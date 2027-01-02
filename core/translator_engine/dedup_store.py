"""Ultra-fast RAM-cached + permanent Cloud-synced 3-layer duplicate video filter."""

from __future__ import annotations

import base64
import gzip
import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx

from ..config import Settings
from ..scanner_engine.translator import (
    format_bilingual_channel_name,
    has_chinese_chars,
    is_bilingual_channel_name,
    translate_chinese_channel_name,
)
from .url_router import URL_RE, RoutedVideoInput


# Common tracking query parameters that do not identify a different video
_TRACKING_PARAMS = {
    "mibextid",
    "rdid",
    "share_source",
    "vd_source",
    "spm_id_from",
    "from_spmid",
    "from",
    "is_from_webapp",
    "sender_device",
    "sender_web_id",
    "si",
    "feature",
    "pp",
    "t",
    "fbclid",
    "gclid",
    "enter_from",
    "previous_page",
    "extra_params",
    "u_code",
    "did",
    "iid",
    "timestamp",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "utm_term",
}

_DEDUP_CLOUD_FILE = "dedup_registry.json"
_CHANNELS_CLOUD_FILE = "channels_registry.json"
_LOCK = threading.RLock()
_GH_WRITE_LOCK = threading.Lock()
_MEM_OUTPUTS_DIR: Optional[Path] = None
_MEM_INDEX: Dict[str, Any] = {}
_MEM_ALIASES: Dict[str, str] = {}
_MEM_CHANNELS: Dict[str, Dict[str, Any]] = {}
_MEM_SCANNED_VIDEOS: Dict[str, List[Dict[str, Any]]] = {}
_MEM_SCANNED_STEMS: set[str] = set()
_MEM_CHANNEL_REPORTS: Dict[str, Dict[str, Any]] = {}
_SYNC_IN_FLIGHT = False
_SYNC_PENDING = False
_CH_SYNC_IN_FLIGHT = False
_CH_SYNC_PENDING = False


@dataclass(frozen=True)
class DuplicateRecord:
    cache_key: str
    platform: str
    video_id: str
    title: str
    title_vi: str
    docx_path: Optional[Path]
    updated_at: str
    matched_by: str  # "url_alias" | "cache_key" | "disk_folder"
    has_article: bool = False


def _now_str(offset_hours: int = 7) -> str:
    return datetime.now(timezone(timedelta(hours=offset_hours))).strftime("%Y-%m-%d %H:%M:%S")


def _cache_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "cache_index.json"


def _alias_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "url_aliases.json"


def _channels_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "channels_index.json"


def _gh_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "telegram-super-miniapp-dedup",
    }


def _gh_put_file(
    token: str,
    repo: str,
    cloud_path: str,
    raw_bytes: bytes,
    message: str,
    timeout: float = 25.0,
) -> bool:
    """Serialized, conflict-safe GitHub Contents API write (prevents concurrent 409 commit drops)."""
    url = f"https://api.github.com/repos/{repo}/contents/{cloud_path}"
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    delays = (0.6, 1.5, 3.0)
    with _GH_WRITE_LOCK:
        for attempt in range(len(delays) + 1):
            try:
                with httpx.Client(headers=_gh_headers(token), timeout=timeout) as c:
                    sha = None
                    gr = c.get(url)
                    if gr.status_code == 200:
                        sha = gr.json().get("sha")
                    req_body: Dict[str, Any] = {"message": message, "content": b64}
                    if sha:
                        req_body["sha"] = sha
                    pr = c.put(url, json=req_body)
                    if pr.status_code in (200, 201):
                        return True
                    if pr.status_code in (409, 422, 500, 502, 503, 504) and attempt < len(delays):
                        time.sleep(delays[attempt])
                        continue
                    print(f"[CloudSync] PUT {cloud_path} failed: {pr.status_code} {pr.text[:200]}")
                    return False
            except Exception as exc:
                if attempt < len(delays):
                    time.sleep(delays[attempt])
                    continue
                print(f"[CloudSync] PUT {cloud_path} error: {exc}")
                return False
    return False


def is_dedup_cloud_enabled(settings: Settings) -> bool:
    return bool((settings.github_data_token or "").strip() and (settings.github_data_repo or "").strip())


def _read_disk_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_disk_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _ensure_mem_loaded(settings: Settings) -> None:
    global _MEM_OUTPUTS_DIR, _MEM_INDEX, _MEM_ALIASES, _MEM_CHANNELS
    out_dir = settings.outputs_dir.resolve()
    with _LOCK:
        if _MEM_OUTPUTS_DIR == out_dir:
            return
        _MEM_INDEX = _read_disk_json(_cache_index_path(settings))
        raw_aliases = _read_disk_json(_alias_index_path(settings))
        _MEM_ALIASES = {str(k): str(v) for k, v in raw_aliases.items()}
        raw_channels = _read_disk_json(_channels_index_path(settings))
        _MEM_CHANNELS = {str(k): v for k, v in raw_channels.items() if isinstance(v, dict)}
        _MEM_OUTPUTS_DIR = out_dir


def sync_dedup_from_cloud(settings: Settings) -> int:
    """Pull dedup_registry.json from private GitHub data repo on startup and hydrate RAM + disk."""
    global _MEM_OUTPUTS_DIR, _MEM_INDEX, _MEM_ALIASES
    _ensure_mem_loaded(settings)

    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    cloud_index: Dict[str, Any] = {}
    cloud_aliases: Dict[str, str] = {}

    if token and repo:
        url = f"https://api.github.com/repos/{repo}/contents/{_DEDUP_CLOUD_FILE}"
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=15.0) as c:
                r = c.get(url)
                if r.status_code == 200:
                    b64 = r.json().get("content", "")
                    if b64:
                        parsed = json.loads(base64.b64decode(b64).decode("utf-8"))
                        if isinstance(parsed, dict):
                            ci = parsed.get("index")
                            ca = parsed.get("aliases")
                            if isinstance(ci, dict):
                                cloud_index = ci
                            if isinstance(ca, dict):
                                cloud_aliases = {str(k): str(v) for k, v in ca.items()}
                    print(f"[DedupStore] Synced {len(cloud_index)} videos + {len(cloud_aliases)} URL aliases from Cloud ({repo})")
                elif r.status_code == 404:
                    print(f"[DedupStore] Cloud dedup registry initialized empty ({repo})")
        except Exception as exc:
            print(f"[DedupStore] Warning reading Cloud dedup registry: {exc}")

    with _LOCK:
        # Merge cloud entries without clobbering newer local entries
        for k, v in cloud_index.items():
            if not isinstance(v, dict):
                continue
            local_v = _MEM_INDEX.get(k)
            if not isinstance(local_v, dict):
                _MEM_INDEX[k] = dict(v)
            else:
                # Preserve existing local docx_path if present
                if not local_v.get("title_vi") and v.get("title_vi"):
                    local_v["title_vi"] = v["title_vi"]
        for u, ck in cloud_aliases.items():
            if u not in _MEM_ALIASES:
                _MEM_ALIASES[u] = ck
        _write_disk_json(_cache_index_path(settings), _MEM_INDEX)
        _write_disk_json(_alias_index_path(settings), _MEM_ALIASES)
        return len(_MEM_INDEX)


def _push_dedup_snapshot_sync(settings: Settings) -> bool:
    """Commit compact dedup_registry.json to private GitHub repo (retries once on SHA conflict)."""
    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if not token or not repo:
        return False

    with _LOCK:
        # Keep cloud JSON ultra-compact (~180 bytes/video)
        compact_index: Dict[str, Any] = {}
        for k, v in _MEM_INDEX.items():
            if not isinstance(v, dict):
                continue
            compact_entry: Dict[str, Any] = {
                "platform": str(v.get("platform") or ""),
                "video_id": str(v.get("video_id") or ""),
                "resolved_url": str(v.get("resolved_url") or ""),
                "title": str(v.get("title") or "")[:160],
                "title_vi": str(v.get("title_vi") or "")[:160],
                "channel_id": str(v.get("channel_id") or "")[:80],
                "channel_name": str(v.get("channel_name") or "")[:100],
                "channel_url": str(v.get("channel_url") or "")[:200],
                "updated_at": str(v.get("updated_at") or ""),
                "has_article": bool(v.get("has_article")),
            }
            if v.get("slot_key"):
                compact_entry["slot_key"] = str(v.get("slot_key") or "")[:32]
                compact_entry["scheduled_date"] = str(v.get("scheduled_date") or "")[:16]
                compact_entry["topic_code"] = str(v.get("topic_code") or "")[:16]
                compact_entry["topic_name"] = str(v.get("topic_name") or "")[:120]
                compact_entry["selected_for_slot"] = bool(v.get("selected_for_slot"))
            if v.get("source"):
                compact_entry["source"] = str(v.get("source") or "")[:24]
            compact_index[k] = compact_entry
        compact_aliases = dict(_MEM_ALIASES)

    body = json.dumps(
        {"version": 1, "index": compact_index, "aliases": compact_aliases},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return _gh_put_file(
        token=token,
        repo=repo,
        cloud_path=_DEDUP_CLOUD_FILE,
        raw_bytes=body,
        message=f"Sync dedup registry ({len(compact_index)} videos)",
        timeout=25.0,
    )


def _schedule_cloud_sync(settings: Settings) -> None:
    """Coalescing background sync so bursts of finished translations only trigger clean sequential GitHub commits."""
    global _SYNC_IN_FLIGHT, _SYNC_PENDING
    if not is_dedup_cloud_enabled(settings):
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
                _push_dedup_snapshot_sync(settings)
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


def load_cache_index(settings: Settings) -> Dict[str, Any]:
    _ensure_mem_loaded(settings)
    with _LOCK:
        return dict(_MEM_INDEX)


def save_cache_index(settings: Settings, index: Dict[str, Any]) -> None:
    global _MEM_INDEX
    _ensure_mem_loaded(settings)
    with _LOCK:
        _MEM_INDEX = dict(index)
        _write_disk_json(_cache_index_path(settings), _MEM_INDEX)


def _load_aliases(settings: Settings) -> Dict[str, str]:
    _ensure_mem_loaded(settings)
    with _LOCK:
        return dict(_MEM_ALIASES)


def _save_aliases(settings: Settings, aliases: Dict[str, str]) -> None:
    global _MEM_ALIASES
    _ensure_mem_loaded(settings)
    with _LOCK:
        _MEM_ALIASES = dict(aliases)
        _write_disk_json(_alias_index_path(settings), _MEM_ALIASES)


def normalize_url_for_dedup(raw_url: str) -> str:
    """Strip tracking params, fragments, and trailing slashes so identical links match reliably."""
    u = (raw_url or "").strip().rstrip(".,);!】》」'\"")
    if not u:
        return ""
    try:
        parsed = urlparse(u)
        scheme = (parsed.scheme or "https").lower()
        netloc = (parsed.netloc or "").lower()
        if netloc.startswith("m."):
            netloc = "www." + netloc[2:]
        path = re.sub(r"/{2,}", "/", parsed.path or "").rstrip("/")
        kept_qs = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
        ]
        kept_qs.sort()
        query = urlencode(kept_qs)
        return urlunparse((scheme, netloc, path, "", query, ""))
    except Exception:
        return u.lower().rstrip("/")


def extract_normalized_raw_url(raw_text: str) -> str:
    m = URL_RE.search(raw_text or "")
    if not m:
        return ""
    return normalize_url_for_dedup(m.group(0))


def _infer_platform(cache_key: str, entry: Dict[str, Any]) -> Tuple[str, str]:
    plat = str(entry.get("platform") or "").strip().lower()
    if plat:
        vid = str(entry.get("video_id") or "")
        if not vid:
            vid = re.sub(r"^(?:yt|tt|fb|dy)_", "", cache_key)
        return plat, vid
    if cache_key.startswith("yt_"):
        return "youtube", cache_key[3:]
    if cache_key.startswith("tt_"):
        return "tiktok", cache_key[3:]
    if cache_key.startswith("fb_"):
        return "facebook", cache_key[3:]
    if cache_key.startswith("dy_"):
        return "douyin", cache_key[3:]
    return "bilibili", cache_key


def _record_from_entry(cache_key: str, entry: Dict[str, Any], matched_by: str) -> DuplicateRecord:
    plat, vid = _infer_platform(cache_key, entry)
    raw_docx = str(entry.get("docx_path") or "").strip()
    docx_path = Path(raw_docx) if raw_docx else None
    return DuplicateRecord(
        cache_key=cache_key,
        platform=plat,
        video_id=vid,
        title=str(entry.get("title") or vid),
        title_vi=str(entry.get("title_vi") or entry.get("title") or vid),
        docx_path=docx_path if (docx_path and docx_path.exists()) else None,
        updated_at=str(entry.get("updated_at") or "Không rõ"),
        matched_by=matched_by,
        has_article=bool(entry.get("has_article")),
    )


def find_duplicate_by_raw_text(raw_text: str, settings: Settings) -> Optional[DuplicateRecord]:
    """O(1) RAM lookup via normalized short/share URL aliases (<0.1ms, 0 network)."""
    norm_raw = extract_normalized_raw_url(raw_text)
    if not norm_raw:
        return None
    _ensure_mem_loaded(settings)
    with _LOCK:
        cache_key = _MEM_ALIASES.get(norm_raw)
        if not cache_key:
            return None
        entry = _MEM_INDEX.get(cache_key)
        if isinstance(entry, dict):
            return _record_from_entry(cache_key, entry, matched_by="url_alias")
    return None


def find_duplicate_video(
    raw_text: str,
    routed: RoutedVideoInput,
    settings: Settings,
) -> Optional[DuplicateRecord]:
    """Check all 3 dedup layers in RAM O(1): (1) canonical platform+video_id, (2) URL alias, (3) disk folder."""
    _ensure_mem_loaded(settings)
    with _LOCK:
        entry = _MEM_INDEX.get(routed.cache_key)
        if isinstance(entry, dict):
            rec = _record_from_entry(routed.cache_key, entry, matched_by="cache_key")
            _register_aliases_for_key(raw_text, routed.resolved_url, routed.cache_key, settings, sync_cloud=True)
            return rec

        for candidate_u in (extract_normalized_raw_url(raw_text), normalize_url_for_dedup(routed.resolved_url)):
            if candidate_u and candidate_u in _MEM_ALIASES:
                aliased_key = _MEM_ALIASES[candidate_u]
                a_entry = _MEM_INDEX.get(aliased_key)
                if isinstance(a_entry, dict):
                    return _record_from_entry(aliased_key, a_entry, matched_by="url_alias")

    # Layer 3: On-disk outputs/<cache_key>/*.docx fallback
    out_dir = settings.outputs_dir / routed.cache_key
    if out_dir.exists() and out_dir.is_dir():
        docx_files = sorted(out_dir.glob("*.docx"), key=lambda p: p.stat().st_mtime, reverse=True)
        if docx_files:
            newest = docx_files[0]
            ts = datetime.fromtimestamp(newest.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            return DuplicateRecord(
                cache_key=routed.cache_key,
                platform=routed.platform,
                video_id=routed.video_id,
                title=newest.stem,
                title_vi=newest.stem,
                docx_path=newest,
                updated_at=ts,
                matched_by="disk_folder",
            )

    return None


def _register_aliases_for_key(
    raw_text: str,
    resolved_url: str,
    cache_key: str,
    settings: Settings,
    sync_cloud: bool = False,
) -> bool:
    norm_raw = extract_normalized_raw_url(raw_text)
    norm_res = normalize_url_for_dedup(resolved_url)
    if not norm_raw and not norm_res:
        return False
    _ensure_mem_loaded(settings)
    changed = False
    with _LOCK:
        for u in (norm_raw, norm_res):
            if u and _MEM_ALIASES.get(u) != cache_key:
                _MEM_ALIASES[u] = cache_key
                changed = True
        if changed:
            _write_disk_json(_alias_index_path(settings), _MEM_ALIASES)
    if changed and sync_cloud:
        _schedule_cloud_sync(settings)
    return changed


def _safe_article_filename(cache_key: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]+", "_", (cache_key or "item").strip())[:80]


def _local_article_path(cache_key: str, settings: Settings) -> Path:
    return settings.outputs_dir / _safe_article_filename(cache_key) / "article.json"


def _push_article_to_cloud(cache_key: str, payload: Dict[str, Any], settings: Settings) -> None:
    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if not token or not repo:
        return
    cloud_path = f"articles/{_safe_article_filename(cache_key)}.json"
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _gh_put_file(
        token=token,
        repo=repo,
        cloud_path=cloud_path,
        raw_bytes=body,
        message=f"Save article {cache_key}",
        timeout=25.0,
    )


def save_article_content(cache_key: str, payload: Dict[str, Any], settings: Settings) -> None:
    """Save translated article locally + sync asynchronously to private Cloud articles/{key}.json."""
    lp = _local_article_path(cache_key, settings)
    _write_disk_json(lp, payload)
    if is_dedup_cloud_enabled(settings):
        threading.Thread(target=_push_article_to_cloud, args=(cache_key, dict(payload), settings), daemon=True).start()


def load_article_content(cache_key: str, settings: Settings) -> Optional[Dict[str, Any]]:
    """Load saved article from local disk first (<1ms), falling back to private GitHub Cloud repo."""
    lp = _local_article_path(cache_key, settings)
    local_data = _read_disk_json(lp)
    if local_data and local_data.get("content_md"):
        return local_data

    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if token and repo:
        cloud_path = f"articles/{_safe_article_filename(cache_key)}.json"
        url = f"https://api.github.com/repos/{repo}/contents/{cloud_path}"
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=15.0) as c:
                r = c.get(url)
                if r.status_code == 200:
                    b64 = r.json().get("content", "")
                    if b64:
                        parsed = json.loads(base64.b64decode(b64).decode("utf-8"))
                        if isinstance(parsed, dict) and parsed.get("content_md"):
                            _write_disk_json(lp, parsed)
                            return parsed
        except Exception as exc:
            print(f"[DedupStore] Error reading article from Cloud ({cache_key}): {exc}")
    return None


def ensure_dedup_docx(cache_key: str, settings: Settings) -> Path:
    """Return existing .docx on disk or rebuild 3-column 11pt Times New Roman .docx from Cloud-saved article in <0.2s."""
    index = load_cache_index(settings)
    entry = index.get(cache_key)
    if isinstance(entry, dict):
        raw_p = str(entry.get("docx_path") or "").strip()
        if raw_p:
            p = Path(raw_p)
            if p.exists():
                return p

    # Check outputs/<cache_key>/*.docx on disk
    out_dir = settings.outputs_dir / _safe_article_filename(cache_key)
    if out_dir.exists() and out_dir.is_dir():
        found = sorted(out_dir.glob("*.docx"), key=lambda x: x.stat().st_mtime, reverse=True)
        if found:
            return found[0]

    # Rebuild from saved article (local or Cloud)
    art = load_article_content(cache_key, settings)
    if not art or not art.get("content_md"):
        raise FileNotFoundError(
            "Video này được dịch trước khi bật lưu toàn văn Cloud nên chưa có nội dung lưu trữ. "
            "Hãy bấm 'Dịch lại' 1 lần để lưu vĩnh viễn!"
        )

    from .browser_collector import BilibiliVideoData
    from .docx_builder import build_complete_video_docx, build_social_video_docx, sanitize_docx_filename
    from .social_collector import SocialVideoData

    plat = str(art.get("platform") or "bilibili").lower()
    vid = str(art.get("video_id") or cache_key)
    title_vi = str(art.get("title_vi") or art.get("title") or vid)
    summary_vi = str(art.get("summary_vi") or "")
    content_md = str(art.get("content_md") or "")
    ch_name_doc = str(art.get("author") or (entry.get("channel_name") if isinstance(entry, dict) else "") or "")
    views_doc = int(art.get("views") or 0)
    likes_doc = int(art.get("likes") or 0)
    comments_doc = int(art.get("comments") or 0)
    out_dir.mkdir(parents=True, exist_ok=True)
    docx_path = out_dir / sanitize_docx_filename(
        title_vi,
        cache_key,
        channel_name=ch_name_doc,
        views=views_doc,
        likes=likes_doc,
        comments=comments_doc,
    )

    if plat == "bilibili":
        vd = BilibiliVideoData(
            video_id=vid,
            url=str(art.get("url") or f"https://www.bilibili.com/video/{vid}"),
            title=str(art.get("title") or title_vi),
            author=ch_name_doc or "Bilibili",
            views=views_doc,
            likes=likes_doc,
            total_comments=comments_doc,
            duration_sec=int(art.get("duration_sec") or 0),
        )
        build_complete_video_docx(vd, title_vi, content_md, [], docx_path, platform_name="Bilibili", summary_vi=summary_vi)
    else:
        sd = SocialVideoData(
            platform=plat,
            video_id=vid,
            url=str(art.get("url") or ""),
            title=str(art.get("title") or title_vi),
            author=ch_name_doc or plat.title(),
            views=views_doc,
            likes=likes_doc,
            total_comments=comments_doc,
            duration_sec=int(art.get("duration_sec") or 0),
        )
        build_social_video_docx(sd, title_vi, content_md, "Bản lưu Cloud", docx_path, summary_vi=summary_vi)

    # Update local docx_path reference
    with _LOCK:
        if isinstance(_MEM_INDEX.get(cache_key), dict):
            _MEM_INDEX[cache_key]["docx_path"] = str(docx_path)
            _write_disk_json(_cache_index_path(settings), _MEM_INDEX)
    return docx_path


def record_processed_video(
    routed: RoutedVideoInput,
    raw_text: str,
    orig_title: str,
    title_vi: str,
    docx_path: Path,
    settings: Settings,
    summary_vi: str = "",
    content_md: str = "",
    author: str = "",
    views: int = 0,
    likes: int = 0,
    comments: int = 0,
    duration_sec: int = 0,
    channel_id: str = "",
    channel_url: str = "",
) -> None:
    """Persist processed video into RAM, disk, and permanent private GitHub Cloud registry + article + channel."""
    _ensure_mem_loaded(settings)
    now_s = _now_str(settings.timezone_offset_hours)
    has_art = bool((content_md or "").strip())
    ch_name = (author or "").strip()
    if ch_name.lower() in ("", "không rõ", "unknown", "none"):
        ch_name = ""
    ch_id = (channel_id or "").strip()
    ch_url = (channel_url or "").strip()
    if ch_name and has_chinese_chars(ch_name):
        ch_name = resolve_bilingual_channel_name(
            settings=settings,
            platform=routed.platform,
            channel_id=ch_id,
            channel_name=ch_name,
            channel_url=ch_url,
        )

    with _LOCK:
        prev_rec = _MEM_INDEX.get(routed.cache_key) if isinstance(_MEM_INDEX.get(routed.cache_key), dict) else {}
        new_rec: Dict[str, Any] = {
            "platform": routed.platform,
            "video_id": routed.video_id,
            "resolved_url": routed.resolved_url,
            "title": orig_title,
            "title_vi": title_vi,
            "channel_id": ch_id,
            "channel_name": ch_name,
            "channel_url": ch_url,
            "docx_path": str(docx_path),
            "updated_at": now_s,
            "has_article": has_art,
        }
        # Preserve existing Xây kênh slot linkage if re-translated
        for lk in ("source", "slot_key", "scheduled_date", "topic_code", "topic_name", "selected_for_slot"):
            if prev_rec.get(lk) not in (None, ""):
                new_rec[lk] = prev_rec[lk]
        _MEM_INDEX[routed.cache_key] = new_rec
        _write_disk_json(_cache_index_path(settings), _MEM_INDEX)
    _register_aliases_for_key(raw_text, routed.resolved_url, routed.cache_key, settings, sync_cloud=False)
    if ch_name or ch_id or ch_url:
        _upsert_channel_record(
            settings=settings,
            platform=routed.platform,
            channel_id=ch_id,
            channel_name=ch_name or ch_id,
            channel_url=ch_url,
            total_videos_scanned=0,
            now_s=now_s,
        )
    if has_art:
        save_article_content(
            routed.cache_key,
            {
                "cache_key": routed.cache_key,
                "platform": routed.platform,
                "video_id": routed.video_id,
                "url": routed.resolved_url,
                "author": ch_name,
                "channel_id": ch_id,
                "channel_url": ch_url,
                "views": int(views or 0),
                "likes": int(likes or 0),
                "comments": int(comments or 0),
                "duration_sec": int(duration_sec or 0),
                "title": orig_title,
                "title_vi": title_vi,
                "summary_vi": summary_vi,
                "content_md": content_md,
                "updated_at": now_s,
            },
            settings,
        )
    _schedule_cloud_sync(settings)


def link_video_to_slot(
    settings: Settings,
    cache_key: str,
    slot_key: str,
    scheduled_date: str,
    topic_code: str = "",
    topic_name: str = "",
    selected_for_slot: bool = False,
    source: str = "xay_kenh",
    sync_cloud: bool = True,
) -> bool:
    """Attach Xây kênh calendar slot metadata to a translated video in Kho."""
    _ensure_mem_loaded(settings)
    changed = False
    with _LOCK:
        entry = _MEM_INDEX.get(cache_key)
        if not isinstance(entry, dict):
            return False
        updates = {
            "source": str(entry.get("source") or source),
            "slot_key": str(slot_key or ""),
            "scheduled_date": str(scheduled_date or ""),
            "topic_code": str(topic_code or ""),
            "topic_name": str(topic_name or "")[:120],
            "selected_for_slot": bool(selected_for_slot),
        }
        for k, v in updates.items():
            if entry.get(k) != v:
                entry[k] = v
                changed = True
        if changed:
            _write_disk_json(_cache_index_path(settings), _MEM_INDEX)
    if changed and sync_cloud:
        _schedule_cloud_sync(settings)
    return changed


def sync_slot_selection_to_kho(
    settings: Settings,
    slot_key: str,
    chosen_id: str,
    scheduled_date: str = "",
    topic_code: str = "",
    topic_name: str = "",
) -> bool:
    """Mark the selected proposal as 'selected_for_slot=True' in Kho and clear others on the same slot."""
    _ensure_mem_loaded(settings)
    changed = False
    with _LOCK:
        for ck, entry in _MEM_INDEX.items():
            if not isinstance(entry, dict):
                continue
            is_chosen = (ck == chosen_id or str(entry.get("video_id") or "") == chosen_id)
            if is_chosen:
                if (
                    entry.get("slot_key") != slot_key
                    or not entry.get("selected_for_slot")
                    or (scheduled_date and entry.get("scheduled_date") != scheduled_date)
                ):
                    entry["slot_key"] = slot_key
                    if scheduled_date:
                        entry["scheduled_date"] = scheduled_date
                    if topic_code:
                        entry["topic_code"] = topic_code
                    if topic_name:
                        entry["topic_name"] = topic_name[:120]
                    if not entry.get("source"):
                        entry["source"] = "xay_kenh"
                    entry["selected_for_slot"] = True
                    changed = True
            elif entry.get("slot_key") == slot_key and entry.get("selected_for_slot"):
                entry["selected_for_slot"] = False
                changed = True
        if changed:
            _write_disk_json(_cache_index_path(settings), _MEM_INDEX)
    if changed:
        _schedule_cloud_sync(settings)
    return changed


def upsert_proposal_into_kho(
    settings: Settings,
    proposal: Dict[str, Any],
    slot_key: str,
    scheduled_date: str,
    topic_code: str = "",
    topic_name: str = "",
    sync_cloud: bool = True,
) -> Optional[str]:
    """Ensure a Xây kênh proposal exists in Kho (dedup_registry + articles + channels_registry) with slot metadata."""
    _ensure_mem_loaded(settings)
    bvid = str(proposal.get("bvid") or "").strip()
    cache_key = str(proposal.get("cache_key") or bvid).strip()
    if not cache_key:
        return None
    plat = str(proposal.get("platform") or ("bilibili" if cache_key.startswith("BV") else "bilibili")).strip().lower()
    vid = str(proposal.get("video_id") or bvid or cache_key).strip()
    url = str(proposal.get("url") or (f"https://www.bilibili.com/video/{vid}" if plat == "bilibili" else "")).strip()
    title_zh = str(proposal.get("title_zh") or proposal.get("title") or proposal.get("title_vi") or vid).strip()
    title_vi = str(proposal.get("title_vi") or title_zh).strip()
    content_md = str(proposal.get("content_md") or "").strip()
    ch_name = str(proposal.get("author") or "").strip()
    if ch_name.lower() in ("", "không rõ", "unknown", "none"):
        ch_name = ""
    ch_id = str(proposal.get("channel_id") or "").strip()
    ch_url = str(proposal.get("channel_url") or "").strip()
    if ch_name and has_chinese_chars(ch_name):
        ch_name = resolve_bilingual_channel_name(settings, plat, ch_id, ch_name, ch_url)

    now_s = str(proposal.get("updated_at") or _now_str(settings.timezone_offset_hours))
    selected = bool(proposal.get("selected"))
    changed = False
    need_article_save = False

    with _LOCK:
        cur = _MEM_INDEX.get(cache_key)
        if not isinstance(cur, dict):
            _MEM_INDEX[cache_key] = {
                "platform": plat,
                "video_id": vid,
                "resolved_url": url,
                "title": title_zh,
                "title_vi": title_vi,
                "channel_id": ch_id,
                "channel_name": ch_name,
                "channel_url": ch_url,
                "docx_path": "",
                "updated_at": now_s,
                "has_article": bool(content_md),
                "source": "xay_kenh",
                "slot_key": slot_key,
                "scheduled_date": scheduled_date,
                "topic_code": topic_code,
                "topic_name": topic_name[:120],
                "selected_for_slot": selected,
            }
            changed = True
            need_article_save = bool(content_md)
        else:
            updates = {
                "slot_key": slot_key,
                "scheduled_date": scheduled_date,
                "topic_code": topic_code or str(cur.get("topic_code") or ""),
                "topic_name": (topic_name or str(cur.get("topic_name") or ""))[:120],
                "selected_for_slot": selected,
            }
            if not cur.get("source"):
                updates["source"] = "xay_kenh"
            if ch_name and not cur.get("channel_name"):
                updates["channel_name"] = ch_name
            if content_md and not cur.get("has_article"):
                updates["has_article"] = True
                need_article_save = True
            for k, v in updates.items():
                if cur.get(k) != v:
                    cur[k] = v
                    changed = True
        if changed:
            _write_disk_json(_cache_index_path(settings), _MEM_INDEX)

    if url:
        _register_aliases_for_key(url, url, cache_key, settings, sync_cloud=False)
    if ch_name or ch_id or ch_url:
        _upsert_channel_record(
            settings=settings,
            platform=plat,
            channel_id=ch_id,
            channel_name=ch_name or ch_id,
            channel_url=ch_url,
            total_videos_scanned=0,
            now_s=now_s,
        )
    if need_article_save and content_md:
        save_article_content(
            cache_key,
            {
                "cache_key": cache_key,
                "platform": plat,
                "video_id": vid,
                "url": url,
                "author": ch_name,
                "channel_id": ch_id,
                "channel_url": ch_url,
                "views": int(proposal.get("views") or 0),
                "likes": 0,
                "comments": 0,
                "duration_sec": 0,
                "title": title_zh,
                "title_vi": title_vi,
                "summary_vi": "",
                "content_md": content_md,
                "updated_at": now_s,
            },
            settings,
        )
    if changed and sync_cloud:
        _schedule_cloud_sync(settings)
    return cache_key


# ---------------------------------------------------------------------------
# Permanent Cloud-synced Channel Directory & Per-Channel Video Aggregation
# ---------------------------------------------------------------------------
def _make_channel_key(platform: str, channel_id: str, channel_name: str, channel_url: str) -> str:
    p = (platform or "other").strip().lower()
    ident = (channel_id or "").strip().lower()
    if not ident and channel_url:
        ident = normalize_url_for_dedup(channel_url).lower()
    if not ident and channel_name:
        base_nm = re.sub(r"\s*\([^()]{2,}\)\s*$", "", channel_name.strip())
        ident = re.sub(r"\s+", " ", (base_nm or channel_name).strip().lower())
    return f"{p}::{ident or 'unknown'}"


def _push_channels_sync(settings: Settings) -> bool:
    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if not token or not repo:
        return False
    with _LOCK:
        snap = dict(_MEM_CHANNELS)
    body = json.dumps({"version": 1, "channels": snap}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _gh_put_file(
        token=token,
        repo=repo,
        cloud_path=_CHANNELS_CLOUD_FILE,
        raw_bytes=body,
        message=f"Sync channels ({len(snap)})",
        timeout=25.0,
    )


def _schedule_channels_sync(settings: Settings) -> None:
    global _CH_SYNC_IN_FLIGHT, _CH_SYNC_PENDING
    if not is_dedup_cloud_enabled(settings):
        return
    with _LOCK:
        if _CH_SYNC_IN_FLIGHT:
            _CH_SYNC_PENDING = True
            return
        _CH_SYNC_IN_FLIGHT = True

    def _worker() -> None:
        global _CH_SYNC_IN_FLIGHT, _CH_SYNC_PENDING
        try:
            while True:
                _push_channels_sync(settings)
                with _LOCK:
                    if _CH_SYNC_PENDING:
                        _CH_SYNC_PENDING = False
                        continue
                    _CH_SYNC_IN_FLIGHT = False
                    break
        except Exception:
            with _LOCK:
                _CH_SYNC_IN_FLIGHT = False
                _CH_SYNC_PENDING = False

    threading.Thread(target=_worker, daemon=True).start()


def sync_channels_from_cloud(settings: Settings) -> int:
    """Pull channels_registry.json and scanned_channels/ directory listing from private GitHub repo on startup."""
    _ensure_mem_loaded(settings)
    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    cloud_ch: Dict[str, Dict[str, Any]] = {}
    cloud_scanned_stems: set[str] = set()
    if token and repo:
        url = f"https://api.github.com/repos/{repo}/contents/{_CHANNELS_CLOUD_FILE}"
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=15.0) as c:
                r = c.get(url)
                if r.status_code == 200:
                    b64 = r.json().get("content", "")
                    if b64:
                        parsed = json.loads(base64.b64decode(b64).decode("utf-8"))
                        ch = parsed.get("channels", {}) if isinstance(parsed, dict) else {}
                        if isinstance(ch, dict):
                            cloud_ch = {str(k): v for k, v in ch.items() if isinstance(v, dict)}
                    print(f"[ChannelStore] Synced {len(cloud_ch)} channels from Cloud ({repo})")
                sr = c.get(f"https://api.github.com/repos/{repo}/contents/scanned_channels")
                if sr.status_code == 200 and isinstance(sr.json(), list):
                    for item in sr.json():
                        nm = str(item.get("name") or "")
                        if nm.endswith(".json.gz"):
                            cloud_scanned_stems.add(nm[:-8])
                        elif nm.endswith(".json"):
                            cloud_scanned_stems.add(nm[:-5])
                    print(f"[ChannelStore] Indexed {len(cloud_scanned_stems)} Cloud scanned channel lists")
        except Exception as exc:
            print(f"[ChannelStore] Warning reading Cloud channels: {exc}")

    with _LOCK:
        _MEM_SCANNED_STEMS.update(cloud_scanned_stems)
        for k, v in cloud_ch.items():
            if k not in _MEM_CHANNELS:
                _MEM_CHANNELS[k] = dict(v)
        _write_disk_json(_channels_index_path(settings), _MEM_CHANNELS)
        return len(_MEM_CHANNELS)


def resolve_bilingual_channel_name(
    settings: Settings,
    platform: str,
    channel_id: str,
    channel_name: str,
    channel_url: str,
    translated_hint: str = "",
) -> str:
    """Ensure any Chinese channel name is formatted as 'Tên gốc (Dịch nghĩa)', reusing Cloud cache before calling Gemini."""
    orig = (channel_name or "").strip()
    if not orig or not has_chinese_chars(orig):
        return orig
    if is_bilingual_channel_name(orig):
        return orig

    # 1. If a translated Vietnamese hint is already available (e.g. from channel scanner), use it with 0 extra tokens!
    if translated_hint:
        cand = format_bilingual_channel_name(orig, translated_hint)
        if is_bilingual_channel_name(cand):
            return cand

    # 2. Check existing in-memory/Cloud channels registry to reuse cached translation (0ms, 0 tokens!)
    _ensure_mem_loaded(settings)
    p = (platform or "other").strip().lower()
    key = _make_channel_key(p, channel_id, orig, channel_url)
    with _LOCK:
        cur = _MEM_CHANNELS.get(key)
        if isinstance(cur, dict):
            saved_name = str(cur.get("channel_name") or "").strip()
            if saved_name and is_bilingual_channel_name(saved_name):
                return saved_name
        prefix = f"{orig} ("
        for info in _MEM_CHANNELS.values():
            if not isinstance(info, dict):
                continue
            saved_name = str(info.get("channel_name") or "").strip()
            if saved_name.startswith(prefix) and is_bilingual_channel_name(saved_name):
                return saved_name

    # 3. First time seeing this Chinese channel -> translate once via Gemini Flash-Lite!
    return translate_chinese_channel_name(orig, settings)


def _upsert_channel_record(
    settings: Settings,
    platform: str,
    channel_id: str,
    channel_name: str,
    channel_url: str,
    total_videos_scanned: int = 0,
    now_s: str = "",
) -> str:
    _ensure_mem_loaded(settings)
    p = (platform or "other").strip().lower()
    key = _make_channel_key(p, channel_id, channel_name, channel_url)
    ts = now_s or _now_str(settings.timezone_offset_hours)
    with _LOCK:
        cur = _MEM_CHANNELS.get(key) or {}
        existing_name = str(cur.get("channel_name") or "").strip()
        incoming_name = (channel_name or "").strip()
        # Never downgrade an already-saved bilingual 'Tên gốc (Dịch nghĩa)' back to raw Chinese!
        if existing_name and is_bilingual_channel_name(existing_name) and not is_bilingual_channel_name(incoming_name):
            final_name = existing_name
        else:
            final_name = incoming_name or existing_name or channel_id or "Chưa rõ kênh"
        _MEM_CHANNELS[key] = {
            "channel_key": key,
            "platform": p,
            "channel_id": (channel_id or cur.get("channel_id") or "").strip(),
            "channel_name": final_name,
            "channel_url": (channel_url or cur.get("channel_url") or "").strip(),
            "total_videos_scanned": max(int(total_videos_scanned or 0), int(cur.get("total_videos_scanned") or 0)),
            "has_report": bool(cur.get("has_report")),
            "report_updated_at": str(cur.get("report_updated_at") or ""),
            "updated_at": ts,
        }
        _write_disk_json(_channels_index_path(settings), _MEM_CHANNELS)
    _schedule_channels_sync(settings)
    return key


def record_scanned_channel(
    settings: Settings,
    platform: str,
    channel_id: str,
    channel_name: str,
    channel_url: str,
    total_videos: int,
) -> str:
    """Persist a scanned channel into the permanent Cloud Channel Directory."""
    return _upsert_channel_record(
        settings=settings,
        platform=platform,
        channel_id=channel_id,
        channel_name=channel_name,
        channel_url=channel_url,
        total_videos_scanned=total_videos,
    )


def _safe_channel_file_stem(channel_key: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]+", "_", (channel_key or "ch").strip())[:90]


def _local_scanned_channel_path(channel_key: str, settings: Settings) -> Path:
    return settings.outputs_dir / "scanned_channels" / f"{_safe_channel_file_stem(channel_key)}.json"


def _local_channel_report_path(channel_key: str, settings: Settings) -> Path:
    return settings.outputs_dir / "channel_reports" / f"{_safe_channel_file_stem(channel_key)}.json"


def _push_channel_report_to_cloud(channel_key: str, payload: Dict[str, Any], settings: Settings) -> None:
    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if not token or not repo:
        return
    cloud_path = f"channel_reports/{_safe_channel_file_stem(channel_key)}.json"
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _gh_put_file(
        token=token,
        repo=repo,
        cloud_path=cloud_path,
        raw_bytes=raw_bytes,
        message=f"Save channel report {channel_key}",
        timeout=25.0,
    )


def save_channel_report(settings: Settings, channel_key: str, report: Dict[str, Any]) -> None:
    """Persist Gemini channel strategy report to RAM, disk, and Cloud + flag has_report in channels_registry."""
    _ensure_mem_loaded(settings)
    lp = _local_channel_report_path(channel_key, settings)
    upd = str(report.get("updated_at") or _now_str(settings.timezone_offset_hours))
    with _LOCK:
        _MEM_CHANNEL_REPORTS[channel_key] = dict(report)
        _write_disk_json(lp, report)
        cur = _MEM_CHANNELS.get(channel_key)
        if isinstance(cur, dict):
            cur["has_report"] = True
            cur["report_updated_at"] = upd
        else:
            _MEM_CHANNELS[channel_key] = {
                "channel_key": channel_key,
                "platform": str(report.get("platform") or channel_key.split("::", 1)[0]).lower(),
                "channel_id": "",
                "channel_name": str(report.get("channel_name") or channel_key),
                "channel_url": str(report.get("channel_url") or ""),
                "total_videos_scanned": int(report.get("analyzed_videos_count") or 0),
                "has_report": True,
                "report_updated_at": upd,
                "updated_at": upd,
            }
        _write_disk_json(_channels_index_path(settings), _MEM_CHANNELS)

    if is_dedup_cloud_enabled(settings):
        threading.Thread(
            target=_push_channel_report_to_cloud,
            args=(channel_key, dict(report), settings),
            daemon=True,
        ).start()
        _schedule_channels_sync(settings)


def load_channel_report(settings: Settings, channel_key: str) -> Optional[Dict[str, Any]]:
    """Load saved Gemini channel report: RAM (<0.1ms) -> disk (<1ms) -> private GitHub Cloud (~0.3s)."""
    _ensure_mem_loaded(settings)
    with _LOCK:
        if channel_key in _MEM_CHANNEL_REPORTS:
            return dict(_MEM_CHANNEL_REPORTS[channel_key])

    lp = _local_channel_report_path(channel_key, settings)
    local_raw = _read_disk_json(lp)
    if local_raw and local_raw.get("report_md"):
        with _LOCK:
            _MEM_CHANNEL_REPORTS[channel_key] = local_raw
        return dict(local_raw)

    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if token and repo:
        cloud_path = f"channel_reports/{_safe_channel_file_stem(channel_key)}.json"
        url = f"https://api.github.com/repos/{repo}/contents/{cloud_path}"
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=20.0) as c:
                r = c.get(url)
                if r.status_code == 200:
                    b64 = r.json().get("content", "")
                    if b64:
                        parsed = json.loads(base64.b64decode(b64).decode("utf-8"))
                        if isinstance(parsed, dict) and parsed.get("report_md"):
                            with _LOCK:
                                _MEM_CHANNEL_REPORTS[channel_key] = parsed
                                _write_disk_json(lp, parsed)
                            return dict(parsed)
        except Exception as exc:
            print(f"[ChannelStore] Error reading channel report from Cloud ({channel_key}): {exc}")
    return None


def ensure_channel_report_docx(settings: Settings, channel_key: str) -> Path:
    """Build or rebuild 11pt Times New Roman .docx report with rich filename from Cloud-saved report in <0.2s."""
    from ..scanner_engine.channel_analyzer import build_channel_report_docx
    from .docx_builder import _fmt_compact_stat

    rep = load_channel_report(settings, channel_key)
    if not rep or not rep.get("report_md"):
        raise FileNotFoundError("Kênh này chưa có báo cáo phân tích. Hãy bấm 'Phân tích' trước.")
    ch_name = re.sub(r'[<>:"/\\|?*\x00-\x1f\r\n\t]+', " ", str(rep.get("channel_name") or channel_key)).strip(" ._-")[:54] or "kenh"
    m = rep.get("metrics") or {}
    total_v = int(m.get("total_videos") or rep.get("analyzed_videos_count") or 0)
    total_views = int(m.get("total_views") or 0)
    stats = [f"{total_v} video"]
    if total_views > 0:
        stats.append(f"{_fmt_compact_stat(total_views)} view")
    fname = f"Báo cáo phân tích - {ch_name} ({', '.join(stats)}).docx"
    out_path = settings.outputs_dir / "channel_reports" / fname
    return build_channel_report_docx(rep, out_path)


def get_channel_info(settings: Settings, channel_key: str) -> Optional[Dict[str, Any]]:
    """Return channel metadata from channels_registry or synthesized from downloaded videos."""
    _ensure_mem_loaded(settings)
    with _LOCK:
        cur = _MEM_CHANNELS.get(channel_key)
        if isinstance(cur, dict):
            return dict(cur)
    stats = get_channel_stats(settings, include_videos=False)
    for ch in stats.get("channels") or []:
        if ch.get("channel_key") == channel_key:
            return dict(ch)
    return None


def _push_scanned_videos_to_cloud(channel_key: str, payload: Dict[str, Any], settings: Settings) -> None:
    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if not token or not repo:
        return
    # Store gzip-compressed JSON so 3,000-5,000 videos take only ~120-200 KB on GitHub Cloud!
    cloud_path = f"scanned_channels/{_safe_channel_file_stem(channel_key)}.json.gz"
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz_bytes = gzip.compress(raw_bytes, compresslevel=6)
    _gh_put_file(
        token=token,
        repo=repo,
        cloud_path=cloud_path,
        raw_bytes=gz_bytes,
        message=f"Sync scanned channel {channel_key} ({len(payload.get('videos') or [])} videos, gz)",
        timeout=30.0,
    )


def save_scanned_channel_videos(
    settings: Settings,
    channel_key: str,
    platform: str,
    videos: List[Any],
) -> int:
    """Persist full scanned channel video list (up to 5,000 videos) to RAM, disk, and gzipped GitHub Cloud."""
    _ensure_mem_loaded(settings)
    compact: List[Dict[str, Any]] = []
    for idx, v in enumerate(videos[:5000]):
        if isinstance(v, dict):
            vid = str(v.get("video_id") or v.get("bvid") or "").strip()
            t_vi = str(v.get("title_vi") or v.get("title_zh") or vid).strip()
            t_zh = str(v.get("title_zh") or t_vi).strip()
            views = int(v.get("views") or 0)
            comments = int(v.get("comments") or v.get("comments_count") or 0)
            created = int(v.get("created") or 0)
            duration = str(v.get("duration") or "")
            url = str(v.get("url") or "")
        else:
            vid = str(getattr(v, "bvid", "") or "").strip()
            t_vi = str(getattr(v, "title_vi", "") or getattr(v, "title_zh", "") or vid).strip()
            t_zh = str(getattr(v, "title_zh", "") or t_vi).strip()
            views = int(getattr(v, "views", 0) or 0)
            comments = int(getattr(v, "comments_count", 0) or 0)
            created = int(getattr(v, "created", 0) or 0)
            duration = str(getattr(v, "duration", "") or "")
            url = str(getattr(v, "url", "") or "")
        if not vid:
            continue
        compact.append({
            "video_id": vid,
            "title_vi": t_vi[:220],
            "title_zh": t_zh[:220],
            "views": views,
            "comments": comments,
            "created": created,
            "duration": duration[:16],
            "url": url,
            "scan_order": idx,
        })

    payload = {
        "version": 1,
        "channel_key": channel_key,
        "platform": (platform or "").lower(),
        "updated_at": _now_str(settings.timezone_offset_hours),
        "videos": compact,
    }
    lp = _local_scanned_channel_path(channel_key, settings)
    with _LOCK:
        _MEM_SCANNED_VIDEOS[channel_key] = compact
        _MEM_SCANNED_STEMS.add(_safe_channel_file_stem(channel_key))
        _write_disk_json(lp, payload)
    if is_dedup_cloud_enabled(settings):
        threading.Thread(
            target=_push_scanned_videos_to_cloud,
            args=(channel_key, dict(payload), settings),
            daemon=True,
        ).start()
    return len(compact)


def load_scanned_channel_videos(settings: Settings, channel_key: str) -> List[Dict[str, Any]]:
    """Load scanned videos for a channel: RAM (<0.1ms) -> disk (<1ms) -> private GitHub Cloud (~0.3s)."""
    _ensure_mem_loaded(settings)
    with _LOCK:
        if channel_key in _MEM_SCANNED_VIDEOS:
            return list(_MEM_SCANNED_VIDEOS[channel_key])

    lp = _local_scanned_channel_path(channel_key, settings)
    local_raw = _read_disk_json(lp)
    if isinstance(local_raw.get("videos"), list):
        vids = [x for x in local_raw["videos"] if isinstance(x, dict)]
        with _LOCK:
            _MEM_SCANNED_VIDEOS[channel_key] = vids
        return list(vids)

    token = (settings.github_data_token or "").strip()
    repo = (settings.github_data_repo or "").strip()
    if token and repo:
        stem = _safe_channel_file_stem(channel_key)
        # Try compressed .json.gz first, then fallback to legacy uncompressed .json
        candidates = (
            (f"scanned_channels/{stem}.json.gz", True),
            (f"scanned_channels/{stem}.json", False),
        )
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=20.0) as c:
                for cloud_path, is_gz in candidates:
                    url = f"https://api.github.com/repos/{repo}/contents/{cloud_path}"
                    r = c.get(url)
                    if r.status_code != 200:
                        continue
                    b64 = r.json().get("content", "")
                    if not b64:
                        continue
                    raw_bytes = base64.b64decode(b64)
                    if is_gz:
                        raw_bytes = gzip.decompress(raw_bytes)
                    parsed = json.loads(raw_bytes.decode("utf-8"))
                    if isinstance(parsed, dict) and isinstance(parsed.get("videos"), list):
                        vids = [x for x in parsed["videos"] if isinstance(x, dict)]
                        with _LOCK:
                            _MEM_SCANNED_VIDEOS[channel_key] = vids
                            _write_disk_json(lp, parsed)
                        return list(vids)
        except Exception as exc:
            print(f"[ChannelStore] Error reading scanned videos from Cloud ({channel_key}): {exc}")
    return []


def get_channel_full_videos(
    settings: Settings,
    channel_key: str,
    sort_by: str = "time",
    filter_mode: str = "all",
) -> Dict[str, Any]:
    """Merge scanned channel videos + translated videos, flag translated ones, and sort by time or views."""
    _ensure_mem_loaded(settings)
    scanned = load_scanned_channel_videos(settings, channel_key)

    # Build lookup of all translated videos by (platform, video_id) and those belonging to this channel_key
    trans_by_pvid: Dict[Tuple[str, str], Dict[str, Any]] = {}
    channel_trans_list: List[Dict[str, Any]] = []
    ch_meta: Dict[str, Any] = {}

    with _LOCK:
        ch_meta = dict(_MEM_CHANNELS.get(channel_key) or {})
        for cache_key, entry in _MEM_INDEX.items():
            if not isinstance(entry, dict):
                continue
            p, vid = _infer_platform(cache_key, entry)
            raw_p = str(entry.get("docx_path") or "")
            dp = Path(raw_p) if raw_p else None
            exists = bool(dp and dp.exists())
            rec_obj = {
                "cache_key": cache_key,
                "platform": p,
                "video_id": vid,
                "title_vi": str(entry.get("title_vi") or entry.get("title") or cache_key),
                "url": str(entry.get("resolved_url") or ""),
                "updated_at": str(entry.get("updated_at") or ""),
                "has_file": exists,
                "download_url": f"/api/files/{dp.parent.name}/{dp.name}" if exists and dp else "",
                "slot_key": str(entry.get("slot_key") or ""),
                "scheduled_date": str(entry.get("scheduled_date") or ""),
                "topic_code": str(entry.get("topic_code") or ""),
                "selected_for_slot": bool(entry.get("selected_for_slot")),
            }
            trans_by_pvid[(p, vid)] = rec_obj

            ch_id = str(entry.get("channel_id") or "").strip()
            ch_name = str(entry.get("channel_name") or "").strip()
            ch_url = str(entry.get("channel_url") or "").strip()
            ck = _make_channel_key(p, ch_id, ch_name, ch_url) if (ch_id or ch_name or ch_url) else f"{p}::unknown"
            if ck == channel_key:
                channel_trans_list.append(rec_obj)

    platform = str(ch_meta.get("platform") or channel_key.split("::", 1)[0]).lower()
    merged: List[Dict[str, Any]] = []
    seen_vids = set()

    # 1. Start with all scanned videos from Cloud (preserving scan order & views/timestamps)
    for idx, sv in enumerate(scanned):
        vid = str(sv.get("video_id") or "").strip()
        if not vid or vid in seen_vids:
            continue
        seen_vids.add(vid)
        tr = trans_by_pvid.get((platform, vid))
        created_ts = int(sv.get("created") or 0)
        date_str = ""
        if created_ts > 0:
            try:
                date_str = datetime.fromtimestamp(
                    created_ts, tz=timezone(timedelta(hours=settings.timezone_offset_hours))
                ).strftime("%d/%m/%Y")
            except Exception:
                date_str = ""
        merged.append({
            "video_id": vid,
            "title_vi": (tr["title_vi"] if tr else "") or str(sv.get("title_vi") or sv.get("title_zh") or vid),
            "views": int(sv.get("views") or 0),
            "comments": int(sv.get("comments") or 0),
            "created": created_ts,
            "date_str": date_str,
            "duration": str(sv.get("duration") or ""),
            "url": str(sv.get("url") or (tr["url"] if tr else "")),
            "is_translated": tr is not None,
            "cache_key": tr["cache_key"] if tr else "",
            "updated_at": tr["updated_at"] if tr else "",
            "download_url": tr["download_url"] if tr else "",
            "slot_key": tr["slot_key"] if tr else "",
            "scheduled_date": tr["scheduled_date"] if tr else "",
            "topic_code": tr["topic_code"] if tr else "",
            "selected_for_slot": tr["selected_for_slot"] if tr else False,
            "scan_order": int(sv.get("scan_order", idx)),
        })

    # 2. Append any translated videos belonging to this channel that weren't in the scanned list
    for tr in channel_trans_list:
        vid = tr["video_id"]
        if vid in seen_vids:
            continue
        seen_vids.add(vid)
        ts_val = 0
        if tr["updated_at"]:
            try:
                ts_val = int(datetime.strptime(tr["updated_at"][:19], "%Y-%m-%d %H:%M:%S").timestamp())
            except Exception:
                ts_val = 0
        merged.append({
            "video_id": vid,
            "title_vi": tr["title_vi"],
            "views": 0,
            "comments": 0,
            "created": ts_val,
            "date_str": tr["updated_at"][:10],
            "duration": "",
            "url": tr["url"],
            "is_translated": True,
            "cache_key": tr["cache_key"],
            "updated_at": tr["updated_at"],
            "download_url": tr["download_url"],
            "slot_key": tr["slot_key"],
            "scheduled_date": tr["scheduled_date"],
            "topic_code": tr["topic_code"],
            "selected_for_slot": tr["selected_for_slot"],
            "scan_order": 999999,
        })

    total_all = len(merged)
    total_translated = sum(1 for x in merged if x["is_translated"])

    if (filter_mode or "").strip().lower() == "translated":
        merged = [x for x in merged if x["is_translated"]]

    s_mode = (sort_by or "time").strip().lower()
    if s_mode == "views":
        merged.sort(key=lambda x: (-int(x["views"]), -int(x["created"]), int(x["scan_order"])))
    else:
        # Sort newest first: items with valid timestamp first (descending), preserving scan_order for equal/0 timestamps
        merged.sort(key=lambda x: (0 if x["created"] > 0 else 1, -int(x["created"]), int(x["scan_order"])))

    return {
        "channel_key": channel_key,
        "platform": platform,
        "channel_name": str(ch_meta.get("channel_name") or ""),
        "channel_url": str(ch_meta.get("channel_url") or ""),
        "has_report": bool(ch_meta.get("has_report")),
        "report_updated_at": str(ch_meta.get("report_updated_at") or ""),
        "total_all": total_all,
        "total_translated": total_translated,
        "total_scanned": len(scanned),
        "sort_by": s_mode,
        "filter_mode": (filter_mode or "all").lower(),
        "videos": merged,
    }


def get_channel_stats(
    settings: Settings,
    q: str = "",
    platform: str = "",
    include_videos: bool = True,
) -> Dict[str, Any]:
    """Group all downloaded videos by channel + merge saved scanned channels, sorted by downloaded count DESC."""
    _ensure_mem_loaded(settings)
    ql = (q or "").strip().lower()
    pl = (platform or "").strip().lower()

    groups: Dict[str, Dict[str, Any]] = {}
    with _LOCK:
        # 1. Seed with saved scanned/recorded channels
        for ck, info in _MEM_CHANNELS.items():
            p = str(info.get("platform") or "other").lower()
            if pl and p != pl:
                continue
            stem = _safe_channel_file_stem(ck)
            has_list = (
                ck in _MEM_SCANNED_VIDEOS
                or stem in _MEM_SCANNED_STEMS
                or _local_scanned_channel_path(ck, settings).exists()
            )
            groups[ck] = {
                "channel_key": ck,
                "platform": p,
                "channel_id": str(info.get("channel_id") or ""),
                "channel_name": str(info.get("channel_name") or "Chưa rõ kênh"),
                "channel_url": str(info.get("channel_url") or ""),
                "total_videos_scanned": int(info.get("total_videos_scanned") or 0),
                "has_scanned_list": has_list,
                "has_report": bool(info.get("has_report")),
                "report_updated_at": str(info.get("report_updated_at") or ""),
                "last_updated": str(info.get("updated_at") or ""),
                "downloaded_count": 0,
                "_titles_search": [],
                "videos": [],
            }

        # 2. Aggregate all downloaded/translated videos into their channel bucket (0 disk I/O when include_videos=False)
        total_dl = 0
        for cache_key, entry in _MEM_INDEX.items():
            if not isinstance(entry, dict):
                continue
            p, vid = _infer_platform(cache_key, entry)
            if pl and p != pl:
                continue
            total_dl += 1
            ch_id = str(entry.get("channel_id") or "").strip()
            ch_name = str(entry.get("channel_name") or "").strip()
            ch_url = str(entry.get("channel_url") or "").strip()
            ck = _make_channel_key(p, ch_id, ch_name, ch_url) if (ch_id or ch_name or ch_url) else f"{p}::unknown"
            upd = str(entry.get("updated_at") or "")
            t_vi = str(entry.get("title_vi") or entry.get("title") or cache_key)

            grp = groups.get(ck)
            if grp is None:
                grp = {
                    "channel_key": ck,
                    "platform": p,
                    "channel_id": ch_id,
                    "channel_name": ch_name or f"Chưa rõ kênh ({p.upper()})",
                    "channel_url": ch_url,
                    "total_videos_scanned": 0,
                    "has_scanned_list": False,
                    "has_report": False,
                    "report_updated_at": "",
                    "last_updated": upd,
                    "downloaded_count": 0,
                    "_titles_search": [],
                    "videos": [],
                }
                groups[ck] = grp
            else:
                if ch_url and not grp["channel_url"]:
                    grp["channel_url"] = ch_url
                if ch_name and grp["channel_name"].startswith("Chưa rõ"):
                    grp["channel_name"] = ch_name
                if upd > grp["last_updated"]:
                    grp["last_updated"] = upd

            grp["downloaded_count"] += 1
            if ql:
                grp["_titles_search"].append(t_vi.lower())
            if include_videos:
                raw_p = str(entry.get("docx_path") or "")
                dp = Path(raw_p) if raw_p else None
                exists = bool(dp and dp.exists())
                grp["videos"].append({
                    "cache_key": cache_key,
                    "video_id": vid,
                    "title_vi": t_vi,
                    "updated_at": upd,
                    "has_file": exists,
                    "download_url": f"/api/files/{dp.parent.name}/{dp.name}" if exists and dp else "",
                })

    rows: List[Dict[str, Any]] = []
    for grp in groups.values():
        if ql:
            name_hit = ql in grp["channel_name"].lower() or ql in grp["channel_id"].lower()
            vid_hit = any(ql in t for t in grp["_titles_search"])
            if not (name_hit or vid_hit):
                continue
        grp.pop("_titles_search", None)
        if include_videos:
            grp["videos"].sort(key=lambda x: x["updated_at"], reverse=True)
        else:
            grp.pop("videos", None)
        rows.append(grp)

    # Priority sort: known channels with full scanned lists FIRST (newest first), then translated channels, then unknown buckets last
    rows.sort(key=lambda g: g["last_updated"], reverse=True)
    rows.sort(
        key=lambda g: (
            1 if g["channel_key"].endswith("::unknown") else 0,
            0 if g.get("has_scanned_list") else 1,
            0 if g.get("has_report") else 1,
            -g["downloaded_count"],
            -g["total_videos_scanned"],
        )
    )

    return {
        "total_channels": len(rows),
        "total_downloaded_videos": total_dl,
        "channels": rows,
    }


def get_dedup_stats(settings: Settings) -> Tuple[int, Dict[str, int], List[DuplicateRecord]]:
    """Return (total_count, counts_by_platform, 5 most recent processed videos)."""
    index = load_cache_index(settings)
    counts: Dict[str, int] = {}
    records: List[DuplicateRecord] = []
    for k, v in index.items():
        if not isinstance(v, dict):
            continue
        rec = _record_from_entry(k, v, matched_by="cache_key")
        counts[rec.platform] = counts.get(rec.platform, 0) + 1
        records.append(rec)
    records.sort(key=lambda r: r.updated_at, reverse=True)
    return len(records), counts, records[:5]
