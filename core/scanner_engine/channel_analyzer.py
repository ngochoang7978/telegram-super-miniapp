"""Gemini strategic channel analyzer: precomputes metrics + 1-call deep 5-part Vietnamese report + Times New Roman .docx."""

from __future__ import annotations

import re
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor
from google import genai

from ..config import Settings
from .translator import _call_gemini

# Prefer full Flash models first for deep strategic analysis, falling back to Lite if needed
_ANALYSIS_PRIMARY_MODEL = "gemini-3.5-flash"


def _parse_duration_to_sec(raw: str) -> int:
    s = (raw or "").strip()
    if not s or not re.match(r"^\d+:\d+(?::\d+)?$", s):
        return 0
    parts = [int(x) for x in s.split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def _fmt_sec(sec: float) -> str:
    t = int(round(sec or 0))
    if t <= 0:
        return "Không rõ"
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _fmt_num(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1_000:
        return f"{n / 1_000:.1f}K".replace(".0K", "K")
    return str(n)


def compute_channel_metrics(videos: List[Dict[str, Any]], tz_hours: int = 7) -> Dict[str, Any]:
    """Compute quantitative KPIs across all scanned videos (supports 1 to 5,000+ videos in <5ms)."""
    n = len(videos)
    if n == 0:
        return {
            "total_videos": 0,
            "total_views": 0,
            "avg_views": 0,
            "median_views": 0,
            "max_views": 0,
            "viral_count": 0,
            "viral_rate_pct": 0.0,
            "avg_duration": "Không rõ",
            "posts_per_week": 0.0,
            "date_range": "Không rõ",
        }

    views_list = [int(v.get("views") or 0) for v in videos]
    nonzero_views = [v for v in views_list if v > 0]
    total_views = sum(views_list)
    avg_views = int(round(total_views / len(nonzero_views))) if nonzero_views else 0
    median_views = int(round(statistics.median(nonzero_views))) if nonzero_views else 0
    max_views = max(views_list) if views_list else 0

    viral_threshold = max(10_000, median_views * 3) if median_views > 0 else 10_000
    viral_count = sum(1 for v in nonzero_views if v >= viral_threshold)
    viral_rate = round((viral_count / len(nonzero_views)) * 100.0, 1) if nonzero_views else 0.0

    durs = [_parse_duration_to_sec(str(v.get("duration") or "")) for v in videos]
    valid_durs = [d for d in durs if d > 0]
    avg_dur_str = _fmt_sec(sum(valid_durs) / len(valid_durs)) if valid_durs else "Không rõ"

    ts_list = sorted(int(v.get("created") or 0) for v in videos if int(v.get("created") or 0) > 1_000_000_000)
    posts_per_week = 0.0
    date_range = "Không rõ"
    if len(ts_list) >= 2:
        tz = timezone(timedelta(hours=tz_hours))
        d_min = datetime.fromtimestamp(ts_list[0], tz=tz).strftime("%d/%m/%Y")
        d_max = datetime.fromtimestamp(ts_list[-1], tz=tz).strftime("%d/%m/%Y")
        date_range = f"{d_min} → {d_max}"
        span_days = max(1.0, (ts_list[-1] - ts_list[0]) / 86400.0)
        posts_per_week = round((len(ts_list) / span_days) * 7.0, 1)
    elif len(ts_list) == 1:
        tz = timezone(timedelta(hours=tz_hours))
        date_range = datetime.fromtimestamp(ts_list[0], tz=tz).strftime("%d/%m/%Y")

    return {
        "total_videos": n,
        "total_views": total_views,
        "avg_views": avg_views,
        "median_views": median_views,
        "max_views": max_views,
        "viral_threshold": viral_threshold,
        "viral_count": viral_count,
        "viral_rate_pct": viral_rate,
        "avg_duration": avg_dur_str,
        "posts_per_week": posts_per_week,
        "date_range": date_range,
    }


def _format_video_line(v: Dict[str, Any], idx: int) -> str:
    title = str(v.get("title_vi") or v.get("title_zh") or v.get("video_id") or "").strip().replace("\n", " ")[:150]
    views = int(v.get("views") or 0)
    dur = str(v.get("duration") or "").strip()
    dt = str(v.get("date_str") or "").strip()
    meta_parts = []
    if views > 0:
        meta_parts.append(f"{_fmt_num(views)} view")
    if dur:
        meta_parts.append(dur)
    if dt:
        meta_parts.append(dt)
    meta = f" [{' | '.join(meta_parts)}]" if meta_parts else ""
    return f"{idx}. {title}{meta}"


def _build_analysis_prompt(
    channel_name: str,
    platform: str,
    channel_url: str,
    videos: List[Dict[str, Any]],
    metrics: Dict[str, Any],
) -> str:
    # Smart stratified sample: Top 40 highest views + 30 newest + 20 lowest views (fits cleanly in 1 Gemini call!)
    by_views = sorted(videos, key=lambda x: (-int(x.get("views") or 0), int(x.get("scan_order") or 0)))
    top_40 = by_views[:40]
    used_ids = {str(v.get("video_id") or "") for v in top_40}

    by_time = sorted(
        videos,
        key=lambda x: (0 if int(x.get("created") or 0) > 0 else 1, -int(x.get("created") or 0), int(x.get("scan_order") or 0)),
    )
    newest_30 = [v for v in by_time if str(v.get("video_id") or "") not in used_ids][:30]
    used_ids.update(str(v.get("video_id") or "") for v in newest_30)

    low_candidates = [v for v in reversed(by_views) if str(v.get("video_id") or "") not in used_ids]
    lowest_20 = low_candidates[:20]

    top_block = "\n".join(_format_video_line(v, i + 1) for i, v in enumerate(top_40))
    new_block = "\n".join(_format_video_line(v, i + 1) for i, v in enumerate(newest_30))
    low_block = "\n".join(_format_video_line(v, i + 1) for i, v in enumerate(lowest_20))

    return f"""Bạn là chuyên gia chiến lược xây kênh video ngắn (TikTok/YouTube/Bilibili/Douyin) và phân tích nội dung thực chiến.
Hãy phân tích chuyên sâu kênh sau bằng tiếng Việt sắc bén, súc tích, có dẫn chứng cụ thể từ tiêu đề & số liệu thực tế (tránh lý thuyết sáo rỗng).

=== THÔNG TIN KÊNH ===
- Tên kênh: {channel_name}
- Nền tảng: {platform.upper()}
- Link: {channel_url or 'Không rõ'}
- Tổng số video đã quét: {metrics['total_videos']}
- Tổng lượt xem: {metrics['total_views']:,} | Trung bình: {metrics['avg_views']:,} | Trung vị: {metrics['median_views']:,} | Cao nhất: {metrics['max_views']:,}
- Số video viral (>= {metrics.get('viral_threshold', 10000):,} view): {metrics['viral_count']} ({metrics['viral_rate_pct']}%)
- Thời lượng trung bình: {metrics['avg_duration']}
- Tần suất đăng ước tính: {metrics['posts_per_week']} video/tuần | Khoảng thời gian: {metrics['date_range']}

=== TOP {len(top_40)} VIDEO NHIỀU VIEW NHẤT ===
{top_block or '(Không có dữ liệu)'}

=== {len(newest_30)} VIDEO MỚI NHẤT GẦN ĐÂY ===
{new_block or '(Không có dữ liệu)'}

=== {len(lowest_20)} VIDEO VIEW THẤP (ĐỂ ĐỐI CHIẾU TƯƠNG PHẢN) ===
{low_block or '(Không có dữ liệu)'}

=== YÊU CẦU CẤU TRÚC BÁO CÁO (BẮT BUỘC ĐỦ 5 PHẦN RÕ RÀNG BẰNG MARKDOWN) ===
## 1. Tổng quan & Chân dung kênh
- Định vị thương hiệu cá nhân/kênh, tệp khán giả mục tiêu (độ tuổi, nỗi đau, khao khát).
- Đánh giá sức khỏe kênh qua số liệu (tỷ lệ viral, mức độ ổn định view, nhịp đăng & độ dài tối ưu).

## 2. Phân tích Trụ cột Nội dung (Content Pillars)
- Chia nội dung kênh thành 3–5 trụ cột chính (ước lượng tỷ trọng % mỗi nhóm).
- Chỉ rõ trụ cột nào là "máy kéo view" mạnh nhất và trụ cột nào hay flop (dẫn chứng cụ thể).

## 3. Giải mã Công thức Viral
- Phân tích các mô-típ đặt tiêu đề, cấu trúc hook tâm lý, xung đột nhận thức hoặc từ khóa lặp lại ở nhóm Top view.
- So sánh sự khác biệt rõ rệt giữa nhóm video triệu view vs nhóm video view thấp.

## 4. Điểm yếu & Khoảng trống có thể vượt qua
- Chỉ ra 3–4 điểm hạn chế của kênh này mà kênh Việt Nam có thể làm sâu hơn, gần gũi hơn hoặc sắc bén hơn.

## 5. Đề xuất 8 Ý tưởng & Góc khai thác Việt hóa (cho kênh Lai Đặng - Về nhà lập nghiệp)
- Liệt kê 8 ý tưởng video cụ thể chắt lọc từ tinh hoa của kênh này, điều chỉnh phù hợp bối cảnh Việt Nam (về quê/lập nghiệp/tư duy kinh doanh/cuộc sống).
- Mỗi ý tưởng ghi rõ: **Tiêu đề gợi ý** · **Hook mở đầu 3 giây** · **Lý do dễ viral**.
"""


def analyze_channel_with_gemini(
    channel_key: str,
    channel_name: str,
    platform: str,
    channel_url: str,
    videos: List[Dict[str, Any]],
    settings: Settings,
) -> Dict[str, Any]:
    """Run 1-call strategic channel analysis via Gemini Flash and return structured report dict."""
    if not settings.gemini_api_key:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trên máy chủ.")
    if not videos:
        raise RuntimeError("Kênh chưa có dữ liệu video để phân tích.")

    metrics = compute_channel_metrics(videos, tz_hours=settings.timezone_offset_hours)
    prompt = _build_analysis_prompt(channel_name, platform, channel_url, videos, metrics)

    client = genai.Client(api_key=settings.gemini_api_key)
    report_md, model_used, in_tok, out_tok = _call_gemini(
        client=client,
        primary_model=_ANALYSIS_PRIMARY_MODEL,
        prompt_text=prompt,
        max_output_tokens=8192,
    )

    now_s = datetime.now(timezone(timedelta(hours=settings.timezone_offset_hours))).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "version": 1,
        "channel_key": channel_key,
        "channel_name": channel_name,
        "platform": platform,
        "channel_url": channel_url,
        "analyzed_videos_count": len(videos),
        "metrics": metrics,
        "report_md": report_md.strip(),
        "model_used": model_used,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "updated_at": now_s,
    }


def _set_cell_bg(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell, top=80, bottom=80, left=120, right=120) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for m, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{m}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _add_formatted_runs(p, text: str, base_size: float = 11.0, base_color: RGBColor = RGBColor(0x1F, 0x29, 0x37)) -> None:
    parts = re.split(r"(\*\*.*?\*\*)", text)
    for part in parts:
        if not part:
            continue
        is_bold = part.startswith("**") and part.endswith("**") and len(part) > 4
        clean = part[2:-2] if is_bold else part
        run = p.add_run(clean)
        run.font.name = "Times New Roman"
        run.font.size = Pt(base_size)
        run.bold = is_bold
        run.font.color.rgb = base_color


def build_channel_report_docx(report: Dict[str, Any], out_path: Path) -> Path:
    """Build a crisp 11pt Times New Roman .docx strategic report for Telegram delivery."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()

    for sec in doc.sections:
        sec.top_margin = Cm(1.8)
        sec.bottom_margin = Cm(1.8)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(11)

    ch_name = str(report.get("channel_name") or report.get("channel_key") or "Kênh")
    plat = str(report.get("platform") or "").upper()
    ch_url = str(report.get("channel_url") or "")
    upd = str(report.get("updated_at") or "")
    metrics = report.get("metrics") or {}

    # Header banner
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_title.paragraph_format.space_after = Pt(4)
    r_t = p_title.add_run(f"BÁO CÁO PHÂN TÍCH KÊNH: {ch_name}")
    r_t.font.name = "Times New Roman"
    r_t.font.size = Pt(15)
    r_t.bold = True
    r_t.font.color.rgb = RGBColor(0xAC, 0x12, 0x1E)

    p_sub = doc.add_paragraph()
    p_sub.paragraph_format.space_after = Pt(10)
    r_s = p_sub.add_run(
        f"Nền tảng: {plat}  |  Ngày phân tích: {upd}  |  Mẫu phân tích: {report.get('analyzed_videos_count', 0)} video"
        + (f"\nLink kênh: {ch_url}" if ch_url else "")
    )
    r_s.font.name = "Times New Roman"
    r_s.font.size = Pt(10.5)
    r_s.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

    # KPI Summary Table (4 columns x 2 rows)
    tbl = doc.add_table(rows=2, cols=4)
    tbl.style = "Table Grid"
    kpis = [
        ("Tổng video", f"{int(metrics.get('total_videos') or 0):,}"),
        ("View trung bình", _fmt_num(int(metrics.get("avg_views") or 0))),
        ("View cao nhất", _fmt_num(int(metrics.get("max_views") or 0))),
        ("Tỷ lệ Viral", f"{metrics.get('viral_rate_pct', 0)}% ({metrics.get('viral_count', 0)} video)"),
    ]
    for idx, (lbl, val) in enumerate(kpis):
        c0 = tbl.cell(0, idx)
        _set_cell_bg(c0, "AC121E")
        _set_cell_margins(c0, 60, 60, 90, 90)
        p0 = c0.paragraphs[0]
        p0.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r0 = p0.add_run(lbl)
        r0.font.name = "Times New Roman"
        r0.font.size = Pt(10)
        r0.bold = True
        r0.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

        c1 = tbl.cell(1, idx)
        _set_cell_bg(c1, "FDF5F5")
        _set_cell_margins(c1, 70, 70, 90, 90)
        p1 = c1.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r1 = p1.add_run(val)
        r1.font.name = "Times New Roman"
        r1.font.size = Pt(11)
        r1.bold = True
        r1.font.color.rgb = RGBColor(0x1F, 0x29, 0x37)

    doc.add_paragraph().paragraph_format.space_after = Pt(4)

    # Render Markdown body cleanly in Times New Roman 11pt
    report_md = str(report.get("report_md") or "")
    for raw_line in report_md.splitlines():
        line = raw_line.strip()
        if not line or line == "---":
            continue
        if line.startswith("## ") or line.startswith("# "):
            heading_txt = re.sub(r"^#+\s*", "", line).strip("* ")
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(heading_txt)
            r.font.name = "Times New Roman"
            r.font.size = Pt(12.5)
            r.bold = True
            r.font.color.rgb = RGBColor(0xAC, 0x12, 0x1E)
        elif line.startswith("### "):
            heading_txt = re.sub(r"^#+\s*", "", line).strip("* ")
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(heading_txt)
            r.font.name = "Times New Roman"
            r.font.size = Pt(11.5)
            r.bold = True
            r.font.color.rgb = RGBColor(0x1F, 0x29, 0x37)
        elif line.startswith("- ") or line.startswith("* "):
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(3)
            _add_formatted_runs(p, line[2:].strip(), base_size=11.0)
        else:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(4)
            _add_formatted_runs(p, line, base_size=11.0)

    doc.save(str(out_path))
    return out_path
