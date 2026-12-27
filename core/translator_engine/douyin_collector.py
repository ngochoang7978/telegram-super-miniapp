"""High-speed zero-Chrome Douyin collector: direct iesdouyin first + IDM-style multi-range download + zero-reencode audio copy + fdown.vn fallback."""

from __future__ import annotations

import html
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .audio_optimizer import find_ffmpeg_bin, probe_audio_duration
from .social_collector import SocialVideoData


MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _extract_raw_douyin_url(raw_input: str, fallback_url: str) -> str:
    m = re.search(r"https?://[a-z0-9.-]*(?:ies)?douyin\.com/[!-~]+", raw_input or "", re.IGNORECASE)
    if m:
        return m.group(0).rstrip(".,);!】》」'\"")
    return fallback_url


def _extract_audio_fast(raw_media: Path, work_dir: Path, video_id: str) -> Path:
    """Instant zero-reencode audio copy (-vn -c:a copy, ~0.05s); only re-encodes MP3 if > 20 MB."""
    if raw_media.suffix.lower() in {".mp3", ".m4a", ".ogg", ".opus"}:
        if raw_media.stat().st_size <= 20 * 1024 * 1024:
            return raw_media

    ffmpeg = find_ffmpeg_bin("ffmpeg")
    if not ffmpeg:
        return raw_media

    # Fast path: copy AAC audio stream directly without re-encoding (~0.05s vs 2-3s!)
    audio_m4a = work_dir / f"dy_{video_id}_audio.m4a"
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(raw_media),
            "-vn",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(audio_m4a),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode == 0 and audio_m4a.exists() and 1024 < audio_m4a.stat().st_size <= 20 * 1024 * 1024:
        if raw_media.resolve() != audio_m4a.resolve():
            raw_media.unlink(missing_ok=True)
        return audio_m4a

    # Fallback for non-AAC audio or very long >20MB tracks: compact 32kbps MP3
    audio_mp3 = work_dir / f"dy_{video_id}_audio.mp3"
    proc2 = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(raw_media),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "32k",
            str(audio_mp3),
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc2.returncode == 0 and audio_mp3.exists() and audio_mp3.stat().st_size > 1024:
        audio_m4a.unlink(missing_ok=True)
        if raw_media.resolve() != audio_mp3.resolve():
            raw_media.unlink(missing_ok=True)
        return audio_mp3
    return raw_media


def _download_single_url_parallel(
    url: str,
    dest_path: Path,
    headers: Dict[str, str],
    workers: int = 8,
) -> Tuple[bool, str]:
    """Download a file using parallel HTTP Range requests (IDM-style) when supported, else single stream."""
    transport = httpx.HTTPTransport(local_address="0.0.0.0")
    try:
        with httpx.Client(transport=transport, follow_redirects=True, timeout=20.0) as probe_client:
            head = probe_client.head(url, headers=headers)
            if head.status_code != 200:
                return False, f"HEAD HTTP {head.status_code}"
            ctype = (head.headers.get("content-type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                return False, f"Non-media ({ctype})"
            final_url = str(head.url)
            total_size = int(head.headers.get("content-length") or 0)
            accept_ranges = (head.headers.get("accept-ranges") or "").lower()
    except Exception:
        final_url = url
        total_size = 0
        accept_ranges = ""

    # Use parallel Range chunks for files >= 2 MB when CDN supports byte ranges
    if total_size >= 2 * 1024 * 1024 and "bytes" in accept_ranges:
        num_parts = min(workers, max(4, total_size // (2 * 1024 * 1024)))
        chunk_size = (total_size + num_parts - 1) // num_parts
        ranges = [
            (i, i * chunk_size, min(total_size - 1, (i + 1) * chunk_size - 1))
            for i in range(num_parts)
            if i * chunk_size < total_size
        ]
        part_paths = [dest_path.parent / f"{dest_path.stem}_p{i}.part" for i, _, _ in ranges]

        def _fetch_range(spec: Tuple[int, int, int]) -> None:
            idx, start, end = spec
            p_path = part_paths[idx]
            r_hdrs = {**headers, "Range": f"bytes={start}-{end}"}
            r_transport = httpx.HTTPTransport(local_address="0.0.0.0")
            with httpx.Client(transport=r_transport, follow_redirects=True, timeout=60.0) as rc:
                with rc.stream("GET", final_url, headers=r_hdrs) as resp:
                    if resp.status_code not in (200, 206):
                        raise RuntimeError(f"Range HTTP {resp.status_code}")
                    with p_path.open("wb") as fh:
                        for b in resp.iter_bytes(chunk_size=131072):
                            if b:
                                fh.write(b)

        try:
            with ThreadPoolExecutor(max_workers=len(ranges)) as pool:
                list(pool.map(_fetch_range, ranges))
            written = 0
            with dest_path.open("wb") as out_f:
                for p_path in part_paths:
                    data = p_path.read_bytes()
                    out_f.write(data)
                    written += len(data)
                    p_path.unlink(missing_ok=True)
            if written >= int(total_size * 0.98):
                return True, ""
        except Exception:
            for p_path in part_paths:
                p_path.unlink(missing_ok=True)

    # Single-stream fallback (for small audio <2 MB or CDNs without Range)
    try:
        s_transport = httpx.HTTPTransport(local_address="0.0.0.0")
        with httpx.Client(transport=s_transport, follow_redirects=True, timeout=90.0) as sc:
            with sc.stream("GET", final_url, headers=headers) as resp:
                if resp.status_code != 200:
                    return False, f"HTTP {resp.status_code}"
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype or "application/json" in ctype:
                    return False, f"Non-media ({ctype})"
                total = 0
                with dest_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=131072):
                        if chunk:
                            fh.write(chunk)
                            total += len(chunk)
                if total > 8 * 1024:
                    return True, ""
                return False, f"File quá nhỏ ({total} B)"
    except Exception as exc:
        return False, str(exc)[:120]


def _download_candidates_to_audio(
    candidate_urls: List[Tuple[str, bool]],
    work_dir: Path,
    video_id: str,
    headers: Dict[str, str],
) -> Path:
    """Download first working candidate (audio-only candidates first, then parallel Range video -> instant audio copy)."""
    last_err = ""
    for url, is_audio_only in candidate_urls[:6]:
        ext = ".mp3" if is_audio_only else ".mp4"
        raw_path = work_dir / f"dy_{video_id}_raw{ext}"
        ok, err = _download_single_url_parallel(url, raw_path, headers=headers, workers=8)
        if ok and raw_path.exists():
            return _extract_audio_fast(raw_path, work_dir, video_id)
        raw_path.unlink(missing_ok=True)
        last_err = err
    raise RuntimeError(f"Không tải được luồng media Douyin ({last_err or 'hết link'}).")


def _extract_router_data(html_text: str) -> Optional[Dict[str, Any]]:
    for pat in (
        r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>",
        r"_ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>",
    ):
        m = re.search(pat, html_text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                continue
    return None


def _find_item_in_router_data(router_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    loader = router_data.get("loaderData") or {}
    if isinstance(loader, dict):
        for key, val in loader.items():
            if isinstance(val, dict) and any(k in key.lower() for k in ("video", "note")):
                items = (val.get("videoInfoRes") or {}).get("item_list") or []
                if isinstance(items, list) and items and isinstance(items[0], dict):
                    return items[0]
    return None


def _pick_fastest_media_candidates(aweme: Dict[str, Any], duration_sec: int) -> List[Tuple[str, bool]]:
    """Return list of (url, is_audio_only): prioritize full-length original music track (~1-2 MB) before native video play_addr."""
    candidates: List[Tuple[str, bool]] = []
    seen: set[str] = set()

    def _push(url: str, is_audio: bool) -> None:
        s = (url or "").strip()
        if s.startswith("http") and s not in seen:
            seen.add(s)
            candidates.append((s, is_audio))

    # Optimization #4: Check if music.play_url is the exact full-length original sound track (~10-15x lighter than MP4!)
    music = aweme.get("music") or {}
    author_nick = str((aweme.get("author") or {}).get("nickname") or "").strip()
    mu_title = str(music.get("title") or "")
    mu_author = str(music.get("author") or "").strip()
    mu_dur = int(music.get("duration") or 0)
    mu_urls = (music.get("play_url") or {}).get("url_list") or []
    is_original_full_audio = (
        bool(mu_urls)
        and (duration_sec <= 0 or abs(mu_dur - duration_sec) <= 3)
        and ("原声" in mu_title or (author_nick and mu_author == author_nick) or bool(music.get("is_original_sound")))
    )
    if is_original_full_audio:
        for u in mu_urls:
            _push(str(u), True)

    # Optimization #3: Keep native play_addr (ratio=720p is actually smaller than 540p/360p on Douyin CDN!)
    video = aweme.get("video") or {}
    for key in ("play_addr", "play_addr_h264"):
        for u in (video.get(key) or {}).get("url_list") or []:
            s = str(u or "").strip()
            if "playwm" in s:
                _push(s.replace("playwm", "play"), False)
            _push(s, False)

    # Fallback music URL for photo/note posts with no video track
    if not is_original_full_audio:
        for u in mu_urls:
            _push(str(u), True)

    return candidates


def _collect_via_iesdouyin_fast(
    resolved_url: str,
    video_id: str,
    work_dir: Path,
) -> Optional[SocialVideoData]:
    """Tier 1 (Fastest — ~0.4s parse + 8-thread Range download + instant 0.05s audio copy, zero Chrome)."""
    transport = httpx.HTTPTransport(local_address="0.0.0.0")
    with httpx.Client(transport=transport, follow_redirects=True, timeout=15.0) as client:
        item: Optional[Dict[str, Any]] = None
        for share_url in (
            f"https://www.iesdouyin.com/share/video/{video_id}/",
            f"https://www.iesdouyin.com/share/note/{video_id}/",
        ):
            try:
                resp = client.get(share_url, headers={"User-Agent": MOBILE_UA})
                if resp.status_code != 200 or len(resp.text) < 2000:
                    continue
                router = _extract_router_data(resp.text)
                if router:
                    found = _find_item_in_router_data(router)
                    if found:
                        item = found
                        break
            except Exception:
                continue

    if not item:
        return None

    stats = item.get("statistics") or {}
    author_obj = item.get("author") or {}
    video_obj = item.get("video") or {}

    title = str(item.get("desc") or "").strip() or f"Douyin {video_id}"
    author = str(author_obj.get("nickname") or "").strip() or "Không rõ"
    ctime = int(item.get("create_time") or 0)
    pub_str = datetime.fromtimestamp(ctime).strftime("%Y-%m-%d %H:%M") if ctime > 0 else "Không rõ"
    dur_ms = float(video_obj.get("duration") or 0)
    duration_sec = int(round(dur_ms / 1000.0)) if dur_ms > 1000 else int(dur_ms)

    candidates = _pick_fastest_media_candidates(item, duration_sec)
    if not candidates:
        return None

    audio_file = _download_candidates_to_audio(
        candidates,
        work_dir,
        video_id,
        headers={"User-Agent": MOBILE_UA, "Referer": "https://www.iesdouyin.com/"},
    )
    if duration_sec <= 0:
        duration_sec = int(round(probe_audio_duration(audio_file)))

    size_mb = audio_file.stat().st_size / (1024 * 1024)
    print(f"      -> [Douyin tốc độ cao — đa luồng] {title[:55]} | Audio: {size_mb:.2f} MB ({audio_file.suffix})")
    sec_uid = str(author_obj.get("sec_uid") or "").strip()
    dy_uid = str(author_obj.get("uid") or author_obj.get("unique_id") or author_obj.get("short_id") or "").strip()
    return SocialVideoData(
        platform="Douyin",
        video_id=video_id,
        url=resolved_url,
        title=title,
        author=author,
        channel_id=sec_uid or dy_uid,
        channel_url=f"https://www.douyin.com/user/{sec_uid}" if sec_uid else "",
        pubdate_str=pub_str,
        duration_sec=duration_sec,
        views=int(stats.get("play_count") or 0),
        likes=int(stats.get("digg_count") or 0),
        total_comments=int(stats.get("comment_count") or 0),
        audio_path=str(audio_file),
    )


def _parse_fdown_html(html_fragment: str) -> Tuple[str, str, List[Tuple[str, bool]]]:
    title = ""
    author = ""
    for pat in (
        r'class=["\'][^"\']*(?:title|desc|caption)[^"\']*["\'][^>]*>(.*?)</',
        r"<h[234][^>]*>(.*?)</h[234]>",
        r"<p[^>]*>(.*?)</p>",
    ):
        m = re.search(pat, html_fragment, re.IGNORECASE | re.DOTALL)
        if m:
            cand = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip()
            cand = re.sub(r"\s+", " ", cand)
            if len(cand) >= 4 and "tải xuống" not in cand.lower():
                title = cand
                break

    hrefs = [html.unescape(u) for u in re.findall(r'href=["\'](https?://[^"\']+|/[^"\']+)["\']', html_fragment, re.I)]
    mp3_urls: List[Tuple[str, bool]] = []
    mp4_urls: List[Tuple[str, bool]] = []
    seen: set[str] = set()
    for raw_u in hrefs:
        u = f"https://fdown.vn{raw_u}" if raw_u.startswith("/") else raw_u
        low = u.lower()
        if u in seen or any(skip in low for skip in ("fdown.vn/douyin", "fdown.vn/facebook", "fdown.vn/tiktok", "javascript:", "#")):
            continue
        seen.add(u)
        if any(k in low for k in (".mp3", "audio", "type=mp3", "music")):
            mp3_urls.append((u, True))
        elif any(k in low for k in (".mp4", "download", "video", "douyinvod", "snssdk", "proxy", "stream")):
            mp4_urls.append((u, False))
    return title, author, mp3_urls + mp4_urls


def _collect_via_fdown_fallback(
    raw_input: str,
    resolved_url: str,
    video_id: str,
    work_dir: Path,
) -> Optional[SocialVideoData]:
    """Tier 2 automatic fallback via https://fdown.vn/douyin-video-downloader."""
    raw_url = _extract_raw_douyin_url(raw_input, resolved_url)
    candidate_inputs = [raw_url]
    if resolved_url not in candidate_inputs:
        candidate_inputs.append(resolved_url)

    transport = httpx.HTTPTransport(local_address="0.0.0.0")
    with httpx.Client(transport=transport, follow_redirects=True, timeout=20.0) as client:
        page_resp = client.get("https://fdown.vn/douyin-video-downloader", headers={"User-Agent": DESKTOP_UA})
        if page_resp.status_code != 200:
            return None
        csrf_m = re.search(r'csrf-token[^>]+content=["\']([A-Za-z0-9+/=_-]+)["\']', page_resp.text)
        csrf_token = csrf_m.group(1) if csrf_m else ""

        headers = {
            "User-Agent": DESKTOP_UA,
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://fdown.vn",
            "Referer": "https://fdown.vn/douyin-video-downloader",
        }
        if csrf_token:
            headers["X-CSRF-TOKEN"] = csrf_token

        for submit_url in candidate_inputs:
            resp = client.post("https://fdown.vn/api/douyin/download", json={"url": submit_url}, headers=headers)
            if resp.status_code != 200:
                continue
            try:
                payload = resp.json()
            except Exception:
                continue
            if not payload.get("success"):
                continue

            html_frag = str(payload.get("html") or "")
            title, author, media_urls = _parse_fdown_html(html_frag)
            data_obj = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if not title and data_obj.get("title"):
                title = str(data_obj["title"]).strip()
            if not author and data_obj.get("author"):
                author = str(data_obj["author"]).strip()
            for key in ("audio", "mp3", "music", "sd", "video", "hd", "url"):
                val = data_obj.get(key)
                if isinstance(val, str) and val.startswith("http"):
                    media_urls.append((val, key in ("audio", "mp3", "music")))

            if not media_urls:
                continue

            audio_file = _download_candidates_to_audio(
                media_urls,
                work_dir,
                video_id,
                headers={"User-Agent": DESKTOP_UA, "Referer": "https://fdown.vn/"},
            )
            dur = int(round(probe_audio_duration(audio_file)))
            size_mb = audio_file.stat().st_size / (1024 * 1024)
            print(f"      -> [Douyin fdown.vn dự phòng] {title[:55] or video_id} | Audio: {size_mb:.2f} MB")
            return SocialVideoData(
                platform="Douyin",
                video_id=video_id,
                url=resolved_url,
                title=title or f"Douyin {video_id}",
                author=author or "Không rõ",
                duration_sec=dur,
                audio_path=str(audio_file),
            )
    return None


def collect_douyin_video(
    raw_input: str,
    resolved_url: str,
    video_id: str,
    work_dir: Path,
) -> SocialVideoData:
    """Fastest zero-Chrome Douyin downloader: iesdouyin multi-range + instant audio copy -> fdown.vn fallback."""
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Fastest path: direct iesdouyin share page + 8-thread Range download + instant audio copy
    try:
        fast_data = _collect_via_iesdouyin_fast(resolved_url, video_id, work_dir)
        if fast_data is not None:
            return fast_data
    except Exception as exc:
        print(f"      -> [Douyin nguồn nhanh] Tạm lỗi ({str(exc)[:80]}) -> chuyển dự phòng sang fdown.vn...")

    # 2. Automatic fallback via fdown.vn
    fdown_data = _collect_via_fdown_fallback(raw_input, resolved_url, video_id, work_dir)
    if fdown_data is not None:
        return fdown_data

    raise RuntimeError(
        "Không tải được video Douyin qua cả nguồn tải nhanh lẫn fdown.vn "
        "(video có thể đang đặt riêng tư, đã bị xóa hoặc link không hợp lệ)."
    )
