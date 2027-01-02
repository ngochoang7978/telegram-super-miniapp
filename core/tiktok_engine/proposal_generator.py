"""Find Top 3 talking-head Bilibili videos for a daily slot and translate all 3 into ready-to-use articles + .docx."""

from __future__ import annotations

import html
import re
from typing import Any, Callable, Dict, List, Optional, Set

import httpx

from core.config import Settings
from core.scanner_engine.bilibili_scanner import (
    USER_AGENT,
    _ensure_buvid_cookies,
    _get_wbi_mixin_key,
    _parse_int,
    _sign_wbi_params,
    load_cookies_readonly,
)
from core.translator_engine.dedup_store import load_cache_index
from core.translator_engine.pipeline import run_pipeline

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_BAD_TITLE_KW = ("鬼畜", "翻唱", "纯音乐", "游戏实况", "MAD", "AMV", "MV", "试玩", "抽奖", "直播回放")


def _parse_bili_duration_sec(raw: Any) -> int:
    s = str(raw or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    parts = [int(x) for x in s.split(":") if x.isdigit()]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def _fmt_dur(sec: int) -> str:
    if sec <= 0:
        return ""
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _build_search_queries(keyword_zh: str) -> List[str]:
    """Generate 1-3 progressively tighter Chinese search queries so Bilibili always returns rich results."""
    raw = re.sub(r"[？?！!。，,、]+", " ", (keyword_zh or "").strip())
    raw = re.sub(r"\s+", " ", raw).strip()
    if not raw:
        return []
    queries = [raw[:32]]
    # Strip conversational filler characters for tighter Bilibili search matching
    tight = re.sub(r"[了的吗呢啊呀吧还要怎么如何哪些应该可以是不是]", " ", raw)
    tight = re.sub(r"\s+", " ", tight).strip()
    if len(tight) >= 4 and tight not in queries:
        queries.append(tight[:24])
    compact = tight.replace(" ", "")[:8]
    if len(compact) >= 4 and compact not in queries:
        queries.append(compact)
    return queries[:3]


def search_bilibili_top_candidates(
    keyword_zh: str,
    cfg: Settings,
    exclude_bvids: Optional[Set[str]] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """Search Bilibili via WBI API (with cookies + homepage buvid warmup) and rank Top talking-head videos."""
    queries = _build_search_queries(keyword_zh)
    if not queries:
        raise ValueError("Slot chưa có từ khóa tiếng Trung để tìm trên Bilibili.")

    excluded = set(exclude_bvids or set())
    processed_index = load_cache_index(cfg)

    cookies: Dict[str, str] = {}
    if cfg.bilibili_cookies_file.exists():
        try:
            cookies = load_cookies_readonly(cfg.bilibili_cookies_file)
        except Exception:
            cookies = {}

    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://search.bilibili.com/",
        "Origin": "https://search.bilibili.com",
    }

    raw_items: List[Dict[str, Any]] = []
    with httpx.Client(headers=headers, cookies=cookies, follow_redirects=True, timeout=18.0) as client:
        try:
            client.get("https://www.bilibili.com/", timeout=10.0)
        except Exception:
            pass
        _ensure_buvid_cookies(client)
        mixin_key = _get_wbi_mixin_key(client)

        for q_try in queries:
            for order_mode in ("totalrank", "click"):
                params = _sign_wbi_params(
                    {
                        "search_type": "video",
                        "keyword": q_try,
                        "order": order_mode,
                        "page": 1,
                        "page_size": 20,
                    },
                    mixin_key,
                )
                r = client.get("https://api.bilibili.com/x/web-interface/wbi/search/type", params=params)
                if r.status_code != 200:
                    continue
                payload = r.json()
                if payload.get("code") == 0:
                    res_list = (payload.get("data") or {}).get("result") or []
                    if isinstance(res_list, list):
                        raw_items.extend([x for x in res_list if isinstance(x, dict)])
                if len(raw_items) >= 16:
                    break
            if len(raw_items) >= 12:
                break

    # Deduplicate & score candidates
    seen: Set[str] = set()
    scored: List[Dict[str, Any]] = []
    for item in raw_items:
        bvid = str(item.get("bvid") or "").strip()
        if not bvid or not bvid.startswith("BV") or bvid in seen or bvid in excluded:
            continue
        seen.add(bvid)

        title = html.unescape(_HTML_TAG_RE.sub("", str(item.get("title") or ""))).strip()
        if not title or any(bad in title for bad in _BAD_TITLE_KW):
            continue

        dur_sec = _parse_bili_duration_sec(item.get("duration"))
        # Skip ultra-short (<75s) or ultra-long (>35min) videos to keep translation fast & talking-head focused
        if dur_sec > 0 and (dur_sec < 75 or dur_sec > 2100):
            continue

        views = _parse_int(item.get("play"), 0)
        comments = _parse_int(item.get("review"), 0) + _parse_int(item.get("video_review"), 0)
        favorites = _parse_int(item.get("favorites"), 0)

        # Sweet-spot scoring: prefer 3–16 min talking-head videos with strong views & engagement, penalize already-translated
        dur_bonus = 1.4 if (180 <= dur_sec <= 960) else (1.0 if dur_sec <= 1500 else 0.7)
        dedup_penalty = 0.25 if bvid in processed_index else 1.0
        score = (views + comments * 25 + favorites * 15) * dur_bonus * dedup_penalty

        scored.append({
            "bvid": bvid,
            "url": f"https://www.bilibili.com/video/{bvid}",
            "title_zh": title,
            "author": str(item.get("author") or "Bilibili").strip(),
            "views": views,
            "comments": comments,
            "duration_sec": dur_sec,
            "duration": _fmt_dur(dur_sec) or str(item.get("duration") or ""),
            "score": score,
        })

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:limit]


def generate_three_proposals_for_slot(
    keyword_zh: str,
    cfg: Settings,
    exclude_bvids: Optional[Set[str]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
    target_count: int = 3,
    natural_vn: bool = True,
) -> List[Dict[str, Any]]:
    """Search Top Bilibili videos and translate 3 full articles (+ .docx) with resilient fallback."""
    if progress_cb:
        progress_cb("Đang săn Top video Bilibili phù hợp...")

    candidates = search_bilibili_top_candidates(keyword_zh, cfg, exclude_bvids=exclude_bvids, limit=10)
    if not candidates:
        # Retry once without exclude_bvids if user exhausted all fresh candidates
        if exclude_bvids:
            candidates = search_bilibili_top_candidates(keyword_zh, cfg, exclude_bvids=set(), limit=8)
        if not candidates:
            raise RuntimeError("Không tìm thấy video Bilibili phù hợp cho từ khóa này.")

    proposals: List[Dict[str, Any]] = []
    errors: List[str] = []

    for cand in candidates:
        if len(proposals) >= target_count:
            break
        idx_now = len(proposals) + 1
        if progress_cb:
            progress_cb(f"Đang dịch bản {idx_now}/{target_count}: {cand['title_zh'][:42]}...")
        try:
            out = run_pipeline(cand["url"], cfg, force=True, clean_vi=False, natural_vn=natural_vn)
            if not out.content_md:
                raise RuntimeError("Không trích xuất được nội dung bài dịch.")
            proposals.append({
                "bvid": cand["bvid"],
                "cache_key": out.cache_key or cand["bvid"],
                "platform": out.platform or "bilibili",
                "url": cand["url"],
                "author": out.author or cand["author"],
                "channel_id": out.channel_id or "",
                "channel_url": out.channel_url or "",
                "views": cand["views"],
                "duration": cand["duration"],
                "title_zh": cand["title_zh"],
                "title_vi": out.title_vi or cand["title_zh"],
                "summary_vi": "",
                "content_md": out.content_md,
                "docx_folder": out.docx_path.parent.name if out.docx_path else cand["bvid"],
                "docx_filename": out.docx_path.name if out.docx_path else "",
                "selected": False,
            })
        except Exception as exc:
            errors.append(f"{cand['bvid']}: {exc}")
            continue

    if not proposals:
        raise RuntimeError(f"Không dịch được video nào trong nhóm đề xuất. Chi tiết: {'; '.join(errors[:2])}")

    return proposals
