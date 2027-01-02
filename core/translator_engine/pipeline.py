"""Unified ultra-lean multi-platform pipeline: Bilibili, Douyin, YouTube, TikTok, Facebook -> 1 Times New Roman DOCX."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from .browser_collector import collect_bilibili_video
from ..config import Settings, get_settings
from .dedup_store import (
    find_duplicate_by_raw_text,
    find_duplicate_video,
    record_processed_video,
    resolve_bilingual_channel_name,
)
from .docx_builder import build_complete_video_docx, build_social_video_docx, sanitize_docx_filename
from .douyin_collector import collect_douyin_video
from .social_collector import collect_social_video
from .transcribe_translate import process_social_video_content, translate_video_with_gemini
from .url_router import route_video_input


@dataclass
class PipelineOutputs:
    platform: str
    video_id: str
    title: str
    title_vi: str
    docx_path: Optional[Path]
    from_cache: bool = False
    skipped_duplicate: bool = False
    processed_at: str = ""
    summary_vi: str = ""
    content_md: str = ""
    cache_key: str = ""
    author: str = ""
    channel_id: str = ""
    channel_url: str = ""


def run_pipeline(
    raw_input: str,
    settings: Optional[Settings] = None,
    force: bool = False,
    clean_vi: bool = False,
    natural_vn: bool = True,
) -> PipelineOutputs:
    """Route link across Bilibili/Douyin/YouTube/TikTok/Facebook -> dedup filter -> 1 DOCX."""
    cfg = settings or get_settings()

    # 1A. Ultra-fast pre-redirect duplicate check via normalized URL alias (<1ms, 0 network)
    if not force and not clean_vi:
        dup_fast = find_duplicate_by_raw_text(raw_input, cfg)
        if dup_fast is not None:
            print(
                f"[LỌC TRÙNG] {dup_fast.platform.upper()}/{dup_fast.video_id} đã tải lúc {dup_fast.updated_at} "
                "-> bỏ qua không tải lại (0 MB, 0 token)!"
            )
            return PipelineOutputs(
                platform=dup_fast.platform,
                video_id=dup_fast.video_id,
                title=dup_fast.title,
                title_vi=dup_fast.title_vi,
                docx_path=dup_fast.docx_path,
                from_cache=True,
                skipped_duplicate=True,
                processed_at=dup_fast.updated_at,
            )

    routed = route_video_input(raw_input)

    # 1B. Full 3-layer duplicate check by canonical platform+video_id / alias / disk folder
    if not force and not clean_vi:
        dup = find_duplicate_video(raw_input, routed, cfg)
        if dup is not None:
            print(
                f"[LỌC TRÙNG] {dup.platform.upper()}/{dup.video_id} đã tải lúc {dup.updated_at} "
                f"(khớp qua {dup.matched_by}) -> bỏ qua không tải lại (0 MB, 0 token)!"
            )
            return PipelineOutputs(
                platform=dup.platform,
                video_id=dup.video_id,
                title=dup.title,
                title_vi=dup.title_vi,
                docx_path=dup.docx_path,
                from_cache=True,
                skipped_duplicate=True,
                processed_at=dup.updated_at,
            )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    work_dir = cfg.data_dir / f"_tmp_{routed.cache_key}_{stamp}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        if routed.platform == "bilibili":
            if not cfg.gemini_api_key:
                raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trong file .env.")
            print(f"[1/3] [Bilibili] Lấy thông tin, Top bình luận & phụ đề: {routed.resolved_url}")
            video_data = collect_bilibili_video(routed.resolved_url, routed.video_id, work_dir, cfg)
            video_data.author = resolve_bilingual_channel_name(
                cfg, "bilibili", video_data.channel_id, video_data.author, video_data.channel_url
            )

            print("[2/3] [Bilibili] Dịch đầy đủ 100% + Top 10 bình luận bằng Gemini...")
            title_vi, summary_vi, translated_md, top_comments = translate_video_with_gemini(
                video_data, cfg, natural_vn=natural_vn
            )

            print("[3/3] Xuất 1 file .docx trọn gói (báo chí 3 cột Times New Roman)...")
            docx_filename = sanitize_docx_filename(
                title_vi,
                routed.video_id,
                channel_name=video_data.author,
                views=video_data.views,
                likes=video_data.likes,
                comments=video_data.total_comments,
            )
            out_dir = cfg.outputs_dir / routed.cache_key
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)
            out_dir.mkdir(parents=True, exist_ok=True)

            docx_path = out_dir / docx_filename
            build_complete_video_docx(
                video_data,
                title_vi,
                translated_md,
                top_comments,
                docx_path,
                platform_name="Bilibili",
                summary_vi=summary_vi,
            )
            orig_title = video_data.title
            final_content_md = translated_md
            meta_author = video_data.author
            meta_channel_id = video_data.channel_id
            meta_channel_url = video_data.channel_url
            meta_views = video_data.views
            meta_likes = video_data.likes
            meta_comments = video_data.total_comments
            meta_duration = video_data.duration_sec
        elif routed.platform == "douyin":
            if not cfg.gemini_api_key:
                raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trong file .env.")
            print(f"[1/3] [Douyin] Tải audio đa luồng tốc độ cao (không mở Chrome, dự phòng fdown.vn): {routed.resolved_url}")
            social_data = collect_douyin_video(routed.raw_input, routed.resolved_url, routed.video_id, work_dir)
            social_data.author = resolve_bilingual_channel_name(
                cfg, "douyin", social_data.channel_id, social_data.author, social_data.channel_url
            )

            print("[2/3] [Douyin] Nghe tiếng Trung (Groq Whisper) & dịch đầy đủ 100%...")
            title_vi, summary_vi, content_md, method_label = process_social_video_content(
                social_data, cfg, clean_vi=False, natural_vn=natural_vn
            )

            print("[3/3] Xuất 1 file .docx trọn gói (báo chí 3 cột Times New Roman)...")
            docx_filename = sanitize_docx_filename(
                title_vi,
                routed.cache_key,
                channel_name=social_data.author,
                views=social_data.views,
                likes=social_data.likes,
                comments=social_data.total_comments,
            )
            out_dir = cfg.outputs_dir / routed.cache_key
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)
            out_dir.mkdir(parents=True, exist_ok=True)

            docx_path = out_dir / docx_filename
            build_social_video_docx(social_data, title_vi, content_md, method_label, docx_path, summary_vi=summary_vi)
            orig_title = social_data.title
            final_content_md = content_md
            meta_author = social_data.author
            meta_channel_id = social_data.channel_id
            meta_channel_url = social_data.channel_url
            meta_views = social_data.views
            meta_likes = social_data.likes
            meta_comments = social_data.total_comments
            meta_duration = social_data.duration_sec
        else:
            print(f"[1/3] [{routed.platform.upper()}] Lấy phụ đề (hoặc audio siêu nhẹ): {routed.resolved_url}")
            social_data = collect_social_video(routed.platform, routed.resolved_url, routed.video_id, work_dir, settings=cfg)
            social_data.author = resolve_bilingual_channel_name(
                cfg, routed.platform, social_data.channel_id, social_data.author, social_data.channel_url
            )

            print(f"[2/3] [{routed.platform.upper()}] Xử lý nội dung liền mạch...")
            title_vi, summary_vi, content_md, method_label = process_social_video_content(
                social_data, cfg, clean_vi=clean_vi, natural_vn=natural_vn
            )

            print("[3/3] Xuất 1 file .docx trọn gói (báo chí 3 cột Times New Roman)...")
            docx_filename = sanitize_docx_filename(
                title_vi,
                routed.cache_key,
                channel_name=social_data.author,
                views=social_data.views,
                likes=social_data.likes,
                comments=social_data.total_comments,
            )
            out_dir = cfg.outputs_dir / routed.cache_key
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)
            out_dir.mkdir(parents=True, exist_ok=True)

            docx_path = out_dir / docx_filename
            build_social_video_docx(social_data, title_vi, content_md, method_label, docx_path, summary_vi=summary_vi)
            orig_title = social_data.title
            final_content_md = content_md
            meta_author = social_data.author
            meta_channel_id = social_data.channel_id
            meta_channel_url = social_data.channel_url
            meta_views = social_data.views
            meta_likes = social_data.likes
            meta_comments = social_data.total_comments
            meta_duration = social_data.duration_sec

        record_processed_video(
            routed,
            raw_input,
            orig_title,
            title_vi,
            docx_path,
            cfg,
            summary_vi=summary_vi,
            content_md=final_content_md,
            author=meta_author,
            views=meta_views,
            likes=meta_likes,
            comments=meta_comments,
            duration_sec=meta_duration,
            channel_id=meta_channel_id,
            channel_url=meta_channel_url,
        )
        print(f"Hoàn tất! File kết quả: {docx_path}")

        return PipelineOutputs(
            platform=routed.platform,
            video_id=routed.video_id,
            title=orig_title,
            title_vi=title_vi,
            docx_path=docx_path,
            from_cache=False,
            skipped_duplicate=False,
            processed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            summary_vi=summary_vi,
            content_md=final_content_md,
            cache_key=routed.cache_key,
            author=meta_author,
            channel_id=meta_channel_id,
            channel_url=meta_channel_url,
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
