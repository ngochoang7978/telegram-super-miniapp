"""3-column A4 editorial newspaper/brief DOCX builder (Times New Roman monochrome, full-width masthead, vertical column dividers, shaded callouts, Page X/Y footer)."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Tuple

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .browser_collector import BilibiliVideoData
from .social_collector import SocialVideoData
from .transcribe_translate import TranslatedComment


INLINE_TOKEN_RE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))")
TIMESTAMP_SEG_RE = re.compile(r"^\[([^\]]+)\]\s*(.+)$")
FONT_NAME = "Times New Roman"

# Monochrome editorial newspaper palette matching the 4-page reference brief
COLOR_BLACK = RGBColor(0x00, 0x00, 0x00)
COLOR_DARK = RGBColor(0x11, 0x11, 0x11)
COLOR_MUTED = RGBColor(0x44, 0x44, 0x44)

HEX_BORDER_DARK = "1A1A1A"
HEX_BORDER_SOFT = "444444"
HEX_SHADE_BOX = "F3F3F3"
HEX_SHADE_BAR = "EBEBEB"


def _fmt_compact_stat(val: int) -> str:
    n = int(val or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1_000:
        return f"{n / 1_000:.1f}K".replace(".0K", "K")
    return str(n)


def sanitize_docx_filename(
    title_vi: str,
    fallback_id: str,
    channel_name: str = "",
    views: int = 0,
    likes: int = 0,
    comments: int = 0,
) -> str:
    """Build filename: 'Tiêu đề - Tên kênh (lượt xem, Tim, Bình luận).docx'."""
    def _clean(raw: str, max_len: int) -> str:
        s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", (raw or "").strip())
        s = re.sub(r"\s+", " ", s).strip(" ._-")
        if len(s) > max_len:
            s = s[:max_len].rstrip(" ._-")
        return s

    title_part = _clean(title_vi, 72) or fallback_id
    ch_part = _clean(channel_name, 38)
    if ch_part.lower() in ("không rõ", "unknown", "none"):
        ch_part = ""

    stat_parts = []
    if int(views or 0) > 0:
        stat_parts.append(f"{_fmt_compact_stat(views)} view")
    if int(likes or 0) > 0:
        stat_parts.append(f"{_fmt_compact_stat(likes)} tim")
    if int(comments or 0) > 0:
        stat_parts.append(f"{_fmt_compact_stat(comments)} bl")

    name = title_part
    if ch_part:
        name = f"{name} - {ch_part}"
    if stat_parts:
        name = f"{name} ({', '.join(stat_parts)})"
    if len(name) > 155:
        name = name[:155].rstrip(" ._-(")
    return f"{name}.docx"


def _fmt_duration(seconds: int) -> str:
    mins, secs = divmod(max(0, seconds), 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"


def _set_rfonts(rpr: Any, font_name: str) -> None:
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(attr), font_name)


def _apply_font_to_style(
    style: Any,
    font_name: str,
    size_pt: float,
    bold: Optional[bool] = None,
    color: Optional[RGBColor] = None,
) -> None:
    style.font.name = font_name
    style.font.size = Pt(size_pt)
    if bold is not None:
        style.font.bold = bold
    if color is not None:
        style.font.color.rgb = color
    _set_rfonts(style.element.get_or_add_rPr(), font_name)


def _add_run(
    paragraph: Any,
    text: str,
    size_pt: float = 11.0,
    bold: bool = False,
    italic: bool = False,
    color: RGBColor = COLOR_DARK,
) -> Any:
    run = paragraph.add_run(text)
    run.bold = bold
    run.italic = italic
    run.font.name = FONT_NAME
    run.font.size = Pt(size_pt)
    run.font.color.rgb = color
    _set_rfonts(run._element.get_or_add_rPr(), FONT_NAME)
    return run


def _add_field(paragraph: Any, field_name: str, size_pt: float = 9.5, bold: bool = True, color: RGBColor = COLOR_DARK) -> None:
    """Insert a live Word field such as PAGE or NUMPAGES."""
    run = paragraph.add_run()
    run.bold = bold
    run.font.name = FONT_NAME
    run.font.size = Pt(size_pt)
    run.font.color.rgb = color
    _set_rfonts(run._element.get_or_add_rPr(), FONT_NAME)

    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_name} "
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")

    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(fld_end)


def _set_paragraph_borders(
    paragraph: Any,
    top: Optional[Tuple[str, str]] = None,
    bottom: Optional[Tuple[str, str]] = None,
) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = p_pr.find(qn("w:pBdr"))
    if p_bdr is None:
        p_bdr = OxmlElement("w:pBdr")
        p_pr.append(p_bdr)
    for side, spec in (("top", top), ("bottom", bottom)):
        if spec is None:
            continue
        sz, color = spec
        el = p_bdr.find(qn(f"w:{side}"))
        if el is None:
            el = OxmlElement(f"w:{side}")
            p_bdr.append(el)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), "3")
        el.set(qn("w:color"), color)


def _set_paragraph_shading(paragraph: Any, fill_hex: str) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    shd = p_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        p_pr.append(shd)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)


def _set_cell_shading(cell: Any, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)


def _set_table_borders(
    table: Any,
    top: Optional[Tuple[str, str]] = None,
    bottom: Optional[Tuple[str, str]] = None,
    left: Optional[Tuple[str, str]] = None,
    right: Optional[Tuple[str, str]] = None,
    inside_h: Optional[Tuple[str, str]] = None,
    inside_v: Optional[Tuple[str, str]] = None,
) -> None:
    tbl_pr = table._tbl.tblPr
    tbl_bdr = tbl_pr.find(qn("w:tblBorders"))
    if tbl_bdr is None:
        tbl_bdr = OxmlElement("w:tblBorders")
        tbl_pr.append(tbl_bdr)
    mapping = (
        ("top", top),
        ("bottom", bottom),
        ("left", left),
        ("right", right),
        ("insideH", inside_h),
        ("insideV", inside_v),
    )
    for side, spec in mapping:
        el = tbl_bdr.find(qn(f"w:{side}"))
        if el is None:
            el = OxmlElement(f"w:{side}")
            tbl_bdr.append(el)
        if spec is None:
            el.set(qn("w:val"), "none")
        else:
            sz, color = spec
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), sz)
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), color)


def _set_table_cell_margins(table: Any, top: int, bottom: int, left: int, right: int) -> None:
    tbl_pr = table._tbl.tblPr
    mar = tbl_pr.find(qn("w:tblCellMar"))
    if mar is None:
        mar = OxmlElement("w:tblCellMar")
        tbl_pr.append(mar)
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        el = mar.find(qn(f"w:{side}"))
        if el is None:
            el = OxmlElement(f"w:{side}")
            mar.append(el)
        el.set(qn("w:w"), str(val))
        el.set(qn("w:type"), "dxa")


def _set_table_width_pct(table: Any, col_pcts: List[int], total_cm: float) -> None:
    table.autofit = False
    tbl_pr = table._tbl.tblPr

    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), "5000")
    tbl_w.set(qn("w:type"), "pct")

    tbl_layout = tbl_pr.find(qn("w:tblLayout"))
    if tbl_layout is None:
        tbl_layout = OxmlElement("w:tblLayout")
        tbl_pr.append(tbl_layout)
    tbl_layout.set(qn("w:type"), "fixed")

    for row in table.rows:
        for idx, pct in enumerate(col_pcts):
            if idx >= len(row.cells):
                break
            cell = row.cells[idx]
            cell.width = Cm(total_cm * (pct / 100.0))
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = tc_pr.find(qn("w:tcW"))
            if tc_w is None:
                tc_w = OxmlElement("w:tcW")
                tc_pr.append(tc_w)
            tc_w.set(qn("w:w"), str(int(pct * 50)))
            tc_w.set(qn("w:type"), "pct")


def _configure_editorial_document(doc: Any, footer_title: str) -> None:
    """Configure A4 editorial page, 11pt monochrome Times New Roman typography, and running Trang X / Y footer."""
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(1.15)
    section.bottom_margin = Cm(1.15)
    section.left_margin = Cm(1.0)
    section.right_margin = Cm(1.0)
    section.footer_distance = Cm(0.55)
    section.header_distance = Cm(0.5)

    # Base Normal style: 11pt Times New Roman justified
    normal = doc.styles["Normal"]
    _apply_font_to_style(normal, FONT_NAME, 11.0, bold=False, color=COLOR_DARK)
    normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    normal.paragraph_format.line_spacing = 1.15
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(4.0)

    # Running footer matching the reference: top rule + italic title left + bold Trang X / Y right
    footer = section.footer
    footer.is_linked_to_previous = False
    if footer.paragraphs:
        p0 = footer.paragraphs[0]
        p0.paragraph_format.space_before = Pt(0)
        p0.paragraph_format.space_after = Pt(0)
    ft_tbl = footer.add_table(rows=1, cols=2, width=Cm(19.0))
    _set_table_borders(ft_tbl, top=("6", HEX_BORDER_SOFT))
    _set_table_cell_margins(ft_tbl, top=45, bottom=0, left=0, right=0)
    _set_table_width_pct(ft_tbl, [78, 22], total_cm=19.0)

    c_left, c_right = ft_tbl.rows[0].cells[0], ft_tbl.rows[0].cells[1]
    p_left = c_left.paragraphs[0]
    p_left.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_left.paragraph_format.space_before = Pt(0)
    p_left.paragraph_format.space_after = Pt(0)
    short_ft = footer_title if len(footer_title) <= 82 else footer_title[:79].rstrip() + "..."
    _add_run(p_left, short_ft, size_pt=9.5, italic=True, color=COLOR_MUTED)

    p_right = c_right.paragraphs[0]
    p_right.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_right.paragraph_format.space_before = Pt(0)
    p_right.paragraph_format.space_after = Pt(0)
    _add_run(p_right, "Trang ", size_pt=9.5, bold=True, color=COLOR_DARK)
    _add_field(p_right, "PAGE", size_pt=9.5, bold=True, color=COLOR_DARK)
    _add_run(p_right, " / ", size_pt=9.5, bold=True, color=COLOR_DARK)
    _add_field(p_right, "NUMPAGES", size_pt=9.5, bold=True, color=COLOR_DARK)


def _add_masthead_and_start_three_columns(
    doc: Any,
    platform_label: str,
    right_meta: str,
    headline: str,
    deck_line: str,
    info_label: str,
    info_lines: List[Tuple[str, str]],
    summary_vi: str = "",
) -> None:
    """Render full-width masthead + Video Info & Metrics + shaded Executive Summary box, then switch continuously to 3 columns."""
    # 1. Top eyebrow bar (thin top rule + thicker bottom rule)
    bar = doc.add_table(rows=1, cols=2)
    _set_table_borders(bar, top=("6", HEX_BORDER_DARK), bottom=("12", HEX_BORDER_DARK))
    _set_table_cell_margins(bar, top=35, bottom=35, left=0, right=0)
    _set_table_width_pct(bar, [55, 45], total_cm=19.0)

    p_l = bar.rows[0].cells[0].paragraphs[0]
    p_l.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_l.paragraph_format.space_before = Pt(0)
    p_l.paragraph_format.space_after = Pt(0)
    _add_run(p_l, platform_label.upper(), size_pt=9.0, bold=True, color=COLOR_DARK)

    p_r = bar.rows[0].cells[1].paragraphs[0]
    p_r.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_r.paragraph_format.space_before = Pt(0)
    p_r.paragraph_format.space_after = Pt(0)
    _add_run(p_r, right_meta.upper(), size_pt=9.0, bold=False, color=COLOR_MUTED)

    # 2. Main centered ALL CAPS newspaper headline
    p_h1 = doc.add_paragraph()
    p_h1.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_h1.paragraph_format.space_before = Pt(7)
    p_h1.paragraph_format.space_after = Pt(3)
    p_h1.paragraph_format.line_spacing = 1.08
    p_h1.paragraph_format.keep_with_next = True
    _add_run(p_h1, headline.upper(), size_pt=20.0, bold=True, color=COLOR_BLACK)

    # 3. Centered italic deck / subtitle with crisp bottom divider rule
    p_deck = doc.add_paragraph()
    p_deck.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_deck.paragraph_format.space_before = Pt(0)
    p_deck.paragraph_format.space_after = Pt(6)
    p_deck.paragraph_format.line_spacing = 1.15
    _set_paragraph_borders(p_deck, bottom=("10", HEX_BORDER_DARK))
    _add_run(p_deck, deck_line, size_pt=11.0, italic=True, color=COLOR_DARK)

    # 4. Compact Full-Width Video Info & Metrics strip
    info_box = doc.add_table(rows=1, cols=1)
    _set_table_borders(
        info_box,
        top=("4", HEX_BORDER_SOFT),
        bottom=("4", HEX_BORDER_SOFT),
        left=("4", HEX_BORDER_SOFT),
        right=("4", HEX_BORDER_SOFT),
    )
    _set_table_cell_margins(info_box, top=60, bottom=60, left=110, right=110)
    _set_table_width_pct(info_box, [100], total_cm=19.0)
    p_info = info_box.rows[0].cells[0].paragraphs[0]
    p_info.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p_info.paragraph_format.space_before = Pt(0)
    p_info.paragraph_format.space_after = Pt(0)
    p_info.paragraph_format.line_spacing = 1.15
    _add_run(p_info, f"{info_label.upper()}: ", size_pt=10.5, bold=True, color=COLOR_BLACK)
    for idx, (lbl, val) in enumerate(info_lines):
        if idx > 0:
            _add_run(p_info, "  ·  ", size_pt=10.5, color=COLOR_MUTED)
        if lbl:
            _add_run(p_info, f"{lbl}: ", size_pt=10.5, bold=True, color=COLOR_DARK)
        display_val = str(val)
        if display_val.startswith("http"):
            display_val = display_val.replace("/", "/\u200b")
        _add_run(p_info, display_val, size_pt=10.5, color=COLOR_DARK)

    # 5. Shaded Executive Summary box directly under Video Info & Metrics (matching "TÓM TẮT ĐIỀU HÀNH" on Page 1!)
    clean_summary = re.sub(r"\s+", " ", (summary_vi or "")).strip()
    if clean_summary:
        p_gap = doc.add_paragraph()
        p_gap.paragraph_format.space_before = Pt(0)
        p_gap.paragraph_format.space_after = Pt(2.5)

        sum_box = doc.add_table(rows=1, cols=1)
        _set_table_borders(
            sum_box,
            top=("8", HEX_BORDER_DARK),
            bottom=("8", HEX_BORDER_DARK),
            left=("8", HEX_BORDER_DARK),
            right=("8", HEX_BORDER_DARK),
        )
        _set_table_cell_margins(sum_box, top=80, bottom=80, left=130, right=130)
        _set_table_width_pct(sum_box, [100], total_cm=19.0)
        s_cell = sum_box.rows[0].cells[0]
        _set_cell_shading(s_cell, HEX_SHADE_BOX)

        p_sum = s_cell.paragraphs[0]
        p_sum.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p_sum.paragraph_format.space_before = Pt(0)
        p_sum.paragraph_format.space_after = Pt(0)
        p_sum.paragraph_format.line_spacing = 1.15
        _add_run(p_sum, "TÓM TẮT SƠ LƯỢC NỘI DUNG: ", size_pt=11.0, bold=True, color=COLOR_BLACK)
        _add_run(p_sum, clean_summary, size_pt=11.0, italic=True, color=COLOR_DARK)

    # Tiny spacer paragraph before continuous section break
    p_sp = doc.add_paragraph()
    p_sp.paragraph_format.space_before = Pt(0)
    p_sp.paragraph_format.space_after = Pt(4)

    # 6. Continuous Section Break -> 3 Equal Columns with vertical hairline separator lines!
    sec2 = doc.add_section(WD_SECTION.CONTINUOUS)
    sec2.page_width = Cm(21.0)
    sec2.page_height = Cm(29.7)
    sec2.top_margin = Cm(1.15)
    sec2.bottom_margin = Cm(1.15)
    sec2.left_margin = Cm(1.0)
    sec2.right_margin = Cm(1.0)
    sec2.footer.is_linked_to_previous = True

    sect_pr = sec2._sectPr
    cols = sect_pr.find(qn("w:cols"))
    if cols is None:
        cols = OxmlElement("w:cols")
        sect_pr.append(cols)
    cols.set(qn("w:num"), "3")
    cols.set(qn("w:space"), "200")  # ~0.35 cm crisp gutter so 11pt columns stay roomy (~6.1 cm each)
    cols.set(qn("w:equalWidth"), "1")
    cols.set(qn("w:sep"), "1")  # vertical hairline rule between columns!


def _add_part_heading(doc: Any, eyebrow: str, title: str) -> None:
    """Add an editorial Part Eyebrow + Bold Black Underlined Section Heading."""
    if eyebrow:
        p_eye = doc.add_paragraph()
        p_eye.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p_eye.paragraph_format.space_before = Pt(7)
        p_eye.paragraph_format.space_after = Pt(1)
        p_eye.paragraph_format.line_spacing = 1.05
        p_eye.paragraph_format.keep_with_next = True
        _add_run(p_eye, eyebrow.upper(), size_pt=9.0, bold=True, color=COLOR_MUTED)

    p_ttl = doc.add_paragraph()
    p_ttl.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_ttl.paragraph_format.space_before = Pt(0 if eyebrow else 7)
    p_ttl.paragraph_format.space_after = Pt(5)
    p_ttl.paragraph_format.line_spacing = 1.1
    p_ttl.paragraph_format.keep_with_next = True
    _set_paragraph_borders(p_ttl, bottom=("10", HEX_BORDER_DARK))
    _add_run(p_ttl, title, size_pt=13.0, bold=True, color=COLOR_BLACK)


def _add_shaded_subbanner(doc: Any, title: str) -> None:
    """Add a shaded subsection header bar (like 'Kịch bản 1' on Page 3)."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(7)
    p.paragraph_format.space_after = Pt(3.5)
    p.paragraph_format.line_spacing = 1.12
    p.paragraph_format.keep_with_next = True
    _set_paragraph_shading(p, HEX_SHADE_BAR)
    _set_paragraph_borders(p, top=("10", HEX_BORDER_DARK), bottom=("4", HEX_BORDER_DARK))
    _add_run(p, title, size_pt=11.5, bold=True, color=COLOR_BLACK)


def _add_callout_box(doc: Any, box_title: str, items: List[Tuple[str, str]]) -> None:
    """Add a crisp monochrome shaded callout box fitting 100% of one newspaper column (~6.08 cm)."""
    box = doc.add_table(rows=1, cols=1)
    _set_table_borders(
        box,
        top=("10", HEX_BORDER_DARK),
        bottom=("6", HEX_BORDER_DARK),
        left=("6", HEX_BORDER_DARK),
        right=("6", HEX_BORDER_DARK),
    )
    _set_table_cell_margins(box, top=60, bottom=60, left=85, right=85)
    _set_table_width_pct(box, [100], total_cm=6.05)
    cell = box.rows[0].cells[0]
    _set_cell_shading(cell, HEX_SHADE_BOX)

    p_hdr = cell.paragraphs[0]
    p_hdr.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_hdr.paragraph_format.space_before = Pt(0)
    p_hdr.paragraph_format.space_after = Pt(3)
    p_hdr.paragraph_format.line_spacing = 1.1
    p_hdr.paragraph_format.keep_with_next = True
    _add_run(p_hdr, box_title.upper(), size_pt=11.0, bold=True, color=COLOR_BLACK)

    for idx, (lead, body) in enumerate(items):
        p = cell.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(3 if idx < len(items) - 1 else 0)
        p.paragraph_format.line_spacing = 1.14
        if lead:
            _add_run(p, lead, size_pt=11.0, bold=True, color=COLOR_BLACK)
        if body:
            _add_formatted_runs(p, body, font_size=11.0)

    p_after = doc.add_paragraph()
    p_after.paragraph_format.space_before = Pt(0)
    p_after.paragraph_format.space_after = Pt(2.5)


def _add_square_bullet(doc: Any, text: str) -> None:
    """Add an editorial square bullet (▪) with crisp hanging indent at 11pt."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.left_indent = Cm(0.38)
    p.paragraph_format.first_line_indent = Cm(-0.38)
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(3.5)
    p.paragraph_format.line_spacing = 1.15
    _add_run(p, "▪ ", size_pt=10.5, bold=True, color=COLOR_BLACK)
    _add_formatted_runs(p, text, font_size=11.0)


def _add_closing_ornament(doc: Any) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(9)
    p.paragraph_format.space_after = Pt(0)
    _add_run(p, "— HẾT BẢN DỊCH —", size_pt=11.0, bold=True, color=COLOR_DARK)


def _count_segments(lines: List[str]) -> int:
    return sum(1 for ln in lines if ln.strip().startswith("### ["))


def build_complete_video_docx(
    video_data: BilibiliVideoData,
    title_vi: str,
    translated_markdown: str,
    top_comments: List[TranslatedComment],
    docx_path: Path,
    platform_name: str = "Bilibili",
    summary_vi: str = "",
) -> Path:
    """Write a 3-column A4 editorial newspaper DOCX (Masthead + Top 10 Comments Callout + Full Translation + Summary)."""
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()

    display_title = (title_vi or video_data.title or video_data.video_id).strip()
    _configure_editorial_document(doc, footer_title=display_title)

    lines = translated_markdown.splitlines()
    start_idx = 0
    for idx, ln in enumerate(lines[:6]):
        s = ln.strip()
        if s.startswith("# ") or "Tác giả / Kênh Bilibili:" in s or "Xem video gốc trên Bilibili" in s:
            start_idx = idx + 1
    body_lines = lines[start_idx:]
    seg_count = _count_segments(body_lines)

    pub_str = (
        datetime.fromtimestamp(video_data.pubdate).strftime("%Y-%m-%d %H:%M")
        if video_data.pubdate > 0
        else "Không rõ"
    )
    dur_str = _fmt_duration(video_data.duration_sec)
    right_meta = f"THỜI LƯỢNG {dur_str}  ·  BẢN DỊCH ĐẦY ĐỦ" + (f" ({seg_count} ĐOẠN)" if seg_count else "")

    deck_parts = [f"Kênh: {video_data.author or 'Không rõ'}", f"Ngày đăng: {pub_str}"]
    if video_data.views > 0:
        deck_parts.append(f"{video_data.views:,} lượt xem")
    deck_parts.append(f"{video_data.likes:,} tim")
    if video_data.total_comments > 0:
        deck_parts.append(f"{video_data.total_comments:,} bình luận")

    summary_items: List[Tuple[str, str]] = [
        ("Tiêu đề gốc", video_data.title),
        ("Mã video", video_data.video_id),
        ("Yêu thích", f"{video_data.favorites:,}"),
        ("Chia sẻ", f"{video_data.shares:,}"),
    ]
    if platform_name.lower() != "douyin" and video_data.coins > 0:
        summary_items.insert(2, ("Xu (Coin)", f"{video_data.coins:,}"))
    summary_items.append(("Link gốc", video_data.url))

    _add_masthead_and_start_three_columns(
        doc=doc,
        platform_label=f"BẢN DỊCH & PHÂN TÍCH VIDEO · {platform_name.upper()}",
        right_meta=right_meta,
        headline=display_title,
        deck_line=" — ".join(deck_parts),
        info_label="THÔNG TIN & CHỈ SỐ VIDEO",
        info_lines=summary_items,
        summary_vi=summary_vi,
    )

    # Part 1: Full Translation Body
    _add_part_heading(doc, "PHẦN 1 · NỘI DUNG CHI TIẾT", "Toàn Văn Bản Dịch Theo Dòng Thời Gian")
    _append_editorial_markdown(doc, body_lines, part_offset=1)

    # Final Callout Box: Top 10 Comments (if any)
    if top_comments:
        comment_items: List[Tuple[str, str]] = []
        for c in top_comments[:10]:
            lead = f"{c.rank}. [❤ {c.likes:,} tim · {c.author}] "
            comment_items.append((lead, c.vi_text))
        _add_callout_box(doc, f"TOP {min(10, len(top_comments))} BÌNH LUẬN NHIỀU TIM NHẤT", comment_items)

    _add_closing_ornament(doc)
    doc.save(str(docx_path))
    return docx_path


def build_social_video_docx(
    social_data: SocialVideoData,
    title_vi: str,
    content_markdown: str,
    method_label: str,
    docx_path: Path,
    summary_vi: str = "",
) -> Path:
    """Write a 3-column A4 editorial newspaper DOCX for YouTube/TikTok/Facebook/Douyin."""
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()

    display_title = (title_vi or social_data.title or social_data.video_id).strip()
    _configure_editorial_document(doc, footer_title=display_title)

    lines = content_markdown.splitlines()
    start_idx = 0
    for idx, ln in enumerate(lines[:4]):
        if ln.strip().startswith("# "):
            start_idx = idx + 1
    body_lines = lines[start_idx:]
    seg_count = _count_segments(body_lines)

    dur_str = _fmt_duration(social_data.duration_sec)
    right_meta = f"THỜI LƯỢNG {dur_str}  ·  BẢN ĐẦY ĐỦ" + (f" ({seg_count} ĐOẠN)" if seg_count else "")

    deck_parts = [f"Kênh: {social_data.author or 'Không rõ'}"]
    if social_data.pubdate_str and social_data.pubdate_str != "Không rõ":
        deck_parts.append(f"Ngày đăng: {social_data.pubdate_str}")
    if social_data.views:
        deck_parts.append(f"{social_data.views:,} lượt xem")
    if social_data.likes:
        deck_parts.append(f"{social_data.likes:,} tim")
    if social_data.total_comments:
        deck_parts.append(f"{social_data.total_comments:,} bình luận")

    summary_items: List[Tuple[str, str]] = [
        ("Nền tảng", social_data.platform),
        ("Tiêu đề gốc", social_data.title),
        ("Nguồn xử lý", method_label),
        ("Link gốc", social_data.url),
    ]

    _add_masthead_and_start_three_columns(
        doc=doc,
        platform_label=f"BẢN DỊCH & GHI CHÚ VIDEO · {social_data.platform.upper()}",
        right_meta=right_meta,
        headline=display_title,
        deck_line=" — ".join(deck_parts),
        info_label="THÔNG TIN & CHỈ SỐ VIDEO",
        info_lines=summary_items,
        summary_vi=summary_vi,
    )

    _add_part_heading(doc, "PHẦN 1 · NỘI DUNG CHI TIẾT", "Toàn Văn Lời Thoại & Bản Dịch Đầy Đủ")
    _append_editorial_markdown(doc, body_lines, part_offset=1)

    _add_closing_ornament(doc)
    doc.save(str(docx_path))
    return docx_path


def _format_segment_bracket(heading_txt: str) -> str:
    """Format '[00:38 - 01:42] Đoạn 1: Chủ đề' -> '[00:38 - 01:42 | ĐOẠN 1 — Chủ đề]' matching Page 3 style."""
    clean = _strip_md(heading_txt)
    m = TIMESTAMP_SEG_RE.match(clean)
    if not m:
        return clean
    ts = m.group(1).strip()
    rest = m.group(2).strip()
    if ":" in rest:
        seg_label, topic = rest.split(":", 1)
        return f"[{ts} | {seg_label.strip().upper()} — {topic.strip()}]"
    return f"[{ts} | {rest.upper()}]"


def _append_editorial_markdown(doc: Any, lines: List[str], part_offset: int = 1) -> None:
    """Render Markdown into 3-column editorial blocks: inline bold timestamps, part underlines, callout boxes, square bullets."""
    i = 0
    n = len(lines)
    part_num = part_offset

    while i < n:
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        # 1. Markdown table -> render as clean stacked editorial insight box (prevents cramped 3-col sub-tables inside narrow newspaper columns!)
        if stripped.startswith("|") and stripped.endswith("|"):
            t_lines: List[str] = []
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                t_lines.append(lines[i].strip())
                i += 1
            _add_editorial_table_cards(doc, t_lines)
            continue

        # 2. Final advice heading -> render as a monochrome shaded callout box!
        if stripped.startswith("### ") and "lời khuyên cuối cùng" in stripped.lower():
            advice_title = _strip_md(stripped[4:].strip()).replace("💡", "").strip(" :")
            i += 1
            advice_paras: List[str] = []
            while i < n:
                nxt = lines[i].strip()
                if not nxt:
                    i += 1
                    continue
                if nxt.startswith("#") or nxt.startswith("|"):
                    break
                advice_paras.append(nxt.lstrip("-* ").strip())
                i += 1
            if advice_paras:
                _add_callout_box(doc, advice_title or "LỜI KHUYÊN CUỐI CÙNG", [("", " ".join(advice_paras))])
            continue

        # 3. Timestamped H3 segment -> merge bold bracket directly into the lead of the next prose paragraph (Page 3 & 4 look!)
        if stripped.startswith("### "):
            raw_h3 = _strip_md(stripped[4:].strip())
            bracket = _format_segment_bracket(raw_h3)

            # Peek ahead to next non-empty line
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1

            if j < n and not lines[j].strip().startswith(("#", "-", "*", "|")):
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                p.paragraph_format.space_before = Pt(3)
                p.paragraph_format.space_after = Pt(4)
                p.paragraph_format.line_spacing = 1.15
                _add_run(p, bracket + " ", size_pt=11.0, bold=True, color=COLOR_BLACK)
                _add_formatted_runs(p, lines[j].strip(), font_size=11.0)
                i = j + 1
                continue
            else:
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                p.paragraph_format.space_before = Pt(5)
                p.paragraph_format.space_after = Pt(2.5)
                p.paragraph_format.keep_with_next = True
                _add_run(p, bracket, size_pt=11.0, bold=True, color=COLOR_BLACK)
                i += 1
                continue

        # 4. H2 / H1 major section headings -> editorial eyebrow + bold underlined heading
        if stripped.startswith("## ") or stripped.startswith("# "):
            heading_txt = _strip_md(re.sub(r"^#+\s*", "", stripped))
            if heading_txt.upper() not in {
                "NỘI DUNG DỊCH ĐẦY ĐỦ 100% THEO MẠCH VIDEO",
                "NỘI DUNG DỊCH ĐẦY ĐỦ",
            }:
                part_num += 1
                if "TỔNG KẾT" in heading_txt.upper():
                    _add_part_heading(doc, f"PHẦN {part_num} · ĐÚC KẾT GIÁ TRỊ", "Tổng Kết & Bài Học Cốt Lõi")
                else:
                    _add_shaded_subbanner(doc, heading_txt)
            i += 1
            continue

        # 5. Bullet points -> crisp square bullets (▪)
        if stripped.startswith("- ") or stripped.startswith("* "):
            _add_square_bullet(doc, stripped[2:].strip())
            i += 1
            continue

        # 6. Normal prose paragraph
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.15
        _add_formatted_runs(p, stripped, font_size=11.0)
        i += 1


def _add_editorial_table_cards(doc: Any, table_lines: List[str]) -> None:
    """Convert Markdown summary tables into sleek stacked editorial cards inside a shaded box (never overflows 3 columns)."""
    parsed_rows: List[List[str]] = []
    for raw in table_lines:
        cells = [c.strip() for c in raw.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c):
            continue
        parsed_rows.append(cells)
    if len(parsed_rows) < 2:
        return

    headers = [_strip_md(h) for h in parsed_rows[0]]
    card_items: List[Tuple[str, str]] = []
    for r_idx, row in enumerate(parsed_rows[1:], start=1):
        if not any(c.strip() for c in row):
            continue
        lead_val = _strip_md(row[0]) if row else f"Mục {r_idx}"
        details: List[str] = []
        for c_idx in range(1, len(row)):
            val = row[c_idx].strip()
            if not val:
                continue
            h_lbl = headers[c_idx] if c_idx < len(headers) and headers[c_idx] else ""
            details.append(f"**{h_lbl}:** {val}" if h_lbl else val)
        card_items.append((f"{r_idx}. {lead_val} — ", " · ".join(details)))

    if card_items:
        _add_callout_box(doc, "BẢNG TỔNG HỢP NHANH", card_items)


def _strip_md(text: str) -> str:
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text.strip()


def _add_formatted_runs(
    paragraph: Any,
    text: str,
    force_bold: bool = False,
    font_size: float = 11.0,
) -> None:
    def _emit(chunk: str, bold: bool = False, italic: bool = False) -> None:
        if not chunk:
            return
        _add_run(paragraph, chunk, size_pt=font_size, bold=(bold or force_bold), italic=italic, color=COLOR_DARK)

    pos = 0
    for match in INLINE_TOKEN_RE.finditer(text):
        if match.start() > pos:
            _emit(text[pos : match.start()])
        token = match.group(0)
        if token.startswith("**") and token.endswith("**"):
            _emit(token[2:-2], bold=True)
        elif token.startswith("*") and token.endswith("*"):
            _emit(token[1:-1], italic=True)
        elif token.startswith("[") and "](" in token and token.endswith(")"):
            m = re.match(r"\[([^\]]+)\]\(([^)]+)\)", token)
            _emit(f"{m.group(1)} ({m.group(2)})" if m else token)
        pos = match.end()
    if pos < len(text):
        _emit(text[pos:])
