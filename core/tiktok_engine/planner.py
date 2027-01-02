"""Priority-tier (Nhóm A WHY-first) + 4-stage interleaved weekly planner and Telegram formatters."""

from __future__ import annotations

import calendar
import html
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import Settings
from .database import (
    DEFAULT_LAUNCH_WEEK_START,
    AssistantDatabase,
    ScheduleSlotRecord,
    TopicKeywordRecord,
    TopicRecord,
    VideoCandidateRecord,
    WeeklyPlanRecord,
)
from .topics_seed import (
    CHANNEL_FORMAT_LABEL,
    CHANNEL_NICHE_LABEL,
    PRIORITY_ORDER,
    SOURCE_PLATFORM_LABEL,
    STAGE_ORDER,
    WHY_TYPE,
)


WEEKDAY_NAMES_VI = {
    1: "Thứ 2",
    2: "Thứ 3",
    3: "Thứ 4",
    4: "Thứ 5",
    5: "Thứ 6",
    6: "Thứ 7",
    7: "Chủ nhật",
}

WEEKDAY_SHORT_VI = {
    1: "T2",
    2: "T3",
    3: "T4",
    4: "T5",
    5: "T6",
    6: "T7",
    7: "CN",
}

STAGE_ICON = {
    "Thức tỉnh": "💡",
    "Chuẩn bị": "🧭",
    "Hành động": "🔥",
    "Phát triển": "🚀",
}

PRIORITY_SHORT = {
    "Nhóm A - Ưu tiên cao": "Nhóm A",
    "Nhóm B - Ưu tiên TB": "Nhóm B",
    "Nhóm B - Ưu tiên TB cao": "Nhóm B",
    "Nhóm C - Bổ trợ": "Nhóm C",
    "Nhóm C - Nội dung bổ trợ": "Nhóm C",
}

MIN_PACE = 1
MAX_PACE = 5


def local_today(offset_hours: int = 7) -> date:
    tz = timezone(timedelta(hours=offset_hours))
    return datetime.now(tz).date()


def get_week_bounds(reference_date: Optional[date] = None, offset_hours: int = 7) -> Tuple[date, date]:
    """Return (Monday, Sunday) containing reference_date."""
    ref = reference_date or local_today(offset_hours)
    monday = ref - timedelta(days=ref.weekday())
    sunday = monday + timedelta(days=6)
    return monday, sunday


def get_active_week_bounds(
    db: AssistantDatabase,
    reference_date: Optional[date] = None,
    offset_hours: int = 7,
) -> Tuple[date, date]:
    """Return active week bounds, anchoring to launch_week_start if today is before launch."""
    today = reference_date or local_today(offset_hours)
    launch_raw = db.get_config("launch_week_start", DEFAULT_LAUNCH_WEEK_START) or DEFAULT_LAUNCH_WEEK_START
    try:
        launch_mon = date.fromisoformat(launch_raw)
    except ValueError:
        launch_mon = date.fromisoformat(DEFAULT_LAUNCH_WEEK_START)
    launch_mon = launch_mon - timedelta(days=launch_mon.weekday())

    if today < launch_mon:
        return launch_mon, launch_mon + timedelta(days=6)
    return get_week_bounds(today, offset_hours)


def get_next_week_bounds(
    reference_date: Optional[date] = None,
    offset_hours: int = 7,
    db: Optional[AssistantDatabase] = None,
) -> Tuple[date, date]:
    if db is not None:
        current_monday, _ = get_active_week_bounds(db, reference_date, offset_hours)
    else:
        current_monday, _ = get_week_bounds(reference_date, offset_hours)
    next_monday = current_monday + timedelta(days=7)
    return next_monday, next_monday + timedelta(days=6)


def format_vn_date(d: date | str) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return d.strftime("%d/%m")


def format_vn_full_date(d: date | str) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return d.strftime("%d/%m/%Y")


def format_duration_mmss(seconds: int) -> str:
    if seconds <= 0:
        return "--:--"
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def build_stage_interleaved_sequence(topics: List[TopicRecord]) -> List[TopicRecord]:
    """Order Nhóm A (8 Mindset topics) first, then Nhóm B, then Nhóm C — interleaved by stage inside each tier."""
    tiers: Dict[int, List[TopicRecord]] = {}
    for t in topics:
        rank = PRIORITY_ORDER.get(t.priority_group, 99)
        tiers.setdefault(rank, []).append(t)

    ordered: List[TopicRecord] = []
    for tier_rank in sorted(tiers.keys()):
        tier_topics = tiers[tier_rank]
        buckets: Dict[str, List[TopicRecord]] = {stage: [] for stage in STAGE_ORDER}
        extra: List[TopicRecord] = []
        for t in tier_topics:
            if t.stage in buckets:
                buckets[t.stage].append(t)
            else:
                extra.append(t)

        for stage in STAGE_ORDER:
            buckets[stage].sort(key=lambda t: (t.sort_order, t.id))
        extra.sort(key=lambda t: (t.sort_order, t.id))

        max_len = max((len(v) for v in buckets.values()), default=0)
        for idx in range(max_len):
            for stage in STAGE_ORDER:
                if idx < len(buckets[stage]):
                    ordered.append(buckets[stage][idx])
        ordered.extend(extra)

    return ordered


def _build_slots_for_week(
    db: AssistantDatabase,
    week_start: date,
    videos_per_day: int,
    topics: List[TopicRecord],
    start_cursor: int,
    topic_usage: Dict[int, int],
    skip_keys: Optional[set[Tuple[str, int]]] = None,
    skip_topic_ids: Optional[set[int]] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Generate 7 days x videos_per_day slots prioritizing Nhóm A + WHY? questions first."""
    if not topics:
        raise RuntimeError("Không có chủ đề nào đang kích hoạt trong SQLite.")

    ordered_topics = build_stage_interleaved_sequence(topics)
    kw_cache: Dict[int, List[TopicKeywordRecord]] = {
        t.id: db.list_topic_keywords(t.id) for t in ordered_topics
    }

    slots: List[Dict[str, Any]] = []
    cursor = start_cursor
    usage_counter = dict(topic_usage)
    existing_keys = skip_keys or set()
    used_in_week_ids = set(skip_topic_ids or set())

    for day_offset in range(7):
        slot_date = week_start + timedelta(days=day_offset)
        slot_date_iso = slot_date.isoformat()
        day_of_week = slot_date.isoweekday()  # 1..7
        for slot_idx in range(1, videos_per_day + 1):
            if (slot_date_iso, slot_idx) in existing_keys:
                continue

            # Advance cursor past topics already kept in this week (e.g., preserved Day 1 T01)
            attempts = 0
            while attempts < len(ordered_topics):
                cand_topic = ordered_topics[cursor % len(ordered_topics)]
                if cand_topic.id not in used_in_week_ids or len(used_in_week_ids) >= len(ordered_topics):
                    break
                cursor += 1
                attempts += 1

            topic = ordered_topics[cursor % len(ordered_topics)]
            used_count = usage_counter.get(topic.id, 0)
            kw_records = kw_cache.get(topic.id) or []
            if kw_records:
                chosen_kw = kw_records[used_count % len(kw_records)]
                keyword_zh = chosen_kw.keyword_zh
                suggested_angle = chosen_kw.meaning_vi
                question_type = chosen_kw.question_type
            else:
                kw_list = topic.keywords_zh or [topic.name_vi]
                angle_list = topic.content_angles or [topic.description_vi]
                keyword_zh = kw_list[used_count % len(kw_list)]
                suggested_angle = angle_list[used_count % len(angle_list)]
                question_type = WHY_TYPE

            slots.append(
                {
                    "scheduled_date": slot_date_iso,
                    "day_of_week": day_of_week,
                    "slot_index": slot_idx,
                    "topic_id": topic.id,
                    "keyword_zh": keyword_zh,
                    "suggested_angle_vi": suggested_angle,
                    "question_type": question_type,
                }
            )
            usage_counter[topic.id] = used_count + 1
            used_in_week_ids.add(topic.id)
            cursor += 1

    return slots, cursor


def ensure_weekly_plan(
    db: AssistantDatabase,
    week_start: date,
) -> Tuple[WeeklyPlanRecord, List[ScheduleSlotRecord]]:
    """Load existing weekly plan from SQLite, filling any missing slots or creating a fresh plan."""
    week_start_iso = week_start.isoformat()
    videos_per_day = max(MIN_PACE, min(MAX_PACE, db.get_int_config("videos_per_day", 1)))
    existing = db.get_weekly_plan(week_start_iso)

    if existing is not None:
        plan, existing_slots = existing
        expected_total = 7 * plan.videos_per_day
        if len(existing_slots) >= expected_total:
            return plan, existing_slots

        # Partially populated week (e.g., Day 1 preserved with 3 .docx after v3 upgrade): fill missing days
        start_cursor = db.get_int_config("rotation_cursor", 0)
        topics = db.list_topics(active_only=True)
        topic_usage = db.count_topic_usage()
        existing_keys = {(s.scheduled_date, s.slot_index) for s in existing_slots}
        existing_topic_ids = {s.topic_id for s in existing_slots}

        missing_slots, new_cursor = _build_slots_for_week(
            db=db,
            week_start=week_start,
            videos_per_day=plan.videos_per_day,
            topics=topics,
            start_cursor=start_cursor,
            topic_usage=topic_usage,
            skip_keys=existing_keys,
            skip_topic_ids=existing_topic_ids,
        )
        return db.fill_missing_slots_for_week(
            week_start_date=week_start_iso,
            videos_per_day=plan.videos_per_day,
            slots_to_insert=missing_slots,
            new_rotation_cursor=new_cursor,
        )

    week_end = week_start + timedelta(days=6)
    start_cursor = db.get_int_config("rotation_cursor", 0)
    topics = db.list_topics(active_only=True)
    topic_usage = db.count_topic_usage()

    slots, new_cursor = _build_slots_for_week(
        db=db,
        week_start=week_start,
        videos_per_day=videos_per_day,
        topics=topics,
        start_cursor=start_cursor,
        topic_usage=topic_usage,
    )

    launch_raw = db.get_config("launch_week_start", DEFAULT_LAUNCH_WEEK_START) or DEFAULT_LAUNCH_WEEK_START
    try:
        base_mon = date.fromisoformat(launch_raw)
        base_mon = base_mon - timedelta(days=base_mon.weekday())
    except ValueError:
        base_mon = week_start

    delta_weeks = (week_start - base_mon).days // 7
    week_number = max(1, delta_weeks + 1)

    return db.create_weekly_plan(
        week_start_date=week_start_iso,
        week_end_date=week_end.isoformat(),
        week_number=week_number,
        videos_per_day=videos_per_day,
        slots=slots,
        new_rotation_cursor=new_cursor,
    )


def regenerate_weekly_plan(
    db: AssistantDatabase,
    week_start: date,
) -> Tuple[WeeklyPlanRecord, List[ScheduleSlotRecord], int]:
    """Regenerate planned slots for a week using current pace & continuing Nhóm A WHY-first rotation."""
    week_start_iso = week_start.isoformat()
    existing = db.get_weekly_plan(week_start_iso)
    if existing is None:
        plan, slots = ensure_weekly_plan(db, week_start)
        return plan, slots, 0

    videos_per_day = max(MIN_PACE, min(MAX_PACE, db.get_int_config("videos_per_day", 1)))
    start_cursor = db.get_int_config("rotation_cursor", 0)
    topics = db.list_topics(active_only=True)
    topic_usage = db.count_topic_usage()

    new_slots, new_cursor = _build_slots_for_week(
        db=db,
        week_start=week_start,
        videos_per_day=videos_per_day,
        topics=topics,
        start_cursor=start_cursor,
        topic_usage=topic_usage,
    )
    return db.replace_planned_slots_for_week(
        week_start_date=week_start_iso,
        videos_per_day=videos_per_day,
        new_slots=new_slots,
        new_rotation_cursor=new_cursor,
    )


def get_daily_video_pace(db: AssistantDatabase) -> int:
    return max(MIN_PACE, min(MAX_PACE, db.get_int_config("videos_per_day", 1)))


# ---------------------------------------------------------------------------
# Vietnamese Lunar Calendar (Ho Ngoc Duc Astronomical Algorithm, UTC+7)
# ---------------------------------------------------------------------------
def _jd_from_date(dd: int, mm: int, yy: int) -> int:
    a = (14 - mm) // 12
    y = yy + 4800 - a
    m = mm + 12 * a - 3
    jd = dd + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045
    if jd < 2299161:
        jd = dd + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083
    return jd


def _new_moon(k: int) -> float:
    t = k / 1236.85
    t2 = t * t
    t3 = t2 * t
    dr = math.pi / 180.0
    jd1 = 2415020.75933 + 29.53058868 * k + 0.0001178 * t2 - 0.000000155 * t3
    jd1 += 0.00033 * math.sin((166.56 + 132.87 * t - 0.009173 * t2) * dr)
    m = 359.2242 + 29.10535608 * k - 0.0000333 * t2 - 0.00000347 * t3
    mpr = 306.0253 + 385.81691806 * k + 0.0107306 * t2 + 0.00001236 * t3
    f = 21.2964 + 390.67050646 * k - 0.0016528 * t2 - 0.00000239 * t3
    c1 = (0.1734 - 0.000393 * t) * math.sin(m * dr) + 0.0021 * math.sin(2 * dr * m)
    c1 = c1 - 0.4068 * math.sin(mpr * dr) + 0.0161 * math.sin(dr * 2 * mpr) - 0.0004 * math.sin(dr * 3 * mpr)
    c1 = c1 + 0.0104 * math.sin(dr * 2 * f) - 0.0051 * math.sin(dr * (m + mpr)) - 0.0074 * math.sin(dr * (m - mpr))
    c1 = c1 + 0.0004 * math.sin(dr * (2 * f + m)) - 0.0004 * math.sin(dr * (2 * f - m)) - 0.0006 * math.sin(dr * (2 * f + mpr))
    c1 = c1 + 0.0010 * math.sin(dr * (2 * f - mpr)) + 0.0005 * math.sin(dr * (2 * mpr + m))
    if t < -11:
        deltat = 0.001 + 0.000839 * t + 0.0002261 * t2 - 0.00000845 * t3 - 0.000000081 * t * t3
    else:
        deltat = -0.000278 + 0.000265 * t + 0.000262 * t2
    return jd1 + c1 - deltat


def _sun_longitude(jdn: float) -> float:
    t = (jdn - 2451545.0) / 36525.0
    t2 = t * t
    dr = math.pi / 180.0
    m = 357.52910 + 35999.05030 * t - 0.0001559 * t2 - 0.00000048 * t * t2
    l0 = 280.46645 + 36000.76983 * t + 0.0003032 * t2
    dl = (1.914600 - 0.004817 * t - 0.000014 * t2) * math.sin(dr * m)
    dl += (0.019993 - 0.000101 * t) * math.sin(dr * 2 * m) + 0.000290 * math.sin(dr * 3 * m)
    l_rad = (l0 + dl) * dr
    return l_rad - math.pi * 2 * math.floor(l_rad / (math.pi * 2))


def _get_lunar_month11(yy: int, tz: float = 7.0) -> int:
    off = _jd_from_date(31, 12, yy) - 2415021
    k = int(off / 29.530588853)
    nm = int(math.floor(_new_moon(k) + 0.5 + tz / 24.0))
    sun_long = int(math.floor(_sun_longitude(nm - 0.5 - tz / 24.0) / math.pi * 6))
    if sun_long >= 9:
        nm = int(math.floor(_new_moon(k - 1) + 0.5 + tz / 24.0))
    return nm


def _get_leap_month_offset(a11: int, tz: float = 7.0) -> int:
    k = int(math.floor((a11 - 2415021.076998695) / 29.530588853 + 0.5))
    last = 0
    i = 1
    arc = int(math.floor(_sun_longitude(math.floor(_new_moon(k + i) + 0.5 + tz / 24.0) - 0.5 - tz / 24.0) / math.pi * 6))
    while True:
        last = arc
        i += 1
        arc = int(math.floor(_sun_longitude(math.floor(_new_moon(k + i) + 0.5 + tz / 24.0) - 0.5 - tz / 24.0) / math.pi * 6))
        if arc == last or i >= 14:
            break
    return i - 1


def solar_to_lunar_vn(d: date | str, tz: float = 7.0) -> Dict[str, Any]:
    """Convert Gregorian date to Vietnamese Lunar Calendar (UTC+7)."""
    if isinstance(d, str):
        d = date.fromisoformat(d)
    day_number = _jd_from_date(d.day, d.month, d.year)
    k = int(math.floor((day_number - 2415021.076998695) / 29.530588853))
    month_start = int(math.floor(_new_moon(k + 1) + 0.5 + tz / 24.0))
    if month_start > day_number:
        month_start = int(math.floor(_new_moon(k) + 0.5 + tz / 24.0))
    a11 = _get_lunar_month11(d.year, tz)
    b11 = a11
    if a11 >= month_start:
        lunar_year = d.year
        a11 = _get_lunar_month11(d.year - 1, tz)
    else:
        lunar_year = d.year + 1
        b11 = _get_lunar_month11(d.year + 1, tz)
    lunar_day = day_number - month_start + 1
    diff = int((month_start - a11) / 29)
    lunar_leap = False
    lunar_month = diff + 11
    if b11 - a11 > 365:
        leap_off = _get_leap_month_offset(a11, tz)
        if diff >= leap_off:
            lunar_month = diff + 10
            if diff == leap_off:
                lunar_leap = True
    if lunar_month > 12:
        lunar_month -= 12
    if lunar_month >= 11 and diff < 4:
        lunar_year -= 1
    suffix = "N" if lunar_leap else ""
    label = f"{lunar_day}/{lunar_month}{suffix}" if (lunar_day == 1 or d.day == 1) else str(lunar_day)
    return {
        "day": lunar_day,
        "month": lunar_month,
        "year": lunar_year,
        "leap": lunar_leap,
        "label": label,
        "is_special": lunar_day in (1, 15),
    }


def ensure_monthly_plan(
    db: AssistantDatabase,
    year: int,
    month: int,
) -> List[ScheduleSlotRecord]:
    """Ensure all weekly plans covering a Gregorian month exist and return all slots inside that month."""
    days_in_month = calendar.monthrange(year, month)[1]
    first_day = date(year, month, 1)
    last_day = date(year, month, days_in_month)
    first_iso = first_day.isoformat()
    last_iso = last_day.isoformat()

    mon = first_day - timedelta(days=first_day.weekday())
    collected: List[ScheduleSlotRecord] = []
    seen_ids: set[int] = set()
    while mon <= last_day:
        _, week_slots = ensure_weekly_plan(db, mon)
        for s in week_slots:
            if first_iso <= s.scheduled_date <= last_iso and s.id not in seen_ids:
                seen_ids.add(s.id)
                collected.append(s)
        mon += timedelta(days=7)

    collected.sort(key=lambda s: (s.scheduled_date, s.slot_index))
    return collected


def apply_pace_to_month(
    db: AssistantDatabase,
    year: int,
    month: int,
) -> List[ScheduleSlotRecord]:
    """Regenerate planned slots across all weeks covering (year, month) using the new videos_per_day pace."""
    days_in_month = calendar.monthrange(year, month)[1]
    first_day = date(year, month, 1)
    last_day = date(year, month, days_in_month)
    mon = first_day - timedelta(days=first_day.weekday())
    while mon <= last_day:
        regenerate_weekly_plan(db, mon)
        mon += timedelta(days=7)
    return ensure_monthly_plan(db, year, month)


def set_daily_video_pace(db: AssistantDatabase, videos_per_day: int) -> int:
    if not (MIN_PACE <= videos_per_day <= MAX_PACE):
        raise ValueError(f"Số video/ngày phải nằm trong khoảng {MIN_PACE}–{MAX_PACE}.")
    db.set_config("videos_per_day", str(videos_per_day))
    return videos_per_day


def _summarize_slot_candidates(candidates: List[VideoCandidateRecord]) -> str:
    if not candidates:
        return "🗓 Chưa săn video"
    approved = [c for c in candidates if c.status == "approved"]
    ready = [c for c in candidates if c.docx_path and Path(c.docx_path).exists() and c.status in {"ready", "approved"}]
    total = len(candidates)
    if approved:
        return f"✅ Đã chọn 1 video ({len(ready)}/{total} file .docx)"
    if ready:
        return f"📄 Sẵn sàng {len(ready)}/{total} file .docx để duyệt"
    return f"🎬 Đã săn {total} video Bilibili (0/{total} .docx)"


def _short_qtype(qtype: str) -> str:
    return "WHY?" if qtype.startswith("WHY") else "HOW?"


def format_home_menu_html(
    db: AssistantDatabase,
    settings: Settings,
    reference_date: Optional[date] = None,
) -> str:
    today = reference_date or local_today(settings.timezone_offset_hours)
    pace = get_daily_video_pace(db)
    stats = db.get_overview_stats()
    cur_mon, cur_sun = get_active_week_bounds(db, today, settings.timezone_offset_hours)
    next_mon, next_sun = get_next_week_bounds(today, settings.timezone_offset_hours, db=db)
    weekday_label = WEEKDAY_NAMES_VI[today.isoweekday()]

    lines = [
        "🎯 <b>TRỢ LÝ TIKTOK CỦA LAI TỔNG TÀI</b>",
        "",
        f"🎙 <b>Hình thức:</b> {html.escape(CHANNEL_FORMAT_LABEL)}",
        f"🧠 <b>Chiến lược:</b> Thông tư duy (<b>WHY?</b> · Nhóm A) trước → Cách làm (<b>HOW?</b>) sau",
        f"🔎 <b>Nguồn nội dung:</b> {html.escape(SOURCE_PLATFORM_LABEL)}",
        "",
        f"📅 <b>Hôm nay:</b> {weekday_label}, {format_vn_full_date(today)}",
        f"⚡ <b>Nhịp độ:</b> <b>{pace} video/ngày</b> ({pace * 7} video/tuần · Nhóm A WHY? ưu tiên trước)",
        f"📚 <b>Kho Chủ đề:</b> <b>{stats['active_topics']} chủ đề</b> · <b>{stats['total_keywords']} từ khóa</b> "
        f"({stats['why_keywords']} WHY? · {stats['how_keywords']} HOW?)",
        f"🎬 <b>Nguồn Bilibili đã săn:</b> {stats['video_candidates']} video · 📄 <b>{stats['ready_docx']} file .docx</b> · ✅ {stats['approved_videos']} đã duyệt",
        f"🗓 <b>Tuần này:</b> {format_vn_date(cur_mon)} – {format_vn_date(cur_sun)} | <b>Tuần tới:</b> {format_vn_date(next_mon)} – {format_vn_date(next_sun)}",
        "",
        "👇 <i>Bấm <b>📅 Lịch tuần này</b> để xem lịch ưu tiên Nhóm A (WHY?), nhận file dịch .docx và chọn video quay:</i>",
    ]
    return "\n".join(lines)


def format_weekly_plan_html(
    plan: WeeklyPlanRecord,
    slots: List[ScheduleSlotRecord],
    candidates_by_slot: Optional[Dict[int, List[VideoCandidateRecord]]] = None,
    reference_date: Optional[date] = None,
    offset_hours: int = 7,
    standalone: bool = False,
    db: Optional[AssistantDatabase] = None,
) -> str:
    today = reference_date or local_today(offset_hours)
    if db is not None:
        cur_mon, _ = get_active_week_bounds(db, today, offset_hours)
        next_mon, _ = get_next_week_bounds(today, offset_hours, db=db)
    else:
        cur_mon, _ = get_week_bounds(today, offset_hours)
        next_mon, _ = get_next_week_bounds(today, offset_hours)

    plan_mon = date.fromisoformat(plan.week_start_date)
    if plan_mon == cur_mon:
        badge = "TUẦN NÀY"
    elif plan_mon == next_mon:
        badge = "TUẦN TỚI"
    else:
        badge = f"TUẦN {plan.week_number}"

    start_str = format_vn_date(plan.week_start_date)
    end_str = format_vn_full_date(plan.week_end_date)
    header = (
        f"📤 <b>LỊCH NỘI DUNG TIKTOK — {badge} ({start_str} – {end_str})</b>"
        if standalone
        else f"📅 <b>LỊCH NỘI DUNG {badge} (Tuần {plan.week_number}: {start_str} – {end_str})</b>"
    )

    c_map = candidates_by_slot or {}
    total_cands = sum(len(c_map.get(s.id, [])) for s in slots)
    total_docx = sum(
        sum(1 for c in c_map.get(s.id, []) if c.docx_path and Path(c.docx_path).exists())
        for s in slots
    )

    lines = [
        header,
        f"⚡ {plan.videos_per_day} video/ngày · Ưu tiên Nhóm A (WHY?) · 🎬 {total_cands} video · 📄 {total_docx} file .docx",
        "",
    ]

    slots_by_day: Dict[str, List[ScheduleSlotRecord]] = {}
    for s in slots:
        slots_by_day.setdefault(s.scheduled_date, []).append(s)

    compact_mode = len(slots) > 10
    for sched_date in sorted(slots_by_day.keys()):
        d_obj = date.fromisoformat(sched_date)
        wd_name = WEEKDAY_NAMES_VI.get(d_obj.isoweekday(), "")
        is_today = d_obj == today
        today_tag = " <b>[HÔM NAY]</b>" if is_today else ""
        day_slots = slots_by_day[sched_date]

        if len(day_slots) == 1:
            s = day_slots[0]
            st_icon = STAGE_ICON.get(s.topic_stage, "📌")
            prio = PRIORITY_SHORT.get(s.topic_priority, "")
            qt = _short_qtype(s.question_type)
            c_status = _summarize_slot_candidates(c_map.get(s.id, []))
            lines.append(
                f"{st_icon} <b>{wd_name} ({format_vn_date(d_obj)})</b>{today_tag} · "
                f"<i>{html.escape(prio)} · {qt} · {html.escape(s.topic_stage)}</i>"
            )
            lines.append(f"   <b>{html.escape(s.topic_name_vi)}</b>")
            lines.append(f"   💬 {html.escape(s.suggested_angle_vi)}")
            lines.append(f"   🔎 <code>{html.escape(s.keyword_zh)}</code>")
            lines.append(f"   {c_status}")
        elif compact_mode:
            lines.append(f"📆 <b>{wd_name} ({format_vn_date(d_obj)})</b>{today_tag}:")
            for s in day_slots:
                c_cnt = len(c_map.get(s.id, []))
                d_cnt = sum(1 for c in c_map.get(s.id, []) if c.docx_path and Path(c.docx_path).exists())
                lines.append(
                    f"  • #{s.slot_index} [{_short_qtype(s.question_type)}] {html.escape(s.topic_name_vi)} "
                    f"(🎬{c_cnt} · 📄{d_cnt})"
                )
        else:
            lines.append(f"📆 <b>{wd_name} ({format_vn_date(d_obj)})</b>{today_tag}:")
            for s in day_slots:
                c_status = _summarize_slot_candidates(c_map.get(s.id, []))
                lines.append(
                    f"  • #{s.slot_index} <b>{html.escape(s.topic_name_vi)}</b> "
                    f"[{html.escape(PRIORITY_SHORT.get(s.topic_priority, ''))} · {_short_qtype(s.question_type)}]\n"
                    f"    🔎 <code>{html.escape(s.keyword_zh)}</code> · {c_status}"
                )

    if not standalone:
        lines.append("")
        lines.append("👇 <i>Bấm vào nút ngày bên dưới để xem 3 video Bilibili &amp; nhận file dịch .docx:</i>")

    return "\n".join(lines)


def format_day_detail_html(
    slot: ScheduleSlotRecord,
    candidates: List[VideoCandidateRecord],
) -> str:
    d_obj = date.fromisoformat(slot.scheduled_date)
    wd_name = WEEKDAY_NAMES_VI.get(d_obj.isoweekday(), "")
    st_icon = STAGE_ICON.get(slot.topic_stage, "📌")
    prio = PRIORITY_SHORT.get(slot.topic_priority, slot.topic_priority)

    lines = [
        f"📅 <b>{wd_name.upper()} ({format_vn_full_date(d_obj)}) — Video #{slot.slot_index}</b>",
        f"{st_icon} <b>{html.escape(prio)}</b> · <b>{html.escape(slot.question_type)}</b> · Giai đoạn: <b>{html.escape(slot.topic_stage)}</b>",
        f"📌 <b>Chủ đề:</b> {html.escape(slot.topic_name_vi)}",
        f"💬 <b>Câu hỏi mục tiêu:</b> {html.escape(slot.suggested_angle_vi)}",
        f"🔎 <b>Từ khóa Bilibili:</b> <code>{html.escape(slot.keyword_zh)}</code>",
        "",
    ]

    if not candidates:
        lines.append("🗓 <i>Chưa săn video Bilibili cho ngày này. Bấm nút <b>🔎 Săn 3 video Bilibili</b> bên dưới nhé!</i>")
        return "\n".join(lines)

    lines.append(f"🎬 <b>DANH SÁCH VIDEO BILIBILI ỨNG VIÊN ({len(candidates)} video):</b>")
    lines.append("")

    for idx, c in enumerate(candidates, 1):
        has_docx = bool(c.docx_path and Path(c.docx_path).exists())
        if c.status == "approved":
            st_badge = "✅ ĐÃ CHỌN LÀM VIDEO"
        elif has_docx:
            st_badge = "📄 Đã dịch .docx (sẵn sàng duyệt)"
        elif c.status == "extracting":
            st_badge = "⏳ Đang dịch..."
        elif c.status == "error":
            st_badge = f"⚠️ Lỗi dịch: {c.error_message[:60]}"
        else:
            st_badge = "🎬 Chưa dịch .docx"

        title_display = c.title_vi.strip() if c.title_vi.strip() else c.title_zh.strip()
        if len(title_display) > 110:
            title_display = title_display[:107] + "..."

        manual_tag = " [Link riêng]" if c.is_manual else ""
        lines.append(
            f"<b>#{idx}{manual_tag} · {st_badge}</b>\n"
            f"📌 {html.escape(title_display)}\n"
            f"👤 {html.escape(c.author or 'Bilibili')} · ⏱ {format_duration_mmss(c.duration_sec)} · "
            f"👁 {c.views:,} · ❤️ {c.likes:,} · 💬 {c.comments_count:,}\n"
            f"🔗 <a href=\"{html.escape(c.url)}\">{html.escape(c.bvid)}</a>"
        )
        lines.append("")

    lines.append("👇 <i>Bấm <b>📥 Nhận các file .docx</b> để tải bản dịch Word và duyệt chọn video ngay bên dưới:</i>")
    return "\n".join(lines)


def format_candidate_caption_html(idx: int, slot: ScheduleSlotRecord, cand: VideoCandidateRecord) -> str:
    d_obj = date.fromisoformat(slot.scheduled_date)
    wd_name = WEEKDAY_NAMES_VI.get(d_obj.isoweekday(), "")
    title = cand.title_vi.strip() or cand.title_zh.strip() or cand.bvid
    status_line = "✅ ĐÃ CHỌN LÀM VIDEO" if cand.status == "approved" else "📄 Chờ bạn duyệt"
    return (
        f"📄 Video #{idx} · {wd_name} {format_vn_date(d_obj)} ({slot.topic_code} · {_short_qtype(slot.question_type)})\n"
        f"📌 {title}\n"
        f"👤 {cand.author or 'Bilibili'} | ⏱ {format_duration_mmss(cand.duration_sec)} | "
        f"👁 {cand.views:,} views | ❤️ {cand.likes:,} tim\n"
        f"🔗 {cand.url}\n"
        f"Trạng thái: {status_line}"
    )[:1000]


def format_topics_list_html(
    topics: List[TopicRecord],
    page: int,
    per_page: int = 5,
    kw_counts: Optional[Dict[int, Tuple[int, int]]] = None,
) -> str:
    total_pages = max(1, (len(topics) + per_page - 1) // per_page)
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * per_page
    chunk = topics[start : start + per_page]

    lines = [
        f"📚 <b>DANH SÁCH CHỦ ĐỀ</b> (Trang {safe_page + 1}/{total_pages} · Tổng {len(topics)} chủ đề)",
        "<i>Ưu tiên Nhóm A (8 chủ đề Tư duy &amp; WHY?) lên đầu → Nhóm B (9) → Nhóm C (3).</i>",
        "",
    ]
    for idx, t in enumerate(chunk, start=start + 1):
        icon = STAGE_ICON.get(t.stage, "📌")
        prio = PRIORITY_SHORT.get(t.priority_group, t.priority_group)
        why_how = ""
        if kw_counts and t.id in kw_counts:
            w, h = kw_counts[t.id]
            why_how = f" · {w} WHY? / {h} HOW?"
        lines.append(f"{idx}. {icon} <b>{html.escape(t.name_vi)}</b>")
        lines.append(f"   <i>⭐ {html.escape(prio)} · {html.escape(t.stage)}{why_how}</i>")
        lines.append("")

    lines.append("👇 <i>Bấm chọn một chủ đề để xem đầy đủ 10 từ khóa WHY?/HOW? (Trung – Việt):</i>")
    return "\n".join(lines)


def format_topic_detail_html(topic: TopicRecord, keywords: Optional[List[TopicKeywordRecord]] = None) -> str:
    icon = STAGE_ICON.get(topic.stage, "📌")
    lines = [
        f"{icon} <b>{html.escape(topic.name_vi)}</b>",
        f"⭐ <b>{html.escape(topic.priority_group)}</b> | 🧭 <b>{html.escape(topic.stage)}</b> | 📂 {html.escape(topic.source_set)}",
        f"📝 <b>Mục tiêu &amp; Góc khai thác:</b> {html.escape(topic.description_vi)}",
        "",
        "🔎 <b>Bộ từ khóa Bilibili (Ưu tiên WHY? trước → HOW? sau):</b>",
    ]

    if keywords:
        for idx, k in enumerate(keywords, 1):
            tag = "🧠 WHY?" if k.question_type.startswith("WHY") else "🛠 HOW?"
            lines.append(
                f"{idx}. <b>[{tag}]</b> <code>{html.escape(k.keyword_zh)}</code>\n"
                f"   <i>→ {html.escape(k.meaning_vi)}</i>"
            )
    else:
        for idx, kw in enumerate(topic.keywords_zh, 1):
            vi = topic.content_angles[idx - 1] if idx - 1 < len(topic.content_angles) else ""
            lines.append(f"{idx}. <code>{html.escape(kw)}</code>" + (f"\n   <i>→ {html.escape(vi)}</i>" if vi else ""))

    return "\n".join(lines)


def format_pace_menu_html(current_pace: int, stats: Dict[str, Any]) -> str:
    return "\n".join([
        "📈 <b>CÀI ĐẶT TỐC ĐỘ ĐĂNG VIDEO</b>",
        "",
        f"• Nhịp độ đang áp dụng: <b>{current_pace} video/ngày</b> (<b>{current_pace * 7} video/tuần</b>)",
        "• Tháng đầu khuyến nghị: <b>1 video/ngày</b> (ưu tiên Nhóm A Tư duy + câu hỏi WHY?).",
        "• Khi quen nhịp quay &amp; dựng, bạn nâng dần lên 2–3 video/ngày.",
        "",
        f"📊 Tổng quan: <b>{stats['active_topics']}</b> chủ đề · <b>{stats['total_keywords']}</b> từ khóa "
        f"({stats['why_keywords']} WHY? / {stats['how_keywords']} HOW?).",
        "",
        "👇 <i>Chọn mức áp dụng:</i>",
    ])


def format_status_html(
    db: AssistantDatabase,
    settings: Settings,
    reference_date: Optional[date] = None,
) -> str:
    today = reference_date or local_today(settings.timezone_offset_hours)
    stats = db.get_overview_stats()
    pace = get_daily_video_pace(db)

    gemini_status = "✅ Sẵn sàng" if settings.gemini_api_key else "❌ Thiếu GEMINI_API_KEY"
    chrome_status = (
        "✅ Profile riêng độc lập (tiktok-assistant-bot/.chrome_profile)"
        if settings.chrome_profile_dir.exists()
        else "⚠️ Chưa thấy .chrome_profile riêng"
    )
    bili_ref_status = (
        "✅ Lõi độc lập tích hợp sẵn (src/bili_core)"
        if settings.bilibili_tool_dir.exists()
        else "⚠️ Thiếu src/bili_core"
    )

    return "\n".join([
        "ℹ️ <b>TRẠNG THÁI HỆ THỐNG — TRỢ LÝ TIKTOK</b>",
        "",
        f"📅 Ngày hệ thống: <b>{format_vn_full_date(today)}</b> (UTC+{settings.timezone_offset_hours})",
        f"🗄 SQLite DB: <code>{html.escape(settings.db_path.name)}</code>",
        f"📚 Kho Chủ đề: <b>{stats['active_topics']} chủ đề</b> · <b>{stats['total_keywords']} từ khóa</b> "
        f"(<b>{stats['why_keywords']} WHY?</b> · {stats['how_keywords']} HOW?) · {stats['suggested_titles']} tiêu đề · {stats['helper_keywords']} từ bổ trợ",
        f"🎬 Video Bilibili đã săn: <b>{stats['video_candidates']}</b> · 📄 File .docx sẵn sàng: <b>{stats['ready_docx']}</b> · ✅ Đã duyệt: <b>{stats['approved_videos']}</b>",
        f"⚡ Nhịp độ: <b>{pace} video/ngày</b> · Lọc độ dài: {settings.min_video_duration_sec // 60}–{settings.max_video_duration_sec // 60} phút",
        f"🤖 Gemini ({html.escape(settings.gemini_model)}): {gemini_status}",
        f"🌐 Chrome Profile: {chrome_status}",
        f"🧩 Lõi trích xuất Bilibili: {bili_ref_status}",
    ])
