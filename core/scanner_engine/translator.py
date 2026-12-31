"""Ultra-low-token Gemini batch translator: packs ALL video titles into 1 single API call."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from ..config import PROJECT_ROOT, Settings


DEFAULT_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.7-flash",
]

MAX_CHARS_PER_CALL = 42000

_COOLDOWN_FILE = PROJECT_ROOT / "data" / "model_cooldown.json"
_MODEL_COOLDOWN_UNTIL: Dict[str, float] = {}

TranslateProgressCallback = Callable[[int, int], None]


@dataclass
class TranslationStats:
    api_calls: int = 0
    total_items: int = 0
    unique_items: int = 0
    model_used: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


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


def _candidate_models(primary: str) -> List[str]:
    cd = _load_cooldowns()
    # Prioritize ultra-fast Flash-Lite models for short title batch translation!
    ordered: List[str] = []
    for m in DEFAULT_FALLBACK_MODELS + [primary]:
        m = (m or "").strip()
        if m and m not in ordered:
            ordered.append(m)

    now = time.time()
    ready = [m for m in ordered if cd.get(m, 0.0) <= now]
    cooling = [m for m in ordered if cd.get(m, 0.0) > now]
    return ready + cooling


def _normalize_line(text: str) -> str:
    return re.sub(r"[\r\n\t]+", " ", (text or "")).strip()


def _call_gemini(
    client: genai.Client,
    primary_model: str,
    prompt_text: str,
    max_output_tokens: int = 65536,
) -> Tuple[str, str, int, int]:
    """Call Gemini with thinking_budget=0 for minimal tokens and automatic model fallback."""
    last_err: Optional[Exception] = None

    for model_name in _candidate_models(primary_model):
        configs: List[types.GenerateContentConfig] = []
        if "lite" not in model_name.lower():
            configs.append(
                types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=max_output_tokens,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                )
            )
        configs.append(
            types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=max_output_tokens,
            )
        )
        configs.append(types.GenerateContentConfig(temperature=0.2))

        for cfg_obj in configs:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt_text,
                    config=cfg_obj,
                )
                text = (resp.text or "").strip()
                if text:
                    usage = getattr(resp, "usage_metadata", None)
                    in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                    out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                    return text, model_name, in_tok, out_tok
                last_err = RuntimeError(f"Gemini trả về nội dung rỗng ({model_name}).")
                break
            except Exception as exc:
                err_s = str(exc)
                if "400" in err_s or "INVALID_ARGUMENT" in err_s:
                    last_err = exc
                    continue
                if "429" in err_s or "RESOURCE_EXHAUSTED" in err_s:
                    _set_cooldown(model_name, 3600)
                    last_err = exc
                    break
                if "404" in err_s or "NOT_FOUND" in err_s:
                    _set_cooldown(model_name, 86400)
                    last_err = exc
                    break
                last_err = exc
                break

    raise RuntimeError(f"Không gọi được Gemini API để dịch: {last_err}")


def _parse_keyed_lines(raw_output: str) -> Dict[int, str]:
    parsed: Dict[int, str] = {}
    for line in raw_output.splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("```"):
            continue
        m = re.match(r"^K(\d+)\s*\|\s*(.*)$", cleaned)
        if m:
            idx = int(m.group(1))
            val = m.group(2).strip()
            if val:
                parsed[idx] = val
    return parsed


def _pack_chunks(items: List[Tuple[int, str]], max_chars: int = MAX_CHARS_PER_CALL) -> List[List[Tuple[int, str]]]:
    chunks: List[List[Tuple[int, str]]] = []
    current: List[Tuple[int, str]] = []
    current_chars = 0

    for idx, text in items:
        line_len = len(f"K{idx}|{text}\n")
        if current and (current_chars + line_len) > max_chars:
            chunks.append(current)
            current = []
            current_chars = 0
        current.append((idx, text))
        current_chars += line_len

    if current:
        chunks.append(current)
    return chunks


_VI_DIACRITICS_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ]"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_BILINGUAL_SUFFIX_RE = re.compile(r"\(([^()]{2,})\)\s*$")


def has_chinese_chars(text: str) -> bool:
    return bool(_HAN_RE.search(text or ""))


def is_bilingual_channel_name(text: str) -> bool:
    """Return True if a Chinese channel name already has a Vietnamese translation in trailing parentheses."""
    s = _normalize_line(text)
    if not s or not has_chinese_chars(s):
        return False
    m = _BILINGUAL_SUFFIX_RE.search(s)
    if not m:
        return False
    inside = m.group(1).strip()
    return bool(inside) and not has_chinese_chars(inside)


def format_bilingual_channel_name(orig_name: str, translated_vi: str = "") -> str:
    """Format Chinese channel name as 'Tên gốc (Dịch nghĩa)', leaving non-Chinese or already-formatted names intact."""
    orig = _normalize_line(orig_name)
    if not orig:
        return ""
    if not has_chinese_chars(orig):
        return orig
    if is_bilingual_channel_name(orig):
        return orig

    vi = _normalize_line(translated_vi).strip(" \"'“”‘’()（）")
    if not vi:
        return orig
    # If model echoed 'Tên gốc (Nghĩa)', extract just the meaning inside parens
    if vi.startswith(orig):
        rem = vi[len(orig):].strip(" -–—:()（）")
        if rem and not has_chinese_chars(rem):
            vi = rem
    m_in = _BILINGUAL_SUFFIX_RE.search(vi)
    if has_chinese_chars(vi) and m_in and not has_chinese_chars(m_in.group(1)):
        vi = m_in.group(1).strip()
    if not vi or vi.lower() == orig.lower() or has_chinese_chars(vi):
        return orig
    return f"{orig} ({vi})"


def translate_chinese_channel_name(orig_name: str, settings: Settings) -> str:
    """Translate a single Chinese channel name to 'Tên gốc (Dịch nghĩa)' using Gemini Flash-Lite."""
    orig = _normalize_line(orig_name)
    if not orig or not has_chinese_chars(orig) or is_bilingual_channel_name(orig):
        return orig
    if not settings.gemini_api_key:
        return orig
    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        prompt = (
            "Dịch tên kênh tiếng Trung sau sang tiếng Việt ngắn gọn, tự nhiên "
            "(chỉ trả về đúng nghĩa tiếng Việt, không lặp lại chữ Trung, không ngoặc đơn, không giải thích):\n"
            f"{orig}"
        )
        raw_out, _, _, _ = _call_gemini(
            client=client,
            primary_model=settings.gemini_model,
            prompt_text=prompt,
            max_output_tokens=128,
        )
        first_line = (raw_out.splitlines()[0] if raw_out else "").strip()
        return format_bilingual_channel_name(orig, first_line)
    except Exception as exc:
        print(f"[ChannelNameTranslator] Warning translating '{orig}': {exc}")
        return orig


def translate_channel_names_batch(names: List[str], settings: Settings) -> Dict[str, str]:
    """Batch-translate multiple Chinese channel names in 1 Gemini Flash-Lite call -> {orig: 'orig (vi)'}."""
    unique: List[str] = []
    seen = set()
    for raw in names:
        n = _normalize_line(raw)
        if not n or n in seen or not has_chinese_chars(n) or is_bilingual_channel_name(n):
            continue
        seen.add(n)
        unique.append(n)
    if not unique or not settings.gemini_api_key:
        return {}

    indexed = [(i + 1, nm) for i, nm in enumerate(unique)]
    body = "\n".join(f"K{idx}|{nm}" for idx, nm in indexed)
    prompt = (
        "Dịch danh sách tên kênh tiếng Trung dưới đây sang tiếng Việt ngắn gọn, tự nhiên. "
        "Bắt buộc giữ nguyên mã K<số>| ở đầu mỗi dòng, chỉ viết nghĩa tiếng Việt sau dấu | "
        "(không lặp lại chữ Trung, không ngoặc đơn, không giải thích):\n"
        f"{body}"
    )
    client = genai.Client(api_key=settings.gemini_api_key)
    raw_out, _, _, _ = _call_gemini(
        client=client,
        primary_model=settings.gemini_model,
        prompt_text=prompt,
        max_output_tokens=4096,
    )
    parsed = _parse_keyed_lines(raw_out)
    result: Dict[str, str] = {}
    for idx, nm in indexed:
        vi = parsed.get(idx, "")
        if vi:
            result[nm] = format_bilingual_channel_name(nm, vi)
    return result


def _is_already_vietnamese(text: str) -> bool:
    s = (text or "").strip()
    if not s or _CJK_RE.search(s):
        return False
    return len(_VI_DIACRITICS_RE.findall(s)) >= 2


def _build_prompt(batch: List[Tuple[int, str]]) -> str:
    body = "\n".join(f"K{idx}|{text}" for idx, text in batch)
    return (
        "Dịch toàn bộ các dòng (tên kênh và tiêu đề video) dưới đây sang tiếng Việt tự nhiên, ngắn gọn "
        "(nếu dòng nào đã là tiếng Việt sẵn thì giữ nguyên). "
        "Bắt buộc giữ nguyên chính xác mã K<số>| ở đầu mỗi dòng, mỗi mục 1 dòng, "
        "không thêm lời giải thích hay định dạng markdown.\n"
        f"{body}"
    )


def _select_priority_video_indices(videos: List[Any], max_count: int) -> set:
    """Pick up to max_count highest-value videos: half newest + half highest-view."""
    n = len(videos)
    if max_count <= 0 or n <= max_count:
        return set(range(n))
    half = max_count // 2
    by_time = sorted(
        range(n),
        key=lambda i: (0 if int(getattr(videos[i], "created", 0) or 0) > 0 else 1, -int(getattr(videos[i], "created", 0) or 0), i),
    )
    selected = set(by_time[:half])
    by_views = sorted(range(n), key=lambda i: (-int(getattr(videos[i], "views", 0) or 0), i))
    for idx in by_views:
        if len(selected) >= max_count:
            break
        selected.add(idx)
    return selected


def translate_channel_content(
    scan: Any,
    settings: Settings,
    progress_cb: Optional[TranslateProgressCallback] = None,
    max_translate_titles: int = 0,
) -> TranslationStats:
    """Batch-translate channel name and video titles into Vietnamese in minimal Gemini calls."""
    if not settings.gemini_api_key:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trong file .env.")

    unique_texts: List[str] = []
    text_to_id: Dict[str, int] = {}
    total_items = 0
    title_refs: List[Optional[int]] = []
    allowed_indices = _select_priority_video_indices(scan.videos, max_translate_titles)

    def register(raw: str) -> Optional[int]:
        nonlocal total_items
        norm = _normalize_line(raw)
        if not norm:
            return None
        total_items += 1
        existing = text_to_id.get(norm)
        if existing is not None:
            return existing
        new_id = len(unique_texts) + 1
        text_to_id[norm] = new_id
        unique_texts.append(norm)
        return new_id

    channel_name_ref = None
    if not scan.channel_name_vi:
        if _is_already_vietnamese(scan.channel_name):
            scan.channel_name_vi = _normalize_line(scan.channel_name)
        else:
            channel_name_ref = register(scan.channel_name)

    for idx, v in enumerate(scan.videos):
        if idx not in allowed_indices or _is_already_vietnamese(v.title_zh):
            v.title_vi = _normalize_line(v.title_zh)
            title_refs.append(None)
        else:
            title_refs.append(register(v.title_zh))

    stats = TranslationStats(total_items=total_items, unique_items=len(unique_texts))
    if not unique_texts:
        return stats

    indexed_items = [(i + 1, txt) for i, txt in enumerate(unique_texts)]
    chunks = _pack_chunks(indexed_items, max_chars=MAX_CHARS_PER_CALL)

    client = genai.Client(api_key=settings.gemini_api_key)
    translated_map: Dict[int, str] = {}

    for chunk_idx, chunk in enumerate(chunks, start=1):
        if progress_cb:
            progress_cb(chunk_idx, len(chunks))
        raw_out, model_used, in_tok, out_tok = _call_gemini(
            client=client,
            primary_model=settings.gemini_model,
            prompt_text=_build_prompt(chunk),
        )
        stats.api_calls += 1
        stats.model_used = model_used
        stats.input_tokens += in_tok
        stats.output_tokens += out_tok
        translated_map.update(_parse_keyed_lines(raw_out))

    missing = [(idx, txt) for idx, txt in indexed_items if idx not in translated_map]
    if missing:
        for chunk in _pack_chunks(missing, max_chars=MAX_CHARS_PER_CALL):
            raw_out, model_used, in_tok, out_tok = _call_gemini(
                client=client,
                primary_model=settings.gemini_model,
                prompt_text=_build_prompt(chunk),
            )
            stats.api_calls += 1
            stats.model_used = model_used
            stats.input_tokens += in_tok
            stats.output_tokens += out_tok
            translated_map.update(_parse_keyed_lines(raw_out))

    if channel_name_ref is not None:
        raw_vi = translated_map.get(channel_name_ref, "")
        scan.channel_name_vi = format_bilingual_channel_name(scan.channel_name, raw_vi)
    elif not scan.channel_name_vi:
        scan.channel_name_vi = _normalize_line(scan.channel_name)
    elif has_chinese_chars(scan.channel_name) and not has_chinese_chars(scan.channel_name_vi):
        scan.channel_name_vi = format_bilingual_channel_name(scan.channel_name, scan.channel_name_vi)

    for v_idx, video in enumerate(scan.videos):
        tid = title_refs[v_idx]
        if tid is not None:
            video.title_vi = translated_map.get(tid, _normalize_line(video.title_zh))
        elif not video.title_vi:
            video.title_vi = _normalize_line(video.title_zh)

    return stats
