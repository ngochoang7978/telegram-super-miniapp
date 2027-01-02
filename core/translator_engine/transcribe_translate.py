"""Ultra-light Gemini translator with long-video smart batching, anti-truncation repair, Groq Whisper ASR, and ffmpeg-compressed parallel Gemini Audio."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from .audio_optimizer import (
    AudioChunk,
    prepare_audio_chunks_for_gemini,
    transcribe_audio_with_groq,
)
from .browser_collector import BilibiliComment, BilibiliVideoData
from ..config import PROJECT_ROOT, Settings
from .natural_vn_skill import build_style_instruction
from .social_collector import SocialVideoData


DEFAULT_FALLBACK_MODELS = [
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

_COOLDOWN_FILE = PROJECT_ROOT / "data" / "model_cooldown.json"
_MODEL_COOLDOWN_UNTIL: Dict[str, float] = {}
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_BLOCK_HDR_RE = re.compile(r"^###\s*(?:\[[^\]]+\]\s*)?Đoạn\s+(\d+)\b", re.IGNORECASE | re.MULTILINE)


def _load_cooldowns() -> Dict[str, float]:
    global _MODEL_COOLDOWN_UNTIL
    if not _MODEL_COOLDOWN_UNTIL and _COOLDOWN_FILE.exists():
        try:
            raw = json.loads(_COOLDOWN_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                _MODEL_COOLDOWN_UNTIL = {str(k): float(v) for k, v in raw.items()}
        except Exception:
            pass
    return _MODEL_COOLDOWN_UNTIL


def _set_cooldown(model_name: str, seconds: float) -> None:
    cd = _load_cooldowns()
    cd[model_name] = time.time() + seconds
    try:
        _COOLDOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        _COOLDOWN_FILE.write_text(json.dumps(cd, indent=2), encoding="utf-8")
    except Exception:
        pass


@dataclass
class TranslatedComment:
    rank: int
    author: str
    likes: int
    ctime: int
    zh_text: str
    vi_text: str


def _candidate_models(primary: str) -> List[str]:
    cd = _load_cooldowns()
    ordered: List[str] = []
    for m in [primary] + DEFAULT_FALLBACK_MODELS:
        m = (m or "").strip()
        if m and m not in ordered:
            ordered.append(m)

    now = time.time()
    ready = [m for m in ordered if cd.get(m, 0.0) <= now]
    cooling = [m for m in ordered if cd.get(m, 0.0) > now]
    return ready + cooling


def _create_gemini_client(api_key: str) -> genai.Client:
    """Create Gemini client with attempts=1 (no slow hidden SDK retries on 503/429) and 120s hard timeout."""
    http_opts = types.HttpOptions(
        timeout=120_000,
        retry_options=types.HttpRetryOptions(attempts=1),
    )
    return genai.Client(api_key=api_key, http_options=http_opts)


def _generate_with_fallback(
    client: genai.Client,
    primary_model: str,
    contents: Any,
    temperature: float = 0.25,
    max_output_tokens: int = 65536,
) -> str:
    last_err: Optional[Exception] = None
    for model_name in _candidate_models(primary_model):
        configs: List[types.GenerateContentConfig] = []
        if "lite" not in model_name.lower():
            # 1) Prefer thinking_budget=0; 2) Fallback to ThinkingLevel.MINIMAL for Gemini 3.x models that reject budget=0
            configs.append(
                types.GenerateContentConfig(
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                )
            )
            configs.append(
                types.GenerateContentConfig(
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                    thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL),
                )
            )
        configs.append(types.GenerateContentConfig(temperature=temperature, max_output_tokens=max_output_tokens))
        configs.append(types.GenerateContentConfig(temperature=temperature))

        for cfg_obj in configs:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=cfg_obj,
                )
                text = (resp.text or "").strip()
                if text:
                    return text
                last_err = RuntimeError(f"Empty response from {model_name}")
                break
            except Exception as exc:
                err_s = str(exc)
                err_low = err_s.lower()
                if "400" in err_s or "INVALID_ARGUMENT" in err_s:
                    last_err = exc
                    continue
                if "429" in err_s or "RESOURCE_EXHAUSTED" in err_s:
                    _set_cooldown(model_name, 3600)
                    print(f"      -> {model_name} hết quota (429, tạm bỏ qua 60p) -> chuyển model dự phòng...")
                    last_err = exc
                    break
                if any(k in err_s for k in ("503", "UNAVAILABLE", "404", "NOT_FOUND", "500", "502", "504")) or any(
                    k in err_low for k in ("timed out", "timeout", "deadline exceeded", "overloaded")
                ):
                    _set_cooldown(model_name, 180)
                    print(f"      -> {model_name} tạm quá tải/timeout ({err_s[:65]}) -> nhảy ngay sang model dự phòng...")
                    last_err = exc
                    break
                raise
    if last_err:
        raise last_err
    raise RuntimeError("Không có model Gemini khả dụng.")


def _fmt_mmss(sec: float) -> str:
    total = max(0, int(sec))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _is_cjk_heavy(text: str) -> bool:
    if not text:
        return False
    sample = text[:2000]
    cjk_count = len(_CJK_RE.findall(sample))
    return cjk_count > len(sample) * 0.18


def _join_cue_texts(cues: List[Dict[str, Any]], cjk_mode: bool) -> str:
    """Compact fragmented subtitle lines into smooth prose to save 15-20% input tokens."""
    sep = "" if cjk_mode else " "
    pieces = [re.sub(r"\s+", " ", str(x.get("text") or "")).strip() for x in cues]
    joined = sep.join(p for p in pieces if p)
    return re.sub(r"\s{2,}", " ", joined).strip()


def _group_cues_into_blocks(
    cues: List[Dict[str, Any]],
    duration_hint_sec: float = 0.0,
) -> List[Dict[str, Any]]:
    """Adaptive block grouping: ~40s blocks for short videos (<10m), ~65s compact blocks for long videos (>=10m)."""
    if not cues:
        return []
    last_end = float(cues[-1].get("end") or cues[-1].get("start") or 0.0)
    total_dur = max(float(duration_hint_sec or 0.0), last_end)
    sample_text = " ".join(str(c.get("text") or "") for c in cues[:30])
    cjk_mode = _is_cjk_heavy(sample_text)

    if total_dur >= 600.0:
        # Video >= 10 minutes: group ~65s per section to save redundant heading/timestamp tokens
        target_sec = 65.0
        max_lines = 45
        max_chars = 650 if cjk_mode else 1500
    else:
        target_sec = 40.0
        max_lines = 22
        max_chars = 420 if cjk_mode else 950

    blocks: List[Dict[str, Any]] = []
    buf: List[Dict[str, Any]] = []
    buf_chars = 0

    for cue in cues:
        txt = str(cue.get("text") or "").strip()
        if not txt:
            continue
        if not buf:
            buf.append(cue)
            buf_chars = len(txt)
            continue
        elapsed = float(cue.get("end") or cue.get("start") or 0.0) - float(buf[0].get("start") or 0.0)
        if elapsed >= target_sec or len(buf) >= max_lines or (buf_chars + len(txt)) >= max_chars:
            blocks.append({
                "num": len(blocks) + 1,
                "start": float(buf[0].get("start") or 0.0),
                "end": float(buf[-1].get("end") or buf[-1].get("start") or 0.0),
                "text": _join_cue_texts(buf, cjk_mode),
            })
            buf = [cue]
            buf_chars = len(txt)
        else:
            buf.append(cue)
            buf_chars += len(txt)

    if buf:
        blocks.append({
            "num": len(blocks) + 1,
            "start": float(buf[0].get("start") or 0.0),
            "end": float(buf[-1].get("end") or buf[-1].get("start") or 0.0),
            "text": _join_cue_texts(buf, cjk_mode),
        })
    return blocks


def _build_smart_batches(blocks: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Keep 10-20 min videos in 1 single call; split >20 min videos into balanced 12-15 min parallel batches."""
    if not blocks:
        return []
    full_text = "".join(b["text"] for b in blocks)
    cjk_mode = _is_cjk_heavy(full_text)
    total_chars = len(full_text)

    single_char_limit = 5500 if cjk_mode else 16000
    single_block_limit = 22
    if total_chars <= single_char_limit and len(blocks) <= single_block_limit:
        return [blocks]

    batch_char_limit = 4000 if cjk_mode else 12000
    batch_block_limit = 14
    batches: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    cur_chars = 0

    for blk in blocks:
        blen = len(blk["text"])
        if cur and (len(cur) >= batch_block_limit or (cur_chars + blen) > batch_char_limit):
            batches.append(cur)
            cur = [blk]
            cur_chars = blen
        else:
            cur.append(blk)
            cur_chars += blen
    if cur:
        batches.append(cur)

    # Merge tiny trailing batch (< 3 blocks) into the previous batch so we never waste a call
    if len(batches) >= 2 and len(batches[-1]) <= 2:
        batches[-2].extend(batches[-1])
        batches.pop()
    return batches


def _format_blocks(blocks: List[Dict[str, Any]]) -> str:
    return "\n\n".join(
        f"[Đoạn {b['num']} | {_fmt_mmss(b['start'])} - {_fmt_mmss(b['end'])}]\n{b['text']}"
        for b in blocks
    )


def _format_compact_comments(comments: List[BilibiliComment]) -> str:
    """Compact token-saving input format (no redundant JSON keys, author, or likes)."""
    if not comments:
        return "(Không có bình luận)"
    lines = []
    for idx, c in enumerate(comments, start=1):
        clean_zh = re.sub(r"\s+", " ", c.zh_text).strip()
        lines.append(f"[C{idx}] {clean_zh}")
    return "\n".join(lines)


def _prev_batch_context(prev_batch: List[Dict[str, Any]]) -> str:
    """Extract last ~180 chars of previous batch so parallel workers stay consistent on pronouns & terminology."""
    if not prev_batch:
        return ""
    tail = prev_batch[-1]["text"].strip()
    if len(tail) > 180:
        tail = "..." + tail[-180:]
    return tail


def parse_delimited_translation(raw_text: str, fallback_title: str) -> Tuple[str, str, str, Dict[int, str]]:
    """Parse ===TITLE_VI=== / ===SUMMARY_VI=== / ===MARKDOWN=== / ===COMMENTS=== with 100% immunity to JSON/quote errors."""
    text = (raw_text or "").strip()

    def _between(start_tag: str, end_tags: List[str]) -> str:
        s_idx = text.find(start_tag)
        if s_idx == -1:
            return ""
        c_start = s_idx + len(start_tag)
        ends = [text.find(et, c_start) for et in end_tags if text.find(et, c_start) != -1]
        e_idx = min(ends) if ends else len(text)
        return text[c_start:e_idx].strip()

    title_vi = _between("===TITLE_VI===", ["===SUMMARY_VI===", "===MARKDOWN===", "===COMMENTS==="])
    summary_vi = _between("===SUMMARY_VI===", ["===MARKDOWN===", "===COMMENTS===", "===END==="])
    markdown = _between("===MARKDOWN===", ["===COMMENTS===", "===END==="])
    comments_raw = _between("===COMMENTS===", ["===END==="])

    if not markdown:
        markdown = text
    if not title_vi:
        m = re.search(r"^#\s+(.+)$", markdown, re.MULTILINE)
        title_vi = m.group(1).strip() if m else fallback_title
    title_vi = re.sub(r"^#+\s*|\*\*|\*", "", title_vi).strip() or fallback_title
    summary_vi = re.sub(r"\s+", " ", re.sub(r"^#+\s*", "", summary_vi)).strip()

    c_map: Dict[int, str] = {}
    if comments_raw:
        current_rank: Optional[int] = None
        buf: List[str] = []
        for line in comments_raw.splitlines():
            m = re.match(r"^\s*\[C(\d+)\]\s*(.*)$", line)
            if m:
                if current_rank is not None and buf:
                    c_map[current_rank] = "\n".join(buf).strip()
                current_rank = int(m.group(1))
                buf = [m.group(2).strip()] if m.group(2).strip() else []
            elif current_rank is not None and line.strip():
                buf.append(line.strip())
        if current_rank is not None and buf:
            c_map[current_rank] = "\n".join(buf).strip()

    return title_vi, summary_vi, markdown, c_map


def summarize_vietnamese_content(
    title: str,
    content_text: str,
    settings: Settings,
    client: Optional[genai.Client] = None,
) -> str:
    """Generate a concise 3-5 sentence executive overview of the full video using a compact sampled digest."""
    plain = re.sub(r"^#+\s*.*$", "", content_text or "", flags=re.MULTILINE)
    plain = re.sub(r"\s+", " ", plain).strip()
    if not plain:
        return ""

    if not settings.gemini_api_key:
        return (plain[:320].rsplit(" ", 1)[0] + "...") if len(plain) > 320 else plain

    # Build a compact ~6,000-char digest spanning start + middle + end so even 60-min videos use minimal tokens
    if len(plain) <= 6500:
        digest = plain
    else:
        mid = len(plain) // 2
        digest = (
            "[PHẦN ĐẦU]\n"
            + plain[:2300]
            + "\n\n[PHẦN GIỮA]\n"
            + plain[max(0, mid - 1150) : mid + 1150]
            + "\n\n[PHẦN CUỐI]\n"
            + plain[-2000:]
        )

    prompt = (
        "Hãy viết 1 đoạn TÓM TẮT SƠ LƯỢC nội dung chính của toàn bộ video dưới đây bằng tiếng Việt tự nhiên, súc tích.\n"
        "YÊU CẦU:\n"
        "- Đúng 1 đoạn văn liền mạch dài 3 đến 5 câu (khoảng 70–130 từ).\n"
        "- Nêu rõ: video nói về chủ đề gì, các luận điểm/nội dung trọng tâm chính và thông điệp/giá trị cốt lõi rút ra.\n"
        "- KHÔNG dùng gạch đầu dòng, KHÔNG tiêu đề, KHÔNG lời mở đầu kiểu 'Dưới đây là tóm tắt'. Chỉ trả về đúng đoạn văn tóm tắt.\n\n"
        f"Tiêu đề video: {title}\n\n"
        f"NỘI DUNG TRÍCH YẾU:\n{digest}"
    )
    try:
        cli = client or _create_gemini_client(settings.gemini_api_key)
        raw = _generate_with_fallback(cli, settings.gemini_model, prompt, temperature=0.2, max_output_tokens=450)
        cleaned = re.sub(r"\s+", " ", re.sub(r"^#+\s*|\*\*|\*", "", raw)).strip()
        if cleaned:
            return cleaned
    except Exception as exc:
        print(f"      -> Cảnh báo không tạo được tóm tắt đầu bài ({str(exc)[:70]}) -> dùng trích đoạn mở đầu.")
    return (plain[:320].rsplit(" ", 1)[0] + "...") if len(plain) > 320 else plain


def _repair_missing_blocks(
    client: genai.Client,
    markdown: str,
    blocks: List[Dict[str, Any]],
    video_title: str,
    settings: Settings,
    src_lang: str = "ngoại ngữ",
    natural_vn: bool = True,
) -> str:
    """Detect any skipped block numbers and surgically translate ONLY missing blocks, splicing them in order."""
    if not blocks or len(blocks) < 4:
        return markdown

    present = {int(m.group(1)) for m in _BLOCK_HDR_RE.finditer(markdown)}
    expected = [b["num"] for b in blocks]
    missing_nums = [n for n in expected if n not in present]

    # Only run surgical repair if a few blocks were dropped (not if model used a completely different heading style)
    if not missing_nums or not present or len(missing_nums) > max(6, len(blocks) // 2):
        return markdown

    missing_blocks = [b for b in blocks if b["num"] in set(missing_nums)]
    print(f"      -> Phát hiện thiếu {len(missing_blocks)} đoạn ({missing_nums}) -> dịch bù tự động...")
    repair_prompt = (
        f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN {len(missing_blocks)} đoạn lời thoại ({src_lang}) bị sót sau sang tiếng Việt.\n"
        f"{build_style_instruction(natural_vn)}\n"
        "- Mỗi đoạn bắt đầu CHÍNH XÁC bằng `### [MM:SS - MM:SS] Đoạn X` đúng số thứ tự đoạn.\n"
        "- TUYỆT ĐỐI KHÔNG tóm tắt, KHÔNG viết lời mở đầu hay kết luận. Không dùng `>`, HTML, LaTeX.\n\n"
        f"Tiêu đề video: {video_title}\n\n{_format_blocks(missing_blocks)}"
    )
    try:
        repaired_raw = _generate_with_fallback(client, settings.gemini_model, repair_prompt)
    except Exception:
        return markdown

    # Extract individual repaired sections by block number
    repaired_map: Dict[int, str] = {}
    matches = list(_BLOCK_HDR_RE.finditer(repaired_raw))
    for i, m in enumerate(matches):
        num = int(m.group(1))
        end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(repaired_raw)
        repaired_map[num] = repaired_raw[m.start() : end_pos].strip()

    if not repaired_map:
        return markdown

    # Separate body and summary section so repaired blocks land in exact numerical order before summary
    summary_match = re.search(r"^##\s+TỔNG KẾT\b", markdown, re.IGNORECASE | re.MULTILINE)
    body_part = markdown[: summary_match.start()].strip() if summary_match else markdown.strip()
    summary_part = markdown[summary_match.start() :].strip() if summary_match else ""

    existing_matches = list(_BLOCK_HDR_RE.finditer(body_part))
    if not existing_matches:
        return markdown

    prefix = body_part[: existing_matches[0].start()].strip()
    sections_map: Dict[int, str] = {}
    for i, m in enumerate(existing_matches):
        num = int(m.group(1))
        end_pos = existing_matches[i + 1].start() if i + 1 < len(existing_matches) else len(body_part)
        sections_map[num] = body_part[m.start() : end_pos].strip()

    for num, sec_text in repaired_map.items():
        if num not in sections_map:
            sections_map[num] = sec_text

    ordered_sections = [sections_map[k] for k in sorted(sections_map.keys())]
    rebuilt = "\n\n".join(([prefix] if prefix else []) + ordered_sections)
    if summary_part:
        rebuilt = rebuilt + "\n\n" + summary_part
    return rebuilt


def _summary_instruction() -> str:
    return (
        "KHÔNG viết phần tóm tắt sơ lược, KHÔNG viết phần Tổng kết hay Bài học rút ra, "
        "KHÔNG viết lời khuyên cuối cùng, KHÔNG dùng bảng, `>`, HTML hay LaTeX."
    )


_TRAILING_SUMMARY_RE = re.compile(
    r"^\s*#{1,3}\s*(?:💡\s*)?(?:TỔNG KẾT|BÀI HỌC|LỜI KHUYÊN CUỐI CÙNG)\b.*$",
    re.IGNORECASE | re.MULTILINE,
)
_INLINE_TS_LEAD_RE = re.compile(
    r"^\s*\[?\s*\d{1,2}:\d{2}(?::\d{2})?\s*[-–—]\s*\d{1,2}:\d{2}(?::\d{2})?\s*(?:\|\s*[^\]\n]+)?\]?\s*(?:Đoạn\s*\d+\s*[:—-]?\s*)?",
    re.IGNORECASE,
)


def merge_translation_into_continuous_prose(raw_md: str) -> str:
    """Strip segment/timestamp headers & trailing summaries, stitch broken sentences, and format pure continuous paragraphs."""
    text = (raw_md or "").strip()
    if not text:
        return ""

    # 1. Remove any trailing summary/lesson/advice section if a model emitted one
    m_sum = _TRAILING_SUMMARY_RE.search(text)
    if m_sum:
        text = text[: m_sum.start()].strip()

    # 2. Extract pure prose chunks (drop markdown headings, tables, horizontal rules)
    chunks: List[str] = []
    for raw_line in text.splitlines():
        ln = raw_line.strip()
        if not ln or ln == "---" or ln.startswith("#"):
            continue
        if ln.startswith("|") and ln.endswith("|"):
            continue
        ln = re.sub(r"^[-*•▪]\s+", "", ln)
        ln = _INLINE_TS_LEAD_RE.sub("", ln).strip()
        # Remove markdown bold/italic wrappers cleanly while keeping text intact
        ln = re.sub(r"\*\*([^*]+)\*\*", r"\1", ln)
        ln = re.sub(r"\*([^*]+)\*", r"\1", ln)
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            chunks.append(ln)

    if not chunks:
        return ""

    # 3. Stitch all chunks into one seamless flow (fixing any mid-sentence breaks between blocks)
    stitched_parts: List[str] = []
    for ch in chunks:
        if not stitched_parts:
            stitched_parts.append(ch)
            continue
        prev = stitched_parts[-1]
        if prev.endswith((".", "!", "?", "…", '."', '!"', '?"', ".”", "!”", "?”", ".'", "?'", "!'")):
            stitched_parts.append(ch)
        else:
            # Mid-sentence break across subtitle block -> join directly onto previous chunk
            stitched_parts[-1] = f"{prev} {ch}"

    full_flow = re.sub(r"\s+", " ", " ".join(stitched_parts)).strip()

    # 4. Split into natural sentences and group into balanced continuous paragraphs (~4-5 sentences / ~130 words)
    sentences = [s.strip() for s in re.findall(r'[^.!?…]+(?:[.!?…]+["”»\')\]]*)?', full_flow) if s.strip()]
    if len(sentences) <= 1:
        # Unpunctuated raw Vietnamese transcript fallback: wrap cleanly every ~130 words
        words = full_flow.split()
        if len(words) <= 145:
            return full_flow
        paras = [" ".join(words[i : i + 130]) for i in range(0, len(words), 130)]
        return "\n\n".join(paras)

    paragraphs: List[str] = []
    buf: List[str] = []
    buf_words = 0
    for sent in sentences:
        w = len(sent.split())
        if buf and (len(buf) >= 5 or (buf_words + w) >= 145):
            paragraphs.append(" ".join(buf))
            buf = [sent]
            buf_words = w
        else:
            buf.append(sent)
            buf_words += w
    if buf:
        if len(paragraphs) >= 1 and len(buf) == 1 and buf_words < 35:
            paragraphs[-1] = f"{paragraphs[-1]} {buf[0]}"
        else:
            paragraphs.append(" ".join(buf))

    return "\n\n".join(paragraphs)


def translate_video_with_gemini(
    video_data: BilibiliVideoData,
    settings: Settings,
    natural_vn: bool = True,
) -> Tuple[str, str, str, List[TranslatedComment]]:
    """Translate full Bilibili video + Top 10 comments (with optional Northern spoken anti-AI skill)."""
    if not settings.gemini_api_key:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong file .env.")

    client = _create_gemini_client(settings.gemini_api_key)
    top10 = sorted(video_data.comments, key=lambda c: c.likes, reverse=True)[:10]
    compact_comments = _format_compact_comments(top10)

    cues = list(video_data.bilibili_subtitles or [])

    # Case A: No Bilibili subtitles -> try Groq Whisper Turbo first (~90% fewer Gemini tokens!), else ffmpeg-optimized Gemini Audio
    if not cues:
        if not video_data.audio_path or not Path(video_data.audio_path).exists():
            raise RuntimeError("Video không có phụ đề lẫn file audio để dịch.")
        audio_path = Path(video_data.audio_path)
        if settings.groq_api_key:
            print("      -> Không có phụ đề sẵn: dùng Groq Whisper Turbo chép lời siêu tốc...")
            groq_res = transcribe_audio_with_groq(
                audio_path=audio_path,
                api_key=settings.groq_api_key,
                model=settings.groq_whisper_model,
                language_hint="zh",
                work_dir=audio_path.parent,
            )
            if groq_res and groq_res.cues:
                cues = groq_res.cues
                print(f"      -> Groq Whisper chép xong {len(cues)} câu thoại -> chuyển sang dịch chữ siêu tiết kiệm token!")
        if not cues:
            return _translate_via_gemini_audio(client, video_data, top10, compact_comments, settings, natural_vn=natural_vn)

    # Case B: Translate timestamped cues with adaptive blocks + smart batching + anti-truncation repair
    blocks = _group_cues_into_blocks(cues, duration_hint_sec=video_data.duration_sec)
    batches = _build_smart_batches(blocks)

    if len(batches) > 1:
        print(f"      -> Video dài ({len(blocks)} đoạn): chia {len(batches)} lô 12-15p chạy song song (0 lượt gọi thừa)...")
        title_vi, markdown, translated_comments = _translate_long_bili_batches(
            client, batches, top10, compact_comments, video_data, settings, natural_vn=natural_vn
        )
    else:
        total_blocks = len(blocks)
        prompt = (
            f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN {total_blocks} đoạn lời thoại tiếng Trung sang tiếng Việt liền mạch và dịch Top {len(top10)} bình luận.\n"
            f"{build_style_instruction(natural_vn)}\n"
            "QUY TẮC BẮT BUỘC:\n"
            f"- Trong ===MARKDOWN===, dịch lần lượt ĐỦ TẤT CẢ từ Đoạn 1 đến Đoạn {total_blocks}. "
            "Mỗi đoạn bắt đầu bằng `### [MM:SS - MM:SS] Đoạn X`, bên dưới trình bày trọn vẹn 100% mọi câu nói, câu chuyện, ví dụ, con số nối tiếp mạch nói tự nhiên. "
            "TUYỆT ĐỐI KHÔNG tóm tắt, KHÔNG rút gọn, KHÔNG bỏ sót đoạn nào.\n"
            f"- {_summary_instruction()}\n"
            "- Trong ===COMMENTS===, dịch tự nhiên từng bình luận đúng mã `[C1]`, `[C2]`...\n\n"
            "ĐỊNH DẠNG BẮT BUỘC:\n"
            "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn thu hút>\n"
            "===MARKDOWN===\n<Toàn văn từ Đoạn 1 đến Đoạn cuối>\n"
            "===COMMENTS===\n[C1] <Bản dịch bình luận 1>\n[C2] <Bản dịch bình luận 2>\n"
            "===END===\n\n"
            f"Tiêu đề gốc: {video_data.title}\n\n"
            f"LỜI THOẠI ({total_blocks} ĐOẠN):\n{_format_blocks(blocks)}\n\n"
            f"TOP {len(top10)} BÌNH LUẬN:\n{compact_comments}"
        )
        raw = _generate_with_fallback(client, settings.gemini_model, prompt)
        title_vi, _, markdown, c_map = parse_delimited_translation(raw, video_data.title)
        translated_comments = [
            TranslatedComment(rank=i, author=c.author, likes=c.likes, ctime=c.ctime, zh_text=c.zh_text, vi_text=c_map.get(i, c.zh_text))
            for i, c in enumerate(top10, start=1)
        ]

    markdown = _repair_missing_blocks(client, markdown, blocks, video_data.title, settings, src_lang="tiếng Trung", natural_vn=natural_vn)
    markdown = merge_translation_into_continuous_prose(markdown)
    return title_vi, "", markdown, translated_comments


def _translate_long_bili_batches(
    client: genai.Client,
    batches: List[List[Dict[str, Any]]],
    top10: List[BilibiliComment],
    compact_comments: str,
    video_data: BilibiliVideoData,
    settings: Settings,
    natural_vn: bool = True,
) -> Tuple[str, str, List[TranslatedComment]]:
    """Zero-overhead parallel batches: Batch 0 includes TITLE_VI + COMMENTS."""
    style_block = build_style_instruction(natural_vn)

    def _run_batch(idx: int) -> Tuple[int, str]:
        grp = batches[idx]
        a, b = grp[0]["num"], grp[-1]["num"]
        prev_ctx = _prev_batch_context(batches[idx - 1]) if idx > 0 else ""
        ctx_line = (
            f"NGỮ CẢNH ĐOẠN TRƯỚC (chỉ đọc để thống nhất xưng hô/thuật ngữ, KHÔNG dịch lại): {prev_ctx}\n\n"
            if prev_ctx
            else ""
        )

        if idx == 0:
            p = (
                f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN các đoạn từ Đoạn {a} đến Đoạn {b} sang tiếng Việt và dịch Top {len(top10)} bình luận.\n"
                f"{style_block}\n"
                f"- Trong ===MARKDOWN===, dịch đủ mọi đoạn từ Đoạn {a} đến Đoạn {b}, mỗi đoạn dùng tiêu đề `### [MM:SS - MM:SS] Đoạn X`.\n"
                f"- {_summary_instruction()}\n"
                "- Trong ===COMMENTS===, dịch tự nhiên từng bình luận đúng mã `[C1]`, `[C2]`...\n\n"
                "ĐỊNH DẠNG BẮT BUỘC:\n"
                "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn thu hút>\n"
                "===MARKDOWN===\n<Toàn văn từ Đoạn 1 đến hết lô này>\n"
                "===COMMENTS===\n[C1] <Bản dịch bình luận 1>\n"
                "===END===\n\n"
                f"Tiêu đề gốc: {video_data.title}\n\n{_format_blocks(grp)}\n\n"
                f"TOP {len(top10)} BÌNH LUẬN:\n{compact_comments}"
            )
            return idx, _generate_with_fallback(client, settings.gemini_model, p)

        p = (
            f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN các đoạn từ Đoạn {a} đến Đoạn {b} sang tiếng Việt.\n"
            f"{style_block}\n"
            f"- Đủ mọi đoạn từ Đoạn {a} đến Đoạn {b}, mỗi đoạn dùng tiêu đề `### [MM:SS - MM:SS] Đoạn X`.\n"
            "- TUYỆT ĐỐI KHÔNG tóm tắt, KHÔNG bỏ sót chi tiết/câu chuyện nào. Không viết lời mở đầu hay kết luận.\n"
            f"- {_summary_instruction()}\n\n"
            f"Tiêu đề video: {video_data.title}\n{ctx_line}{_format_blocks(grp)}"
        )
        return idx, _generate_with_fallback(client, settings.gemini_model, p)

    with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
        results = list(pool.map(_run_batch, range(len(batches))))
    results.sort(key=lambda x: x[0])

    title_vi, _, first_md, c_map = parse_delimited_translation(results[0][1], video_data.title)
    parts = [first_md] + [txt.strip() for _, txt in results[1:]]
    translated_comments = [
        TranslatedComment(rank=i, author=c.author, likes=c.likes, ctime=c.ctime, zh_text=c.zh_text, vi_text=c_map.get(i, c.zh_text))
        for i, c in enumerate(top10, start=1)
    ]
    return title_vi, "\n\n".join(parts), translated_comments


def _send_audio_part_to_gemini(
    client: genai.Client,
    chunk: AudioChunk,
    prompt: str,
    settings: Settings,
) -> str:
    size_mb = chunk.path.stat().st_size / (1024 * 1024)
    mime = _guess_audio_mime(chunk.path)
    uploaded_file = None
    try:
        if size_mb <= 18.0:
            part = types.Part.from_bytes(data=chunk.path.read_bytes(), mime_type=mime)
            contents: Any = [part, prompt]
        else:
            uploaded_file = client.files.upload(file=str(chunk.path), config={"mime_type": mime})
            contents = [uploaded_file, prompt]
        return _generate_with_fallback(client, settings.gemini_model, contents)
    finally:
        if uploaded_file is not None:
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass


def _translate_via_gemini_audio(
    client: genai.Client,
    video_data: BilibiliVideoData,
    top10: List[BilibiliComment],
    compact_comments: str,
    settings: Settings,
    natural_vn: bool = True,
) -> Tuple[str, str, str, List[TranslatedComment]]:
    """Fallback Gemini Audio with ffmpeg silence-trim + 1.25x speed (~35-45% fewer tokens) & parallel chunks for >12m audio."""
    audio_path = Path(video_data.audio_path)
    chunks = prepare_audio_chunks_for_gemini(audio_path, work_dir=audio_path.parent)
    opt_note = "nén im lặng + 1.25x" if chunks[0].compressed else "nguyên bản"
    print(f"      -> Dùng Gemini Audio ({len(chunks)} mảnh, {opt_note})...")
    style_block = build_style_instruction(natural_vn)

    if len(chunks) == 1:
        prompt = (
            "Hãy nghe TOÀN BỘ tệp âm thanh tiếng Trung đính kèm và dịch ĐẦY ĐỦ 100% NGUYÊN VĂN nội dung sang tiếng Việt thành các đoạn văn liền mạch, "
            f"đồng thời dịch Top {len(top10)} bình luận bên dưới.\n"
            f"{style_block}\n"
            "QUY TẮC BẮT BUỘC:\n"
            "- Trong ===MARKDOWN===, viết thuần các đoạn văn liền mạch từ đầu tới cuối (KHÔNG ghi mốc thời gian, KHÔNG đặt tiêu đề phụ, KHÔNG gạch đầu dòng), "
            "giữ TRỌN VẸN 100% mọi câu nói, câu chuyện, ví dụ, con số — TUYỆT ĐỐI KHÔNG tóm tắt hay bỏ sót.\n"
            f"- {_summary_instruction()}\n"
            "- Trong ===COMMENTS===, dịch tự nhiên từng bình luận đúng mã `[C1]`, `[C2]`...\n\n"
            "ĐỊNH DẠNG BẮT BUỘC:\n"
            "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn thu hút>\n"
            "===MARKDOWN===\n<Toàn văn bản dịch liền mạch đầy đủ>\n"
            "===COMMENTS===\n[C1] <Bản dịch bình luận 1>\n"
            "===END===\n\n"
            f"Tiêu đề gốc: {video_data.title}\n\n"
            f"TOP {len(top10)} BÌNH LUẬN:\n{compact_comments}"
        )
        raw = _send_audio_part_to_gemini(client, chunks[0], prompt, settings)
        title_vi, _, markdown, c_map = parse_delimited_translation(raw, video_data.title)
    else:
        def _run_chunk(idx: int) -> Tuple[int, str]:
            ch = chunks[idx]
            window = f"{_fmt_mmss(ch.orig_start_sec)} - {_fmt_mmss(ch.orig_end_sec)}"
            if idx == 0:
                p = (
                    f"Hãy nghe TOÀN BỘ tệp âm thanh phần {idx + 1}/{len(chunks)} (khung gốc {window}) và dịch ĐẦY ĐỦ 100% NGUYÊN VĂN tiếng Trung sang tiếng Việt liền mạch, "
                    f"đồng thời dịch Top {len(top10)} bình luận.\n"
                    f"{style_block}\n"
                    "- Viết thuần đoạn văn liền mạch, KHÔNG ghi mốc thời gian, KHÔNG đặt tiêu đề phụ. Dịch đủ 100%, KHÔNG tóm tắt.\n"
                    f"- {_summary_instruction()}\n\n"
                    "ĐỊNH DẠNG BẮT BUỘC:\n"
                    "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn thu hút>\n"
                    "===MARKDOWN===\n<Toàn văn bản dịch phần này>\n"
                    "===COMMENTS===\n[C1] <Bản dịch bình luận 1>\n"
                    "===END===\n\n"
                    f"Tiêu đề gốc: {video_data.title}\n\nTOP {len(top10)} BÌNH LUẬN:\n{compact_comments}"
                )
            else:
                p = (
                    f"Hãy nghe TOÀN BỘ tệp âm thanh phần {idx + 1}/{len(chunks)} (khung gốc {window}) và dịch ĐẦY ĐỦ 100% NGUYÊN VĂN tiếng Trung sang tiếng Việt liền mạch.\n"
                    f"{style_block}\n"
                    "- Viết thuần đoạn văn liền mạch, KHÔNG ghi mốc thời gian, KHÔNG đặt tiêu đề phụ. Dịch đủ 100%, KHÔNG tóm tắt.\n"
                    f"- {_summary_instruction()}\n\n"
                    f"Tiêu đề gốc: {video_data.title}"
                )
            return idx, _send_audio_part_to_gemini(client, ch, p, settings)

        with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
            res = list(pool.map(_run_chunk, range(len(chunks))))
        res.sort(key=lambda x: x[0])
        title_vi, _, first_md, c_map = parse_delimited_translation(res[0][1], video_data.title)
        markdown = "\n\n".join([first_md] + [txt.strip() for _, txt in res[1:]])

    markdown = merge_translation_into_continuous_prose(markdown)
    translated_comments = [
        TranslatedComment(rank=i, author=c.author, likes=c.likes, ctime=c.ctime, zh_text=c.zh_text, vi_text=c_map.get(i, c.zh_text))
        for i, c in enumerate(top10, start=1)
    ]
    return title_vi, "", markdown, translated_comments


def process_social_video_content(
    social_data: SocialVideoData,
    settings: Settings,
    clean_vi: bool = False,
    natural_vn: bool = True,
) -> Tuple[str, str, str, str]:
    """Process YouTube/TikTok/Facebook/Douyin -> (title_vi, summary_vi, content_md, method_label)."""
    cues = list(social_data.subtitles or [])
    is_vi = bool(social_data.is_vietnamese)
    src_lang = social_data.subtitle_lang or ""
    source_tag = f"Phụ đề sẵn ({src_lang})" if cues else ""

    # Tier 3A: No subtitles -> try Groq Whisper Turbo first! (0 Gemini translation tokens if Vietnamese, ~90% fewer if foreign!)
    if not cues and social_data.audio_path and Path(social_data.audio_path).exists() and settings.groq_api_key:
        audio_path = Path(social_data.audio_path)
        print("      -> Không có phụ đề sẵn: dùng Groq Whisper Turbo nghe siêu tốc...")
        groq_lang_hint = "zh" if social_data.platform.lower() == "douyin" else None
        groq_res = transcribe_audio_with_groq(
            audio_path=audio_path,
            api_key=settings.groq_api_key,
            model=settings.groq_whisper_model,
            language_hint=groq_lang_hint,
            work_dir=audio_path.parent,
        )
        if groq_res and groq_res.cues:
            cues = groq_res.cues
            is_vi = groq_res.is_vietnamese
            src_lang = groq_res.language
            source_tag = f"Groq Whisper ({src_lang})"
            print(f"      -> Groq Whisper nhận diện ngôn ngữ '{src_lang}' ({len(cues)} câu thoại)!")

    # Case 1: Vietnamese content -> if natural_vn=True, polish into Northern spoken anti-AI style; else 0-token raw prose!
    if cues and is_vi and not clean_vi:
        blocks = _group_cues_into_blocks(cues, duration_hint_sec=social_data.duration_sec)
        if natural_vn and settings.gemini_api_key:
            client = _create_gemini_client(settings.gemini_api_key)
            batches = _build_smart_batches(blocks)
            style_block = build_style_instruction(True)
            if len(batches) == 1:
                p = (
                    f"Viết lại ĐẦY ĐỦ 100% nội dung lời thoại tiếng Việt dưới đây (từ Đoạn 1 đến Đoạn {len(blocks)}) "
                    "để dọn sạch mùi AI, câu máy móc và chuyển thành văn nói đời thường miền Bắc tự nhiên.\n"
                    f"{style_block}\n"
                    "- Giữ ĐỦ 100% ý, ví dụ, câu chuyện, TUYỆT ĐỐI KHÔNG tóm tắt hay bỏ câu nào.\n"
                    "- Mỗi đoạn dùng tiêu đề `### [MM:SS - MM:SS] Đoạn X`.\n"
                    f"- {_summary_instruction()}\n\n"
                    f"Tiêu đề: {social_data.title}\n\n{_format_blocks(blocks)}"
                )
                polished = _generate_with_fallback(client, settings.gemini_model, p)
            else:
                def _polish_vi_batch(grp: List[Dict[str, Any]]) -> str:
                    a, b = grp[0]["num"], grp[-1]["num"]
                    p = (
                        f"Viết lại ĐẦY ĐỦ 100% lời thoại tiếng Việt từ Đoạn {a} đến Đoạn {b} sang văn nói đời thường miền Bắc, dọn sạch mùi AI.\n"
                        f"{style_block}\n"
                        "- Giữ ĐỦ 100% ý gốc, KHÔNG tóm tắt. Mỗi đoạn dùng `### [MM:SS - MM:SS] Đoạn X`.\n"
                        f"- {_summary_instruction()}\n\n{_format_blocks(grp)}"
                    )
                    return _generate_with_fallback(client, settings.gemini_model, p)

                with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
                    polished = "\n\n".join(pool.map(_polish_vi_batch, batches))
            polished = _repair_missing_blocks(client, polished, blocks, social_data.title, settings, src_lang="tiếng Việt", natural_vn=True)
            full_md = merge_translation_into_continuous_prose(polished)
            return social_data.title, "", full_md, f"{source_tag} → Giọng đời Miền Bắc (sạch mùi AI)"

        raw_flow = "\n\n".join(b["text"] for b in blocks)
        full_md = merge_translation_into_continuous_prose(raw_flow)
        return social_data.title, "", full_md, f"{source_tag} — Tiếng Việt nguyên bản (0 token)"

    if not settings.gemini_api_key:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong file .env.")
    client = _create_gemini_client(settings.gemini_api_key)

    # Case 2: Still no cues -> YouTube Native Gemini URL (0 cookies!) or Gemini Audio fallback
    if not cues:
        if social_data.use_gemini_native_url or (
            social_data.platform.lower() == "youtube" and (not social_data.audio_path or not Path(social_data.audio_path).exists())
        ):
            return _process_youtube_url_directly_with_gemini(client, social_data, settings, natural_vn=natural_vn)
        if not social_data.audio_path or not Path(social_data.audio_path).exists():
            raise RuntimeError("Không có phụ đề lẫn âm thanh để trích xuất nội dung.")
        return _process_social_audio_with_gemini(client, social_data, settings, natural_vn=natural_vn)

    blocks = _group_cues_into_blocks(cues, duration_hint_sec=social_data.duration_sec)

    # Case 3: Vietnamese cues with /clean -> add punctuation & headings cleanly (smart batching if long)
    if is_vi and clean_vi:
        batches = _build_smart_batches(blocks)
        if len(batches) == 1:
            prompt = (
                f"Hãy thêm dấu chấm, dấu phẩy, viết hoa chuẩn chính tả và chia tiểu mục cho {len(blocks)} đoạn lời thoại tiếng Việt dưới đây.\n"
                f"- Giữ NGUYÊN 100% nội dung lời nói từ Đoạn 1 đến Đoạn {len(blocks)}, TUYỆT ĐỐI KHÔNG tóm tắt hay bỏ câu nào.\n"
                "- Mỗi đoạn dùng tiêu đề `### [MM:SS - MM:SS] Đoạn X: <Chủ đề ngắn>`. Không dùng `>`, HTML, LaTeX.\n\n"
                f"Tiêu đề: {social_data.title}\n\n{_format_blocks(blocks)}"
            )
            cleaned_md = _generate_with_fallback(client, settings.gemini_model, prompt, temperature=0.15)
        else:
            def _clean_batch(grp: List[Dict[str, Any]]) -> str:
                a, b = grp[0]["num"], grp[-1]["num"]
                p = (
                    f"Thêm dấu câu, viết hoa chuẩn chính tả cho Đoạn {a} đến Đoạn {b} (tiếng Việt). "
                    "Giữ NGUYÊN 100% lời nói, KHÔNG tóm tắt. Mỗi đoạn dùng `### [MM:SS - MM:SS] Đoạn X: <Chủ đề ngắn>`.\n\n"
                    f"{_format_blocks(grp)}"
                )
                return _generate_with_fallback(client, settings.gemini_model, p, temperature=0.15)

            with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
                cleaned_md = "\n\n".join(pool.map(_clean_batch, batches))
        cleaned_md = merge_translation_into_continuous_prose(cleaned_md)
        return social_data.title, "", cleaned_md, f"{source_tag} — Tiếng Việt đã làm sạch dấu câu"

    # Case 4: Foreign cues -> smart single-call (<=20m) or zero-overhead parallel batches (>20m) + anti-truncation repair
    batches = _build_smart_batches(blocks)
    lang_label = src_lang or "ngoại ngữ"
    style_tag = " (Giọng đời Miền Bắc)" if natural_vn else ""

    if len(batches) > 1:
        print(f"      -> Video dài ({len(blocks)} đoạn): chia {len(batches)} lô 12-15p chạy song song...")
        title_vi, markdown = _translate_long_social_batches(client, batches, social_data, settings, lang_label, natural_vn=natural_vn)
        method_label = f"{source_tag} → Dịch song song {len(batches)} lô Gemini{style_tag}"
    else:
        total_b = len(blocks)
        prompt = (
            f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN {total_b} đoạn lời thoại ({lang_label}) dưới đây sang tiếng Việt liền mạch.\n"
            f"{build_style_instruction(natural_vn)}\n"
            "QUY TẮC BẮT BUỘC:\n"
            f"- Trong ===MARKDOWN===, dịch lần lượt ĐỦ TẤT CẢ từ Đoạn 1 đến Đoạn {total_b}. "
            "Mỗi đoạn bắt đầu bằng `### [MM:SS - MM:SS] Đoạn X`, bên dưới trình bày trọn vẹn 100% mọi câu nói, ví dụ, con số, lập luận nối tiếp mạch nói tự nhiên. "
            "TUYỆT ĐỐI KHÔNG tóm tắt, KHÔNG rút gọn, KHÔNG bỏ sót đoạn nào.\n"
            f"- {_summary_instruction()}\n\n"
            "ĐỊNH DẠNG BẮT BUỘC:\n"
            "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn đời thường>\n"
            "===MARKDOWN===\n<Toàn văn từ Đoạn 1 đến Đoạn cuối>\n"
            "===END===\n\n"
            f"Nền tảng: {social_data.platform} | Tiêu đề gốc: {social_data.title}\n\n"
            f"LỜI THOẠI ({total_b} ĐOẠN):\n{_format_blocks(blocks)}"
        )
        raw = _generate_with_fallback(client, settings.gemini_model, prompt)
        title_vi, _, markdown, _ = parse_delimited_translation(raw, social_data.title)
        method_label = f"{source_tag} → Dịch 1 lượt Gemini{style_tag}"

    markdown = _repair_missing_blocks(client, markdown, blocks, social_data.title, settings, src_lang=lang_label, natural_vn=natural_vn)
    markdown = merge_translation_into_continuous_prose(markdown)
    return title_vi, "", markdown, method_label


def _translate_long_social_batches(
    client: genai.Client,
    batches: List[List[Dict[str, Any]]],
    social_data: SocialVideoData,
    settings: Settings,
    src_lang: str,
    natural_vn: bool = True,
) -> Tuple[str, str]:
    """Zero-overhead parallel batches for YouTube/TikTok/Facebook."""
    style_block = build_style_instruction(natural_vn)

    def _run_batch(idx: int) -> Tuple[int, str]:
        grp = batches[idx]
        a, b = grp[0]["num"], grp[-1]["num"]
        prev_ctx = _prev_batch_context(batches[idx - 1]) if idx > 0 else ""
        ctx_line = (
            f"NGỮ CẢNH ĐOẠN TRƯỚC (chỉ đọc để thống nhất xưng hô/thuật ngữ, KHÔNG dịch lại): {prev_ctx}\n\n"
            if prev_ctx
            else ""
        )

        if idx == 0:
            p = (
                f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN các đoạn từ Đoạn {a} đến Đoạn {b} ({src_lang}) sang tiếng Việt.\n"
                f"{style_block}\n"
                f"- Trong ===MARKDOWN===, dịch đủ mọi đoạn từ Đoạn {a} đến Đoạn {b}, mỗi đoạn dùng tiêu đề `### [MM:SS - MM:SS] Đoạn X`.\n"
                f"- {_summary_instruction()}\n\n"
                "ĐỊNH DẠNG BẮT BUỘC:\n"
                "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn đời thường>\n"
                "===MARKDOWN===\n<Toàn văn từ Đoạn 1 đến hết lô này>\n"
                "===END===\n\n"
                f"Nền tảng: {social_data.platform} | Tiêu đề gốc: {social_data.title}\n\n{_format_blocks(grp)}"
            )
            return idx, _generate_with_fallback(client, settings.gemini_model, p)

        p = (
            f"Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN các đoạn từ Đoạn {a} đến Đoạn {b} ({src_lang}) sang tiếng Việt.\n"
            f"{style_block}\n"
            f"- Đủ mọi đoạn từ Đoạn {a} đến Đoạn {b}, mỗi đoạn dùng tiêu đề `### [MM:SS - MM:SS] Đoạn X`.\n"
            "- TUYỆT ĐỐI KHÔNG tóm tắt, KHÔNG bỏ sót chi tiết nào. Không viết mở đầu hay kết luận.\n"
            f"- {_summary_instruction()}\n\n"
            f"Tiêu đề gốc: {social_data.title}\n{ctx_line}{_format_blocks(grp)}"
        )
        return idx, _generate_with_fallback(client, settings.gemini_model, p)

    with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
        results = list(pool.map(_run_batch, range(len(batches))))
    results.sort(key=lambda x: x[0])

    title_vi, _, first_md, _ = parse_delimited_translation(results[0][1], social_data.title)
    parts = [first_md] + [txt.strip() for _, txt in results[1:]]
    return title_vi, "\n\n".join(parts)


def _guess_audio_mime(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".m4s": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".webm": "audio/webm",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".wav": "audio/wav",
    }.get(ext, "audio/mp4")


def _process_youtube_url_directly_with_gemini(
    client: genai.Client,
    social_data: SocialVideoData,
    settings: Settings,
    natural_vn: bool = True,
) -> Tuple[str, str, str, str]:
    """Read & translate public YouTube URL directly via Gemini Native URI (0 cookies, 0 downloads, 0 IP blocks)."""
    yt_url = f"https://www.youtube.com/watch?v={social_data.video_id}" if social_data.video_id else social_data.url
    print(f"      -> Gọi Gemini Native YouTube trực tiếp (0 cookies): {yt_url}")
    style_block = build_style_instruction(natural_vn)
    vi_rule = (
        "- Nếu người nói dùng TIẾNG VIỆT: giữ ĐỦ 100% ý nhưng viết lại theo đúng giọng nói đời thường miền Bắc (dọn sạch mùi AI/câu máy móc)."
        if natural_vn
        else "- Nếu người nói dùng TIẾNG VIỆT: chép lại ĐẦY ĐỦ 100% NGUYÊN VĂN lời nói tiếng Việt rõ ràng có dấu câu."
    )
    prompt = (
        "Hãy nghe và xem TOÀN BỘ video YouTube đính kèm từ đầu đến cuối, xử lý theo đúng ngôn ngữ người nói:\n"
        f"{vi_rule}\n"
        "- Nếu người nói dùng NGOẠI NGỮ (Anh, Trung, Nhật, Hàn...): dịch ĐẦY ĐỦ 100% nội dung sang tiếng Việt.\n"
        f"{style_block}\n"
        "QUY TẮC TRÌNH BÀY:\n"
        "- Viết thuần các đoạn văn liền mạch từ đầu tới cuối (KHÔNG ghi mốc thời gian, KHÔNG chia Đoạn 1/Đoạn 2, KHÔNG đặt tiêu đề phụ, KHÔNG gạch đầu dòng). "
        "TUYỆT ĐỐI KHÔNG tóm tắt hay bỏ sót phần nào.\n"
        f"- {_summary_instruction()}\n\n"
        "ĐỊNH DẠNG BẮT BUỘC:\n"
        "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn (giữ nguyên nếu tiêu đề gốc đã tiếng Việt)>\n"
        "===MARKDOWN===\n<Toàn văn nội dung liền mạch đầy đủ từ đầu đến cuối>\n"
        "===END===\n\n"
        f"Tiêu đề gốc: {social_data.title} | Kênh: {social_data.author or 'YouTube'}"
    )
    yt_part = types.Part.from_uri(file_uri=yt_url, mime_type="video/mp4")
    raw = _generate_with_fallback(client, settings.gemini_model, [yt_part, prompt])
    title_vi, _, markdown, _ = parse_delimited_translation(raw, social_data.title)
    markdown = merge_translation_into_continuous_prose(markdown)
    tag = " — Giọng đời Miền Bắc" if natural_vn else ""
    return title_vi, "", markdown, f"Gemini YouTube Trực Tiếp (0 cookies){tag}"


def _process_social_audio_with_gemini(
    client: genai.Client,
    social_data: SocialVideoData,
    settings: Settings,
    natural_vn: bool = True,
) -> Tuple[str, str, str, str]:
    """Fallback Gemini Audio for YouTube/TikTok/Facebook with ffmpeg silence-trim + 1.25x speed & parallel chunks."""
    audio_path = Path(social_data.audio_path)
    chunks = prepare_audio_chunks_for_gemini(audio_path, work_dir=audio_path.parent)
    opt_note = "nén im lặng + 1.25x" if chunks[0].compressed else "nguyên bản"
    print(f"      -> Gọi Gemini Audio ({len(chunks)} mảnh, {opt_note})...")
    style_block = build_style_instruction(natural_vn)
    vi_rule = (
        "- Nếu ngôn ngữ nói là TIẾNG VIỆT: giữ ĐỦ 100% ý nhưng chuyển sang giọng nói đời thường miền Bắc (dọn sạch mùi AI)."
        if natural_vn
        else "- Nếu ngôn ngữ nói là TIẾNG VIỆT: chép lại NGUYÊN VĂN 100% lời nói tiếng Việt rõ ràng có dấu câu."
    )

    if len(chunks) == 1:
        prompt = (
            "Hãy nghe TOÀN BỘ tệp âm thanh đính kèm và xử lý theo đúng ngôn ngữ người nói:\n"
            f"{vi_rule}\n"
            "- Nếu ngôn ngữ nói là NGOẠI NGỮ (Anh, Trung, Nhật, Hàn...): dịch ĐẦY ĐỦ 100% nội dung sang tiếng Việt.\n"
            f"{style_block}\n"
            "QUY TẮC TRÌNH BÀY:\n"
            "- Viết thuần các đoạn văn liền mạch từ đầu tới cuối (KHÔNG ghi mốc thời gian, KHÔNG chia Phần 1/Đoạn 1, KHÔNG đặt tiêu đề phụ). TUYỆT ĐỐI KHÔNG tóm tắt hay bỏ sót câu nào.\n"
            f"- {_summary_instruction()}\n\n"
            "ĐỊNH DẠNG BẮT BUỘC:\n"
            "===TITLE_VI===\n<Tiêu đề tiếng Việt ngắn gọn (nếu tiêu đề gốc đã tiếng Việt thì giữ nguyên)>\n"
            "===MARKDOWN===\n<Toàn văn nội dung liền mạch đầy đủ>\n"
            "===END===\n\n"
            f"Nền tảng: {social_data.platform} | Tiêu đề gốc: {social_data.title}"
        )
        raw = _send_audio_part_to_gemini(client, chunks[0], prompt, settings)
        title_vi, _, markdown, _ = parse_delimited_translation(raw, social_data.title)
        markdown = merge_translation_into_continuous_prose(markdown)
        return title_vi, "", markdown, f"Gemini Audio ({opt_note})"

    def _run_chunk(idx: int) -> Tuple[int, str]:
        ch = chunks[idx]
        window = f"{_fmt_mmss(ch.orig_start_sec)} - {_fmt_mmss(ch.orig_end_sec)}"
        lang_rule = (
            f"{vi_rule}\n"
            "- Nếu ngoại ngữ: dịch ĐẦY ĐỦ 100% nội dung sang tiếng Việt.\n"
            f"{style_block}\n"
            "- Viết thuần đoạn văn liền mạch, KHÔNG ghi mốc thời gian, KHÔNG đặt tiêu đề phụ. KHÔNG tóm tắt.\n"
        )
        if idx == 0:
            p = (
                f"Nghe phần {idx + 1}/{len(chunks)} (khung gốc {window}) của âm thanh đính kèm:\n{lang_rule}"
                f"- {_summary_instruction()}\n\n"
                "ĐỊNH DẠNG BẮT BUỘC:\n"
                "===TITLE_VI===\n<Tiêu đề tiếng Việt (giữ nguyên nếu đã tiếng Việt)>\n"
                "===MARKDOWN===\n<Toàn văn phần này>\n"
                "===END===\n\n"
                f"Nền tảng: {social_data.platform} | Tiêu đề gốc: {social_data.title}"
            )
        else:
            p = (
                f"Nghe phần {idx + 1}/{len(chunks)} (khung gốc {window}) của âm thanh đính kèm:\n{lang_rule}"
                f"- {_summary_instruction()}\n\n"
                f"Tiêu đề gốc: {social_data.title}"
            )
        return idx, _send_audio_part_to_gemini(client, ch, p, settings)

    with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
        res = list(pool.map(_run_chunk, range(len(chunks))))
    res.sort(key=lambda x: x[0])
    title_vi, _, first_md, _ = parse_delimited_translation(res[0][1], social_data.title)
    markdown = "\n\n".join([first_md] + [txt.strip() for _, txt in res[1:]])
    markdown = merge_translation_into_continuous_prose(markdown)
    return title_vi, "", markdown, f"Gemini Audio song song {len(chunks)} mảnh ({opt_note})"
