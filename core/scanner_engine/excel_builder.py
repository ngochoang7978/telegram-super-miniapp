"""Excel (.xlsx) builder for Bilibili channel scan results (8 columns, Vietnamese titles)."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .bilibili_scanner import ChannelScanResult


VN_TZ = timezone(timedelta(hours=7))
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean_excel_text(text: str) -> str:
    cleaned = _ILLEGAL_XML_RE.sub("", text or "")
    if cleaned.startswith("="):
        cleaned = "\u200b" + cleaned
    return cleaned


def _format_pubdate(ts: int) -> str:
    if not ts or ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d %H:%M")


def _safe_filename(name: str, max_len: int = 56) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\r\n\t]+', " ", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    return cleaned[:max_len].rstrip(" ._-") or "channel"


def _fmt_compact_stat(val: int) -> str:
    n = int(val or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1_000:
        return f"{n / 1_000:.1f}K".replace(".0K", "K")
    return str(n)


def _estimate_row_height(title: str) -> float:
    title_lines = max(1, math.ceil(len(title) / 52))
    return min(90.0, max(22.0, title_lines * 16.5 + 6.0))


def build_channel_excel(scan: ChannelScanResult, outputs_dir: Path) -> Path:
    headers: Sequence[str] = [
        "STT",
        "Tiêu đề (Tiếng Việt)",
        "Lượt xem / Tim",
        "Bình luận / Tương tác",
        "Ngày đăng",
        "Thời lượng",
        "Mã Video",
        "Link video",
    ]
    rows: List[List[Any]] = []
    for idx, v in enumerate(scan.videos, start=1):
        rows.append([
            idx,
            _clean_excel_text(v.title_vi or v.title_zh),
            int(v.views or 0),
            int(v.comments_count or 0),
            _format_pubdate(v.created),
            _clean_excel_text(v.duration),
            _clean_excel_text(v.bvid),
            v.url,
        ])

    plat_map = {"bilibili": "Bilibili", "douyin": "Douyin", "youtube": "YouTube", "tiktok": "TikTok", "facebook": "Facebook"}
    plat_label = plat_map.get(str(getattr(scan, "platform", "bilibili")).lower(), "Channel")
    ch_id = _safe_filename(str(getattr(scan, "channel_id", "") or scan.mid or "ch"), max_len=24)
    ch_display = _safe_filename(scan.channel_name_vi or scan.channel_name or ch_id, max_len=58)
    total_views = sum(int(v.views or 0) for v in scan.videos)
    total_comments = sum(int(v.comments_count or 0) for v in scan.videos)
    stat_parts = [f"{len(scan.videos)} video"]
    if total_views > 0:
        stat_parts.append(f"{_fmt_compact_stat(total_views)} view")
    if total_comments > 0:
        stat_parts.append(f"{_fmt_compact_stat(total_comments)} bl")
    fname = f"Quét kênh {plat_label} - {ch_display} ({', '.join(stat_parts)}).xlsx"
    out_path = outputs_dir / "scans" / fname
    out_path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "Danh sach Video"

    col_widths = [7, 56, 14, 18, 18, 12, 20, 44]
    header_fill = PatternFill(start_color="AC121E", end_color="AC121E", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    zebra_fill = PatternFill(start_color="FDF5F5", end_color="FDF5F5", fill_type="solid")
    base_font = Font(name="Calibri", size=10.5, color="111827")
    link_font = Font(name="Calibri", size=10.5, color="0563C1", underline="single")
    thin_side = Side(border_style="thin", color="D9E1EC")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(list(headers))
    ws.row_dimensions[1].height = 28
    for col_idx, width in enumerate(col_widths, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = cell_border
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    for idx, row_values in enumerate(rows, start=1):
        row_num = idx + 1
        title_vi = str(row_values[1] or "")
        url = str(row_values[7] or "")
        ws.append(row_values)
        is_zebra = (idx % 2 == 0)
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=row_num, column=col_idx)
            c.font = base_font
            c.border = cell_border
            if is_zebra:
                c.fill = zebra_fill
            if col_idx in (1, 5, 6, 7):
                c.alignment = Alignment(horizontal="center", vertical="center")
            elif col_idx in (3, 4):
                c.alignment = Alignment(horizontal="right", vertical="center")
                c.number_format = "#,##0"
            elif col_idx == 2:
                c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            elif col_idx == 8:
                c.alignment = Alignment(horizontal="left", vertical="center")
                if url.startswith("http"):
                    c.hyperlink = url
                    c.font = link_font
        ws.row_dimensions[row_num].height = _estimate_row_height(title_vi)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:H{len(rows) + 1}"
    wb.save(str(out_path))
    return out_path
