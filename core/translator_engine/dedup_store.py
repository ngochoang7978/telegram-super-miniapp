"""Ultra-fast RAM-cached + permanent Cloud-synced 3-layer duplicate video filter."""

from __future__ import annotations

import base64
import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx

from ..config import Settings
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
_LOCK = threading.RLock()
_MEM_OUTPUTS_DIR: Optional[Path] = None
_MEM_INDEX: Dict[str, Any] = {}
_MEM_ALIASES: Dict[str, str] = {}
_SYNC_IN_FLIGHT = False
_SYNC_PENDING = False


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


def _now_str(offset_hours: int = 7) -> str:
    return datetime.now(timezone(timedelta(hours=offset_hours))).strftime("%Y-%m-%d %H:%M:%S")


def _cache_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "cache_index.json"


def _alias_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "url_aliases.json"


def _gh_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "telegram-super-miniapp-dedup",
    }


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
    global _MEM_OUTPUTS_DIR, _MEM_INDEX, _MEM_ALIASES
    out_dir = settings.outputs_dir.resolve()
    with _LOCK:
        if _MEM_OUTPUTS_DIR == out_dir:
            return
        _MEM_INDEX = _read_disk_json(_cache_index_path(settings))
        raw_aliases = _read_disk_json(_alias_index_path(settings))
        _MEM_ALIASES = {str(k): str(v) for k, v in raw_aliases.items()}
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
            compact_index[k] = {
                "platform": str(v.get("platform") or ""),
                "video_id": str(v.get("video_id") or ""),
                "resolved_url": str(v.get("resolved_url") or ""),
                "title": str(v.get("title") or "")[:160],
                "title_vi": str(v.get("title_vi") or "")[:160],
                "updated_at": str(v.get("updated_at") or ""),
            }
        compact_aliases = dict(_MEM_ALIASES)

    body = json.dumps(
        {"version": 1, "index": compact_index, "aliases": compact_aliases},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    b64 = base64.b64encode(body.encode("utf-8")).decode("ascii")
    url = f"https://api.github.com/repos/{repo}/contents/{_DEDUP_CLOUD_FILE}"

    for attempt in range(2):
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=20.0) as c:
                sha = None
                gr = c.get(url)
                if gr.status_code == 200:
                    sha = gr.json().get("sha")
                payload: Dict[str, Any] = {
                    "message": f"Sync dedup registry ({len(compact_index)} videos)",
                    "content": b64,
                }
                if sha:
                    payload["sha"] = sha
                pr = c.put(url, json=payload)
                if pr.status_code in (200, 201):
                    return True
                if pr.status_code == 409 and attempt == 0:
                    continue
                print(f"[DedupStore] Cloud sync failed: {pr.status_code} {pr.text[:200]}")
                return False
        except Exception as exc:
            print(f"[DedupStore] Cloud sync error: {exc}")
            return False
    return False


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


def record_processed_video(
    routed: RoutedVideoInput,
    raw_text: str,
    orig_title: str,
    title_vi: str,
    docx_path: Path,
    settings: Settings,
) -> None:
    """Persist processed video into RAM, disk, and permanent private GitHub Cloud registry."""
    _ensure_mem_loaded(settings)
    with _LOCK:
        _MEM_INDEX[routed.cache_key] = {
            "platform": routed.platform,
            "video_id": routed.video_id,
            "resolved_url": routed.resolved_url,
            "title": orig_title,
            "title_vi": title_vi,
            "docx_path": str(docx_path),
            "updated_at": _now_str(settings.timezone_offset_hours),
        }
        _write_disk_json(_cache_index_path(settings), _MEM_INDEX)
    _register_aliases_for_key(raw_text, routed.resolved_url, routed.cache_key, settings, sync_cloud=False)
    _schedule_cloud_sync(settings)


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
