"""Parse Bilibili video links and mobile share text snippets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import httpx


BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
AVID_RE = re.compile(r"(?:^|[/=])(av\d+)", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff\"'<>]+")
B23_RE = re.compile(r"https?://(?:b23\.tv|bili2233\.cn)/[0-9A-Za-z]+", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedBilibiliInput:
    raw_input: str
    resolved_url: str
    video_id: str  # BV... or av...


def resolve_bilibili_input(raw_text: str) -> ParsedBilibiliInput:
    """Extract and resolve a Bilibili video URL and ID from a link or share snippet."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Input text is empty.")

    text = raw_text.strip()

    # 1. Direct BV id check anywhere in the text
    bv_match = BVID_RE.search(text)
    if bv_match:
        bvid = bv_match.group(1)
        return ParsedBilibiliInput(
            raw_input=text,
            resolved_url=f"https://www.bilibili.com/video/{bvid}/",
            video_id=bvid,
        )

    # 2. Short link check (b23.tv / bili2233.cn)
    b23_match = B23_RE.search(text)
    if b23_match:
        short_url = b23_match.group(0)
        resolved = _follow_redirect(short_url)
        bv_after = BVID_RE.search(resolved)
        if bv_after:
            bvid = bv_after.group(1)
            return ParsedBilibiliInput(
                raw_input=text,
                resolved_url=f"https://www.bilibili.com/video/{bvid}/",
                video_id=bvid,
            )
        av_after = AVID_RE.search(resolved)
        if av_after:
            avid = av_after.group(1).lower()
            return ParsedBilibiliInput(
                raw_input=text,
                resolved_url=f"https://www.bilibili.com/video/{avid}/",
                video_id=avid,
            )
        return ParsedBilibiliInput(raw_input=text, resolved_url=resolved, video_id=_extract_slug(resolved))

    # 3. Direct av id check
    av_match = AVID_RE.search(text)
    if av_match:
        avid = av_match.group(1).lower()
        return ParsedBilibiliInput(
            raw_input=text,
            resolved_url=f"https://www.bilibili.com/video/{avid}/",
            video_id=avid,
        )

    # 4. Generic URL check
    url_match = URL_RE.search(text)
    if url_match:
        url = url_match.group(0)
        resolved = _follow_redirect(url)
        bv_after = BVID_RE.search(resolved)
        if bv_after:
            bvid = bv_after.group(1)
            return ParsedBilibiliInput(
                raw_input=text,
                resolved_url=f"https://www.bilibili.com/video/{bvid}/",
                video_id=bvid,
            )
        return ParsedBilibiliInput(raw_input=text, resolved_url=resolved, video_id=_extract_slug(resolved))

    raise ValueError(f"Could not find a valid Bilibili link or BV/av ID in: {text!r}")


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


def _extract_slug(url: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_-]", "_", url.split("?")[0].rstrip("/").split("/")[-1])
    return cleaned or "bilibili_video"


def extract_video_id_quick(text: str) -> Optional[str]:
    """Quickly extract BV/av ID without network calls if present."""
    bv = BVID_RE.search(text or "")
    if bv:
        return bv.group(1)
    av = AVID_RE.search(text or "")
    if av:
        return av.group(1).lower()
    return None
