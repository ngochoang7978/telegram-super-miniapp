"""Fast Bilibili channel video list scanner using WBI API and read-only cookies."""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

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

ProgressCallback = Callable[[str, int, int, str], None]


@dataclass
class ChannelVideo:
    bvid: str
    aid: int
    title_zh: str
    title_vi: str = ""
    views: int = 0
    comments_count: int = 0
    created: int = 0
    duration: str = ""
    url: str = ""


@dataclass
class ChannelScanResult:
    mid: int
    channel_name: str
    channel_name_vi: str = ""
    videos: List[ChannelVideo] = field(default_factory=list)
    platform: str = "bilibili"
    channel_id: str = ""


def load_cookies_readonly(cookies_file: Path) -> Dict[str, str]:
    """Read Bilibili cookies from JSON (Playwright list format or plain dict) without modifying the file."""
    if not cookies_file.exists():
        raise FileNotFoundError(f"Không tìm thấy file cookie Bilibili: {cookies_file}")
    raw = json.loads(cookies_file.read_text(encoding="utf-8"))
    cookies: Dict[str, str] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("name"):
                cookies[str(item["name"])] = str(item.get("value", ""))
    elif isinstance(raw, dict):
        cookies = {str(k): str(v) for k, v in raw.items()}
    if not cookies.get("SESSDATA"):
        raise RuntimeError(
            "File cookie Bilibili không có SESSDATA (hoặc chưa đăng nhập). "
            "Hãy kiểm tra lại bilibili_cookies.json."
        )
    return cookies


def _ensure_buvid_cookies(client: httpx.Client) -> None:
    """Populate buvid3/buvid4 from Bilibili SPI endpoint if absent, reducing -352 risk-control errors."""
    if client.cookies.get("buvid3") and client.cookies.get("buvid4"):
        return
    try:
        resp = client.get("https://api.bilibili.com/x/frontend/finger/spi", timeout=15.0)
        data = (resp.json().get("data") or {}) if resp.status_code == 200 else {}
        if data.get("b_3") and not client.cookies.get("buvid3"):
            client.cookies.set("buvid3", str(data["b_3"]), domain=".bilibili.com")
        if data.get("b_4") and not client.cookies.get("buvid4"):
            client.cookies.set("buvid4", str(data["b_4"]), domain=".bilibili.com")
    except Exception:
        pass


def _get_wbi_mixin_key(client: httpx.Client, force_refresh: bool = False) -> str:
    global _CACHED_WBI_KEY
    cached_key, cached_ts = _CACHED_WBI_KEY
    if not force_refresh and cached_key and (time.time() - cached_ts) < 1800:
        return cached_key

    resp = client.get("https://api.bilibili.com/x/web-interface/nav", timeout=20.0)
    resp.raise_for_status()
    wbi = (resp.json().get("data") or {}).get("wbi_img") or {}
    img_key = Path(str(wbi.get("img_url") or "")).stem
    sub_key = Path(str(wbi.get("sub_url") or "")).stem
    raw_key = img_key + sub_key
    if not raw_key:
        raise RuntimeError("Không lấy được khóa WBI từ Bilibili /x/web-interface/nav.")
    mixin = "".join(raw_key[i] for i in _WBI_MIXIN_TAB if i < len(raw_key))[:32]
    _CACHED_WBI_KEY = (mixin, time.time())
    return mixin


def _sign_wbi_params(params: Dict[str, Any], mixin_key: str) -> Dict[str, str]:
    clean = {str(k): re.sub(r"[!'()*]", "", str(v)) for k, v in params.items()}
    clean["wts"] = str(int(time.time()))
    sorted_items = sorted(clean.items())
    query = urllib.parse.urlencode(sorted_items)
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    clean["w_rid"] = w_rid
    return clean


def _parse_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value or "").strip().replace(",", "")
    if not s or s == "--":
        return default
    try:
        return int(float(s))
    except ValueError:
        return default


def _extract_first_url(text: str) -> Optional[str]:
    m = re.search(r"https?://[^\s<>\"']+", text)
    if not m:
        return None
    return m.group(0).rstrip(".,);】》」")


def _extract_mid_from_url(url: str) -> Optional[int]:
    patterns = [
        r"space\.bilibili\.com/(?:en/)?(\d+)",
        r"m\.bilibili\.com/(?:en/)?space/(\d+)",
        r"[?&]mid=(\d+)",
    ]
    for pat in patterns:
        m = re.search(pat, url, flags=re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def _extract_video_id(text: str) -> Optional[Tuple[str, str]]:
    bv = re.search(r"(BV[0-9A-Za-z]{10})", text)
    if bv:
        return ("bvid", bv.group(1))
    av = re.search(r"(?:^|/|video/)(?:av|AV)(\d+)", text)
    if av:
        return ("aid", av.group(1))
    return None


def resolve_channel_mid(raw_input: str, client: httpx.Client) -> Tuple[int, str]:
    """Resolve a channel URL, plain UID, b23.tv link, or video URL into (mid, optional_channel_name)."""
    text = (raw_input or "").strip()
    if not text:
        raise ValueError("Chưa nhập link kênh hoặc UID Bilibili.")

    if re.fullmatch(r"\d{1,16}", text):
        return int(text), ""

    url = _extract_first_url(text) or text

    # Resolve short links (b23.tv / bili2233.cn)
    if re.search(r"https?://(?:b23\.tv|bili2233\.cn)/", url, flags=re.IGNORECASE):
        resp = client.get(url, follow_redirects=True, timeout=20.0)
        url = str(resp.url)

    mid = _extract_mid_from_url(url)
    if mid:
        return mid, ""

    vid = _extract_video_id(url) or _extract_video_id(text)
    if vid:
        key, val = vid
        resp = client.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={key: val},
            timeout=20.0,
        )
        data = resp.json()
        if data.get("code") == 0 and isinstance(data.get("data"), dict):
            owner = data["data"].get("owner") or {}
            owner_mid = _parse_int(owner.get("mid"))
            owner_name = str(owner.get("name") or "").strip()
            if owner_mid:
                return owner_mid, owner_name

    raise ValueError(
        "Không nhận diện được kênh Bilibili. Hãy gửi link kênh dạng "
        "https://space.bilibili.com/123456, UID số, hoặc link 1 video thuộc kênh đó."
    )


def _fetch_channel_name_fallback(mid: int, client: httpx.Client, mixin_key: str) -> str:
    try:
        signed = _sign_wbi_params({"mid": mid}, mixin_key)
        resp = client.get(
            "https://api.bilibili.com/x/space/wbi/acc/info",
            params=signed,
            headers={"Referer": f"https://space.bilibili.com/{mid}/video"},
            timeout=15.0,
        )
        j = resp.json()
        if j.get("code") == 0 and isinstance(j.get("data"), dict):
            return str(j["data"].get("name") or "").strip()
    except Exception:
        pass
    return ""


def resolve_input_mid(raw_input: str, settings: Settings) -> Tuple[int, str]:
    """Quickly resolve a channel URL, UID, b23.tv link, or video URL into (mid, channel_name) with minimal API calls."""
    text = (raw_input or "").strip()
    if re.fullmatch(r"\d{1,16}", text):
        return int(text), ""

    cookies = load_cookies_readonly(settings.bilibili_cookies_file)
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://www.bilibili.com/",
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    with httpx.Client(headers=headers, cookies=cookies, follow_redirects=True, timeout=20.0) as client:
        _ensure_buvid_cookies(client)
        return resolve_channel_mid(text, client)


def scan_channel(
    raw_input: str,
    settings: Settings,
    progress_cb: Optional[ProgressCallback] = None,
    exclude_bvids: Optional[Set[str]] = None,
) -> ChannelScanResult:
    """Fast scan of a Bilibili channel's videos; if exclude_bvids is given, fetch ONLY newer unseen videos."""
    cookies = load_cookies_readonly(settings.bilibili_cookies_file)
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://www.bilibili.com/",
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    excluded = exclude_bvids or set()

    with httpx.Client(headers=headers, cookies=cookies, follow_redirects=True, timeout=25.0) as client:
        _ensure_buvid_cookies(client)
        mid, channel_name = resolve_channel_mid(raw_input, client)
        mixin_key = _get_wbi_mixin_key(client)

        if progress_cb:
            progress_cb("videos", 0, 0, f"UID {mid}")

        videos: List[ChannelVideo] = []
        seen_bvids: set[str] = set()
        pn = 1
        ps = 30
        total_expected = 0
        req_max = int(settings.max_videos or 0)
        hard_limit = min(req_max, 5000) if req_max > 0 else 5000
        backoff_delays = [2.0, 5.0, 10.0, 16.0]

        while True:
            page_json: Optional[Dict[str, Any]] = None
            last_error_msg = ""

            for attempt in range(len(backoff_delays) + 1):
                try:
                    params = {
                        "mid": mid,
                        "ps": ps,
                        "tid": 0,
                        "pn": pn,
                        "keyword": "",
                        "order": "pubdate",
                        "platform": "web",
                        "web_location": "1550101",
                    }
                    signed = _sign_wbi_params(params, mixin_key)
                    resp = client.get(
                        "https://api.bilibili.com/x/space/wbi/arc/search",
                        params=signed,
                        headers={
                            "Referer": f"https://space.bilibili.com/{mid}/video",
                            "Origin": "https://space.bilibili.com",
                        },
                        timeout=25.0,
                    )
                    if resp.status_code in (412, 429) or resp.status_code >= 500:
                        last_error_msg = f"HTTP {resp.status_code}"
                        if attempt < len(backoff_delays):
                            time.sleep(backoff_delays[attempt])
                            continue
                        break

                    j = resp.json()
                    code = j.get("code")
                    if code == 0 and isinstance(j.get("data"), dict):
                        page_json = j["data"]
                        break

                    last_error_msg = f"code={code}, message={j.get('message', '')}"
                    if code in (-352, -403, -412, -799, -509):
                        if code == -352:
                            mixin_key = _get_wbi_mixin_key(client, force_refresh=True)
                        if attempt < len(backoff_delays):
                            time.sleep(backoff_delays[attempt])
                            continue
                    break
                except httpx.HTTPError as exc:
                    last_error_msg = str(exc)
                    if attempt < len(backoff_delays):
                        time.sleep(backoff_delays[attempt])
                        continue
                    break

            if page_json is None:
                if videos:
                    break
                raise RuntimeError(
                    f"Bilibili từ chối truy vấn danh sách video ({last_error_msg}). "
                    "Có thể cookie SESSDATA đã hết hạn hoặc bị giới hạn tốc độ."
                )

            page_info = page_json.get("page") or {}
            total_expected = max(total_expected, _parse_int(page_info.get("count"), 0))
            vlist = (page_json.get("list") or {}).get("vlist") or []
            if not vlist:
                break

            hit_existing = False
            for item in vlist:
                bvid = str(item.get("bvid") or "").strip()
                if not bvid:
                    continue
                if not channel_name:
                    channel_name = str(item.get("author") or "").strip()
                if bvid in excluded:
                    hit_existing = True
                    continue
                if bvid in seen_bvids:
                    continue
                seen_bvids.add(bvid)
                videos.append(
                    ChannelVideo(
                        bvid=bvid,
                        aid=_parse_int(item.get("aid"), 0),
                        title_zh=str(item.get("title") or "").strip(),
                        views=_parse_int(item.get("play"), 0),
                        comments_count=_parse_int(item.get("comment"), 0),
                        created=_parse_int(item.get("created"), 0),
                        duration=str(item.get("length") or "").strip(),
                        url=f"https://www.bilibili.com/video/{bvid}",
                    )
                )

            if progress_cb:
                target_total = len(videos) if excluded else min(total_expected or hard_limit, hard_limit)
                progress_cb("videos", min(len(videos), hard_limit), target_total, channel_name or f"UID {mid}")

            if (
                (excluded and hit_existing)
                or len(videos) >= hard_limit
                or len(vlist) < ps
                or (total_expected > 0 and len(videos) >= total_expected)
            ):
                break

            pn += 1
            time.sleep(max(0.4, settings.request_delay_sec))

        if not channel_name:
            channel_name = _fetch_channel_name_fallback(mid, client, mixin_key) or f"UID_{mid}"

    return ChannelScanResult(mid=mid, channel_name=channel_name, videos=videos[:hard_limit])
