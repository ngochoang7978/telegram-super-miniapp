"""Unified Telegram Super Bot + Mobile-First Telegram Mini App (FastAPI, Hugging Face Spaces Docker port 7860)."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.config import Settings, get_settings
from core.scanner_engine.channel_analyzer import analyze_channel_with_gemini
from core.scanner_engine.excel_builder import build_channel_excel
from core.scanner_engine.multi_scanner import scan_any_channel
from core.scanner_engine.translator import translate_channel_content
from core.tiktok_engine.database import AssistantDatabase
from core.tiktok_engine.keyword_expander import (
    expand_topic_keywords,
    translate_single_keyword,
)
from core.tiktok_engine.keyword_store import (
    add_custom_keywords,
    delete_custom_keyword,
    is_cloud_persistence_enabled,
    list_custom_keywords,
    push_to_cloud_sync,
    sync_from_cloud,
)
from core.tiktok_engine.planner import (
    apply_pace_to_month,
    ensure_monthly_plan,
    ensure_weekly_plan,
    get_active_week_bounds,
    local_today,
    solar_to_lunar_vn,
)
from core.tiktok_engine.proposal_generator import generate_three_proposals_for_slot
from core.tiktok_engine.proposal_store import (
    attach_kho_article_to_slot,
    ensure_proposal_docx,
    get_proposal_detail,
    get_slot_proposals_summary,
    get_slot_seen_bvids,
    make_slot_key,
    reconcile_proposals_into_kho,
    save_slot_proposals,
    select_slot_proposal,
    sync_proposals_from_cloud,
)
from core.translator_engine.dedup_store import (
    DuplicateRecord,
    ensure_channel_report_docx,
    ensure_dedup_docx,
    find_duplicate_by_raw_text,
    find_duplicate_video,
    get_channel_full_videos,
    get_channel_info,
    get_channel_stats,
    get_dedup_stats,
    is_dedup_cloud_enabled,
    load_article_content,
    load_cache_index,
    load_channel_report,
    load_scanned_channel_videos,
    record_scanned_channel,
    resolve_bilingual_channel_name,
    save_channel_report,
    save_scanned_channel_videos,
    sync_channels_from_cloud,
    sync_dedup_from_cloud,
)
from core.translator_engine.pipeline import run_pipeline
from core.translator_engine.transcribe_translate import merge_translation_into_continuous_prose
from core.translator_engine.url_router import route_video_input


# ---------------------------------------------------------------------------
# Background Job Store (thread-safe, lightweight)
# ---------------------------------------------------------------------------
_JOBS_LOCK = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_EXECUTOR = ThreadPoolExecutor(max_workers=4)
_TRANSLATE_EXECUTOR = ThreadPoolExecutor(max_workers=2)
_SCAN_EXECUTOR = ThreadPoolExecutor(max_workers=1)

_BILI_CHANNEL_RE = re.compile(r"space\.bilibili\.com/(\d+)|^\s*(\d{5,12})\s*$", re.IGNORECASE)


def _create_job(kind: str, label: str, user_id: Optional[int] = None, initial_status: str = "running") -> str:
    jid = uuid.uuid4().hex[:12]
    with _JOBS_LOCK:
        # Keep RAM lean on Render Free 512MB: prune finished jobs beyond the newest 30
        finished = [
            (k, v.get("updated_ts", 0))
            for k, v in _JOBS.items()
            if v.get("status") not in ("running", "queued")
        ]
        if len(finished) > 30:
            finished.sort(key=lambda item: item[1])
            for k, _ in finished[:-30]:
                _JOBS.pop(k, None)
        _JOBS[jid] = {
            "job_id": jid,
            "kind": kind,
            "label": label,
            "user_id": user_id,
            "status": initial_status,
            "progress": "Đang chờ..." if initial_status == "queued" else "Đang khởi tạo...",
            "created_ts": time.time(),
            "updated_ts": time.time(),
            "result": None,
            "error": None,
        }
    return jid


def _update_job(jid: str, **fields: Any) -> None:
    with _JOBS_LOCK:
        if jid in _JOBS:
            _JOBS[jid].update(fields)
            _JOBS[jid]["updated_ts"] = time.time()


def _get_job(jid: str) -> Optional[Dict[str, Any]]:
    with _JOBS_LOCK:
        j = _JOBS.get(jid)
        return dict(j) if j else None


# ---------------------------------------------------------------------------
# Lightweight Telegram HTTP Helper (Webhook + Document Sender + Mini App Menu)
# ---------------------------------------------------------------------------
class TelegramAPI:
    def __init__(self, token: str) -> None:
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"

    def _client(self, timeout: float = 30.0) -> httpx.Client:
        return httpx.Client(timeout=timeout)

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: Optional[str] = "HTML",
    ) -> Dict[str, Any]:
        if not self.token or not chat_id:
            return {}
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        with self._client() as c:
            r = c.post(f"{self.base}/sendMessage", json=payload)
            if r.status_code == 400 and parse_mode:
                payload.pop("parse_mode", None)
                payload["text"] = html.unescape(re.sub(r"<[^>]+>", "", text))
                r = c.post(f"{self.base}/sendMessage", json=payload)
            return r.json().get("result", {}) if r.status_code == 200 else {}

    def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        if not self.token or not chat_id or not message_id:
            return
        with self._client() as c:
            c.post(
                f"{self.base}/editMessageText",
                json={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )

    def delete_message(self, chat_id: int, message_id: int) -> None:
        if not self.token or not chat_id or not message_id:
            return
        try:
            with self._client(10.0) as c:
                c.post(f"{self.base}/deleteMessage", json={"chat_id": chat_id, "message_id": message_id})
        except Exception:
            pass

    def send_document(self, chat_id: int, file_path: Path, caption: str = "") -> bool:
        if not self.token or not chat_id or not file_path.exists():
            return False
        data: Dict[str, str] = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption[:1000]
        with self._client(120.0) as c:
            with file_path.open("rb") as fh:
                r = c.post(f"{self.base}/sendDocument", data=data, files={"document": (file_path.name, fh)})
                return r.status_code == 200

    def setup_webhook_and_menu(self, space_url: str, webhook_secret: str = "") -> None:
        if not self.token or not space_url:
            return
        wh_url = f"{space_url}/api/telegram/webhook"
        wh_payload: Dict[str, Any] = {"url": wh_url, "allowed_updates": ["message"]}
        if webhook_secret:
            wh_payload["secret_token"] = webhook_secret
        try:
            with self._client(15.0) as c:
                r1 = c.post(f"{self.base}/setWebhook", json=wh_payload)
                print(f"[Telegram] setWebhook -> {wh_url} | status={r1.status_code}")
                r2 = c.post(
                    f"{self.base}/setChatMenuButton",
                    json={
                        "menu_button": {
                            "type": "web_app",
                            "text": "Mở Mini App",
                            "web_app": {"url": f"{space_url}/"},
                        }
                    },
                )
                print(f"[Telegram] setChatMenuButton (Mini App) -> status={r2.status_code}")
        except Exception as exc:
            print(f"[Telegram] Cảnh báo cài đặt Webhook/MenuButton: {exc}")


# ---------------------------------------------------------------------------
# Telegram Mini App initData Verification
# ---------------------------------------------------------------------------
def verify_telegram_init_data(init_data: str, bot_token: str) -> Optional[Dict[str, Any]]:
    """Validate Telegram WebApp initData signature using HMAC-SHA256 per official Telegram docs."""
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(urllib.parse.parse_qsl(init_data, strict_parsing=True))
        received_hash = pairs.pop("hash", "")
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        computed = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(computed, received_hash):
            return None
        user_raw = pairs.get("user")
        return json.loads(user_raw) if user_raw else {}
    except Exception:
        return None


def require_authorized_user(
    x_telegram_init_data: str = Header(default="", alias="X-Telegram-Init-Data"),
) -> Optional[int]:
    """Authenticate Mini App API requests via Telegram initData (allows local preview when DEV_BYPASS_AUTH=1)."""
    cfg = get_settings()
    if os.getenv("DEV_BYPASS_AUTH", "").strip() in {"1", "true", "yes"}:
        allowed = cfg.allowed_user_id_set
        return next(iter(allowed), 0)

    if not cfg.telegram_bot_token:
        return 0

    if x_telegram_init_data:
        user = verify_telegram_init_data(x_telegram_init_data, cfg.telegram_bot_token)
        if user is None:
            raise HTTPException(status_code=401, detail="Xác thực Telegram Mini App không hợp lệ.")
        uid = int(user.get("id") or 0)
        if cfg.allowed_user_id_set and uid not in cfg.allowed_user_id_set:
            raise HTTPException(status_code=403, detail=f"Tài khoản Telegram ({uid}) chưa được cấp quyền.")
        return uid

    # If allowed_user_ids is set and no initData provided, require opening inside Telegram
    if cfg.allowed_user_id_set:
        raise HTTPException(
            status_code=401,
            detail="Vui lòng mở ứng dụng này trực tiếp từ nút 'Mở Mini App' bên trong Telegram.",
        )
    return 0


# ---------------------------------------------------------------------------
# TikTok Assistant DB helper
# ---------------------------------------------------------------------------
def _get_tiktok_db(cfg: Settings) -> AssistantDatabase:
    db = AssistantDatabase(cfg.sqlite_path)
    db.initialize()
    return db


# ---------------------------------------------------------------------------
# FastAPI Lifespan & App Setup
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg = get_settings()
    _get_tiktok_db(cfg)
    # Hydrate all 4 Cloud registries concurrently (~65% faster cold start)
    with ThreadPoolExecutor(max_workers=4) as boot_pool:
        futs = [
            boot_pool.submit(sync_from_cloud, cfg),
            boot_pool.submit(sync_dedup_from_cloud, cfg),
            boot_pool.submit(sync_channels_from_cloud, cfg),
            boot_pool.submit(sync_proposals_from_cloud, cfg),
        ]
        for fut in futs:
            try:
                fut.result()
            except Exception as boot_exc:
                print(f"[Startup] Cloud sync warning: {boot_exc}")
    try:
        reconcile_proposals_into_kho(cfg)
    except Exception as rec_exc:
        print(f"[Startup] Proposal->Kho reconcile warning: {rec_exc}")
    if cfg.telegram_bot_token and cfg.space_url:
        TelegramAPI(cfg.telegram_bot_token).setup_webhook_and_menu(cfg.space_url, cfg.webhook_secret)
    else:
        print("[Startup] Running in local/manual mode (chưa cấu hình SPACE_URL hoặc TELEGRAM_BOT_TOKEN).")
    yield


app = FastAPI(title="Telegram Super MiniApp (Bilibili · Douyin · YouTube · TikTok · Facebook)", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)


@app.middleware("http")
async def _static_cache_headers(request: Request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if path.startswith("/static/") and "v=" in str(request.url.query):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif path == "/":
        resp.headers["Cache-Control"] = "no-cache"
    return resp

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------
class TranslateRequest(BaseModel):
    url: str
    force: bool = False
    clean_vi: bool = False
    natural_vn: bool = True
    send_to_telegram: bool = True


class ResendRequest(BaseModel):
    cache_key: str


class ScanRequest(BaseModel):
    channel: str
    platform: str = "auto"
    max_videos: int = 0
    translate: bool = True
    send_to_telegram: bool = True


class SendFileRequest(BaseModel):
    folder: str
    filename: str


class AnalyzeChannelRequest(BaseModel):
    channel_key: str
    force_rescan: bool = False


class SendChannelReportRequest(BaseModel):
    channel_key: str


class PaceRequest(BaseModel):
    videos_per_day: int
    rebuild_next_week: bool = True
    year: int = 0
    month: int = 0


class SlotStatusRequest(BaseModel):
    status: str


class ExpandTopicRequest(BaseModel):
    seed: str = ""
    count: int = 8


class AddKeywordRequest(BaseModel):
    text: str


class GenerateProposalsRequest(BaseModel):
    replace: bool = False
    natural_vn: bool = True


class PrepareTodayRequest(BaseModel):
    natural_vn: bool = True


class AttachKhoArticleRequest(BaseModel):
    cache_key: str
    scheduled_date: str
    slot_index: int = 1
    auto_select: bool = True


# ---------------------------------------------------------------------------
# Background Workers (shared by Mini App & Telegram Webhook)
# ---------------------------------------------------------------------------
def _run_translate_job(
    job_id: str,
    raw_url: str,
    force: bool,
    clean_vi: bool,
    chat_id: Optional[int],
    status_msg_id: int = 0,
    natural_vn: bool = True,
) -> None:
    cfg = get_settings()
    tg = TelegramAPI(cfg.telegram_bot_token) if (cfg.telegram_bot_token and chat_id) else None
    try:
        _update_job(job_id, status="running", progress="Đang lấy phụ đề / âm thanh & dịch...")
        out = run_pipeline(raw_url, cfg, force=force, clean_vi=clean_vi, natural_vn=natural_vn)

        if out.skipped_duplicate:
            _update_job(
                job_id,
                status="duplicate",
                progress="Video đã tải trước đó — bỏ qua không tải lại!",
                result={
                    "platform": out.platform,
                    "video_id": out.video_id,
                    "title_vi": out.title_vi,
                    "processed_at": out.processed_at,
                    "download_url": (
                        f"/api/files/{out.docx_path.parent.name}/{urllib.parse.quote(out.docx_path.name)}"
                        if out.docx_path and out.docx_path.exists()
                        else ""
                    ),
                },
            )
            if tg and chat_id:
                if status_msg_id:
                    tg.delete_message(chat_id, status_msg_id)
                tg.send_message(
                    chat_id,
                    "⏭️ <b>Video này đã tải &amp; dịch trước đó — bỏ qua không tải lại!</b>\n"
                    f"• <b>Nền tảng:</b> {html.escape(out.platform.upper())} (<code>{html.escape(out.video_id)}</code>)\n"
                    f"• <b>Tiêu đề:</b> {html.escape(out.title_vi[:120])}\n"
                    f"• <b>Đã xử lý lúc:</b> {html.escape(out.processed_at)}",
                )
            return

        sent_tg = False
        if tg and chat_id and out.docx_path and out.docx_path.exists():
            sent_tg = tg.send_document(chat_id, out.docx_path)
            if status_msg_id:
                tg.delete_message(chat_id, status_msg_id)

        dl_url = (
            f"/api/files/{out.docx_path.parent.name}/{urllib.parse.quote(out.docx_path.name)}"
            if out.docx_path and out.docx_path.exists()
            else ""
        )
        _update_job(
            job_id,
            status="done",
            progress="Hoàn tất!",
            result={
                "platform": out.platform,
                "video_id": out.video_id,
                "cache_key": out.docx_path.parent.name if out.docx_path else out.video_id,
                "title": out.title,
                "title_vi": out.title_vi,
                "folder": out.docx_path.parent.name if out.docx_path else "",
                "filename": out.docx_path.name if out.docx_path else "",
                "download_url": dl_url,
                "sent_to_telegram": sent_tg,
            },
        )
    except Exception as exc:
        err_msg = str(exc)
        _update_job(job_id, status="error", progress="Có lỗi xảy ra", error=err_msg)
        if tg and chat_id:
            txt = f"❌ <b>Lỗi xử lý video:</b>\n<code>{html.escape(err_msg[:750])}</code>"
            if status_msg_id:
                tg.edit_message(chat_id, status_msg_id, txt)
            else:
                tg.send_message(chat_id, txt)


def _run_scan_job(
    job_id: str,
    channel_input: str,
    max_videos: int,
    chat_id: Optional[int],
    status_msg_id: int = 0,
    platform_hint: str = "auto",
    do_translate: bool = True,
) -> None:
    cfg = get_settings()
    if max_videos > 0:
        cfg = Settings(**{**cfg.__dict__, "max_videos": max_videos})
    tg = TelegramAPI(cfg.telegram_bot_token) if (cfg.telegram_bot_token and chat_id) else None
    try:
        def _prog(phase: str, done: int, total: int, detail: str) -> None:
            _update_job(job_id, status="running", progress=f"Đang quét {detail}: {done}/{total or '?'} video...")

        _update_job(job_id, status="running", progress="Đang lấy danh sách video kênh...")
        scan = scan_any_channel(channel_input, cfg, platform_hint=platform_hint, progress_cb=_prog)
        if not scan.videos:
            raise RuntimeError("Không tìm thấy video nào từ kênh này.")

        plat_labels = {"bilibili": "Bilibili", "douyin": "Douyin", "youtube": "YouTube", "tiktok": "TikTok", "facebook": "Facebook"}
        plat_label = plat_labels.get(scan.platform, scan.platform.upper())

        api_calls = 0
        translated_cap = 0
        if do_translate:
            if len(scan.videos) > 500:
                translated_cap = 300
                _update_job(
                    job_id,
                    progress=f"Đang dịch nhanh Top {translated_cap}/{len(scan.videos)} tiêu đề mới nhất & nhiều view ({plat_label})...",
                )
            else:
                _update_job(job_id, progress=f"Đang dịch nhanh {len(scan.videos)} tiêu đề ({plat_label})...")
            stats = translate_channel_content(
                scan,
                cfg,
                progress_cb=lambda i, n: _update_job(job_id, progress=f"Đang dịch tiêu đề lượt {i}/{n}..."),
                max_translate_titles=translated_cap,
            )
            api_calls = stats.api_calls
        else:
            scan.channel_name_vi = scan.channel_name_vi or scan.channel_name
            for v in scan.videos:
                if not v.title_vi:
                    v.title_vi = v.title_zh

        ch_id_display = scan.channel_id or (str(scan.mid) if scan.mid else "")
        ch_url_save = channel_input.strip()
        if not ch_url_save.startswith("http"):
            if scan.platform == "bilibili" and ch_id_display:
                ch_url_save = f"https://space.bilibili.com/{ch_id_display}"
            elif scan.platform == "douyin" and ch_id_display:
                ch_url_save = f"https://www.douyin.com/user/{ch_id_display}"
            elif scan.platform == "youtube" and ch_id_display:
                ch_url_save = (
                    f"https://www.youtube.com/{ch_id_display}"
                    if ch_id_display.startswith("@")
                    else f"https://www.youtube.com/channel/{ch_id_display}"
                )
            elif scan.platform == "tiktok" and ch_id_display:
                ch_url_save = f"https://www.tiktok.com/@{ch_id_display.lstrip('@')}"
            elif scan.platform == "facebook" and ch_id_display:
                ch_url_save = f"https://www.facebook.com/{ch_id_display}/videos"

        # Always format Chinese channel names as 'Tên gốc (Dịch nghĩa)' across scan UI, Excel, Telegram & Kho
        scan.channel_name_vi = resolve_bilingual_channel_name(
            settings=cfg,
            platform=scan.platform,
            channel_id=ch_id_display,
            channel_name=scan.channel_name,
            channel_url=ch_url_save,
            translated_hint=(scan.channel_name_vi if do_translate else ""),
        ) or scan.channel_name_vi or scan.channel_name

        _update_job(job_id, progress="Đang xuất file Excel (.xlsx)...")
        xlsx_path = build_channel_excel(scan, cfg.outputs_dir)
        ch_key_saved = ""
        try:
            ch_key_saved = record_scanned_channel(
                settings=cfg,
                platform=scan.platform,
                channel_id=ch_id_display,
                channel_name=scan.channel_name_vi or scan.channel_name,
                channel_url=ch_url_save,
                total_videos=len(scan.videos),
            )
            save_scanned_channel_videos(cfg, ch_key_saved, scan.platform, scan.videos)
        except Exception as rec_exc:
            print(f"[ChannelStore] Warning recording scanned channel: {rec_exc}")
        videos_payload = [
            {
                "bvid": v.bvid,
                "title_vi": v.title_vi or v.title_zh,
                "title_zh": v.title_zh,
                "views": v.views,
                "comments": v.comments_count,
                "duration": v.duration,
                "url": v.url,
            }
            for v in scan.videos[:500]
        ]
        # Mark job DONE immediately so Mini App renders results without waiting for Telegram upload!
        _update_job(
            job_id,
            status="done",
            progress=f"Quét xong {len(scan.videos)} video!",
            result={
                "platform": scan.platform,
                "platform_label": plat_label,
                "channel_key": ch_key_saved,
                "mid": ch_id_display,
                "channel_name": scan.channel_name,
                "channel_name_vi": scan.channel_name_vi or scan.channel_name,
                "total_videos": len(scan.videos),
                "translated_cap": translated_cap,
                "folder": "scans",
                "filename": xlsx_path.name,
                "download_url": f"/api/files/scans/{urllib.parse.quote(xlsx_path.name)}",
                "sent_to_telegram": bool(tg and chat_id),
                "videos": videos_payload,
            },
        )

        # Send Excel to Telegram asynchronously in background
        if tg and chat_id:
            caption = (
                f"📊 Kênh {plat_label}: {scan.channel_name_vi or scan.channel_name}"
                + (f" ({ch_id_display})" if ch_id_display else "")
                + f"\n• Tổng số video: {len(scan.videos)}"
                + (f" | Gemini: {api_calls} lượt" if do_translate else " | Bản gốc")
            )
            def _bg_send() -> None:
                try:
                    tg.send_document(chat_id, xlsx_path, caption=caption)
                    if status_msg_id:
                        tg.delete_message(chat_id, status_msg_id)
                except Exception as send_exc:
                    print(f"[Scan TG Send Warning] {send_exc}")
            _EXECUTOR.submit(_bg_send)
    except Exception as exc:
        err_msg = str(exc)
        _update_job(job_id, status="error", progress="Quét kênh thất bại", error=err_msg)
        if tg and chat_id:
            txt = f"❌ <b>Lỗi quét kênh:</b>\n<code>{html.escape(err_msg[:750])}</code>"
            if status_msg_id:
                tg.edit_message(chat_id, status_msg_id, txt)
            else:
                tg.send_message(chat_id, txt)


def _run_analyze_channel_job(
    job_id: str,
    channel_key: str,
    force_rescan: bool = False,
) -> None:
    """Analyze a channel with Gemini (auto-scanning entire channel first if only single videos exist) and save Report to Kho Cloud."""
    cfg = get_settings()
    try:
        ch_info = get_channel_info(cfg, channel_key) or {}
        platform = str(ch_info.get("platform") or channel_key.split("::", 1)[0]).lower()
        ch_id = str(ch_info.get("channel_id") or "").strip()
        ch_name = str(ch_info.get("channel_name") or ch_id or channel_key).strip()
        ch_url = str(ch_info.get("channel_url") or "").strip()

        scanned = load_scanned_channel_videos(cfg, channel_key)

        # If this channel only has single downloaded videos (0 scanned videos) or force_rescan -> scan entire channel first!
        if not scanned or force_rescan:
            if not ch_url and ch_id:
                if platform == "bilibili":
                    ch_url = f"https://space.bilibili.com/{ch_id}"
                elif platform == "douyin":
                    ch_url = f"https://www.douyin.com/user/{ch_id}"
                elif platform == "youtube":
                    ch_url = (
                        f"https://www.youtube.com/{ch_id}"
                        if ch_id.startswith("@")
                        else f"https://www.youtube.com/channel/{ch_id}"
                    )
                elif platform == "tiktok":
                    ch_url = f"https://www.tiktok.com/@{ch_id.lstrip('@')}"
                elif platform == "facebook":
                    ch_url = f"https://www.facebook.com/{ch_id}/videos"

            if not ch_url:
                raise RuntimeError("Kênh này chưa có đường dẫn kênh để tự quét. Hãy quét kênh từ tab Quét kênh trước.")

            _update_job(job_id, status="running", progress="Đang quét toàn bộ video của kênh...")
            scan_cfg = Settings(**{**cfg.__dict__, "max_videos": 0})

            def _prog(phase: str, done: int, total: int, detail: str) -> None:
                _update_job(job_id, status="running", progress=f"Đang quét {detail}: {done}/{total or '?'} video...")

            scan = scan_any_channel(ch_url, scan_cfg, platform_hint=platform, progress_cb=_prog)
            if not scan.videos:
                raise RuntimeError("Không quét được video nào từ kênh này để phân tích.")

            trans_cap = 300 if len(scan.videos) > 500 else 0
            _update_job(
                job_id,
                status="running",
                progress=(
                    f"Đang dịch nhanh Top {trans_cap}/{len(scan.videos)} tiêu đề..."
                    if trans_cap
                    else f"Đang dịch nhanh {len(scan.videos)} tiêu đề..."
                ),
            )
            try:
                translate_channel_content(scan, cfg, max_translate_titles=trans_cap)
            except Exception as tr_exc:
                print(f"[AnalyzeChannel] Title translation warning (continuing with raw titles): {tr_exc}")
                for v in scan.videos:
                    if not v.title_vi:
                        v.title_vi = v.title_zh

            ch_id_disp = scan.channel_id or (str(scan.mid) if scan.mid else ch_id)
            ch_name = resolve_bilingual_channel_name(
                settings=cfg,
                platform=scan.platform,
                channel_id=ch_id_disp,
                channel_name=scan.channel_name or ch_name,
                channel_url=ch_url,
                translated_hint=scan.channel_name_vi,
            ) or scan.channel_name_vi or scan.channel_name or ch_name

            saved_key = record_scanned_channel(
                settings=cfg,
                platform=scan.platform,
                channel_id=ch_id_disp,
                channel_name=ch_name,
                channel_url=ch_url,
                total_videos=len(scan.videos),
            )
            save_scanned_channel_videos(cfg, channel_key, scan.platform, scan.videos)
            if saved_key != channel_key:
                save_scanned_channel_videos(cfg, saved_key, scan.platform, scan.videos)
            scanned = load_scanned_channel_videos(cfg, channel_key)

        if not scanned:
            raise RuntimeError("Không có dữ liệu video để gửi phân tích.")

        _update_job(
            job_id,
            status="running",
            progress=f"Đang gửi {len(scanned)} video sang Gemini phân tích chuyên sâu...",
        )
        report = analyze_channel_with_gemini(
            channel_key=channel_key,
            channel_name=ch_name,
            platform=platform,
            channel_url=ch_url,
            videos=scanned,
            settings=cfg,
        )
        save_channel_report(cfg, channel_key, report)
        _update_job(
            job_id,
            status="done",
            progress="Hoàn tất báo cáo phân tích!",
            result={
                "channel_key": channel_key,
                "channel_name": ch_name,
                "platform": platform,
                "analyzed_videos_count": len(scanned),
                "total_videos_scanned": len(scanned),
                "updated_at": report.get("updated_at", ""),
            },
        )
    except Exception as exc:
        _update_job(job_id, status="error", progress="Phân tích thất bại", error=str(exc))


# ---------------------------------------------------------------------------
# Routes: Frontend & Health (support both GET and HEAD for UptimeRobot 24/7!)
# ---------------------------------------------------------------------------
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def serve_miniapp() -> HTMLResponse:
    idx = STATIC_DIR / "index.html"
    if not idx.exists():
        return HTMLResponse("<h1>Mini App UI chưa được khởi tạo.</h1>", status_code=404)
    return HTMLResponse(idx.read_text(encoding="utf-8"))


@app.get("/favicon.ico")
async def favicon():
    fav = STATIC_DIR / "favicon.png"
    if fav.exists():
        return FileResponse(path=str(fav), media_type="image/png")
    return HTMLResponse(status_code=204)


@app.api_route("/health", methods=["GET", "HEAD"])
async def health_check() -> Dict[str, Any]:
    cfg = get_settings()
    total, by_plat, _ = get_dedup_stats(cfg)
    return {
        "ok": True,
        "space_url": cfg.space_url,
        "bot_ready": bool(cfg.telegram_bot_token),
        "gemini_ready": bool(cfg.gemini_api_key),
        "groq_ready": bool(cfg.groq_api_key),
        "bilibili_cookies_ready": cfg.bilibili_cookies_file.exists(),
        "dedup_cloud_ready": is_dedup_cloud_enabled(cfg),
        "dedup_total": total,
        "dedup_by_platform": by_plat,
    }


# ---------------------------------------------------------------------------
# Routes: Mini App APIs
# ---------------------------------------------------------------------------
@app.get("/api/status")
async def api_status(user_id: Optional[int] = Depends(require_authorized_user)) -> Dict[str, Any]:
    cfg = get_settings()
    total, by_plat, latest = get_dedup_stats(cfg)
    index = load_cache_index(cfg)
    recent_items = []
    for rec in latest:
        recent_items.append({
            "cache_key": rec.cache_key,
            "platform": rec.platform,
            "video_id": rec.video_id,
            "title_vi": rec.title_vi,
            "updated_at": rec.updated_at,
            "has_file": bool(rec.docx_path and rec.docx_path.exists()),
            "download_url": (
                f"/api/files/{rec.docx_path.parent.name}/{urllib.parse.quote(rec.docx_path.name)}"
                if rec.docx_path and rec.docx_path.exists()
                else ""
            ),
        })
    return {
        "user_id": user_id,
        "gemini_ready": bool(cfg.gemini_api_key),
        "groq_ready": bool(cfg.groq_api_key),
        "bilibili_cookies_ready": cfg.bilibili_cookies_file.exists(),
        "youtube_cookies_ready": cfg.youtube_cookies_file.exists(),
        "dedup_cloud_ready": is_dedup_cloud_enabled(cfg),
        "dedup_total": total,
        "dedup_by_platform": by_plat,
        "recent": recent_items,
        "all_count": len(index),
    }


@app.get("/api/history")
async def api_history(
    q: str = Query(default=""),
    platform: str = Query(default=""),
    source: str = Query(default=""),
    limit: int = Query(default=80, ge=1, le=300),
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    index = load_cache_index(cfg)
    ql = q.strip().lower()
    pl = platform.strip().lower()
    src_filter = source.strip().lower()
    all_rows = []
    for k, v in index.items():
        if not isinstance(v, dict):
            continue
        p_name = str(v.get("platform") or ("bilibili" if k.startswith("BV") else "")).lower()
        if pl and p_name != pl:
            continue
        title_vi = str(v.get("title_vi") or v.get("title") or k)
        ch_name = str(v.get("channel_name") or "")
        topic_code = str(v.get("topic_code") or "")
        slot_key = str(v.get("slot_key") or "")
        sched_date = str(v.get("scheduled_date") or "")
        selected_slot = bool(v.get("selected_for_slot"))
        is_xk = bool(slot_key or str(v.get("source") or "") == "xay_kenh")
        if ql and (
            ql not in title_vi.lower()
            and ql not in k.lower()
            and ql not in ch_name.lower()
            and ql not in topic_code.lower()
        ):
            continue
        raw_p = str(v.get("docx_path") or "")
        dp = Path(raw_p) if raw_p else None
        exists = bool(dp and dp.exists())
        all_rows.append({
            "cache_key": k,
            "platform": p_name or "bilibili",
            "video_id": str(v.get("video_id") or k),
            "title_vi": title_vi,
            "channel_name": ch_name,
            "channel_url": str(v.get("channel_url") or ""),
            "updated_at": str(v.get("updated_at") or ""),
            "has_file": exists,
            "has_article": bool(v.get("has_article")) or (cfg.outputs_dir / k / "article.json").exists(),
            "download_url": f"/api/files/{dp.parent.name}/{urllib.parse.quote(dp.name)}" if exists and dp else "",
            "source": "xay_kenh" if is_xk else str(v.get("source") or ""),
            "slot_key": slot_key,
            "scheduled_date": sched_date,
            "topic_code": topic_code,
            "topic_name": str(v.get("topic_name") or ""),
            "selected_for_slot": selected_slot,
        })

    xay_kenh_count = sum(1 for r in all_rows if r["source"] == "xay_kenh")
    selected_count = sum(1 for r in all_rows if r["selected_for_slot"])

    if src_filter == "xay_kenh":
        rows = [r for r in all_rows if r["source"] == "xay_kenh"]
    elif src_filter == "selected":
        rows = [r for r in all_rows if r["selected_for_slot"]]
    else:
        rows = all_rows

    rows.sort(key=lambda x: x["updated_at"], reverse=True)
    return {
        "total": len(rows),
        "total_all": len(all_rows),
        "xay_kenh_count": xay_kenh_count,
        "selected_count": selected_count,
        "items": rows[:limit],
    }


@app.get("/api/channels")
async def api_channels(
    q: str = Query(default=""),
    platform: str = Query(default=""),
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    # Channel video rows load on-demand via /api/channels/videos -> strip redundant videos list (~65% smaller JSON!)
    return get_channel_stats(cfg, q=q, platform=platform, include_videos=False)


@app.get("/api/channels/videos")
async def api_channel_videos(
    channel_key: str = Query(...),
    sort: str = Query(default="time"),
    filter: str = Query(default="all"),
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    data = get_channel_full_videos(cfg, channel_key=channel_key, sort_by=sort, filter_mode=filter)
    for v in data["videos"]:
        if v.get("download_url"):
            parts = v["download_url"].split("/")
            if len(parts) >= 5:
                parts[-1] = urllib.parse.quote(parts[-1])
                v["download_url"] = "/".join(parts)
    return data


@app.post("/api/channels/analyze")
async def api_analyze_channel(
    req: AnalyzeChannelRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    ck = (req.channel_key or "").strip()
    if not ck:
        raise HTTPException(status_code=400, detail="Thiếu mã kênh (channel_key).")
    jid = _create_job("analyze_channel", ck[:80], user_id=user_id, initial_status="running")
    _EXECUTOR.submit(_run_analyze_channel_job, jid, ck, req.force_rescan)
    return {"status": "running", "job_id": jid}


@app.get("/api/channels/report")
async def api_get_channel_report(
    channel_key: str = Query(...),
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    rep = load_channel_report(cfg, channel_key.strip())
    if not rep or not rep.get("report_md"):
        raise HTTPException(status_code=404, detail="Kênh này chưa có báo cáo phân tích. Hãy bấm 'Phân tích' trước.")
    return rep


@app.post("/api/channels/report/send")
async def api_send_channel_report(
    req: SendChannelReportRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    if not user_id or not cfg.telegram_bot_token:
        raise HTTPException(status_code=400, detail="Chỉ gửi được khi mở Mini App bên trong Telegram.")
    try:
        dp = ensure_channel_report_docx(cfg, req.channel_key.strip())
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    ok = TelegramAPI(cfg.telegram_bot_token).send_document(user_id, dp)
    if not ok:
        raise HTTPException(status_code=502, detail="Không gửi được file báo cáo tới Telegram.")
    return {"ok": True, "filename": dp.name}


@app.get("/api/articles/{cache_key}")
async def api_get_saved_article(
    cache_key: str,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    art = load_article_content(cache_key, cfg)
    if not art or not art.get("content_md"):
        raise HTTPException(
            status_code=404,
            detail="Bài viết này được dịch trước khi bật lưu toàn văn Cloud. Hãy bấm 'Dịch lại' 1 lần để lưu vĩnh viễn!",
        )
    idx_entry = load_cache_index(cfg).get(cache_key)
    meta = idx_entry if isinstance(idx_entry, dict) else {}
    return {
        "cache_key": cache_key,
        "platform": str(art.get("platform") or ""),
        "video_id": str(art.get("video_id") or cache_key),
        "url": str(art.get("url") or ""),
        "author": str(art.get("author") or ""),
        "views": int(art.get("views") or 0),
        "title_vi": str(art.get("title_vi") or art.get("title") or cache_key),
        "summary_vi": "",
        "content_md": merge_translation_into_continuous_prose(str(art.get("content_md") or "")),
        "updated_at": str(art.get("updated_at") or ""),
        "slot_key": str(meta.get("slot_key") or ""),
        "scheduled_date": str(meta.get("scheduled_date") or ""),
        "topic_code": str(meta.get("topic_code") or ""),
        "selected_for_slot": bool(meta.get("selected_for_slot")),
    }


@app.post("/api/history/resend")
async def api_history_resend(
    req: ResendRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    if not user_id or not cfg.telegram_bot_token:
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ gửi lại qua Telegram khi mở từ trong Telegram.")
    try:
        dp = ensure_dedup_docx(req.cache_key, cfg)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    ok = TelegramAPI(cfg.telegram_bot_token).send_document(user_id, dp)
    if not ok:
        raise HTTPException(status_code=502, detail="Không gửi được file tới Telegram.")
    return {"ok": True, "filename": dp.name}


@app.post("/api/translate")
async def api_translate(
    req: TranslateRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    raw_url = (req.url or "").strip()
    if not raw_url:
        raise HTTPException(status_code=400, detail="Vui lòng dán link video.")

    # Instant pre-check for duplicate when not forcing
    if not req.force and not req.clean_vi:
        dup = find_duplicate_by_raw_text(raw_url, cfg)
        if dup is None:
            try:
                routed = route_video_input(raw_url)
                dup = find_duplicate_video(raw_url, routed, cfg)
            except ValueError as err:
                raise HTTPException(status_code=400, detail=str(err)) from err
        if dup is not None:
            return {
                "status": "duplicate",
                "platform": dup.platform,
                "video_id": dup.video_id,
                "cache_key": dup.cache_key,
                "title_vi": dup.title_vi,
                "processed_at": dup.updated_at,
                "has_article": dup.has_article,
                "download_url": (
                    f"/api/files/{dup.docx_path.parent.name}/{urllib.parse.quote(dup.docx_path.name)}"
                    if dup.docx_path and dup.docx_path.exists()
                    else ""
                ),
            }
    else:
        try:
            route_video_input(raw_url)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err

    jid = _create_job("translate", raw_url[:80], user_id=user_id, initial_status="queued")
    target_chat = user_id if (req.send_to_telegram and user_id) else None
    _TRANSLATE_EXECUTOR.submit(_run_translate_job, jid, raw_url, req.force, req.clean_vi, target_chat, 0, req.natural_vn)
    return {"status": "queued", "job_id": jid}


@app.post("/api/scan")
async def api_scan_channel(
    req: ScanRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    ch = (req.channel or "").strip()
    if not ch:
        raise HTTPException(status_code=400, detail="Vui lòng nhập link kênh hoặc @handle / UID.")
    jid = _create_job("scan", ch[:80], user_id=user_id, initial_status="queued")
    target_chat = user_id if (req.send_to_telegram and user_id) else None
    _SCAN_EXECUTOR.submit(_run_scan_job, jid, ch, req.max_videos, target_chat, 0, req.platform, req.translate)
    return {"status": "queued", "job_id": jid}


@app.post("/api/files/send")
async def api_send_file_to_telegram(
    req: SendFileRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    if not user_id or not cfg.telegram_bot_token:
        raise HTTPException(status_code=400, detail="Chỉ gửi được khi mở Mini App bên trong Telegram.")
    safe_folder = Path(req.folder).name
    safe_name = Path(req.filename).name
    target = (cfg.outputs_dir / safe_folder / safe_name).resolve()
    if not str(target).startswith(str(cfg.outputs_dir.resolve())) or not target.exists():
        raise HTTPException(status_code=404, detail="File không còn trên máy chủ.")
    ok = TelegramAPI(cfg.telegram_bot_token).send_document(user_id, target)
    if not ok:
        raise HTTPException(status_code=502, detail="Không gửi được file tới Telegram.")
    return {"ok": True, "filename": target.name}


@app.get("/api/jobs/{job_id}")
async def api_get_job(job_id: str, _uid: Optional[int] = Depends(require_authorized_user)) -> Dict[str, Any]:
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình.")
    return job


@app.get("/api/files/{folder}/{filename}")
async def api_download_file(folder: str, filename: str) -> FileResponse:
    cfg = get_settings()
    safe_folder = Path(folder).name
    safe_name = Path(filename).name
    target = (cfg.outputs_dir / safe_folder / safe_name).resolve()
    if not str(target).startswith(str(cfg.outputs_dir.resolve())) or not target.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file.")
    return FileResponse(str(target), filename=safe_name)


# ---------------------------------------------------------------------------
# Routes: TikTok Assistant Planner & Topics APIs
# ---------------------------------------------------------------------------
@app.get("/api/tiktok/plan")
async def api_tiktok_plan(
    week_offset: int = Query(default=0, ge=-4, le=8),
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    base_mon, _ = get_active_week_bounds(db, offset_hours=cfg.timezone_offset_hours)
    from datetime import timedelta

    target_mon = base_mon + timedelta(days=week_offset * 7)
    plan, slots = ensure_weekly_plan(db, target_mon)
    pace = int(db.get_config("videos_per_day", "1") or "1")
    return {
        "pace": pace,
        "week_number": plan.week_number,
        "week_start": plan.week_start_date,
        "week_end": plan.week_end_date,
        "total_slots": len(slots),
        "today": local_today(cfg.timezone_offset_hours).isoformat(),
        "slots": [
            {
                "id": s.id,
                "slot_key": make_slot_key(s.scheduled_date, s.slot_index),
                "date": s.scheduled_date,
                "weekday": s.day_of_week,
                "slot_index": s.slot_index,
                "topic_code": s.topic_code,
                "topic_name": s.topic_name_vi,
                "stage": s.topic_stage,
                "priority_group": s.topic_priority,
                "keyword_zh": s.keyword_zh,
                "keyword_vi": s.suggested_angle_vi,
                "status": s.status,
                "proposals": get_slot_proposals_summary(cfg, make_slot_key(s.scheduled_date, s.slot_index)),
            }
            for s in slots
        ],
    }


@app.get("/api/tiktok/plan/month")
async def api_tiktok_plan_month(
    year: int = Query(default=0),
    month: int = Query(default=0),
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    import calendar
    from datetime import date, timedelta

    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    today_dt = local_today(cfg.timezone_offset_hours)
    today_iso = today_dt.isoformat()

    y = year if 2020 <= year <= 2035 else today_dt.year
    m = month if 1 <= month <= 12 else today_dt.month

    slots = ensure_monthly_plan(db, y, m)
    pace = int(db.get_config("videos_per_day", "1") or "1")

    days_in_month = calendar.monthrange(y, m)[1]
    first_day = date(y, m, 1)
    start_offset = first_day.weekday()  # Monday = 0
    total_cells = ((start_offset + days_in_month + 6) // 7) * 7

    grid_days: List[Dict[str, Any]] = []
    for idx in range(total_cells):
        dt = first_day + timedelta(days=idx - start_offset)
        iso = dt.isoformat()
        lun = solar_to_lunar_vn(dt, tz=float(cfg.timezone_offset_hours))
        grid_days.append({
            "date": iso,
            "day": dt.day,
            "month": dt.month,
            "year": dt.year,
            "weekday": dt.isoweekday(),
            "outside": dt.month != m,
            "is_today": iso == today_iso,
            "lunar": lun,
        })

    slot_payloads = []
    for s in slots:
        sk = make_slot_key(s.scheduled_date, s.slot_index)
        slot_payloads.append({
            "id": s.id,
            "slot_key": sk,
            "date": s.scheduled_date,
            "weekday": s.day_of_week,
            "slot_index": s.slot_index,
            "topic_code": s.topic_code,
            "topic_name": s.topic_name_vi,
            "stage": s.topic_stage,
            "priority_group": s.topic_priority,
            "keyword_zh": s.keyword_zh,
            "keyword_vi": s.suggested_angle_vi,
            "status": s.status,
            "proposals": get_slot_proposals_summary(cfg, sk),
        })

    return {
        "year": y,
        "month": m,
        "pace": pace,
        "today": today_iso,
        "total_slots": len(slot_payloads),
        "days": grid_days,
        "slots": slot_payloads,
    }


@app.post("/api/tiktok/pace")
async def api_tiktok_pace(
    req: PaceRequest,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    pace = max(1, min(5, int(req.videos_per_day)))
    db = _get_tiktok_db(cfg)
    db.set_config("videos_per_day", str(pace))
    if 2020 <= req.year <= 2035 and 1 <= req.month <= 12:
        apply_pace_to_month(db, req.year, req.month)
    elif req.rebuild_next_week:
        today_dt = local_today(cfg.timezone_offset_hours)
        apply_pace_to_month(db, today_dt.year, today_dt.month)
    return {"ok": True, "videos_per_day": pace}


@app.post("/api/tiktok/slot/{slot_id}/status")
async def api_tiktok_slot_status(
    slot_id: int,
    req: SlotStatusRequest,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    allowed_st = {"planned", "scripted", "filmed", "published", "skipped"}
    st = (req.status or "").strip().lower()
    if st not in allowed_st:
        raise HTTPException(status_code=400, detail=f"Trạng thái không hợp lệ: {st}")
    db = _get_tiktok_db(cfg)
    db.update_slot_status(slot_id, st)
    return {"ok": True, "slot_id": slot_id, "status": st}


def _run_slot_proposals_job(
    job_id: str,
    slot_id: int,
    slot_key: str,
    topic_code: str,
    topic_name: str,
    keyword_zh: str,
    replace: bool,
    natural_vn: bool = True,
) -> None:
    cfg = get_settings()
    try:
        _update_job(job_id, status="running", progress="Đang săn Top 3 video Bilibili...")
        exclude = set(get_slot_seen_bvids(cfg, slot_key)) if replace else set()
        proposals = generate_three_proposals_for_slot(
            keyword_zh=keyword_zh,
            cfg=cfg,
            exclude_bvids=exclude,
            progress_cb=lambda msg: _update_job(job_id, status="running", progress=msg),
            target_count=3,
            natural_vn=natural_vn,
        )
        save_slot_proposals(cfg, slot_key, topic_code, keyword_zh, proposals, topic_name=topic_name)
        _update_job(
            job_id,
            status="done",
            progress=f"Đã tạo sẵn {len(proposals)} bản dịch & lưu vào Kho!",
            result={
                "slot_id": slot_id,
                "slot_key": slot_key,
                "proposals": get_slot_proposals_summary(cfg, slot_key),
            },
        )
    except Exception as exc:
        _update_job(job_id, status="error", progress="Tạo 3 bản dịch thất bại", error=str(exc))


@app.post("/api/tiktok/slot/{slot_id}/proposals/generate")
async def api_generate_slot_proposals(
    slot_id: int,
    req: GenerateProposalsRequest,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    slot = db.get_slot_by_id(slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch quay này.")
    if not slot.keyword_zh:
        raise HTTPException(status_code=400, detail="Slot này chưa có từ khóa tiếng Trung.")

    slot_key = make_slot_key(slot.scheduled_date, slot.slot_index)
    jid = _create_job("proposals", f"{slot.topic_code}:{slot_key}", user_id=user_id, initial_status="queued")
    _TRANSLATE_EXECUTOR.submit(
        _run_slot_proposals_job,
        jid,
        slot.id,
        slot_key,
        slot.topic_code,
        slot.topic_name_vi,
        slot.keyword_zh,
        req.replace,
        req.natural_vn,
    )
    return {"status": "queued", "job_id": jid, "slot_id": slot.id, "slot_key": slot_key}


@app.post("/api/tiktok/proposals/prepare-today")
async def api_prepare_today_proposals(
    req: Optional[PrepareTodayRequest] = None,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    natural_vn = req.natural_vn if req is not None else True
    today_dt = local_today(cfg.timezone_offset_hours)
    today_iso = today_dt.isoformat()
    slots = ensure_monthly_plan(db, today_dt.year, today_dt.month)

    today_slots = [s for s in slots if s.scheduled_date == today_iso]
    if not today_slots:
        today_slots = slots[:1]

    jobs_started: List[Dict[str, Any]] = []
    for s in today_slots:
        sk = make_slot_key(s.scheduled_date, s.slot_index)
        if get_slot_proposals_summary(cfg, sk):
            continue
        if not s.keyword_zh:
            continue
        jid = _create_job("proposals", f"{s.topic_code}:{sk}", user_id=user_id, initial_status="queued")
        _TRANSLATE_EXECUTOR.submit(
            _run_slot_proposals_job,
            jid,
            s.id,
            sk,
            s.topic_code,
            s.topic_name_vi,
            s.keyword_zh,
            False,
            natural_vn,
        )
        jobs_started.append({"job_id": jid, "slot_id": s.id, "slot_key": sk})

    return {"ok": True, "started_count": len(jobs_started), "jobs": jobs_started}


@app.get("/api/tiktok/proposals/{slot_key}/{bvid}")
async def api_get_proposal_detail(
    slot_key: str,
    bvid: str,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    detail = get_proposal_detail(cfg, slot_key, bvid)
    if not detail:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài viết đề xuất này.")
    return {
        "slot_key": slot_key,
        "bvid": detail["bvid"],
        "cache_key": str(detail.get("cache_key") or detail["bvid"]),
        "platform": str(detail.get("platform") or "bilibili"),
        "url": detail.get("url", ""),
        "author": detail.get("author", ""),
        "views": int(detail.get("views") or 0),
        "duration": detail.get("duration", ""),
        "title_vi": detail.get("title_vi", ""),
        "summary_vi": "",
        "content_md": merge_translation_into_continuous_prose(str(detail.get("content_md") or "")),
        "selected": bool(detail.get("selected")),
    }


@app.post("/api/tiktok/slot/{slot_id}/proposals/{bvid}/select")
async def api_select_slot_proposal(
    slot_id: int,
    bvid: str,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    slot = db.get_slot_by_id(slot_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch quay này.")
    slot_key = make_slot_key(slot.scheduled_date, slot.slot_index)
    chosen = select_slot_proposal(
        cfg,
        slot_key,
        bvid,
        topic_code=slot.topic_code,
        topic_name=slot.topic_name_vi,
    )
    if not chosen:
        raise HTTPException(status_code=404, detail="Không tìm thấy bản dịch để chọn.")
    if slot.status == "planned":
        db.update_slot_status(slot_id, "scripted")
    return {"ok": True, "slot_id": slot_id, "slot_key": slot_key, "selected_bvid": bvid}


@app.post("/api/tiktok/slot/attach-article")
async def api_attach_kho_article_to_slot(
    req: AttachKhoArticleRequest,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    from datetime import date

    cfg = get_settings()
    ck = (req.cache_key or "").strip()
    sched_str = (req.scheduled_date or "").strip()
    if not ck or not sched_str:
        raise HTTPException(status_code=400, detail="Thiếu mã bài viết hoặc ngày dự kiến.")
    try:
        target_dt = date.fromisoformat(sched_str)
    except ValueError as err:
        raise HTTPException(status_code=400, detail="Định dạng ngày không hợp lệ (YYYY-MM-DD).") from err

    idx = load_cache_index(cfg)
    meta = idx.get(ck) if isinstance(idx.get(ck), dict) else {}
    art = load_article_content(ck, cfg) or {}
    if not meta and not art:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài dịch này trong Kho.")

    article_payload = {
        "cache_key": ck,
        "platform": str(art.get("platform") or meta.get("platform") or "bilibili"),
        "video_id": str(art.get("video_id") or meta.get("video_id") or ck),
        "url": str(art.get("url") or meta.get("resolved_url") or ""),
        "author": str(art.get("author") or meta.get("channel_name") or ""),
        "views": int(art.get("views") or 0),
        "duration": str(art.get("duration") or ""),
        "title": str(art.get("title") or meta.get("title") or ""),
        "title_vi": str(art.get("title_vi") or meta.get("title_vi") or ck),
        "content_md": str(art.get("content_md") or ""),
    }

    db = _get_tiktok_db(cfg)
    month_slots = ensure_monthly_plan(db, target_dt.year, target_dt.month)
    day_slots = [s for s in month_slots if s.scheduled_date == sched_str]
    if not day_slots:
        raise HTTPException(status_code=404, detail="Không tìm thấy khung lịch cho ngày này.")

    target_slot = next((s for s in day_slots if s.slot_index == req.slot_index), day_slots[0])
    slot_key = make_slot_key(target_slot.scheduled_date, target_slot.slot_index)
    attach_kho_article_to_slot(
        cfg=cfg,
        slot_key=slot_key,
        topic_code=target_slot.topic_code,
        topic_name=target_slot.topic_name_vi,
        keyword_zh=target_slot.keyword_zh,
        article=article_payload,
        auto_select=req.auto_select,
    )
    if target_slot.status == "planned":
        db.update_slot_status(target_slot.id, "scripted")

    return {
        "ok": True,
        "slot_id": target_slot.id,
        "slot_key": slot_key,
        "scheduled_date": target_slot.scheduled_date,
        "topic_code": target_slot.topic_code,
        "title_vi": article_payload["title_vi"],
    }


@app.post("/api/tiktok/proposals/{slot_key}/{bvid}/send")
async def api_send_proposal_docx(
    slot_key: str,
    bvid: str,
    user_id: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    if not user_id or not cfg.telegram_bot_token:
        raise HTTPException(status_code=400, detail="Chỉ gửi được khi mở Mini App bên trong Telegram.")
    try:
        docx_path = ensure_proposal_docx(cfg, slot_key, bvid)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    ok = TelegramAPI(cfg.telegram_bot_token).send_document(user_id, docx_path)
    if not ok:
        raise HTTPException(status_code=502, detail="Không gửi được file .docx tới Telegram.")
    return {"ok": True, "filename": docx_path.name}


@app.get("/api/tiktok/proposals/{slot_key}/{bvid}/download")
async def api_download_proposal_docx(slot_key: str, bvid: str) -> FileResponse:
    cfg = get_settings()
    try:
        docx_path = ensure_proposal_docx(cfg, slot_key, bvid)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    return FileResponse(str(docx_path), filename=docx_path.name)


@app.get("/api/tiktok/topics")
async def api_tiktok_topics(_uid: Optional[int] = Depends(require_authorized_user)) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    topics = db.list_topics(active_only=True)
    custom_all = list_custom_keywords(cfg)
    custom_by_code: Dict[str, List[Dict[str, Any]]] = {}
    for item in custom_all:
        tc = str(item.get("topic_code", "")).upper()
        custom_by_code.setdefault(tc, []).append(item)

    result_topics: List[Dict[str, Any]] = []
    for t in topics:
        tc = t.code.upper()
        seed_kws = db.list_topic_keywords(t.id)
        merged_kws: List[Dict[str, Any]] = []
        # Custom permanent keywords first (newest on top)
        for ck in custom_by_code.get(tc, []):
            merged_kws.append({
                "id": str(ck.get("id", "")),
                "keyword_zh": str(ck.get("keyword_zh", "")),
                "meaning_vi": str(ck.get("meaning_vi", "")),
                "question_type": str(ck.get("question_type", "HOW? (Cách làm)")),
                "source": str(ck.get("source", "AI")),
                "is_custom": True,
            })
        for sk in seed_kws:
            merged_kws.append({
                "id": f"seed_{sk.seq_no}",
                "keyword_zh": sk.keyword_zh,
                "meaning_vi": sk.meaning_vi,
                "question_type": sk.question_type,
                "source": "Kho gốc",
                "is_custom": False,
            })
        result_topics.append({
            "id": t.id,
            "code": t.code,
            "name_vi": t.name_vi,
            "priority_group": t.priority_group,
            "stage": t.stage,
            "description_vi": t.description_vi,
            "keywords_zh": [k["keyword_zh"] for k in merged_kws[:10]],
            "keywords": merged_kws,
            "custom_count": len(custom_by_code.get(tc, [])),
        })

    return {
        "total": len(result_topics),
        "cloud_persistence": is_cloud_persistence_enabled(cfg),
        "topics": result_topics,
    }


@app.post("/api/tiktok/topics/{topic_code}/expand")
async def api_expand_topic_keywords(
    topic_code: str,
    req: ExpandTopicRequest,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    topic = db.get_topic_by_code(topic_code.strip().upper())
    if topic is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy chủ đề {topic_code}")

    seed_kws = db.list_topic_keywords(topic.id)
    custom_kws = list_custom_keywords(cfg, topic.code)
    existing_zh = [k.keyword_zh for k in seed_kws] + [str(c.get("keyword_zh", "")) for c in custom_kws]

    try:
        expanded = expand_topic_keywords(
            cfg=cfg,
            topic_code=topic.code,
            topic_name_vi=topic.name_vi,
            topic_stage=topic.stage,
            topic_desc_vi=topic.description_vi,
            existing_zh=existing_zh,
            seed_input=req.seed,
            count=req.count,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    added, snapshot = add_custom_keywords(
        cfg=cfg,
        topic_code=topic.code,
        new_entries=expanded["items"],
        existing_zh_set=set(existing_zh),
    )
    if added and is_cloud_persistence_enabled(cfg):
        _EXECUTOR.submit(push_to_cloud_sync, cfg, snapshot)

    return {
        "ok": True,
        "topic_code": topic.code,
        "bili_hits": expanded["bili_hits"],
        "baidu_hits": expanded["baidu_hits"],
        "added_count": len(added),
        "cloud_persistence": is_cloud_persistence_enabled(cfg),
        "added": [
            {
                "id": it["id"],
                "keyword_zh": it["keyword_zh"],
                "meaning_vi": it["meaning_vi"],
                "question_type": it["question_type"],
                "source": it["source"],
                "is_custom": True,
            }
            for it in added
        ],
    }


@app.post("/api/tiktok/topics/{topic_code}/keywords")
async def api_add_single_keyword(
    topic_code: str,
    req: AddKeywordRequest,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    db = _get_tiktok_db(cfg)
    topic = db.get_topic_by_code(topic_code.strip().upper())
    if topic is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy chủ đề {topic_code}")

    raw_text = (req.text or "").strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Vui lòng nhập từ khóa.")

    try:
        entry = translate_single_keyword(cfg, raw_text, topic.name_vi)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    seed_kws = db.list_topic_keywords(topic.id)
    existing_zh = {k.keyword_zh for k in seed_kws}
    added, snapshot = add_custom_keywords(cfg, topic.code, [entry], existing_zh_set=existing_zh)
    if not added:
        raise HTTPException(status_code=409, detail="Từ khóa tiếng Trung này đã có trong chủ đề.")
    if is_cloud_persistence_enabled(cfg):
        _EXECUTOR.submit(push_to_cloud_sync, cfg, snapshot)

    it = added[0]
    return {
        "ok": True,
        "cloud_persistence": is_cloud_persistence_enabled(cfg),
        "item": {
            "id": it["id"],
            "keyword_zh": it["keyword_zh"],
            "meaning_vi": it["meaning_vi"],
            "question_type": it["question_type"],
            "source": it["source"],
            "is_custom": True,
        },
    }


@app.delete("/api/tiktok/topics/{topic_code}/keywords/{kw_id}")
async def api_delete_custom_keyword(
    topic_code: str,
    kw_id: str,
    _uid: Optional[int] = Depends(require_authorized_user),
) -> Dict[str, Any]:
    cfg = get_settings()
    deleted, snapshot = delete_custom_keyword(cfg, topic_code, kw_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Không tìm thấy từ khóa tùy chỉnh để xóa.")
    if is_cloud_persistence_enabled(cfg):
        _EXECUTOR.submit(push_to_cloud_sync, cfg, snapshot)
    return {"ok": True, "deleted_id": kw_id}


# ---------------------------------------------------------------------------
# Route: Telegram Bot Webhook (Direct Chat + Mini App Launcher)
# ---------------------------------------------------------------------------
@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request) -> JSONResponse:
    cfg = get_settings()
    if cfg.webhook_secret:
        hdr = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if hdr != cfg.webhook_secret:
            raise HTTPException(status_code=403, detail="Invalid webhook secret")

    update = await request.json()
    msg = update.get("message")
    if not isinstance(msg, dict):
        return JSONResponse({"ok": True})

    # Run webhook handler in background so Telegram ALWAYS gets instant 200 OK (<50ms) and never drops updates!
    _EXECUTOR.submit(_process_telegram_message_sync, msg, cfg)
    return JSONResponse({"ok": True})


def _process_telegram_message_sync(msg: Dict[str, Any], cfg: Settings) -> None:
    try:
        sender = msg.get("from") or {}
        if sender.get("is_bot"):
            return

        chat_id = int((msg.get("chat") or {}).get("id") or 0)
        user_id = int(sender.get("id") or 0)
        text = str(msg.get("text") or msg.get("caption") or "").strip()
        if not chat_id or not text:
            return

        tg = TelegramAPI(cfg.telegram_bot_token)

        if text.startswith("/id"):
            tg.send_message(chat_id, f"🆔 Telegram User ID của bạn: <code>{user_id}</code>")
            return

        if cfg.allowed_user_id_set and user_id not in cfg.allowed_user_id_set:
            tg.send_message(chat_id, f"⛔ Bot riêng tư (User ID: <code>{user_id}</code>).")
            return

        miniapp_markup = (
            {
                "inline_keyboard": [
                    [{"text": "Mở Siêu Ứng Dụng (Mini App)", "web_app": {"url": f"{cfg.space_url}/"}}]
                ]
            }
            if cfg.space_url
            else None
        )

        if text.startswith("/start") or text.startswith("/help") or text.startswith("/app"):
            tg.send_message(
                chat_id,
                "<b>Siêu Bot Nghiên Cứu Video &amp; Trợ Lý TikTok (Cloud 24/7)</b>\n\n"
                "• <b>Dán link video</b> (Bilibili · Douyin · YouTube · TikTok · Facebook) → lọc trùng tự động &amp; trả file <b>.docx báo chí 3 cột 11pt</b> kèm tóm tắt đầu bài.\n"
                "• <b>Dán link kênh Bilibili</b> (<code>space.bilibili.com/...</code> hoặc <code>/scan &lt;link&gt;</code>) → quét toàn kênh &amp; trả Excel <b>.xlsx</b>.\n"
                "• <b>Bấm nút bên dưới</b> để mở giao diện <b>Mini App</b> trên điện thoại.\n\n"
                "Lệnh nhanh: <code>/stats</code> · <code>/resend &lt;link&gt;</code> · <code>/force &lt;link&gt;</code>",
                reply_markup=miniapp_markup,
            )
            return

        if text.startswith("/stats"):
            total, by_plat, latest = get_dedup_stats(cfg)
            plat_s = " · ".join(f"{k.upper()}: <b>{v}</b>" for k, v in sorted(by_plat.items())) or "Chưa có"
            rec_s = "\n".join(f"• [{r.platform.upper()}] {html.escape(r.title_vi[:55])}" for r in latest)
            tg.send_message(
                chat_id,
                f"<b>Kho lọc trùng: {total} video</b>\n{plat_s}\n\n<b>5 video gần nhất:</b>\n{rec_s or '(Trống)'}",
                reply_markup=miniapp_markup,
            )
            return

        # Channel scan command (/scan <url>) or direct space.bilibili.com link
        if text.startswith("/scan") or _BILI_CHANNEL_RE.search(text):
            ch_input = text[len("/scan") :].strip() if text.startswith("/scan") else text
            st = tg.send_message(chat_id, "⏳ Đang quét danh sách video kênh trên Cloud...")
            jid = _create_job("scan", ch_input[:80], user_id=user_id)
            _run_scan_job(jid, ch_input, 0, chat_id, int(st.get("message_id") or 0), "auto")
            return

        # Video translation command (/force, /clean, /resend, or plain link)
        force = text.startswith("/force")
        clean_vi = text.startswith("/clean")
        resend = text.startswith("/resend")
        clean_text = re.sub(r"^/(?:force|clean|resend)\s*", "", text).strip()

        if not force and not clean_vi:
            dup = find_duplicate_by_raw_text(clean_text, cfg)
            if dup is None:
                try:
                    routed = route_video_input(clean_text)
                    dup = find_duplicate_video(clean_text, routed, cfg)
                except ValueError as err:
                    tg.send_message(chat_id, f"❓ {html.escape(str(err))}", reply_markup=miniapp_markup)
                    return
            if dup is not None:
                if resend:
                    try:
                        dp = ensure_dedup_docx(dup.cache_key, cfg)
                        tg.send_document(chat_id, dp)
                    except FileNotFoundError:
                        tg.send_message(chat_id, "⚠️ Bài cũ chưa có bản lưu toàn văn trên Cloud. Hãy dùng <code>/force &lt;link&gt;</code>.")
                else:
                    tg.send_message(
                        chat_id,
                        "⏭️ <b>Video này đã tải &amp; dịch trước đó — bỏ qua không tải lại!</b>\n"
                        f"• <b>Nền tảng:</b> {html.escape(dup.platform.upper())} (<code>{html.escape(dup.video_id)}</code>)\n"
                        f"• <b>Tiêu đề:</b> {html.escape(dup.title_vi[:120])}\n"
                        f"• <b>Đã xử lý lúc:</b> {html.escape(dup.updated_at)}\n\n"
                        "Dùng <code>/resend &lt;link&gt;</code> để lấy lại file cũ hoặc <code>/force &lt;link&gt;</code> để dịch lại.",
                    )
                return
            if resend:
                tg.send_message(chat_id, "❓ Video này chưa có trong kho. Hãy dán thẳng link để tải mới.")
                return
        else:
            try:
                routed = route_video_input(clean_text)
            except ValueError as err:
                tg.send_message(chat_id, f"❓ {html.escape(str(err))}")
                return

        st = tg.send_message(
            chat_id,
            f"⏳ Đang xử lý <b>{html.escape(routed.platform.upper())}</b> (<code>{html.escape(routed.video_id)}</code>)...",
        )
        jid = _create_job("translate", clean_text[:80], user_id=user_id)
        _run_translate_job(jid, clean_text, force, clean_vi, chat_id, int(st.get("message_id") or 0))
    except Exception as exc:
        print(f"[Webhook Error] {exc}")
