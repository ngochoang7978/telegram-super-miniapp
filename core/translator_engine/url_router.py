"""Unified URL router for Bilibili, Douyin, YouTube, TikTok, and Facebook links/share text."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import httpx

from .bili_url_parser import B23_RE, BVID_RE, resolve_bilibili_input


URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff\"'<>]+")
YT_ID_RE = re.compile(r"^[0-9A-Za-z_-]{11}$")
TIKTOK_ID_RE = re.compile(r"/(?:video|photo)/(\d+)")
DOUYIN_ID_RE = re.compile(r"(?:douyin\.com/(?:video|note)/|iesdouyin\.com/share/(?:video|note)/|[?&]modal_id=)(\d{10,25})", re.IGNORECASE)
FB_ID_RE = re.compile(r"(?:/reel/|/videos/|/watch/?\?v=|story_fbid=)(\d+)")


@dataclass(frozen=True)
class RoutedVideoInput:
    platform: str       # "bilibili" | "douyin" | "youtube" | "tiktok" | "facebook"
    raw_input: str
    resolved_url: str
    video_id: str       # platform-local ID (BV..., numeric Douyin/TT/FB ID, 11-char YT ID, or hash)
    cache_key: str      # unique folder/cache key across all platforms


def route_video_input(raw_text: str) -> RoutedVideoInput:
    """Detect platform and normalize URL/ID from any direct link or mobile share snippet."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Nội dung tin nhắn trống.")

    text = raw_text.strip()

    # 1. Bilibili direct BV or b23.tv / bilibili.com
    if BVID_RE.search(text) or B23_RE.search(text) or "bilibili.com" in text.lower():
        parsed = resolve_bilibili_input(text)
        return RoutedVideoInput(
            platform="bilibili",
            raw_input=text,
            resolved_url=parsed.resolved_url,
            video_id=parsed.video_id,
            cache_key=parsed.video_id,
        )

    url_match = URL_RE.search(text)
    if not url_match:
        raise ValueError("Không tìm thấy đường link hợp lệ (hỗ trợ Bilibili, Douyin, YouTube, TikTok, Facebook).")

    url = url_match.group(0).rstrip(".,);!】》」")
    host = (urlparse(url).netloc or "").lower()

    # 2. Douyin (douyin.com, v.douyin.com, iesdouyin.com)
    if any(d in host for d in ("douyin.com", "iesdouyin.com")):
        m = DOUYIN_ID_RE.search(url)
        resolved = url
        if not m:
            resolved = _follow_redirect(url)
            m = DOUYIN_ID_RE.search(resolved)
        if not m:
            raise ValueError(
                f"Không tách được mã video Douyin từ link: {resolved}. "
                "Hãy gửi link video Douyin (dạng v.douyin.com/... hoặc douyin.com/video/...)."
            )
        dy_id = m.group(1)
        return RoutedVideoInput(
            platform="douyin",
            raw_input=text,
            resolved_url=f"https://www.douyin.com/video/{dy_id}",
            video_id=dy_id,
            cache_key=f"dy_{dy_id}",
        )

    # 2. YouTube
    if any(d in host for d in ("youtube.com", "youtu.be", "youtube-nocookie.com")):
        yt_id = _extract_youtube_id(url)
        if not yt_id:
            resolved = _follow_redirect(url)
            yt_id = _extract_youtube_id(resolved)
            url = resolved
        if not yt_id:
            raise ValueError(f"Không tách được mã video YouTube từ link: {url}")
        return RoutedVideoInput(
            platform="youtube",
            raw_input=text,
            resolved_url=f"https://www.youtube.com/watch?v={yt_id}",
            video_id=yt_id,
            cache_key=f"yt_{yt_id}",
        )

    # 3. TikTok
    if "tiktok.com" in host:
        resolved = _follow_redirect(url) if any(h in host for h in ("vt.tiktok.com", "vm.tiktok.com")) else url
        m = TIKTOK_ID_RE.search(resolved)
        tt_id = m.group(1) if m else _short_hash(resolved)
        return RoutedVideoInput(
            platform="tiktok",
            raw_input=text,
            resolved_url=resolved,
            video_id=tt_id,
            cache_key=f"tt_{tt_id}",
        )

    # 4. Facebook
    if any(d in host for d in ("facebook.com", "fb.watch", "fb.com")):
        resolved = _follow_redirect(url) if ("fb.watch" in host or "/share/" in url) else url
        m = FB_ID_RE.search(resolved)
        fb_id = m.group(1) if m else _short_hash(resolved)
        return RoutedVideoInput(
            platform="facebook",
            raw_input=text,
            resolved_url=resolved,
            video_id=fb_id,
            cache_key=f"fb_{fb_id}",
        )

    # 5. Fallback: maybe a redirected bilibili short link
    resolved = _follow_redirect(url)
    if "bilibili.com" in resolved.lower() or BVID_RE.search(resolved):
        parsed = resolve_bilibili_input(resolved)
        return RoutedVideoInput(
            platform="bilibili",
            raw_input=text,
            resolved_url=parsed.resolved_url,
            video_id=parsed.video_id,
            cache_key=parsed.video_id,
        )

    raise ValueError(f"Nền tảng chưa hỗ trợ ({host}). Hiện hỗ trợ: Bilibili, Douyin, YouTube, TikTok, Facebook.")


def _extract_youtube_id(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    path = parsed.path or ""

    if "youtu.be" in host:
        cand = path.lstrip("/").split("/")[0]
        if YT_ID_RE.match(cand):
            return cand

    qs = parse_qs(parsed.query)
    if "v" in qs and qs["v"] and YT_ID_RE.match(qs["v"][0]):
        return qs["v"][0]

    for prefix in ("/shorts/", "/embed/", "/live/", "/v/"):
        if prefix in path:
            cand = path.split(prefix, 1)[1].split("/")[0]
            if YT_ID_RE.match(cand):
                return cand
    return ""


def _follow_redirect(url: str) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    try:
        with httpx.Client(follow_redirects=True, timeout=15.0, headers=headers) as client:
            resp = client.get(url)
            return str(resp.url)
    except Exception:
        return url


def _short_hash(text: str) -> str:
    # Strip volatile tracking query parameters before hashing fallback URLs (e.g. Facebook /share/ links)
    try:
        parsed = urlparse(text)
        clean = f"{(parsed.netloc or '').lower()}{(parsed.path or '').rstrip('/')}"
        if clean:
            return hashlib.sha1(clean.encode("utf-8")).hexdigest()[:12]
    except Exception:
        pass
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
