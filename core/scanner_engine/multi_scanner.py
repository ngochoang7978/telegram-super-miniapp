"""Multi-platform channel video scanner: Bilibili, YouTube, TikTok, and Facebook."""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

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


def _extract_first_url(raw: str) -> str:
    m = _URL_RE.search(raw or "")
    return m.group(0).rstrip(".,);】」") if m else (raw or "").strip()


def detect_channel_platform(raw_input: str, platform_hint: str = "auto") -> Tuple[str, str]:
    """Detect target platform ('bilibili'|'youtube'|'tiktok'|'facebook') and normalized URL/input."""
    hint = (platform_hint or "auto").strip().lower()
    raw = (raw_input or "").strip()
    url = _extract_first_url(raw)
    low = url.lower()

    # Explicit domain detection always wins when a URL is provided
    if "bilibili.com" in low or "b23.tv" in low:
        return "bilibili", url
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube", url
    if "tiktok.com" in low:
        return "tiktok", url
    if "facebook.com" in low or "fb.com" in low or "fb.watch" in low:
        return "facebook", url

    # Non-URL shorthand inputs guided by hint or pattern
    if hint in ("youtube", "tiktok", "facebook", "bilibili"):
        handle = raw.strip().lstrip("@")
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
        "Không nhận diện được nền tảng kênh. Hãy dán link kênh Bilibili, YouTube, TikTok hoặc Facebook "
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


def _normalize_youtube_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.rstrip("/")
    # Keep playlists or explicit tabs (/videos, /shorts, /streams) intact
    if "/playlist" in path or "list=" in parsed.query:
        return url
    if re.search(r"/(videos|shorts|streams|playlists)$", path, re.IGNORECASE):
        return url
    # Default bare channel URL to /videos tab so yt-dlp returns flat video entries cleanly
    return f"{parsed.scheme or 'https'}://{parsed.netloc}{path}/videos"


def _scan_ytdlp_channel(
    platform: str,
    url: str,
    settings: Settings,
    progress_cb: Optional[ProgressCallback] = None,
) -> ChannelScanResult:
    target_url = _normalize_youtube_url(url) if platform == "youtube" else url
    max_videos = int(settings.max_videos or 0)
    limit = max_videos if max_videos > 0 else 150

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
    # Flatten 1 nested level (e.g. YouTube channel returning Videos/Shorts sub-tabs)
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


def _normalize_facebook_videos_url(url: str) -> str:
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    host = "www.facebook.com"
    path = parsed.path.rstrip("/")
    query = parsed.query
    if path.endswith("/videos") or path.endswith("/reels"):
        return f"https://{host}{path}" + (f"?{query}" if query else "")
    if "profile.php" in path and "id=" in query:
        qs = urllib.parse.parse_qs(query)
        pid = (qs.get("id") or [""])[0]
        if pid:
            return f"https://{host}/profile.php?id={pid}&sk=videos"
    if path and path != "/":
        return f"https://{host}{path}/videos"
    return url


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
                )
            )
        ):
            found.append(obj)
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


def _scan_facebook_channel(
    url: str,
    settings: Settings,
    progress_cb: Optional[ProgressCallback] = None,
) -> ChannelScanResult:
    max_videos = int(settings.max_videos or 0)
    limit = max_videos if max_videos > 0 else 100
    target_url = _normalize_facebook_videos_url(url)

    if progress_cb:
        progress_cb("scan", 0, limit, "trang Facebook")

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
    }

    with httpx.Client(headers=headers, follow_redirects=True, timeout=20.0) as c:
        resp = c.get(target_url)
        if resp.status_code != 200:
            raise RuntimeError(f"Không tải được trang Facebook (HTTP {resp.status_code}).")
        raw_html = resp.text

    scripts = re.findall(r'<script[^>]+type="application/json"[^>]*>(.*?)</script>', raw_html, re.S)
    found: List[Dict[str, Any]] = []
    for s in scripts:
        if "playable_duration_in_ms" in s or "savable_title" in s or '"__typename":"Video"' in s:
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

    # Fallback: extract page name from owner or <title>
    page_name = ""
    for node in by_id.values():
        owner = node.get("owner")
        if isinstance(owner, dict) and owner.get("name"):
            page_name = str(owner["name"]).strip()
            break
    if not page_name:
        tm = re.search(r"<title>(.*?)</title>", raw_html, re.S | re.I)
        if tm:
            page_name = html.unescape(tm.group(1)).split("|")[0].strip()
    if not page_name:
        parsed = urllib.parse.urlparse(target_url)
        page_name = parsed.path.strip("/").split("/")[0] or "Facebook_Page"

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
            "(trang có thể yêu cầu đăng nhập hoặc chưa có tab Video công khai)."
        )

    if progress_cb:
        progress_cb("scan", len(videos), len(videos), "trang Facebook")

    slug = urllib.parse.urlparse(target_url).path.strip("/").split("/")[0] or "fb"
    return ChannelScanResult(
        mid=0,
        channel_name=page_name,
        videos=videos,
        platform="facebook",
        channel_id=slug[:30],
    )


def scan_any_channel(
    channel_input: str,
    settings: Settings,
    platform_hint: str = "auto",
    progress_cb: Optional[ProgressCallback] = None,
) -> ChannelScanResult:
    """Unified channel scanner routing automatically to Bilibili, YouTube, TikTok, or Facebook."""
    platform, normalized = detect_channel_platform(channel_input, platform_hint=platform_hint)
    if platform == "bilibili":
        res = scan_bilibili_channel(normalized, settings, progress_cb=progress_cb)
        res.platform = "bilibili"
        res.channel_id = str(res.mid)
        return res
    if platform in ("youtube", "tiktok"):
        return _scan_ytdlp_channel(platform, normalized, settings, progress_cb=progress_cb)
    if platform == "facebook":
        return _scan_facebook_channel(normalized, settings, progress_cb=progress_cb)
    raise ValueError(f"Nền tảng chưa hỗ trợ: {platform}")
