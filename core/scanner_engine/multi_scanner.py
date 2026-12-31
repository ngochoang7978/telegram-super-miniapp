"""Fast multi-platform channel scanner: Bilibili, YouTube (InnerTube + yt-dlp), TikTok, Facebook (/videos + /reels) with 30-min cache."""

from __future__ import annotations

import copy
import html
import json
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
import yt_dlp

from ..config import Settings
from .bilibili_scanner import (
    ChannelScanResult,
    ChannelVideo,
    ProgressCallback,
    USER_AGENT,
    scan_channel as scan_bilibili_channel,
)

_URL_RE = re.compile(r"https?://[^\s<>'\"`]+", re.IGNORECASE)
_PURE_DIGITS_RE = re.compile(r"^\d{5,15}$")

# 30-minute in-memory channel scan cache
_SCAN_CACHE_TTL_SEC = 1800.0
_SCAN_CACHE_LOCK = threading.Lock()
_SCAN_CACHE: Dict[Tuple[str, str, int], Tuple[float, ChannelScanResult]] = {}


def _get_cached_scan(platform: str, norm_url: str, limit: int) -> Optional[ChannelScanResult]:
    key = (platform, norm_url.lower(), limit)
    now = time.time()
    with _SCAN_CACHE_LOCK:
        entry = _SCAN_CACHE.get(key)
        if not entry:
            return None
        ts, res = entry
        if (now - ts) > _SCAN_CACHE_TTL_SEC:
            _SCAN_CACHE.pop(key, None)
            return None
        return copy.deepcopy(res)


def _set_cached_scan(platform: str, norm_url: str, limit: int, res: ChannelScanResult) -> None:
    key = (platform, norm_url.lower(), limit)
    now = time.time()
    with _SCAN_CACHE_LOCK:
        if len(_SCAN_CACHE) > 40:
            stale = [k for k, (t, _) in _SCAN_CACHE.items() if (now - t) > _SCAN_CACHE_TTL_SEC]
            for k in stale:
                _SCAN_CACHE.pop(k, None)
            if len(_SCAN_CACHE) > 40:
                oldest = sorted(_SCAN_CACHE.items(), key=lambda kv: kv[1][0])[:15]
                for k, _ in oldest:
                    _SCAN_CACHE.pop(k, None)
        _SCAN_CACHE[key] = (now, copy.deepcopy(res))


def _extract_first_url(raw: str) -> str:
    m = _URL_RE.search(raw or "")
    return m.group(0).rstrip(".,);】」") if m else (raw or "").strip()


def detect_channel_platform(raw_input: str, platform_hint: str = "auto") -> Tuple[str, str]:
    """Detect target platform ('bilibili'|'douyin'|'youtube'|'tiktok'|'facebook') and normalized URL/input."""
    hint = (platform_hint or "auto").strip().lower()
    raw = (raw_input or "").strip()
    url = _extract_first_url(raw)
    low = url.lower()

    if "bilibili.com" in low or "b23.tv" in low:
        return "bilibili", url
    if "douyin.com" in low or "iesdouyin.com" in low:
        return "douyin", url
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube", url
    if "tiktok.com" in low:
        return "tiktok", url
    if "facebook.com" in low or "fb.com" in low or "fb.watch" in low:
        return "facebook", url

    if raw.startswith("MS4wLjAB"):
        return "douyin", f"https://www.douyin.com/user/{raw.split()[0]}"

    if hint in ("douyin", "youtube", "tiktok", "facebook", "bilibili"):
        handle = raw.strip().lstrip("@")
        if hint == "douyin":
            return "douyin", (raw if raw.startswith("http") else f"https://www.douyin.com/user/{handle}")
        if hint == "youtube":
            return "youtube", f"https://www.youtube.com/@{handle}/videos"
        if hint == "tiktok":
            return "tiktok", f"https://www.tiktok.com/@{handle}"
        if hint == "facebook":
            return "facebook", f"https://www.facebook.com/{handle}/videos"
        return "bilibili", raw

    if _PURE_DIGITS_RE.match(raw):
        return "bilibili", raw
    if raw.startswith("@") and len(raw) > 1:
        return "tiktok", f"https://www.tiktok.com/{raw}"

    raise ValueError(
        "Không nhận diện được nền tảng kênh. Hãy dán link kênh Bilibili, Douyin, YouTube, TikTok hoặc Facebook "
        "(hoặc chọn nền tảng rồi nhập @handle / UID)."
    )


def _format_duration_sec(sec: Any) -> str:
    try:
        total = int(float(sec or 0))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _parse_upload_ts(entry: Dict[str, Any]) -> int:
    ts = entry.get("timestamp") or entry.get("release_timestamp")
    if ts:
        try:
            return int(ts)
        except (TypeError, ValueError):
            pass
    ud = str(entry.get("upload_date") or "").strip()
    if len(ud) == 8 and ud.isdigit():
        try:
            return int(datetime.strptime(ud, "%Y%m%d").timestamp())
        except Exception:
            pass
    return 0


def _parse_view_text(raw: str) -> int:
    """Parse YouTube localized view count text like '3,512,345 views' or '3.5M views' or '120K'."""
    s = (raw or "").strip().upper().replace(",", "").replace(".", ".")
    if not s:
        return 0
    m = re.search(r"(\d+(?:\.\d+)?)\s*([KMB])?", s)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2) or ""
    if unit == "K":
        val *= 1_000
    elif unit == "M":
        val *= 1_000_000
    elif unit == "B":
        val *= 1_000_000_000
    return int(val)


def _normalize_youtube_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.rstrip("/")
    if "/playlist" in path or "list=" in parsed.query:
        return url
    if re.search(r"/(videos|shorts|streams|playlists)$", path, re.IGNORECASE):
        return url
    return f"{parsed.scheme or 'https'}://{parsed.netloc}{path}/videos"


# ---------------------------------------------------------------------------
# Fast YouTube InnerTube Scanner (direct httpx ~1-1.5s/50 videos, yt-dlp fallback)
# ---------------------------------------------------------------------------
def _extract_yt_text(obj: Any) -> str:
    if isinstance(obj, str):
        return obj.strip()
    if isinstance(obj, dict):
        if isinstance(obj.get("simpleText"), str):
            return obj["simpleText"].strip()
        runs = obj.get("runs")
        if isinstance(runs, list):
            return "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict)).strip()
    return ""


def _parse_relative_yt_time(raw: str) -> int:
    """Convert YouTube relative publish text like '2 days ago', '3 weeks ago', '1 year ago' to approximate Unix ts."""
    s = (raw or "").strip().lower()
    if not s:
        return 0
    m = re.search(r"(\d+)\s*(second|minute|hour|day|week|month|year)", s)
    if not m:
        return 0
    n = int(m.group(1))
    unit = m.group(2)
    mult = {
        "second": 1,
        "minute": 60,
        "hour": 3600,
        "day": 86400,
        "week": 7 * 86400,
        "month": 30 * 86400,
        "year": 365 * 86400,
    }.get(unit, 0)
    return max(0, int(time.time()) - n * mult) if mult else 0


def _walk_yt_videos(obj: Any, videos: List[ChannelVideo], seen: set, continuations: List[str]) -> None:
    if isinstance(obj, dict):
        # Standard /videos item: videoRenderer
        vr = obj.get("videoRenderer")
        if isinstance(vr, dict) and vr.get("videoId"):
            vid = str(vr["videoId"]).strip()
            if vid and vid not in seen:
                seen.add(vid)
                title = _extract_yt_text(vr.get("title")) or vid
                views_txt = _extract_yt_text(vr.get("viewCountText")) or _extract_yt_text(vr.get("shortViewCountText"))
                dur_txt = _extract_yt_text(vr.get("lengthText"))
                pub_txt = _extract_yt_text(vr.get("publishedTimeText"))
                videos.append(
                    ChannelVideo(
                        bvid=vid,
                        aid=0,
                        title_zh=title,
                        views=_parse_view_text(views_txt),
                        comments_count=0,
                        created=_parse_relative_yt_time(pub_txt),
                        duration=dur_txt,
                        url=f"https://www.youtube.com/watch?v={vid}",
                    )
                )
            return

        # Shorts item: reelItemRenderer / shortsLockupViewModel
        rr = obj.get("reelItemRenderer")
        if isinstance(rr, dict) and rr.get("videoId"):
            vid = str(rr["videoId"]).strip()
            if vid and vid not in seen:
                seen.add(vid)
                title = _extract_yt_text(rr.get("headline")) or vid
                views_txt = _extract_yt_text(rr.get("viewCountText"))
                videos.append(
                    ChannelVideo(
                        bvid=vid,
                        aid=0,
                        title_zh=title,
                        views=_parse_view_text(views_txt),
                        comments_count=0,
                        created=0,
                        duration="Short",
                        url=f"https://www.youtube.com/shorts/{vid}",
                    )
                )
            return

        sl = obj.get("shortsLockupViewModel")
        if isinstance(sl, dict):
            on_tap = ((sl.get("onTap") or {}).get("innertubeCommand") or {}).get("reelWatchEndpoint") or {}
            vid = str(on_tap.get("videoId") or "").strip()
            if vid and vid not in seen:
                seen.add(vid)
                overlay = sl.get("overlayMetadata") or {}
                title = _extract_yt_text(overlay.get("primaryText")) or vid
                views_txt = _extract_yt_text(overlay.get("secondaryText"))
                videos.append(
                    ChannelVideo(
                        bvid=vid,
                        aid=0,
                        title_zh=title,
                        views=_parse_view_text(views_txt),
                        comments_count=0,
                        created=0,
                        duration="Short",
                        url=f"https://www.youtube.com/shorts/{vid}",
                    )
                )
            return

        # Continuation token for pagination (>30 videos)
        cont = obj.get("continuationItemRenderer")
        if isinstance(cont, dict):
            tok = (
                ((cont.get("continuationEndpoint") or {}).get("continuationCommand") or {}).get("token")
            )
            if isinstance(tok, str) and tok and tok not in continuations:
                continuations.append(tok)
            return

        for v in obj.values():
            _walk_yt_videos(v, videos, seen, continuations)
    elif isinstance(obj, list):
        for item in obj:
            _walk_yt_videos(item, videos, seen, continuations)


def _scan_youtube_innertube(
    url: str,
    limit: int,
    progress_cb: Optional[ProgressCallback] = None,
) -> Optional[ChannelScanResult]:
    """Direct YouTube HTML ytInitialData + InnerTube /browse continuation (2x faster than yt-dlp)."""
    target_url = _normalize_youtube_url(url)
    if "/playlist" in target_url or "list=" in target_url:
        return None  # Let yt-dlp handle playlists cleanly

    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "CONSENT=YES+cb.20210328-17-p0.en+FX+667; SOCS=CAI",
    }
    eff_limit = min(limit, 5000) if limit > 0 else 5000
    max_pages = min(200, max(12, (eff_limit // 25) + 6))
    try:
        with httpx.Client(headers=headers, follow_redirects=True, timeout=25.0) as c:
            r = c.get(target_url)
            if r.status_code != 200:
                return None
            raw_html = r.text

            m_data = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", raw_html, re.S)
            if not m_data:
                return None
            initial = json.loads(m_data.group(1))

            api_key_m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', raw_html)
            client_ver_m = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', raw_html)
            api_key = api_key_m.group(1) if api_key_m else ""
            client_ver = client_ver_m.group(1) if client_ver_m else "2.20250101.00.00"

            meta = (initial.get("metadata") or {}).get("channelMetadataRenderer") or {}
            channel_name = str(meta.get("title") or "").strip()
            channel_id = str(meta.get("externalId") or "").strip()

            videos: List[ChannelVideo] = []
            seen: set = set()
            continuations: List[str] = []
            _walk_yt_videos(initial, videos, seen, continuations)

            if progress_cb and videos:
                progress_cb("scan", min(len(videos), eff_limit), eff_limit if limit > 0 else 0, "kênh YouTube")

            # Paginate via InnerTube /youtubei/v1/browse (supports 1,000 - 5,000 videos cleanly!)
            page_guard = 0
            while len(videos) < eff_limit and continuations and api_key and page_guard < max_pages:
                page_guard += 1
                tok = continuations.pop(0)
                payload = {
                    "context": {
                        "client": {
                            "hl": "en",
                            "gl": "US",
                            "clientName": "WEB",
                            "clientVersion": client_ver,
                        }
                    },
                    "continuation": tok,
                }
                try:
                    pr = c.post(
                        f"https://www.youtube.com/youtubei/v1/browse?key={api_key}",
                        json=payload,
                        headers={"Content-Type": "application/json", "Origin": "https://www.youtube.com"},
                    )
                    if pr.status_code != 200:
                        break
                    before = len(videos)
                    _walk_yt_videos(pr.json(), videos, seen, continuations)
                except Exception:
                    break
                if progress_cb:
                    progress_cb("scan", min(len(videos), eff_limit), eff_limit if limit > 0 else 0, "kênh YouTube")
                if len(videos) == before:
                    break
                if page_guard > 15:
                    time.sleep(0.15)

            if not videos:
                return None

            return ChannelScanResult(
                mid=0,
                channel_name=channel_name or target_url,
                videos=videos[:eff_limit],
                platform="youtube",
                channel_id=channel_id or channel_name[:24],
            )
    except Exception:
        return None


def _scan_ytdlp_channel(
    platform: str,
    url: str,
    settings: Settings,
    progress_cb: Optional[ProgressCallback] = None,
) -> ChannelScanResult:
    target_url = _normalize_youtube_url(url) if platform == "youtube" else url
    max_videos = int(settings.max_videos or 0)
    limit = min(max_videos, 5000) if max_videos > 0 else 3000

    label = "YouTube" if platform == "youtube" else "TikTok"
    if progress_cb:
        progress_cb("scan", 0, limit, f"kênh {label}")

    ydl_opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "playlistend": limit,
        "skip_download": True,
        "ignoreerrors": True,
        "socket_timeout": 20,
    }
    if platform == "youtube" and settings.youtube_cookies_file.exists():
        ydl_opts["cookiefile"] = str(settings.youtube_cookies_file)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(target_url, download=False) or {}

    raw_entries = info.get("entries") or []
    flat_entries: List[Dict[str, Any]] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        if item.get("_type") == "playlist" and item.get("entries"):
            for sub in item.get("entries") or []:
                if isinstance(sub, dict):
                    flat_entries.append(sub)
        else:
            flat_entries.append(item)

    channel_name = str(
        info.get("channel")
        or info.get("uploader")
        or info.get("uploader_id")
        or info.get("title")
        or target_url
    ).strip()
    channel_id = str(
        info.get("channel_id")
        or info.get("uploader_id")
        or info.get("id")
        or ""
    ).strip()

    videos: List[ChannelVideo] = []
    seen_ids = set()
    for e in flat_entries:
        vid = str(e.get("id") or "").strip()
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)

        title = str(e.get("title") or e.get("description") or vid).strip()
        vurl = str(e.get("webpage_url") or e.get("url") or "").strip()
        if platform == "youtube":
            if not vurl.startswith("http"):
                vurl = f"https://www.youtube.com/watch?v={vid}"
        elif platform == "tiktok":
            if not vurl.startswith("http"):
                handle = channel_id.lstrip("@") or "user"
                vurl = f"https://www.tiktok.com/@{handle}/video/{vid}"

        videos.append(
            ChannelVideo(
                bvid=vid,
                aid=0,
                title_zh=title,
                views=int(e.get("view_count") or 0),
                comments_count=int(e.get("comment_count") or e.get("like_count") or 0),
                created=_parse_upload_ts(e),
                duration=_format_duration_sec(e.get("duration")),
                url=vurl,
            )
        )
        if len(videos) >= limit:
            break

    if progress_cb:
        progress_cb("scan", len(videos), len(videos), f"kênh {label}")

    return ChannelScanResult(
        mid=0,
        channel_name=channel_name,
        videos=videos,
        platform=platform,
        channel_id=channel_id or channel_name[:24],
    )


# ---------------------------------------------------------------------------
# Fast Parallel Facebook Scanner (/videos + /reels concurrently)
# ---------------------------------------------------------------------------
def _normalize_facebook_urls(url: str) -> Tuple[str, str, str]:
    """Return (videos_url, reels_url, slug) for concurrent scanning."""
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    host = "www.facebook.com"
    path = parsed.path.rstrip("/")
    query = parsed.query

    if "profile.php" in path and "id=" in query:
        qs = urllib.parse.parse_qs(query)
        pid = (qs.get("id") or [""])[0]
        if pid:
            return (
                f"https://{host}/profile.php?id={pid}&sk=videos",
                f"https://{host}/profile.php?id={pid}&sk=reels_tab",
                pid[:30],
            )

    clean_path = re.sub(r"/(videos|reels)/?$", "", path, flags=re.IGNORECASE)
    slug = clean_path.strip("/").split("/")[0] if clean_path.strip("/") else "fb"
    if clean_path and clean_path != "/":
        return (
            f"https://{host}{clean_path}/videos",
            f"https://{host}{clean_path}/reels/",
            slug[:30],
        )
    return url, "", slug[:30]


def _walk_fb_videos(obj: Any, found: List[Dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        vid = obj.get("id")
        if obj.get("__typename") == "Video" or (
            isinstance(vid, str)
            and vid.isdigit()
            and len(vid) >= 10
            and any(
                k in obj
                for k in (
                    "playable_duration_in_ms",
                    "play_count",
                    "post_play_count",
                    "video_view_count",
                    "savable_title",
                    "canonical_uri_with_fallback",
                    "short_form_video_context",
                )
            )
        ):
            found.append(obj)
        # Reels often store video id inside short_form_video_context.video
        sf = obj.get("short_form_video_context")
        if isinstance(sf, dict) and isinstance(sf.get("video"), dict):
            found.append(sf["video"])
        for v in obj.values():
            _walk_fb_videos(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _walk_fb_videos(item, found)


def _extract_fb_text(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        for k in ("text", "name", "title"):
            if isinstance(val.get(k), str) and val[k].strip():
                return val[k].strip()
    return ""


def _extract_fb_comments(node: Dict[str, Any]) -> int:
    fb = node.get("feedback")
    if not isinstance(fb, dict):
        return 0
    for path in (
        ("comment_rendering_instance", "comments", "total_count"),
        ("total_comment_count",),
        ("comments", "total_count"),
        ("reactors", "count"),
        ("reaction_count", "count"),
    ):
        cur: Any = fb
        for key in path:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                cur = None
                break
        if isinstance(cur, (int, float)) and cur > 0:
            return int(cur)
    return 0


def _fetch_fb_page_html(target_url: str) -> str:
    if not target_url:
        return ""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
    }
    try:
        with httpx.Client(headers=headers, follow_redirects=True, timeout=18.0) as c:
            r = c.get(target_url)
            return r.text if r.status_code == 200 else ""
    except Exception:
        return ""


def _scan_facebook_channel(
    url: str,
    settings: Settings,
    progress_cb: Optional[ProgressCallback] = None,
) -> ChannelScanResult:
    max_videos = int(settings.max_videos or 0)
    limit = max_videos if max_videos > 0 else 100
    videos_url, reels_url, slug = _normalize_facebook_urls(url)

    if progress_cb:
        progress_cb("scan", 0, limit, "Facebook (/videos + /reels)")

    # Fetch /videos and /reels concurrently in ~1.2s total
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_vid = pool.submit(_fetch_fb_page_html, videos_url)
        f_reel = pool.submit(_fetch_fb_page_html, reels_url)
        html_videos = f_vid.result()
        html_reels = f_reel.result()

    if not html_videos and not html_reels:
        raise RuntimeError("Không tải được trang Facebook (có thể yêu cầu đăng nhập hoặc link không hợp lệ).")

    found: List[Dict[str, Any]] = []
    for raw_html in (html_videos, html_reels):
        if not raw_html:
            continue
        scripts = re.findall(r'<script[^>]+type="application/json"[^>]*>(.*?)</script>', raw_html, re.S)
        for s in scripts:
            if (
                "playable_duration_in_ms" in s
                or "savable_title" in s
                or '"__typename":"Video"' in s
                or "short_form_video_context" in s
            ):
                try:
                    _walk_fb_videos(json.loads(s), found)
                except Exception:
                    continue

    by_id: Dict[str, Dict[str, Any]] = {}
    for node in found:
        vid = str(node.get("id") or "").strip()
        if not vid or not vid.isdigit():
            continue
        merged = by_id.setdefault(vid, {})
        for k, v in node.items():
            if v is not None and (k not in merged or not merged[k]):
                merged[k] = v

    page_name = ""
    for node in by_id.values():
        owner = node.get("owner")
        if isinstance(owner, dict) and owner.get("name"):
            page_name = str(owner["name"]).strip()
            break
    if not page_name:
        for raw_html in (html_videos, html_reels):
            tm = re.search(r"<title>(.*?)</title>", raw_html, re.S | re.I)
            if tm:
                page_name = html.unescape(tm.group(1)).split("|")[0].strip()
                break
    page_name = page_name or slug or "Facebook_Page"

    videos: List[ChannelVideo] = []
    for vid, node in by_id.items():
        title = (
            _extract_fb_text(node.get("savable_title"))
            or _extract_fb_text(node.get("title"))
            or _extract_fb_text(node.get("name"))
            or _extract_fb_text((node.get("creation_story") or {}).get("message") if isinstance(node.get("creation_story"), dict) else None)
            or f"Video Facebook {vid}"
        )
        title = re.sub(r"\s+", " ", title).strip()
        views = int(node.get("play_count") or node.get("post_play_count") or node.get("video_view_count") or 0)
        comments = _extract_fb_comments(node)
        dur_ms = int(node.get("playable_duration_in_ms") or 0)
        dur_str = _format_duration_sec(dur_ms / 1000.0) if dur_ms > 0 else ""
        pub_ts = int(node.get("publish_time") or 0)
        vurl = str(node.get("canonical_uri_with_fallback") or node.get("permalink_url") or f"https://www.facebook.com/watch/?v={vid}")
        if not vurl.startswith("http"):
            vurl = f"https://www.facebook.com/watch/?v={vid}"

        videos.append(
            ChannelVideo(
                bvid=vid,
                aid=0,
                title_zh=title,
                views=views,
                comments_count=comments,
                created=pub_ts,
                duration=dur_str,
                url=vurl,
            )
        )
        if len(videos) >= limit:
            break

    if not videos:
        raise RuntimeError(
            "Không quét được danh sách video công khai từ trang Facebook này "
            "(trang có thể yêu cầu đăng nhập hoặc chưa có video công khai)."
        )

    if progress_cb:
        progress_cb("scan", len(videos), len(videos), "Facebook")

    return ChannelScanResult(
        mid=0,
        channel_name=page_name,
        videos=videos,
        platform="facebook",
        channel_id=slug,
    )


# ---------------------------------------------------------------------------
# Douyin Channel Scanner via Apify (Strictly channel metadata ONLY — 0 video downloads!)
# ---------------------------------------------------------------------------
def _resolve_douyin_profile_url(raw_url: str) -> Tuple[str, str]:
    """Resolve v.douyin.com / iesdouyin share user links into canonical https://www.douyin.com/user/<sec_uid>."""
    u = (raw_url or "").strip()
    sec_m = re.search(r"(?:douyin\.com/user/|sec_uid=)(MS4wLjAB[0-9A-Za-z_-]+)", u)
    if sec_m:
        sec_uid = sec_m.group(1)
        return f"https://www.douyin.com/user/{sec_uid}", sec_uid

    if "v.douyin.com" in u.lower() or "iesdouyin.com" in u.lower():
        try:
            with httpx.Client(
                headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"},
                follow_redirects=True,
                timeout=15.0,
            ) as c:
                r = c.get(u)
                final_u = str(r.url)
                sec_m2 = re.search(r"(?:douyin\.com/user/|sec_uid=)(MS4wLjAB[0-9A-Za-z_-]+)", final_u)
                if sec_m2:
                    sec_uid = sec_m2.group(1)
                    return f"https://www.douyin.com/user/{sec_uid}", sec_uid
                # If user accidentally pasted a single Douyin video link, grab the creator's sec_uid from the video page!
                sec_m3 = re.search(r'"sec_uid":"(MS4wLjAB[0-9A-Za-z_-]+)"', r.text)
                if sec_m3:
                    sec_uid = sec_m3.group(1)
                    return f"https://www.douyin.com/user/{sec_uid}", sec_uid
                return final_u, ""
        except Exception:
            pass
    return u, ""


def _parse_apify_douyin_items(items: List[Dict[str, Any]], fallback_sec_uid: str, limit: int) -> ChannelScanResult:
    channel_name = ""
    sec_uid = fallback_sec_uid
    videos: List[ChannelVideo] = []
    seen_ids = set()

    for it in items:
        if not isinstance(it, dict):
            continue
        item_type = str(it.get("type") or "").lower()
        if item_type == "user":
            if it.get("nickname") and not channel_name:
                channel_name = str(it["nickname"]).strip()
            if it.get("secUid") and not sec_uid:
                sec_uid = str(it["secUid"]).strip()
            continue

        vid = str(it.get("awemeId") or it.get("aweme_id") or it.get("id") or "").strip()
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)

        if not channel_name:
            author_meta = it.get("authorMeta") if isinstance(it.get("authorMeta"), dict) else {}
            author_obj = it.get("author") if isinstance(it.get("author"), dict) else {}
            channel_name = str(
                it.get("authorName")
                or author_meta.get("name")
                or author_obj.get("nickname")
                or ""
            ).strip()
        if not sec_uid:
            author_meta = it.get("authorMeta") if isinstance(it.get("authorMeta"), dict) else {}
            sec_uid = str(it.get("authorSecUid") or author_meta.get("secUid") or "").strip()

        title = str(it.get("title") or it.get("description") or it.get("desc") or it.get("text") or vid).strip()
        title = re.sub(r"\s+", " ", title).strip()

        stats = it.get("statistics") if isinstance(it.get("statistics"), dict) else {}
        plays_or_likes = int(
            it.get("plays")
            or stats.get("playCount")
            or stats.get("play_count")
            or it.get("likes")
            or stats.get("diggCount")
            or stats.get("digg_count")
            or 0
        )
        comments = int(
            it.get("comments")
            or stats.get("commentCount")
            or stats.get("comment_count")
            or 0
        )

        raw_dur = it.get("duration") or (it.get("videoMeta") or {}).get("duration") or 0
        try:
            dur_val = float(raw_dur or 0)
            dur_sec = dur_val / 1000.0 if dur_val > 10000 else dur_val
        except (TypeError, ValueError):
            dur_sec = 0.0

        created_ts = int(it.get("createTimestamp") or it.get("create_time") or 0)
        if not created_ts and isinstance(it.get("createTime"), (int, float)):
            created_ts = int(it["createTime"])
        elif not created_ts and isinstance(it.get("createTime"), str):
            try:
                created_ts = int(datetime.fromisoformat(it["createTime"].replace("Z", "+00:00")).timestamp())
            except Exception:
                created_ts = 0

        vurl = str(it.get("url") or "").strip()
        if not vurl.startswith("http"):
            vurl = f"https://www.douyin.com/video/{vid}"

        videos.append(
            ChannelVideo(
                bvid=vid,
                aid=0,
                title_zh=title,
                views=plays_or_likes,
                comments_count=comments,
                created=created_ts,
                duration=_format_duration_sec(dur_sec),
                url=vurl,
            )
        )
        if len(videos) >= limit:
            break

    return ChannelScanResult(
        mid=0,
        channel_name=channel_name or sec_uid or "Douyin",
        videos=videos,
        platform="douyin",
        channel_id=sec_uid or channel_name[:32],
    )


def _scan_douyin_apify(
    raw_url: str,
    settings: Settings,
    progress_cb: Optional[ProgressCallback] = None,
) -> ChannelScanResult:
    token = (settings.apify_token or "").strip()
    if not token:
        raise RuntimeError("Chưa cấu hình APIFY_TOKEN trên máy chủ để quét kênh Douyin.")

    max_videos = int(settings.max_videos or 0)
    # 0 = full scan capped at 3000 (protects against runaway Apify billing while supporting >1000 videos)
    limit = min(max_videos, 3000) if max_videos > 0 else 1000

    if progress_cb:
        progress_cb("scan", 0, limit, "kênh Douyin (Apify)")

    profile_url, sec_uid = _resolve_douyin_profile_url(raw_url)
    last_err = ""

    # Primary Actor: memo23~douyin-scraper ($0.003/video, strictly metadata only — ZERO video downloads!)
    attempts = [
        (
            "memo23~douyin-scraper",
            {
                "startUrls": [{"url": profile_url}],
                "includeUserPosts": True,
                "maxUserPosts": limit,
                "maxItems": limit + 1,
                "includeComments": False,
                "downloadVideos": False,
                "downloadCovers": False,
                "downloadSlideshowImages": False,
                "includePlayCounts": False,
                "includeDanmaku": False,
                "includeRelatedVideos": False,
            },
        ),
        (
            "natanielsantos~douyin-scraper",
            {
                "profileUrls": [profile_url],
                "maxItemsPerUrl": limit,
                "scrapePlayCount": False,
                "scrapeAdditionalUserInfo": False,
                "shouldDownloadVideos": False,
                "shouldDownloadCovers": False,
            },
        ),
    ]

    # Use Async Run + Polling so >500-3000 video channels never hit the 120s sync HTTP timeout!
    actor_timeout = min(600, max(180, int(limit * 0.45)))
    memory_mb = 512 if limit > 300 else 256

    with httpx.Client(timeout=35.0) as client:
        for actor_id, payload in attempts:
            try:
                start_r = client.post(
                    f"https://api.apify.com/v2/acts/{actor_id}/runs",
                    params={"token": token, "timeout": actor_timeout, "memory": memory_mb},
                    json=payload,
                )
                if start_r.status_code not in (200, 201):
                    last_err = f"{actor_id} HTTP {start_r.status_code}: {start_r.text[:160]}"
                    continue

                run_data = (start_r.json().get("data") or {})
                run_id = str(run_data.get("id") or "")
                dataset_id = str(run_data.get("defaultDatasetId") or "")
                if not run_id or not dataset_id:
                    last_err = f"{actor_id} không trả về run_id/dataset_id"
                    continue

                deadline = time.time() + actor_timeout + 30
                status = str(run_data.get("status") or "RUNNING")
                while status in ("READY", "RUNNING") and time.time() < deadline:
                    time.sleep(3.0)
                    sr = client.get(f"https://api.apify.com/v2/actor-runs/{run_id}", params={"token": token})
                    if sr.status_code == 200:
                        status = str((sr.json().get("data") or {}).get("status") or status)
                    if progress_cb:
                        try:
                            dr = client.get(f"https://api.apify.com/v2/datasets/{dataset_id}", params={"token": token})
                            if dr.status_code == 200:
                                cnt = int((dr.json().get("data") or {}).get("itemCount") or 0)
                                progress_cb("scan", min(cnt, limit), limit, "kênh Douyin (Apify)")
                        except Exception:
                            pass

                # Even if TIMED-OUT or ABORTED, still fetch whatever partial items were scraped!
                items_r = client.get(
                    f"https://api.apify.com/v2/datasets/{dataset_id}/items",
                    params={"token": token, "clean": "true", "limit": limit + 10},
                    timeout=60.0,
                )
                if items_r.status_code not in (200, 201):
                    last_err = f"{actor_id} dataset HTTP {items_r.status_code} (status={status})"
                    continue

                items = items_r.json()
                if not isinstance(items, list) or not items:
                    last_err = f"{actor_id} trả về danh sách trống (status={status})"
                    continue

                res = _parse_apify_douyin_items(items, sec_uid, limit)
                if res.videos:
                    if progress_cb:
                        progress_cb("scan", len(res.videos), len(res.videos), "kênh Douyin")
                    return res
                last_err = f"{actor_id} không trích xuất được video nào"
            except Exception as exc:
                last_err = f"{actor_id}: {exc}"
                continue

    raise RuntimeError(f"Không quét được kênh Douyin qua Apify ({last_err}).")


def scan_any_channel(
    channel_input: str,
    settings: Settings,
    platform_hint: str = "auto",
    progress_cb: Optional[ProgressCallback] = None,
    use_cache: bool = True,
) -> ChannelScanResult:
    """Unified ultra-fast channel scanner (Bilibili, Douyin via Apify Async, YouTube InnerTube/yt-dlp, TikTok, Facebook)."""
    platform, normalized = detect_channel_platform(channel_input, platform_hint=platform_hint)
    limit = int(settings.max_videos or 0)

    if use_cache:
        cached = _get_cached_scan(platform, normalized, limit)
        if cached is not None:
            if progress_cb:
                progress_cb("scan", len(cached.videos), len(cached.videos), f"{platform} (cache)")
            return cached

    if platform == "bilibili":
        res = scan_bilibili_channel(normalized, settings, progress_cb=progress_cb)
        res.platform = "bilibili"
        res.channel_id = str(res.mid)
    elif platform == "douyin":
        res = _scan_douyin_apify(normalized, settings, progress_cb=progress_cb)
    elif platform == "youtube":
        eff_limit = min(limit, 5000) if limit > 0 else 5000
        res = _scan_youtube_innertube(normalized, eff_limit, progress_cb=progress_cb)
        if res is None:
            res = _scan_ytdlp_channel("youtube", normalized, settings, progress_cb=progress_cb)
    elif platform == "tiktok":
        res = _scan_ytdlp_channel("tiktok", normalized, settings, progress_cb=progress_cb)
    elif platform == "facebook":
        res = _scan_facebook_channel(normalized, settings, progress_cb=progress_cb)
    else:
        raise ValueError(f"Nền tảng chưa hỗ trợ: {platform}")

    if res.videos:
        _set_cached_scan(platform, normalized, limit, res)
    return res
