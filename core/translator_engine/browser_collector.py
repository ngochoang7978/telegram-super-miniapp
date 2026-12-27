"""Cloud-safe pure-HTTP Bilibili video collector (WBI-signed API + DASH audio fallback, zero Chrome required)."""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..config import Settings


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_WBI_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

_CACHED_WBI_KEY: Tuple[str, float] = ("", 0.0)


@dataclass
class BilibiliComment:
    rpid: str
    author: str
    likes: int
    ctime: int
    zh_text: str


@dataclass
class BilibiliVideoData:
    video_id: str
    url: str
    title: str = ""
    author: str = ""
    channel_id: str = ""
    channel_url: str = ""
    duration_sec: int = 0
    pubdate: int = 0
    description: str = ""
    views: int = 0
    likes: int = 0
    coins: int = 0
    favorites: int = 0
    shares: int = 0
    total_comments: int = 0
    audio_path: Optional[str] = None
    bilibili_subtitles: List[Dict[str, Any]] = field(default_factory=list)
    comments: List[BilibiliComment] = field(default_factory=list)


def _load_saved_cookies(settings: Settings) -> Dict[str, str]:
    p = settings.bilibili_cookies_file
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        out: Dict[str, str] = {}
        if isinstance(raw, list):
            for c in raw:
                if isinstance(c, dict) and c.get("name") and c.get("value"):
                    out[str(c["name"])] = str(c["value"])
        elif isinstance(raw, dict):
            out = {str(k): str(v) for k, v in raw.items() if v}
        return out
    except Exception:
        return {}


def _get_wbi_mixin_key(client: httpx.Client) -> str:
    global _CACHED_WBI_KEY
    key, ts = _CACHED_WBI_KEY
    if key and (time.time() - ts) < 1800:
        return key
    resp = client.get("https://api.bilibili.com/x/web-interface/nav", timeout=12.0)
    wbi = ((resp.json().get("data") or {}).get("wbi_img") or {}) if resp.status_code == 200 else {}
    img_key = Path(str(wbi.get("img_url") or "")).stem
    sub_key = Path(str(wbi.get("sub_url") or "")).stem
    raw = img_key + sub_key
    if len(raw) < 64:
        return ""
    mixed = "".join(raw[i] for i in _WBI_MIXIN_TAB)[:32]
    _CACHED_WBI_KEY = (mixed, time.time())
    return mixed


def _sign_wbi(params: Dict[str, Any], mixin_key: str) -> Dict[str, Any]:
    signed = dict(params)
    signed["wts"] = int(time.time())
    signed = dict(sorted(signed.items()))
    cleaned = {k: re.sub(r"[!'()*]", "", str(v)) for k, v in signed.items()}
    query = urllib.parse.urlencode(cleaned)
    cleaned["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    return cleaned


def _fetch_subtitles(client: httpx.Client, bvid: str, cid: int, mixin_key: str) -> List[Dict[str, Any]]:
    try:
        params = {"bvid": bvid, "cid": cid}
        if mixin_key:
            params = _sign_wbi(params, mixin_key)
        resp = client.get("https://api.bilibili.com/x/player/wbi/v2", params=params, timeout=12.0)
        if resp.status_code != 200:
            return []
        subs = (((resp.json().get("data") or {}).get("subtitle") or {}).get("subtitles") or [])
        if not subs:
            return []
        best = sorted(
            subs,
            key=lambda s: (0 if "zh" in str(s.get("lan", "")).lower() else 1, 0 if not str(s.get("lan", "")).startswith("ai-") else 1),
        )[0]
        sub_url = str(best.get("subtitle_url") or "").strip()
        if sub_url.startswith("//"):
            sub_url = "https:" + sub_url
        if not sub_url.startswith("http"):
            return []
        sr = client.get(sub_url, timeout=12.0)
        if sr.status_code != 200:
            return []
        body = sr.json().get("body") or []
        cues = []
        for item in body:
            txt = str(item.get("content") or "").strip()
            if txt:
                cues.append({"start": float(item.get("from", 0.0)), "end": float(item.get("to", 0.0)), "text": txt})
        return cues
    except Exception:
        return []


def _fetch_comments(client: httpx.Client, aid: int, max_comments: int, mixin_key: str) -> List[BilibiliComment]:
    comments: Dict[str, BilibiliComment] = {}
    for pn in range(1, 3):
        try:
            params: Dict[str, Any] = {"type": 1, "oid": aid, "sort": 2, "pn": pn, "ps": 20, "nohot": 0}
            resp = client.get("https://api.bilibili.com/x/v2/reply", params=params, timeout=12.0)
            if resp.status_code != 200:
                break
            data = resp.json().get("data") or {}
            batch = list(data.get("hots") or []) + list(data.get("replies") or [])
            if not batch:
                break
            for item in batch:
                rpid = str(item.get("rpid") or "")
                msg = str((item.get("content") or {}).get("message") or "").strip()
                if not rpid or not msg or rpid in comments:
                    continue
                comments[rpid] = BilibiliComment(
                    rpid=rpid,
                    author=str((item.get("member") or {}).get("uname") or "Ẩn danh"),
                    likes=int(item.get("like") or 0),
                    ctime=int(item.get("ctime") or 0),
                    zh_text=msg,
                )
            if len(comments) >= max_comments:
                break
        except Exception:
            break
    return sorted(comments.values(), key=lambda c: c.likes, reverse=True)[:max_comments]


def _download_dash_audio(client: httpx.Client, bvid: str, cid: int, work_dir: Path, mixin_key: str) -> Optional[Path]:
    """Download lightweight DASH audio stream directly via httpx (or yt-dlp fallback) when a video lacks subtitles."""
    try:
        params: Dict[str, Any] = {"bvid": bvid, "cid": cid, "fnval": 16, "fourk": 0}
        if mixin_key:
            params = _sign_wbi(params, mixin_key)
        resp = client.get("https://api.bilibili.com/x/player/wbi/playurl", params=params, timeout=15.0)
        dash = ((resp.json().get("data") or {}).get("dash") or {}) if resp.status_code == 200 else {}
        audios = dash.get("audio") or []
        if audios:
            # Pick smallest bandwidth audio track (64k/128k)
            best_a = sorted(audios, key=lambda a: int(a.get("bandwidth") or 10**9))[0]
            urls = [best_a.get("baseUrl") or best_a.get("base_url")] + list(best_a.get("backupUrl") or best_a.get("backup_url") or [])
            out_m4a = work_dir / f"{bvid}_audio.m4a"
            for u in urls:
                if not u:
                    continue
                try:
                    with client.stream("GET", str(u), headers={"Referer": f"https://www.bilibili.com/video/{bvid}/"}, timeout=90.0) as sr:
                        if sr.status_code == 200:
                            with out_m4a.open("wb") as fh:
                                for chunk in sr.iter_bytes(chunk_size=131072):
                                    if chunk:
                                        fh.write(chunk)
                            if out_m4a.exists() and out_m4a.stat().st_size > 16 * 1024:
                                return out_m4a
                except Exception:
                    continue
    except Exception:
        pass

    # Secondary fallback via yt-dlp audio-only
    try:
        from yt_dlp import YoutubeDL

        out_tpl = str(work_dir / f"{bvid}_ytdlp.%(ext)s")
        opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "outtmpl": out_tpl,
            "http_headers": {"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
        }
        with YoutubeDL(opts) as ydl:
            ydl.download([f"https://www.bilibili.com/video/{bvid}/"])
        cands = sorted(work_dir.glob(f"{bvid}_ytdlp.*"), key=lambda p: p.stat().st_size)
        if cands:
            return cands[0]
    except Exception:
        pass
    return None


def collect_bilibili_video(
    video_url: str,
    bvid: str,
    work_dir: Path,
    settings: Settings,
) -> BilibiliVideoData:
    """Collect Bilibili video metadata, comments, subtitles (or audio stream) purely via HTTP API (cloud-safe!)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    cookies = _load_saved_cookies(settings)
    headers = {"User-Agent": USER_AGENT, "Referer": f"https://www.bilibili.com/video/{bvid}/"}

    with httpx.Client(headers=headers, cookies=cookies, follow_redirects=True, timeout=20.0) as client:
        view_resp = client.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bvid})
        if view_resp.status_code != 200:
            raise RuntimeError(f"Không lấy được thông tin video Bilibili ({bvid}): HTTP {view_resp.status_code}")
        payload = view_resp.json()
        if payload.get("code") != 0 or not payload.get("data"):
            raise RuntimeError(f"Bilibili báo lỗi cho {bvid}: {payload.get('message', 'Không rõ')}")

        info = payload["data"]
        aid = int(info.get("aid") or 0)
        cid = int(info.get("cid") or 0)
        stat = info.get("stat") or {}
        owner = info.get("owner") or {}

        mixin_key = _get_wbi_mixin_key(client)
        subtitles = _fetch_subtitles(client, bvid, cid, mixin_key) if cid else []
        comments = _fetch_comments(client, aid, settings.max_comments, mixin_key) if aid else []

        audio_path: Optional[str] = None
        if not subtitles and cid:
            af = _download_dash_audio(client, bvid, cid, work_dir, mixin_key)
            if af:
                audio_path = str(af)

        if not subtitles and not audio_path:
            raise RuntimeError(
                f"Video Bilibili {bvid} không có phụ đề sẵn và không tải được audio trên cloud. "
                "Hãy cập nhật secret BILIBILI_COOKIES_JSON (có SESSDATA) trong Hugging Face Space Settings."
            )

        mid_str = str(owner.get("mid") or "").strip()
        data = BilibiliVideoData(
            video_id=bvid,
            url=f"https://www.bilibili.com/video/{bvid}/",
            title=str(info.get("title") or bvid).strip(),
            author=str(owner.get("name") or "Không rõ").strip(),
            channel_id=mid_str,
            channel_url=f"https://space.bilibili.com/{mid_str}" if mid_str else "",
            duration_sec=int(info.get("duration") or 0),
            pubdate=int(info.get("pubdate") or 0),
            description=str(info.get("desc") or "").strip(),
            views=int(stat.get("view") or 0),
            likes=int(stat.get("like") or 0),
            coins=int(stat.get("coin") or 0),
            favorites=int(stat.get("favorite") or 0),
            shares=int(stat.get("share") or 0),
            total_comments=int(stat.get("reply") or len(comments)),
            bilibili_subtitles=subtitles,
            comments=comments,
            audio_path=audio_path,
        )
        src_note = f"{len(subtitles)} dòng phụ đề" if subtitles else f"Audio {Path(audio_path).stat().st_size/1024/1024:.2f} MB"
        print(f"      -> [Bilibili Cloud API] {data.title[:55]} | {len(comments)} bình luận | {src_note}")
        return data
