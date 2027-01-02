"""Permanent Cloud-synced storage for 3 translated Bilibili article proposals per daily slot."""

from __future__ import annotations

import base64
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core.config import Settings
from core.translator_engine.browser_collector import BilibiliVideoData
from core.translator_engine.dedup_store import (
    _gh_put_file,
    _schedule_cloud_sync as _schedule_dedup_cloud_sync,
    sync_slot_selection_to_kho,
    upsert_proposal_into_kho,
)
from core.translator_engine.docx_builder import build_complete_video_docx, sanitize_docx_filename
from core.translator_engine.transcribe_translate import merge_translation_into_continuous_prose

_CLOUD_FILE = "slot_proposals.json"
_LOCK = threading.RLock()
_MEM_LOADED_DIR: Optional[Path] = None
_MEM_SLOTS: Dict[str, Dict[str, Any]] = {}
_SYNC_IN_FLIGHT = False
_SYNC_PENDING = False


def make_slot_key(scheduled_date: str, slot_index: int) -> str:
    return f"{scheduled_date}_{int(slot_index)}"


def _now_iso(offset_hours: int = 7) -> str:
    return datetime.now(timezone(timedelta(hours=offset_hours))).isoformat(timespec="seconds")


def _local_path(cfg: Settings) -> Path:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    return cfg.data_dir / _CLOUD_FILE


def _gh_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "telegram-super-miniapp-proposals",
    }


def is_proposal_cloud_enabled(cfg: Settings) -> bool:
    return bool((cfg.github_data_token or "").strip() and (cfg.github_data_repo or "").strip())


def _save_local(cfg: Settings, data: Dict[str, Dict[str, Any]]) -> None:
    p = _local_path(cfg)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "slots": data}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _load_local(cfg: Settings) -> Dict[str, Dict[str, Any]]:
    p = _local_path(cfg)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        slots = raw.get("slots", {}) if isinstance(raw, dict) else {}
        return {str(k): v for k, v in slots.items() if isinstance(v, dict)}
    except Exception:
        return {}


def _ensure_loaded(cfg: Settings) -> None:
    global _MEM_LOADED_DIR, _MEM_SLOTS
    d = cfg.data_dir.resolve()
    with _LOCK:
        if _MEM_LOADED_DIR == d:
            return
        _MEM_SLOTS = _load_local(cfg)
        _MEM_LOADED_DIR = d


def sync_proposals_from_cloud(cfg: Settings) -> int:
    """Pull slot_proposals.json from private GitHub Cloud repo on startup."""
    global _MEM_LOADED_DIR, _MEM_SLOTS
    _ensure_loaded(cfg)
    token = (cfg.github_data_token or "").strip()
    repo = (cfg.github_data_repo or "").strip()
    cloud_slots: Dict[str, Dict[str, Any]] = {}

    if token and repo:
        url = f"https://api.github.com/repos/{repo}/contents/{_CLOUD_FILE}"
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=15.0) as c:
                r = c.get(url)
                if r.status_code == 200:
                    b64 = r.json().get("content", "")
                    if b64:
                        parsed = json.loads(base64.b64decode(b64).decode("utf-8"))
                        s = parsed.get("slots", {}) if isinstance(parsed, dict) else {}
                        if isinstance(s, dict):
                            cloud_slots = {str(k): v for k, v in s.items() if isinstance(v, dict)}
                    print(f"[ProposalStore] Synced {len(cloud_slots)} slot proposal sets from Cloud ({repo})")
                elif r.status_code == 404:
                    print(f"[ProposalStore] Cloud proposals initialized empty ({repo})")
        except Exception as exc:
            print(f"[ProposalStore] Warning reading Cloud proposals: {exc}")

    with _LOCK:
        for k, v in cloud_slots.items():
            if k not in _MEM_SLOTS:
                _MEM_SLOTS[k] = v
        _save_local(cfg, _MEM_SLOTS)
        return len(_MEM_SLOTS)


def _push_cloud_sync(cfg: Settings) -> bool:
    token = (cfg.github_data_token or "").strip()
    repo = (cfg.github_data_repo or "").strip()
    if not token or not repo:
        return False

    with _LOCK:
        # Keep latest 60 slots so file stays crisp & fast even after months of usage
        items = sorted(
            _MEM_SLOTS.items(),
            key=lambda kv: str(kv[1].get("updated_at") or ""),
            reverse=True,
        )[:60]
        snapshot = {k: v for k, v in items}

    body = json.dumps({"version": 1, "slots": snapshot}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _gh_put_file(
        token=token,
        repo=repo,
        cloud_path=_CLOUD_FILE,
        raw_bytes=body,
        message=f"Sync slot proposals ({len(snapshot)} slots)",
        timeout=25.0,
    )


def _schedule_cloud_sync(cfg: Settings) -> None:
    global _SYNC_IN_FLIGHT, _SYNC_PENDING
    if not is_proposal_cloud_enabled(cfg):
        return
    with _LOCK:
        if _SYNC_IN_FLIGHT:
            _SYNC_PENDING = True
            return
        _SYNC_IN_FLIGHT = True

    def _worker() -> None:
        global _SYNC_IN_FLIGHT, _SYNC_PENDING
        try:
            while True:
                _push_cloud_sync(cfg)
                with _LOCK:
                    if _SYNC_PENDING:
                        _SYNC_PENDING = False
                        continue
                    _SYNC_IN_FLIGHT = False
                    break
        except Exception:
            with _LOCK:
                _SYNC_IN_FLIGHT = False
                _SYNC_PENDING = False

    threading.Thread(target=_worker, daemon=True).start()


def get_slot_proposals_summary(cfg: Settings, slot_key: str) -> List[Dict[str, Any]]:
    """Return lightweight metadata list of proposals for a slot (without full article body)."""
    _ensure_loaded(cfg)
    with _LOCK:
        rec = _MEM_SLOTS.get(slot_key)
        if not rec:
            return []
        out: List[Dict[str, Any]] = []
        for p in rec.get("proposals") or []:
            bv = str(p.get("bvid") or "")
            out.append({
                "bvid": bv,
                "cache_key": str(p.get("cache_key") or bv),
                "platform": str(p.get("platform") or ("bilibili" if bv.startswith("BV") else "bilibili")).lower(),
                "url": str(p.get("url") or ""),
                "author": str(p.get("author") or ""),
                "views": int(p.get("views") or 0),
                "duration": str(p.get("duration") or ""),
                "title_vi": str(p.get("title_vi") or p.get("title_zh") or ""),
                "selected": bool(p.get("selected")),
                "from_kho": bool(p.get("from_kho")),
                "has_content": bool(p.get("content_md")),
            })
        return out


def get_slot_seen_bvids(cfg: Settings, slot_key: str) -> List[str]:
    _ensure_loaded(cfg)
    with _LOCK:
        rec = _MEM_SLOTS.get(slot_key) or {}
        return [str(x) for x in (rec.get("seen_bvids") or []) if x]


def get_proposal_detail(cfg: Settings, slot_key: str, bvid: str) -> Optional[Dict[str, Any]]:
    _ensure_loaded(cfg)
    with _LOCK:
        rec = _MEM_SLOTS.get(slot_key)
        if not rec:
            return None
        for p in rec.get("proposals") or []:
            if str(p.get("bvid")) == bvid:
                return dict(p)
        return None


def save_slot_proposals(
    cfg: Settings,
    slot_key: str,
    topic_code: str,
    keyword_zh: str,
    proposals: List[Dict[str, Any]],
    topic_name: str = "",
) -> None:
    _ensure_loaded(cfg)
    sched_date = slot_key.split("_", 1)[0] if "_" in slot_key else ""
    with _LOCK:
        prev = _MEM_SLOTS.get(slot_key) or {}
        seen = list(dict.fromkeys([str(x) for x in (prev.get("seen_bvids") or [])] + [str(p.get("bvid") or "") for p in proposals if p.get("bvid")]))
        _MEM_SLOTS[slot_key] = {
            "slot_key": slot_key,
            "topic_code": topic_code,
            "topic_name": topic_name,
            "keyword_zh": keyword_zh,
            "updated_at": _now_iso(cfg.timezone_offset_hours),
            "seen_bvids": seen[-30:],
            "proposals": proposals,
        }
        _save_local(cfg, _MEM_SLOTS)
    # Link every proposal bidirectionally to Kho (dedup_registry + articles + channels)
    for p in proposals:
        upsert_proposal_into_kho(
            cfg,
            p,
            slot_key=slot_key,
            scheduled_date=sched_date,
            topic_code=topic_code,
            topic_name=topic_name,
            sync_cloud=False,
        )
    _schedule_dedup_cloud_sync(cfg)
    _schedule_cloud_sync(cfg)


def select_slot_proposal(
    cfg: Settings,
    slot_key: str,
    bvid: str,
    topic_code: str = "",
    topic_name: str = "",
) -> Optional[Dict[str, Any]]:
    _ensure_loaded(cfg)
    chosen: Optional[Dict[str, Any]] = None
    rec_tc = topic_code
    rec_tn = topic_name
    with _LOCK:
        rec = _MEM_SLOTS.get(slot_key)
        if not rec:
            return None
        rec_tc = rec_tc or str(rec.get("topic_code") or "")
        rec_tn = rec_tn or str(rec.get("topic_name") or "")
        for p in rec.get("proposals") or []:
            is_match = str(p.get("bvid")) == bvid or str(p.get("cache_key") or "") == bvid
            p["selected"] = is_match
            if is_match:
                chosen = dict(p)
        if chosen is not None:
            rec["updated_at"] = _now_iso(cfg.timezone_offset_hours)
            _save_local(cfg, _MEM_SLOTS)
    if chosen is not None:
        sched_date = slot_key.split("_", 1)[0] if "_" in slot_key else ""
        chosen_ck = str(chosen.get("cache_key") or chosen.get("bvid") or bvid)
        sync_slot_selection_to_kho(
            cfg,
            slot_key=slot_key,
            chosen_id=chosen_ck,
            scheduled_date=sched_date,
            topic_code=rec_tc,
            topic_name=rec_tn,
        )
        _schedule_cloud_sync(cfg)
    return chosen


def attach_kho_article_to_slot(
    cfg: Settings,
    slot_key: str,
    topic_code: str,
    topic_name: str,
    keyword_zh: str,
    article: Dict[str, Any],
    auto_select: bool = True,
) -> Dict[str, Any]:
    """Attach any translated article from Kho (any platform) directly into a Xây kênh calendar slot."""
    _ensure_loaded(cfg)
    ck = str(article.get("cache_key") or "").strip()
    if not ck:
        raise ValueError("Thiếu mã bài viết (cache_key).")
    plat = str(article.get("platform") or "bilibili").strip().lower()
    vid = str(article.get("video_id") or ck).strip()
    sched_date = slot_key.split("_", 1)[0] if "_" in slot_key else ""
    new_prop: Dict[str, Any] = {
        "bvid": ck,
        "cache_key": ck,
        "video_id": vid,
        "platform": plat,
        "url": str(article.get("url") or ""),
        "author": str(article.get("author") or ""),
        "views": int(article.get("views") or 0),
        "duration": str(article.get("duration") or ""),
        "title_zh": str(article.get("title") or article.get("title_vi") or vid),
        "title_vi": str(article.get("title_vi") or article.get("title") or vid),
        "summary_vi": "",
        "content_md": merge_translation_into_continuous_prose(str(article.get("content_md") or "")),
        "selected": bool(auto_select),
        "from_kho": True,
    }
    with _LOCK:
        rec = _MEM_SLOTS.get(slot_key) or {
            "slot_key": slot_key,
            "topic_code": topic_code,
            "topic_name": topic_name,
            "keyword_zh": keyword_zh,
            "seen_bvids": [],
            "proposals": [],
        }
        props: List[Dict[str, Any]] = [
            p for p in (rec.get("proposals") or [])
            if str(p.get("cache_key") or p.get("bvid") or "") != ck
        ]
        if auto_select:
            for p in props:
                p["selected"] = False
        props.insert(0, new_prop)
        rec["proposals"] = props[:5]
        rec["topic_code"] = topic_code or str(rec.get("topic_code") or "")
        rec["topic_name"] = topic_name or str(rec.get("topic_name") or "")
        rec["updated_at"] = _now_iso(cfg.timezone_offset_hours)
        _MEM_SLOTS[slot_key] = rec
        _save_local(cfg, _MEM_SLOTS)

    sync_slot_selection_to_kho(
        cfg,
        slot_key=slot_key,
        chosen_id=ck,
        scheduled_date=sched_date,
        topic_code=topic_code,
        topic_name=topic_name,
    )
    _schedule_cloud_sync(cfg)
    return new_prop


def reconcile_proposals_into_kho(cfg: Settings) -> int:
    """Backfill/reconcile all existing slot proposals into Kho on boot so old Xây kênh articles appear in Kho."""
    _ensure_loaded(cfg)
    with _LOCK:
        snapshot = list(_MEM_SLOTS.items())
    synced = 0
    for slot_key, rec in snapshot:
        if not isinstance(rec, dict):
            continue
        sched_date = slot_key.split("_", 1)[0] if "_" in slot_key else ""
        tc = str(rec.get("topic_code") or "")
        tn = str(rec.get("topic_name") or "")
        for p in rec.get("proposals") or []:
            if not isinstance(p, dict):
                continue
            ck = upsert_proposal_into_kho(
                cfg,
                p,
                slot_key=slot_key,
                scheduled_date=sched_date,
                topic_code=tc,
                topic_name=tn,
                sync_cloud=False,
            )
            if ck:
                synced += 1
    if synced > 0:
        _schedule_dedup_cloud_sync(cfg)
        print(f"[ProposalStore] Reconciled {synced} Xây kênh proposal articles into Kho")
    return synced


def ensure_proposal_docx(cfg: Settings, slot_key: str, bvid: str) -> Path:
    """Return existing .docx on disk or rebuild it in <0.2s from Cloud-saved article text (0 tokens!)."""
    prop = get_proposal_detail(cfg, slot_key, bvid)
    if not prop:
        raise FileNotFoundError("Không tìm thấy bài viết đề xuất này.")

    folder = str(prop.get("docx_folder") or bvid)
    filename = str(prop.get("docx_filename") or "")
    if folder and filename:
        existing = cfg.outputs_dir / Path(folder).name / Path(filename).name
        if existing.exists():
            return existing

    # Rebuild 3-column 11pt Times New Roman .docx cleanly from Cloud-saved text (continuous prose, no summary)
    title_vi = str(prop.get("title_vi") or prop.get("title_zh") or bvid)
    content_md = merge_translation_into_continuous_prose(str(prop.get("content_md") or ""))
    if not content_md:
        raise FileNotFoundError("Bài viết chưa có nội dung đầy đủ để xuất .docx.")

    vd = BilibiliVideoData(
        video_id=bvid,
        url=str(prop.get("url") or f"https://www.bilibili.com/video/{bvid}"),
        title=str(prop.get("title_zh") or title_vi),
        author=str(prop.get("author") or "Bilibili"),
        views=int(prop.get("views") or 0),
    )
    out_dir = cfg.outputs_dir / bvid
    out_dir.mkdir(parents=True, exist_ok=True)
    out_name = sanitize_docx_filename(title_vi, bvid, channel_name=vd.author, views=vd.views)
    out_path = out_dir / out_name
    build_complete_video_docx(
        vd,
        title_vi,
        content_md,
        [],
        out_path,
        platform_name=str(prop.get("platform") or "Bilibili").title(),
        summary_vi="",
    )
    return out_path
