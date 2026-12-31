"""Real-time Chinese keyword & question expansion: Bilibili Suggest + Baidu Suggest + Gemini Flash."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Tuple

import httpx
from google import genai
from google.genai import types

from core.config import Settings

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TAG_RE = re.compile(r"<[^>]+>")


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def _fetch_bilibili_suggest(term: str, timeout: float = 4.5) -> List[str]:
    term = (term or "").strip()
    if not term:
        return []
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = c.get("https://s.search.bilibili.com/main/suggest", params={"term": term, "main_ver": "v1"})
            if r.status_code != 200:
                return []
            data = r.json()
            tags = (data.get("result") or {}).get("tag") or []
            out: List[str] = []
            for item in tags:
                val = str(item.get("value") or item.get("term") or "").strip()
                val = _TAG_RE.sub("", val).strip()
                if val and val not in out:
                    out.append(val)
            return out[:12]
    except Exception:
        return []


def _fetch_baidu_suggest(term: str, timeout: float = 4.5) -> List[str]:
    term = (term or "").strip()
    if not term:
        return []
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = c.get("https://www.baidu.com/sugrec", params={"prod": "pc", "wd": term})
            if r.status_code != 200:
                return []
            data = r.json()
            rows = data.get("g") or []
            out: List[str] = []
            for item in rows:
                val = str(item.get("q") or "").strip()
                if val and val not in out:
                    out.append(val)
            return out[:12]
    except Exception:
        return []


def _extract_short_stems(existing_zh: List[str], limit: int = 2) -> List[str]:
    """Pick 1-2 short 4-8 char Chinese root stems from existing topic keywords for fresh suggest queries."""
    stems: List[str] = []
    for kw in existing_zh:
        clean = re.sub(r"[？?，,。.！!、\s]+", " ", kw).strip()
        parts = [p for p in clean.split(" ") if len(p) >= 4]
        if not parts:
            continue
        cand = parts[0][:7]
        if cand not in stems:
            stems.append(cand)
        if len(stems) >= limit:
            break
    return stems


def _gemini_json_call(cfg: Settings, prompt: str) -> Any:
    if not cfg.gemini_api_key:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trên máy chủ.")
    client = genai.Client(api_key=cfg.gemini_api_key)
    models = [cfg.gemini_model, "gemini-3.5-flash", "gemini-3.5-flash-lite"]
    last_err: Exception | None = None
    for model_name in dict.fromkeys(m for m in models if m):
        try:
            gen_cfg = types.GenerateContentConfig(
                temperature=0.5,
                response_mime_type="application/json",
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            )
            resp = client.models.generate_content(model=model_name, contents=prompt, config=gen_cfg)
            raw = (resp.text or "").strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
            return json.loads(raw)
        except Exception as exc:
            last_err = exc
            # Retry without thinking_config if unsupported by model
            try:
                gen_cfg2 = types.GenerateContentConfig(temperature=0.5, response_mime_type="application/json")
                resp = client.models.generate_content(model=model_name, contents=prompt, config=gen_cfg2)
                raw = (resp.text or "").strip()
                if raw.startswith("```"):
                    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
                return json.loads(raw)
            except Exception as exc2:
                last_err = exc2
                continue
    raise RuntimeError(f"Lỗi gọi Gemini mở rộng từ khóa: {last_err}")


def _seed_to_chinese_stems(cfg: Settings, seed: str, topic_name_vi: str) -> List[str]:
    seed = (seed or "").strip()
    if not seed:
        return []
    if _has_cjk(seed):
        short = re.sub(r"[？?，,。.！!\s]+", "", seed)[:8]
        return list(dict.fromkeys([seed[:16], short]))
    # Vietnamese seed -> fast 2 Chinese search stems
    prompt = (
        f'Chủ đề kênh (khởi nghiệp đàn ông 30-45 tuổi): "{topic_name_vi}".\n'
        f'Người dùng nhập từ khóa tiếng Việt: "{seed}".\n'
        'Trả về JSON dạng {"stems": ["từ khóa Trung ngắn 4-8 chữ 1", "từ khóa Trung ngắn 4-8 chữ 2"]} '
        "để gõ tìm kiếm thật trên Bilibili và Baidu."
    )
    try:
        res = _gemini_json_call(cfg, prompt)
        stems = [str(s).strip() for s in (res.get("stems") or []) if str(s).strip()]
        return stems[:2]
    except Exception:
        return []


def fetch_real_suggestions(stems: List[str]) -> Tuple[List[str], List[str]]:
    """Query Bilibili Suggest and Baidu Suggest in parallel (< 0.5s total)."""
    stems = [s for s in dict.fromkeys(stems) if s][:3]
    if not stems:
        return [], []
    bili_all: List[str] = []
    baidu_all: List[str] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        bili_futs = [pool.submit(_fetch_bilibili_suggest, s) for s in stems]
        baidu_futs = [pool.submit(_fetch_baidu_suggest, s) for s in stems]
        for f in bili_futs:
            for item in f.result():
                if item not in bili_all:
                    bili_all.append(item)
        for f in baidu_futs:
            for item in f.result():
                if item not in baidu_all:
                    baidu_all.append(item)
    return bili_all[:18], baidu_all[:18]


def expand_topic_keywords(
    cfg: Settings,
    topic_code: str,
    topic_name_vi: str,
    topic_stage: str,
    topic_desc_vi: str,
    existing_zh: List[str],
    seed_input: str = "",
    count: int = 8,
) -> Dict[str, Any]:
    """Generate fresh real-search + AI-refined Chinese questions/keywords with Vietnamese translations."""
    count = max(3, min(12, int(count or 8)))
    seed_clean = (seed_input or "").strip()

    # Step 1: Build Chinese search stems
    stems = _seed_to_chinese_stems(cfg, seed_clean, topic_name_vi) if seed_clean else _extract_short_stems(existing_zh, limit=2)
    bili_sugs, baidu_sugs = fetch_real_suggestions(stems)

    # Step 2: Single Gemini Flash call to curate real suggestions + expand + translate naturally to Vietnamese
    existing_preview = "\n".join(f"- {x}" for x in existing_zh[:40])
    bili_block = "\n".join(f"- {x}" for x in bili_sugs) or "(không có)"
    baidu_block = "\n".join(f"- {x}" for x in baidu_sugs) or "(không có)"

    prompt = f"""Bạn là chuyên gia nghiên cứu từ khóa & nội dung video tiếng Trung trên Bilibili/Douyin cho ngách: Đàn ông 30–45 tuổi khởi nghiệp, làm kinh doanh, nâng cấp tư duy.

Chủ đề hiện tại: [{topic_code}] {topic_name_vi} (Giai đoạn: {topic_stage})
Mô tả ngắn: {topic_desc_vi}
Từ khóa người dùng vừa nhập thêm: {seed_clean or "(không nhập — tự mở rộng thêm theo chủ đề)"}

Dữ liệu GỢI Ý TÌM KIẾM THẬT vừa kéo từ Bilibili:
{bili_block}

Dữ liệu GỢI Ý TÌM KIẾM THẬT vừa kéo từ Baidu:
{baidu_block}

Danh sách từ khóa ĐÃ CÓ (TUYỆT ĐỐI KHÔNG TRÙNG LẶP):
{existing_preview}

Yêu cầu:
- Trả về đúng {count} câu hỏi hoặc cụm từ khóa tiếng Trung chất lượng cao, sát nhu cầu tìm kiếm thật để dùng đi tìm video trên Bilibili/Douyin.
- Ưu tiên tối đa các gợi ý THẬT từ Bilibili/Baidu (có thể giữ nguyên cụm từ thật hoặc thêm dấu hỏi nhẹ để tìm video chuẩn hơn), phần còn lại mở rộng thêm góc nhìn đắt giá không trùng.
- Mỗi mục PHẢI có:
  - "keyword_zh": câu hỏi hoặc cụm từ tìm kiếm bằng tiếng Trung giản thể
  - "meaning_vi": bản dịch tiếng Việt ngắn gọn, tự nhiên, đúng ngữ cảnh
  - "question_type": chỉ chọn 1 trong 2 giá trị "WHY? (Tư duy)" hoặc "HOW? (Cách làm)"
  - "source": "Bilibili" (nếu dựa trên gợi ý Bilibili), "Baidu" (nếu dựa trên gợi ý Baidu), hoặc "AI" (nếu AI mở rộng thêm)

Trả về JSON duy nhất đúng cấu trúc:
{{"items": [{{"keyword_zh": "...", "meaning_vi": "...", "question_type": "WHY? (Tư duy)", "source": "Bilibili"}}]}}"""

    data = _gemini_json_call(cfg, prompt)
    raw_items = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])

    cleaned: List[Dict[str, Any]] = []
    for it in raw_items or []:
        if not isinstance(it, dict):
            continue
        zh = str(it.get("keyword_zh") or "").strip()
        vi = str(it.get("meaning_vi") or "").strip()
        if not zh:
            continue
        src = str(it.get("source") or "AI").strip()
        if src not in ("Bilibili", "Baidu", "AI"):
            src = "AI"
        cleaned.append({
            "keyword_zh": zh,
            "meaning_vi": vi or zh,
            "question_type": str(it.get("question_type") or "HOW? (Cách làm)").strip(),
            "source": src,
            "seed_input": seed_clean,
        })

    return {
        "stems": stems,
        "bili_hits": len(bili_sugs),
        "baidu_hits": len(baidu_sugs),
        "items": cleaned,
    }


def translate_single_keyword(
    cfg: Settings,
    raw_text: str,
    topic_name_vi: str,
) -> Dict[str, Any]:
    """Convert 1 user-entered keyword (Vietnamese or Chinese) into a bilingual {keyword_zh, meaning_vi, question_type} record."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Vui lòng nhập từ khóa trước.")

    prompt = f"""Chủ đề: "{topic_name_vi}" (khởi nghiệp đàn ông 30–45 tuổi).
Người dùng muốn lưu từ khóa/câu hỏi sau vào kho tìm kiếm Bilibili/Douyin: "{text}"

Hãy chuẩn hóa thành JSON duy nhất:
- Nếu đầu vào là tiếng Việt: dịch sang cụm từ/câu hỏi tiếng Trung giản thể tự nhiên để tìm kiếm trên Bilibili vào "keyword_zh", giữ nghĩa tiếng Việt gọn đẹp vào "meaning_vi".
- Nếu đầu vào là tiếng Trung: giữ nguyên tiếng Trung vào "keyword_zh", dịch tiếng Việt tự nhiên vào "meaning_vi".
- "question_type": chọn "WHY? (Tư duy)" hoặc "HOW? (Cách làm)".

JSON output:
{{"keyword_zh": "...", "meaning_vi": "...", "question_type": "HOW? (Cách làm)"}}"""

    res = _gemini_json_call(cfg, prompt)
    zh = str(res.get("keyword_zh") or (text if _has_cjk(text) else "")).strip()
    vi = str(res.get("meaning_vi") or text).strip()
    if not zh:
        zh = text
    return {
        "keyword_zh": zh,
        "meaning_vi": vi,
        "question_type": str(res.get("question_type") or "HOW? (Cách làm)").strip(),
        "source": "Tự nhập",
        "seed_input": text,
    }
