"""Cloud-safe YouTube/TikTok/Facebook collector (native subtitles first -> tiny audio fallback + optional youtube_cookies.txt)."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from youtube_transcript_api import YouTubeTranscriptApi
from yt_dlp import YoutubeDL

from ..config import Settings, get_settings


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

VIET_DIACRITICS_RE = re.compile(
    r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)


@dataclass
class SocialVideoData:
    platform: str
    video_id: str
    url: str
    title: str = ""
    author: str = ""
    channel_id: str = ""
    channel_url: str = ""
    duration_sec: int = 0
    pubdate_str: str = "Không rõ"
    description: str = ""
    views: int = 0
    likes: int = 0
    total_comments: int = 0
    subtitle_lang: str = ""
    is_vietnamese: bool = False
    subtitles: List[Dict[str, Any]] = field(default_factory=list)
    audio_path: Optional[str] = None
    use_gemini_native_url: bool = False


def is_vietnamese_text(sample: str) -> bool:
    clean = re.sub(r"\s+", "", sample or "")
    if len(clean) < 20:
        return False
    return (len(VIET_DIACRITICS_RE.findall(clean)) / len(clean)) >= 0.06


def _fetch_youtube_oembed(video_id: str) -> Dict[str, str]:
    """Fetch YouTube title, channel name, and channel URL via public oEmbed (0 cookies, 0 IP blocks, ~0.2s)."""
    canonical = f"https://www.youtube.com/watch?v={video_id}"
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=10.0) as c:
            r = c.get("https://www.youtube.com/oembed", params={"url": canonical, "format": "json"})
            if r.status_code == 200:
                j = r.json()
                return {
                    "title": str(j.get("title") or "").strip(),
                    "author": str(j.get("author_name") or "").strip(),
                    "channel_url": str(j.get("author_url") or "").strip(),
                }
    except Exception:
        pass
    return {}


def collect_social_video(
    platform: str,
    url: str,
    video_id: str,
    work_dir: Path,
    settings: Optional[Settings] = None,
) -> SocialVideoData:
    work_dir.mkdir(parents=True, exist_ok=True)
    cfg = settings or get_settings()
    pretty = {"youtube": "YouTube", "tiktok": "TikTok", "facebook": "Facebook"}.get(platform, platform)
    canonical_url = f"https://www.youtube.com/watch?v={video_id}" if platform == "youtube" else url
    data = SocialVideoData(platform=pretty, video_id=video_id, url=canonical_url)

    cookie_file = str(cfg.youtube_cookies_file) if (platform == "youtube" and cfg.youtube_cookies_file.exists()) else None

    # Fast cookie-free path for YouTube: oEmbed metadata + fast caption attempt first!
    if platform == "youtube":
        oe = _fetch_youtube_oembed(video_id)
        if oe.get("title"):
            data.title = oe["title"]
        if oe.get("author"):
            data.author = oe["author"]
        if oe.get("channel_url"):
            data.channel_url = oe["channel_url"]
            handle_m = re.search(r"youtube\.com/(@[^/?#]+|channel/[^/?#]+)", oe["channel_url"])
            if handle_m:
                data.channel_id = handle_m.group(1).replace("channel/", "")

        lan, cues = _fetch_youtube_transcript_fast(video_id)
        if len(cues) >= 2:
            if not data.title:
                data.title = video_id
            data.subtitle_lang = lan
            data.subtitles = cues
            data.is_vietnamese = lan.lower().startswith("vi") or is_vietnamese_text(" ".join(c["text"] for c in cues[:30]))
            return data

    info: Dict[str, Any] = {}
    if platform != "youtube" or cookie_file:
        try:
            ydl_opts: Dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
                "http_headers": {"User-Agent": USER_AGENT},
            }
            if cookie_file:
                ydl_opts["cookiefile"] = cookie_file
            with YoutubeDL(ydl_opts) as ydl:
                extracted = ydl.extract_info(canonical_url, download=False)
                if isinstance(extracted, dict):
                    info = extracted
        except Exception as exc:
            print(f"      -> Cảnh báo metadata yt-dlp ({exc})")

    if info:
        data.title = str(info.get("title") or info.get("fulltitle") or data.title or video_id).strip()
        data.author = str(info.get("uploader") or info.get("channel") or info.get("creator") or data.author or "").strip()
        data.channel_id = str(info.get("channel_id") or info.get("uploader_id") or data.channel_id or "").strip()
        ch_url = str(info.get("channel_url") or info.get("uploader_url") or data.channel_url or "").strip()
        if not ch_url and data.channel_id:
            if platform == "youtube":
                ch_url = (
                    f"https://www.youtube.com/{data.channel_id}"
                    if data.channel_id.startswith("@")
                    else f"https://www.youtube.com/channel/{data.channel_id}"
                )
            elif platform == "tiktok":
                ch_url = f"https://www.tiktok.com/@{data.channel_id.lstrip('@')}"
        data.channel_url = ch_url
        data.duration_sec = int(info.get("duration") or 0)
        data.description = str(info.get("description") or "").strip()
        data.views = int(info.get("view_count") or 0)
        data.likes = int(info.get("like_count") or 0)
        data.total_comments = int(info.get("comment_count") or 0)
        up = str(info.get("upload_date") or "").strip()
        if len(up) == 8 and up.isdigit():
            data.pubdate_str = f"{up[:4]}-{up[4:6]}-{up[6:8]}"
    elif not data.title:
        data.title = video_id

    if info:
        lan, cues = _fetch_subtitles_from_ytdlp_info(info)
        if len(cues) >= 2:
            data.subtitle_lang = lan
            data.subtitles = cues
            data.is_vietnamese = lan.lower().startswith("vi") or is_vietnamese_text(" ".join(c["text"] for c in cues[:30]))
            return data

    # For YouTube on Cloud (no cookies or yt-dlp bot-blocked): use Gemini Native YouTube URL directly (0 cookies, 0 downloads!)
    if platform == "youtube":
        if cookie_file:
            try:
                audio_file = _download_tiny_audio_only(canonical_url, video_id, work_dir, cookie_file=cookie_file)
                data.audio_path = str(audio_file)
                return data
            except Exception as exc:
                print(f"      -> Cảnh báo tải audio YouTube với cookie ({exc}) -> chuyển sang Gemini YouTube Trực Tiếp!")
        print("      -> [YouTube 0-Cookie Mode] Chuyển trực tiếp sang Gemini đọc link YouTube (không cần cookies)!")
        data.use_gemini_native_url = True
        return data

    audio_file = _download_tiny_audio_only(url, video_id, work_dir, cookie_file=cookie_file)
    data.audio_path = str(audio_file)
    return data


def _fetch_youtube_transcript_fast(video_id: str) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        ytt = YouTubeTranscriptApi()
        tracks = list(ytt.list(video_id))
        if not tracks:
            return "", []

        def _rank(t: Any) -> int:
            code = str(getattr(t, "language_code", "") or "").lower()
            is_gen = bool(getattr(t, "is_generated", False))
            if code.startswith("vi") and not is_gen:
                return 100
            if code.startswith("vi") and is_gen:
                return 90
            return 70 if not is_gen else 50

        best = sorted(tracks, key=_rank, reverse=True)[0]
        cues = []
        for snip in best.fetch():
            txt = html.unescape(str(getattr(snip, "text", "") or "")).replace("\n", " ").strip()
            if not txt:
                continue
            start = float(getattr(snip, "start", 0.0) or 0.0)
            dur = float(getattr(snip, "duration", 0.0) or 0.0)
            cues.append({"start": start, "end": start + dur, "text": txt})
        return str(getattr(best, "language_code", "") or ""), cues
    except Exception:
        return "", []


def _fetch_subtitles_from_ytdlp_info(info: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
    manual_subs = info.get("subtitles") or {}
    auto_subs = info.get("automatic_captions") or {}
    candidates: List[Tuple[int, str, List[Dict[str, Any]]]] = []

    for is_auto, mapping in ((False, manual_subs), (True, auto_subs)):
        if not isinstance(mapping, dict):
            continue
        for lang, entries in mapping.items():
            if not isinstance(entries, list) or not entries:
                continue
            native_entries = [e for e in entries if isinstance(e, dict) and "tlang=" not in str(e.get("url") or "")]
            if not native_entries:
                continue
            low = str(lang).lower()
            if low.startswith("vi") and not is_auto:
                prio = 100
            elif low.startswith("vi") and is_auto:
                prio = 90
            elif low.endswith("-orig"):
                prio = 85
            elif not is_auto:
                prio = 75
            else:
                prio = 45
            candidates.append((prio, str(lang), native_entries))

    candidates.sort(key=lambda x: x[0], reverse=True)
    with httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=15.0) as client:
        for _, lang, entries in candidates[:4]:
            ordered = sorted(entries, key=lambda e: {"json3": 0, "vtt": 1, "srt": 2}.get(str(e.get("ext", "")).lower(), 9))
            for entry in ordered[:2]:
                sub_url = str(entry.get("url") or "").strip()
                if not sub_url.startswith("http"):
                    continue
                try:
                    resp = client.get(sub_url)
                    if resp.status_code != 200:
                        continue
                    ext = str(entry.get("ext") or "").lower()
                    cues = _parse_json3(resp.text) if ext == "json3" else _parse_vtt_srt(resp.text)
                    if len(cues) >= 2:
                        return lang, cues
                except Exception:
                    continue
    return "", []


def _parse_json3(raw: str) -> List[Dict[str, Any]]:
    try:
        data = json.loads(raw)
    except Exception:
        return []
    cues: List[Dict[str, Any]] = []
    for ev in data.get("events") or []:
        segs = ev.get("segs") or []
        txt = "".join(str(s.get("utf8") or "") for s in segs if isinstance(s, dict))
        txt = html.unescape(txt).replace("\n", " ").strip()
        if not txt:
            continue
        start = float(ev.get("tStartMs") or 0) / 1000.0
        dur = float(ev.get("dDurationMs") or 0) / 1000.0
        cues.append({"start": start, "end": start + dur, "text": txt})
    return cues


def _parse_vtt_srt(raw: str) -> List[Dict[str, Any]]:
    time_re = re.compile(r"(\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}\s*-->\s*(\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}")

    def _to_sec(ts: str) -> float:
        parts = ts.strip().replace(",", ".").split(":")
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return 0.0

    cues: List[Dict[str, Any]] = []
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        if time_re.search(lines[i]):
            t_parts = lines[i].split("-->")
            start = _to_sec(t_parts[0])
            end = _to_sec(t_parts[1].split()[0])
            i += 1
            buf = []
            while i < len(lines) and lines[i].strip():
                buf.append(html.unescape(re.sub(r"<[^>]+>", "", lines[i])).strip())
                i += 1
            joined = " ".join(x for x in buf if x).strip()
            if joined and (not cues or cues[-1]["text"] != joined):
                cues.append({"start": start, "end": max(start, end), "text": joined})
        i += 1
    return cues


def _download_tiny_audio_only(url: str, video_id: str, work_dir: Path, cookie_file: Optional[str] = None) -> Path:
    out_tpl = str(work_dir / f"audio_{video_id}.%(ext)s")
    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "worstaudio[ext=m4a]/bestaudio[ext=m4a]/worstaudio/bestaudio/worst",
        "outtmpl": out_tpl,
        "http_headers": {"User-Agent": USER_AGENT},
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a", "preferredquality": "64"}],
    }
    if cookie_file:
        opts["cookiefile"] = cookie_file
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    cands = sorted(work_dir.glob(f"audio_{video_id}.*"), key=lambda p: p.stat().st_size)
    if not cands:
        raise RuntimeError("Không tải được luồng âm thanh nhẹ từ video này.")
    return cands[0]
