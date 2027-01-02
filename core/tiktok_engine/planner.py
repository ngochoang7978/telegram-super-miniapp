"""Priority-tier (Nhóm A WHY-first) + 4-stage interleaved weekly planner and Telegram formatters."""

from __future__ import annotations

import calendar
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .database import (
    DEFAULT_LAUNCH_WEEK_START,
    AssistantDatabase,
    ScheduleSlotRecord,
    TopicKeywordRecord,
    TopicRecord,
    WeeklyPlanRecord,
)
from .topics_seed import (
    PRIORITY_ORDER,
    STAGE_ORDER,
    WHY_TYPE,
)


MIN_PACE = 1
MAX_PACE = 5


def local_today(offset_hours: int = 7) -> date:
    tz = timezone(timedelta(hours=offset_hours))
    return datetime.now(tz).date()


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
