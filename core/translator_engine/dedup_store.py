"""Persistent 3-layer duplicate video filter across Bilibili, Douyin, YouTube, TikTok, and Facebook."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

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


def _cache_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "cache_index.json"


def _alias_index_path(settings: Settings) -> Path:
    return settings.outputs_dir / "url_aliases.json"


def load_cache_index(settings: Settings) -> Dict[str, Any]:
    p = _cache_index_path(settings)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_cache_index(settings: Settings, index: Dict[str, Any]) -> None:
    p = _cache_index_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_aliases(settings: Settings) -> Dict[str, str]:
    p = _alias_index_path(settings)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_aliases(settings: Settings, aliases: Dict[str, str]) -> None:
    p = _alias_index_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(aliases, ensure_ascii=False, indent=2), encoding="utf-8")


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
    """Fast pre-redirect duplicate lookup via saved normalized short/share URL aliases (<1ms, 0 network)."""
    norm_raw = extract_normalized_raw_url(raw_text)
    if not norm_raw:
        return None
    aliases = _load_aliases(settings)
    cache_key = aliases.get(norm_raw)
    if not cache_key:
        return None
    index = load_cache_index(settings)
    if cache_key in index and isinstance(index[cache_key], dict):
        return _record_from_entry(cache_key, index[cache_key], matched_by="url_alias")
    return None


def find_duplicate_video(
    raw_text: str,
    routed: RoutedVideoInput,
    settings: Settings,
) -> Optional[DuplicateRecord]:
    """Check all 3 dedup layers: (1) URL alias, (2) canonical platform+video_id cache, (3) outputs/<key> folder."""
    index = load_cache_index(settings)

    # Layer 1: Direct cache_key hit (catches any short link / tracking variant resolving to the same video_id)
    if routed.cache_key in index and isinstance(index[routed.cache_key], dict):
        # Record this new alias too so future repeats hit in <1ms without redirect
        _register_aliases_for_key(raw_text, routed.resolved_url, routed.cache_key, settings)
        return _record_from_entry(routed.cache_key, index[routed.cache_key], matched_by="cache_key")

    # Layer 2: Normalized raw/resolved URL alias hit
    aliases = _load_aliases(settings)
    for candidate_u in (extract_normalized_raw_url(raw_text), normalize_url_for_dedup(routed.resolved_url)):
        if candidate_u and candidate_u in aliases:
            aliased_key = aliases[candidate_u]
            if aliased_key in index and isinstance(index[aliased_key], dict):
                return _record_from_entry(aliased_key, index[aliased_key], matched_by="url_alias")

    # Layer 3: On-disk outputs/<cache_key>/*.docx fallback (covers videos saved before index updates)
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


def _register_aliases_for_key(raw_text: str, resolved_url: str, cache_key: str, settings: Settings) -> None:
    norm_raw = extract_normalized_raw_url(raw_text)
    norm_res = normalize_url_for_dedup(resolved_url)
    if not norm_raw and not norm_res:
        return
    aliases = _load_aliases(settings)
    changed = False
    for u in (norm_raw, norm_res):
        if u and aliases.get(u) != cache_key:
            aliases[u] = cache_key
            changed = True
    if changed:
        _save_aliases(settings, aliases)


def record_processed_video(
    routed: RoutedVideoInput,
    raw_text: str,
    orig_title: str,
    title_vi: str,
    docx_path: Path,
    settings: Settings,
) -> None:
    """Persist processed video into cache_index.json and url_aliases.json for future duplicate filtering."""
    index = load_cache_index(settings)
    index[routed.cache_key] = {
        "platform": routed.platform,
        "video_id": routed.video_id,
        "resolved_url": routed.resolved_url,
        "title": orig_title,
        "title_vi": title_vi,
        "docx_path": str(docx_path),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_cache_index(settings, index)
    _register_aliases_for_key(raw_text, routed.resolved_url, routed.cache_key, settings)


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
