"""SQLite storage layer for 20 Excel topics (Nhóm A WHY-first), 200 keywords, schedules, and Bilibili candidates."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from .topics_seed import (
    CHANNEL_FORMAT_LABEL,
    CHANNEL_NICHE_LABEL,
    DEFAULT_TOPICS,
    HELPER_KEYWORDS,
    SOURCE_PLATFORM_LABEL,
    SUGGESTED_TITLES,
    WHY_TYPE,
)


SCHEMA_VERSION = 3
DEFAULT_LAUNCH_WEEK_START = "2026-12-07"


@dataclass(frozen=True)
class TopicKeywordRecord:
    id: int
    seq_no: int
    topic_id: int
    keyword_zh: str
    meaning_vi: str
    question_type: str
    status: str


@dataclass(frozen=True)
class TopicRecord:
    id: int
    code: str
    sort_order: int
    name_vi: str
    source_set: str
    priority_group: str
    stage: str
    description_vi: str
    target_audience: str
    keywords_zh: List[str]
    content_angles: List[str]
    is_active: bool


@dataclass(frozen=True)
class HelperKeywordRecord:
    id: int
    seq_no: int
    keyword_zh: str
    meaning_vi: str
    usage_vi: str


@dataclass(frozen=True)
class SuggestedTitleRecord:
    id: int
    seq_no: int
    question_type: str
    question_zh: str
    title_vi: str
    stage: str
    status: str


@dataclass(frozen=True)
class WeeklyPlanRecord:
    id: int
    week_start_date: str
    week_end_date: str
    week_number: int
    videos_per_day: int
    total_slots: int
    status: str
    sent_at: Optional[str]
    created_at: str


@dataclass(frozen=True)
class ScheduleSlotRecord:
    id: int
    weekly_plan_id: int
    scheduled_date: str
    day_of_week: int
    slot_index: int
    topic_id: int
    topic_code: str
    topic_name_vi: str
    topic_stage: str
    topic_priority: str
    keyword_zh: str
    suggested_angle_vi: str
    question_type: str
    status: str


@dataclass(frozen=True)
class VideoCandidateRecord:
    id: int
    slot_id: int
    rank_order: int
    bvid: str
    url: str
    title_zh: str
    title_vi: str
    author: str
    duration_sec: int
    views: int
    likes: int
    coins: int
    favorites: int
    comments_count: int
    pubdate_ts: int
    score: float
    search_query: str
    status: str
    docx_path: str
    summary_json_path: str
    is_manual: bool
    error_message: str
    created_at: str
    updated_at: str


def utc_plus_7_now_iso(offset_hours: int = 7) -> str:
    tz = timezone(timedelta(hours=offset_hours))
    return datetime.now(tz).isoformat(timespec="seconds")


class AssistantDatabase:
    """Short-lived connection SQLite wrapper for tiktok-assistant-bot."""

    def __init__(self, db_path: Path, timezone_offset_hours: int = 7) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.tz_offset_hours = timezone_offset_hours

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _now_iso(self) -> str:
        return utc_plus_7_now_iso(self.tz_offset_hours)

    def initialize(
        self,
        default_videos_per_day: int = 1,
        min_duration_sec: int = 240,
        max_duration_sec: int = 900,
        candidates_per_day: int = 3,
        launch_week_start: str = DEFAULT_LAUNCH_WEEK_START,
    ) -> None:
        """Create or migrate schema to v3 (Nhóm A Mindset + WHY?/HOW? priority)."""
        now = self._now_iso()
        with self.transaction() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channel_config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT UNIQUE NOT NULL,
                    sort_order INTEGER NOT NULL,
                    name_vi TEXT NOT NULL,
                    source_set TEXT NOT NULL DEFAULT 'Bộ 1 - Nền tảng',
                    priority_group TEXT NOT NULL DEFAULT 'Nhóm A - Ưu tiên cao',
                    stage TEXT NOT NULL DEFAULT 'Thức tỉnh',
                    description_vi TEXT NOT NULL,
                    target_audience TEXT NOT NULL,
                    keywords_zh_json TEXT NOT NULL,
                    content_angles_json TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS topic_keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    seq_no INTEGER UNIQUE NOT NULL,
                    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
                    keyword_zh TEXT NOT NULL,
                    meaning_vi TEXT NOT NULL,
                    question_type TEXT NOT NULL DEFAULT 'WHY? (Tư duy)',
                    status TEXT NOT NULL DEFAULT 'Chưa làm',
                    notes TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS suggested_titles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    seq_no INTEGER UNIQUE NOT NULL,
                    question_type TEXT NOT NULL DEFAULT 'WHY? (Tư duy)',
                    question_zh TEXT NOT NULL,
                    title_vi TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Chưa làm'
                );

                CREATE TABLE IF NOT EXISTS helper_keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    seq_no INTEGER UNIQUE NOT NULL,
                    keyword_zh TEXT NOT NULL,
                    meaning_vi TEXT NOT NULL,
                    usage_vi TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS weekly_plans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    week_start_date TEXT UNIQUE NOT NULL,
                    week_end_date TEXT NOT NULL,
                    week_number INTEGER NOT NULL,
                    videos_per_day INTEGER NOT NULL DEFAULT 1,
                    total_slots INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planned',
                    sent_at TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS schedule_slots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    weekly_plan_id INTEGER NOT NULL REFERENCES weekly_plans(id) ON DELETE CASCADE,
                    scheduled_date TEXT NOT NULL,
                    day_of_week INTEGER NOT NULL,
                    slot_index INTEGER NOT NULL,
                    topic_id INTEGER NOT NULL REFERENCES topics(id),
                    keyword_zh TEXT NOT NULL,
                    suggested_angle_vi TEXT NOT NULL,
                    question_type TEXT NOT NULL DEFAULT 'WHY? (Tư duy)',
                    status TEXT NOT NULL DEFAULT 'planned',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(scheduled_date, slot_index)
                );

                CREATE TABLE IF NOT EXISTS video_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slot_id INTEGER NOT NULL REFERENCES schedule_slots(id) ON DELETE CASCADE,
                    rank_order INTEGER NOT NULL DEFAULT 1,
                    bvid TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title_zh TEXT NOT NULL DEFAULT '',
                    title_vi TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    duration_sec INTEGER NOT NULL DEFAULT 0,
                    views INTEGER NOT NULL DEFAULT 0,
                    likes INTEGER NOT NULL DEFAULT 0,
                    coins INTEGER NOT NULL DEFAULT 0,
                    favorites INTEGER NOT NULL DEFAULT 0,
                    comments_count INTEGER NOT NULL DEFAULT 0,
                    pubdate_ts INTEGER NOT NULL DEFAULT 0,
                    score REAL NOT NULL DEFAULT 0.0,
                    search_query TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'candidate',
                    docx_path TEXT NOT NULL DEFAULT '',
                    summary_json_path TEXT NOT NULL DEFAULT '',
                    is_manual INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(slot_id, bvid)
                );

                CREATE INDEX IF NOT EXISTS idx_schedule_slots_plan_date
                    ON schedule_slots(weekly_plan_id, scheduled_date, slot_index);
                CREATE INDEX IF NOT EXISTS idx_video_candidates_slot
                    ON video_candidates(slot_id, rank_order);
                CREATE INDEX IF NOT EXISTS idx_video_candidates_bvid
                    ON video_candidates(bvid);
                """
            )

            # In-place column migrations from v1/v2
            topic_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(topics)").fetchall()}
            if "source_set" not in topic_cols:
                conn.execute("ALTER TABLE topics ADD COLUMN source_set TEXT NOT NULL DEFAULT 'Bộ 1 - Nền tảng'")
            if "priority_group" not in topic_cols:
                conn.execute("ALTER TABLE topics ADD COLUMN priority_group TEXT NOT NULL DEFAULT 'Nhóm A - Ưu tiên cao'")
            if "stage" not in topic_cols:
                conn.execute("ALTER TABLE topics ADD COLUMN stage TEXT NOT NULL DEFAULT 'Thức tỉnh'")

            kw_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(topic_keywords)").fetchall()}
            if "question_type" not in kw_cols:
                conn.execute(
                    f"ALTER TABLE topic_keywords ADD COLUMN question_type TEXT NOT NULL DEFAULT '{WHY_TYPE}'"
                )

            st_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(suggested_titles)").fetchall()}
            if "question_type" not in st_cols:
                conn.execute(
                    f"ALTER TABLE suggested_titles ADD COLUMN question_type TEXT NOT NULL DEFAULT '{WHY_TYPE}'"
                )

            slot_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(schedule_slots)").fetchall()}
            if "question_type" not in slot_cols:
                conn.execute(
                    f"ALTER TABLE schedule_slots ADD COLUMN question_type TEXT NOT NULL DEFAULT '{WHY_TYPE}'"
                )

            applied = {
                int(r["version"]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            is_new_v3 = SCHEMA_VERSION not in applied

            default_cfg = {
                "channel_format": CHANNEL_FORMAT_LABEL,
                "channel_niche": CHANNEL_NICHE_LABEL,
                "source_platform": SOURCE_PLATFORM_LABEL,
                "videos_per_day": str(max(1, default_videos_per_day)),
                "min_duration_sec": str(min_duration_sec),
                "max_duration_sec": str(max_duration_sec),
                "candidates_per_day": str(candidates_per_day),
                "rotation_cursor": "0",
                "launch_week_start": launch_week_start,
                "primary_chat_id": "",
            }
            for key, value in default_cfg.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO channel_config (key, value, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (key, value, now),
                )

            if is_new_v3:
                conn.execute(
                    "UPDATE channel_config SET value = ?, updated_at = ? WHERE key = 'channel_niche'",
                    (CHANNEL_NICHE_LABEL, now),
                )
                conn.execute(
                    """
                    INSERT INTO channel_config (key, value, updated_at)
                    VALUES ('launch_week_start', ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (launch_week_start, now),
                )
                conn.execute(
                    "UPDATE channel_config SET value = '0', updated_at = ? WHERE key = 'rotation_cursor'",
                    (now,),
                )
                # When upgrading from v1/v2 to v3, keep slots that already have extracted .docx files
                # (e.g., Day 1 T01 2026-12-07 with 3 ready .docx) and clear un-extracted slots so
                # the rest of the week regenerates under the new Nhóm A WHY-first schedule!
                if applied:
                    conn.execute(
                        """
                        DELETE FROM schedule_slots
                        WHERE id NOT IN (
                            SELECT DISTINCT slot_id FROM video_candidates WHERE docx_path != ''
                        )
                        """
                    )
                    conn.execute(
                        "DELETE FROM weekly_plans WHERE id NOT IN (SELECT DISTINCT weekly_plan_id FROM schedule_slots)"
                    )
                    # Clear topic_keywords so renumbered seq_no (1..200) inserts cleanly without conflict
                    conn.execute("DELETE FROM topic_keywords")

            # Upsert all 20 topics from new Excel seed (ordered Nhóm A -> Nhóm B -> Nhóm C)
            for topic in DEFAULT_TOPICS:
                kw_zh_list = [k.keyword_zh for k in topic.keywords]
                angles_vi_list = [k.meaning_vi for k in topic.keywords]
                conn.execute(
                    """
                    INSERT INTO topics (
                        code, sort_order, name_vi, source_set, priority_group, stage,
                        description_vi, target_audience, keywords_zh_json, content_angles_json,
                        is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(code) DO UPDATE SET
                        sort_order = excluded.sort_order,
                        name_vi = excluded.name_vi,
                        source_set = excluded.source_set,
                        priority_group = excluded.priority_group,
                        stage = excluded.stage,
                        description_vi = excluded.description_vi,
                        target_audience = excluded.target_audience,
                        keywords_zh_json = excluded.keywords_zh_json,
                        content_angles_json = excluded.content_angles_json,
                        is_active = 1,
                        updated_at = excluded.updated_at
                    """,
                    (
                        topic.code,
                        topic.sort_order,
                        topic.name_vi,
                        topic.source_set,
                        topic.priority_group,
                        topic.stage,
                        topic.description_vi,
                        topic.target_audience,
                        json.dumps(kw_zh_list, ensure_ascii=False),
                        json.dumps(angles_vi_list, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                topic_row = conn.execute("SELECT id FROM topics WHERE code = ?", (topic.code,)).fetchone()
                topic_id = int(topic_row["id"])
                for kw in topic.keywords:
                    conn.execute(
                        """
                        INSERT INTO topic_keywords (seq_no, topic_id, keyword_zh, meaning_vi, question_type, status)
                        VALUES (?, ?, ?, ?, ?, 'Chưa làm')
                        ON CONFLICT(seq_no) DO UPDATE SET
                            topic_id = excluded.topic_id,
                            keyword_zh = excluded.keyword_zh,
                            meaning_vi = excluded.meaning_vi,
                            question_type = excluded.question_type
                        """,
                        (kw.seq_no, topic_id, kw.keyword_zh, kw.meaning_vi, kw.question_type),
                    )

            for st in SUGGESTED_TITLES:
                conn.execute(
                    """
                    INSERT INTO suggested_titles (seq_no, question_type, question_zh, title_vi, stage, status)
                    VALUES (?, ?, ?, ?, ?, 'Chưa làm')
                    ON CONFLICT(seq_no) DO UPDATE SET
                        question_type = excluded.question_type,
                        question_zh = excluded.question_zh,
                        title_vi = excluded.title_vi,
                        stage = excluded.stage
                    """,
                    (st.seq_no, st.question_type, st.question_zh, st.title_vi, st.stage),
                )

            for hk in HELPER_KEYWORDS:
                conn.execute(
                    """
                    INSERT INTO helper_keywords (seq_no, keyword_zh, meaning_vi, usage_vi)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(seq_no) DO UPDATE SET
                        keyword_zh = excluded.keyword_zh,
                        meaning_vi = excluded.meaning_vi,
                        usage_vi = excluded.usage_vi
                    """,
                    (hk.seq_no, hk.keyword_zh, hk.meaning_vi, hk.usage_vi),
                )

            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations (version, name, applied_at)
                VALUES (?, ?, ?)
                """,
                (SCHEMA_VERSION, "excel_nhom_a_mindset_why_first_priority", now),
            )

    # ── Config helpers ────────────────────────────────────────────────────────

    def get_config(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.transaction() as conn:
            row = conn.execute("SELECT value FROM channel_config WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row is not None else default

    def get_int_config(self, key: str, default: int) -> int:
        raw = self.get_config(key)
        if raw is None or not raw.strip():
            return default
        try:
            return int(raw.strip())
        except ValueError:
            return default

    def set_config(self, key: str, value: str) -> None:
        now = self._now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO channel_config (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_all_config(self) -> Dict[str, str]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT key, value FROM channel_config ORDER BY key").fetchall()
            return {str(r["key"]): str(r["value"]) for r in rows}

    # ── Topics & Keywords helpers ─────────────────────────────────────────────

    def list_topics(self, active_only: bool = True) -> List[TopicRecord]:
        sql = "SELECT * FROM topics"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY sort_order ASC, id ASC"
        with self.transaction() as conn:
            rows = conn.execute(sql).fetchall()
            return [self._row_to_topic(r) for r in rows]

    def get_topic_by_id(self, topic_id: int) -> Optional[TopicRecord]:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
            return self._row_to_topic(row) if row is not None else None

    def get_topic_by_code(self, code: str) -> Optional[TopicRecord]:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM topics WHERE code = ?", (code,)).fetchone()
            return self._row_to_topic(row) if row is not None else None

    def list_topic_keywords(self, topic_id: int) -> List[TopicKeywordRecord]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM topic_keywords
                WHERE topic_id = ?
                ORDER BY CASE WHEN question_type LIKE 'WHY%' THEN 0 ELSE 1 END, seq_no ASC
                """,
                (topic_id,),
            ).fetchall()
            return [
                TopicKeywordRecord(
                    id=int(r["id"]),
                    seq_no=int(r["seq_no"]),
                    topic_id=int(r["topic_id"]),
                    keyword_zh=str(r["keyword_zh"]),
                    meaning_vi=str(r["meaning_vi"]),
                    question_type=str(r["question_type"]),
                    status=str(r["status"]),
                )
                for r in rows
            ]

    def list_helper_keywords(self) -> List[HelperKeywordRecord]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM helper_keywords ORDER BY seq_no ASC").fetchall()
            return [
                HelperKeywordRecord(
                    id=int(r["id"]),
                    seq_no=int(r["seq_no"]),
                    keyword_zh=str(r["keyword_zh"]),
                    meaning_vi=str(r["meaning_vi"]),
                    usage_vi=str(r["usage_vi"]),
                )
                for r in rows
            ]

    def list_suggested_titles(self) -> List[SuggestedTitleRecord]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM suggested_titles ORDER BY seq_no ASC").fetchall()
            return [
                SuggestedTitleRecord(
                    id=int(r["id"]),
                    seq_no=int(r["seq_no"]),
                    question_type=str(r["question_type"]),
                    question_zh=str(r["question_zh"]),
                    title_vi=str(r["title_vi"]),
                    stage=str(r["stage"]),
                    status=str(r["status"]),
                )
                for r in rows
            ]

    def count_topic_usage(self) -> Dict[int, int]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT topic_id, COUNT(*) AS cnt FROM schedule_slots GROUP BY topic_id"
            ).fetchall()
            return {int(r["topic_id"]): int(r["cnt"]) for r in rows}

    # ── Weekly plans & slots ──────────────────────────────────────────────────

    def get_weekly_plan(self, week_start_date: str) -> Optional[Tuple[WeeklyPlanRecord, List[ScheduleSlotRecord]]]:
        with self.transaction() as conn:
            plan_row = conn.execute(
                "SELECT * FROM weekly_plans WHERE week_start_date = ?",
                (week_start_date,),
            ).fetchone()
            if plan_row is None:
                return None

            slot_rows = conn.execute(
                """
                SELECT s.*,
                       t.code AS topic_code,
                       t.name_vi AS topic_name_vi,
                       t.stage AS topic_stage,
                       t.priority_group AS topic_priority
                FROM schedule_slots s
                JOIN topics t ON t.id = s.topic_id
                WHERE s.weekly_plan_id = ?
                ORDER BY s.scheduled_date ASC, s.slot_index ASC
                """,
                (int(plan_row["id"]),),
            ).fetchall()

            return self._row_to_plan(plan_row), [self._row_to_slot(r) for r in slot_rows]

    def get_slot_by_id(self, slot_id: int) -> Optional[ScheduleSlotRecord]:
        with self.transaction() as conn:
            row = conn.execute(
                """
                SELECT s.*,
                       t.code AS topic_code,
                       t.name_vi AS topic_name_vi,
                       t.stage AS topic_stage,
                       t.priority_group AS topic_priority
                FROM schedule_slots s
                JOIN topics t ON t.id = s.topic_id
                WHERE s.id = ?
                """,
                (slot_id,),
            ).fetchone()
            return self._row_to_slot(row) if row is not None else None

    def get_slot_by_id(self, slot_id: int) -> Optional[ScheduleSlotRecord]:
        with self.transaction() as conn:
            row = conn.execute(
                """
                SELECT s.*,
                       t.code AS topic_code,
                       t.name_vi AS topic_name_vi,
                       t.stage AS topic_stage,
                       t.priority_group AS topic_priority
                FROM schedule_slots s
                JOIN topics t ON t.id = s.topic_id
                WHERE s.id = ?
                """,
                (slot_id,),
            ).fetchone()
            return self._row_to_slot(row) if row is not None else None

    def get_slot_by_date(self, scheduled_date: str, slot_index: int = 1) -> Optional[ScheduleSlotRecord]:
        with self.transaction() as conn:
            row = conn.execute(
                """
                SELECT s.*,
                       t.code AS topic_code,
                       t.name_vi AS topic_name_vi,
                       t.stage AS topic_stage,
                       t.priority_group AS topic_priority
                FROM schedule_slots s
                JOIN topics t ON t.id = s.topic_id
                WHERE s.scheduled_date = ? AND s.slot_index = ?
                """,
                (scheduled_date, slot_index),
            ).fetchone()
            return self._row_to_slot(row) if row is not None else None

    def update_slot_status(self, slot_id: int, status: str) -> None:
        now = self._now_iso()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE schedule_slots SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, slot_id),
            )

    def list_weekly_plans(self) -> List[WeeklyPlanRecord]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM weekly_plans ORDER BY week_start_date ASC").fetchall()
            return [self._row_to_plan(r) for r in rows]

    def create_weekly_plan(
        self,
        week_start_date: str,
        week_end_date: str,
        week_number: int,
        videos_per_day: int,
        slots: List[Dict[str, Any]],
        new_rotation_cursor: int,
    ) -> Tuple[WeeklyPlanRecord, List[ScheduleSlotRecord]]:
        now = self._now_iso()
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO weekly_plans (
                    week_start_date, week_end_date, week_number,
                    videos_per_day, total_slots, status, sent_at, created_at
                ) VALUES (?, ?, ?, ?, ?, 'planned', NULL, ?)
                """,
                (week_start_date, week_end_date, week_number, videos_per_day, len(slots), now),
            )
            plan_id = int(cur.lastrowid)

            for s in slots:
                conn.execute(
                    """
                    INSERT INTO schedule_slots (
                        weekly_plan_id, scheduled_date, day_of_week, slot_index,
                        topic_id, keyword_zh, suggested_angle_vi, question_type, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                    """,
                    (
                        plan_id,
                        s["scheduled_date"],
                        s["day_of_week"],
                        s["slot_index"],
                        s["topic_id"],
                        s["keyword_zh"],
                        s["suggested_angle_vi"],
                        s.get("question_type", WHY_TYPE),
                        now,
                        now,
                    ),
                )

            conn.execute(
                """
                INSERT INTO channel_config (key, value, updated_at)
                VALUES ('rotation_cursor', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (str(new_rotation_cursor), now),
            )

        loaded = self.get_weekly_plan(week_start_date)
        assert loaded is not None
        return loaded

    def fill_missing_slots_for_week(
        self,
        week_start_date: str,
        videos_per_day: int,
        slots_to_insert: List[Dict[str, Any]],
        new_rotation_cursor: int,
    ) -> Tuple[WeeklyPlanRecord, List[ScheduleSlotRecord]]:
        """Insert missing slots into an existing partially-populated weekly plan (preserving existing slots)."""
        now = self._now_iso()
        with self.transaction() as conn:
            plan_row = conn.execute(
                "SELECT * FROM weekly_plans WHERE week_start_date = ?",
                (week_start_date,),
            ).fetchone()
            if plan_row is None:
                raise ValueError(f"Weekly plan not found for {week_start_date}")
            plan_id = int(plan_row["id"])

            existing_keys = {
                (str(r["scheduled_date"]), int(r["slot_index"]))
                for r in conn.execute(
                    "SELECT scheduled_date, slot_index FROM schedule_slots WHERE weekly_plan_id = ?",
                    (plan_id,),
                ).fetchall()
            }

            for s in slots_to_insert:
                key = (str(s["scheduled_date"]), int(s["slot_index"]))
                if key in existing_keys:
                    continue
                conn.execute(
                    """
                    INSERT INTO schedule_slots (
                        weekly_plan_id, scheduled_date, day_of_week, slot_index,
                        topic_id, keyword_zh, suggested_angle_vi, question_type, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                    """,
                    (
                        plan_id,
                        s["scheduled_date"],
                        s["day_of_week"],
                        s["slot_index"],
                        s["topic_id"],
                        s["keyword_zh"],
                        s["suggested_angle_vi"],
                        s.get("question_type", WHY_TYPE),
                        now,
                        now,
                    ),
                )

            total_slots = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM schedule_slots WHERE weekly_plan_id = ?",
                    (plan_id,),
                ).fetchone()["cnt"]
            )
            conn.execute(
                "UPDATE weekly_plans SET videos_per_day = ?, total_slots = ? WHERE id = ?",
                (videos_per_day, total_slots, plan_id),
            )
            conn.execute(
                """
                INSERT INTO channel_config (key, value, updated_at)
                VALUES ('rotation_cursor', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (str(new_rotation_cursor), now),
            )

        loaded = self.get_weekly_plan(week_start_date)
        assert loaded is not None
        return loaded

    def replace_planned_slots_for_week(
        self,
        week_start_date: str,
        videos_per_day: int,
        new_slots: List[Dict[str, Any]],
        new_rotation_cursor: int,
    ) -> Tuple[WeeklyPlanRecord, List[ScheduleSlotRecord], int]:
        """Replace only 'planned' slots (keeping any slots with extracted .docx or active decisions)."""
        now = self._now_iso()
        with self.transaction() as conn:
            plan_row = conn.execute(
                "SELECT * FROM weekly_plans WHERE week_start_date = ?",
                (week_start_date,),
            ).fetchone()
            if plan_row is None:
                raise ValueError(f"Weekly plan not found for {week_start_date}")

            plan_id = int(plan_row["id"])
            locked_rows = conn.execute(
                """
                SELECT scheduled_date, slot_index
                FROM schedule_slots
                WHERE weekly_plan_id = ? AND status != 'planned'
                """,
                (plan_id,),
            ).fetchall()
            locked_keys = {(str(r["scheduled_date"]), int(r["slot_index"])) for r in locked_rows}

            conn.execute(
                "DELETE FROM schedule_slots WHERE weekly_plan_id = ? AND status = 'planned'",
                (plan_id,),
            )

            for s in new_slots:
                key = (str(s["scheduled_date"]), int(s["slot_index"]))
                if key in locked_keys:
                    continue
                conn.execute(
                    """
                    INSERT INTO schedule_slots (
                        weekly_plan_id, scheduled_date, day_of_week, slot_index,
                        topic_id, keyword_zh, suggested_angle_vi, question_type, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                    """,
                    (
                        plan_id,
                        s["scheduled_date"],
                        s["day_of_week"],
                        s["slot_index"],
                        s["topic_id"],
                        s["keyword_zh"],
                        s["suggested_angle_vi"],
                        s.get("question_type", WHY_TYPE),
                        now,
                        now,
                    ),
                )

            total_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM schedule_slots WHERE weekly_plan_id = ?",
                (plan_id,),
            ).fetchone()
            total_slots = int(total_row["cnt"]) if total_row is not None else 0

            conn.execute(
                "UPDATE weekly_plans SET videos_per_day = ?, total_slots = ? WHERE id = ?",
                (videos_per_day, total_slots, plan_id),
            )
            conn.execute(
                """
                INSERT INTO channel_config (key, value, updated_at)
                VALUES ('rotation_cursor', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (str(new_rotation_cursor), now),
            )

        loaded = self.get_weekly_plan(week_start_date)
        assert loaded is not None
        return loaded[0], loaded[1], len(locked_keys)

    def mark_weekly_plan_sent(self, week_start_date: str) -> None:
        now = self._now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE weekly_plans
                SET sent_at = ?, status = CASE WHEN status = 'planned' THEN 'sent' ELSE status END
                WHERE week_start_date = ?
                """,
                (now, week_start_date),
            )

    # ── Video candidates (Bilibili hunting + DOCX extraction + review) ────────

    def get_used_bvids(self) -> Set[str]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT DISTINCT bvid FROM video_candidates").fetchall()
            return {str(r["bvid"]) for r in rows if r["bvid"]}

    def list_candidates_for_slot(
        self,
        slot_id: int,
        include_rejected: bool = False,
    ) -> List[VideoCandidateRecord]:
        sql = "SELECT * FROM video_candidates WHERE slot_id = ?"
        if not include_rejected:
            sql += " AND status != 'rejected'"
        sql += " ORDER BY CASE status WHEN 'approved' THEN 0 WHEN 'ready' THEN 1 ELSE 2 END, rank_order ASC, id ASC"
        with self.transaction() as conn:
            rows = conn.execute(sql, (slot_id,)).fetchall()
            return [self._row_to_candidate(r) for r in rows]

    def list_candidates_for_plan(self, weekly_plan_id: int) -> Dict[int, List[VideoCandidateRecord]]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT vc.*
                FROM video_candidates vc
                JOIN schedule_slots s ON s.id = vc.slot_id
                WHERE s.weekly_plan_id = ? AND vc.status != 'rejected'
                ORDER BY vc.slot_id ASC, vc.rank_order ASC, vc.id ASC
                """,
                (weekly_plan_id,),
            ).fetchall()
        grouped: Dict[int, List[VideoCandidateRecord]] = {}
        for r in rows:
            rec = self._row_to_candidate(r)
            grouped.setdefault(rec.slot_id, []).append(rec)
        return grouped

    def get_candidate_by_id(self, candidate_id: int) -> Optional[VideoCandidateRecord]:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM video_candidates WHERE id = ?", (candidate_id,)).fetchone()
            return self._row_to_candidate(row) if row is not None else None

    def upsert_candidates_for_slot(
        self,
        slot_id: int,
        candidates: List[Dict[str, Any]],
        clear_unextracted: bool = False,
    ) -> List[VideoCandidateRecord]:
        now = self._now_iso()
        with self.transaction() as conn:
            if clear_unextracted:
                conn.execute(
                    """
                    DELETE FROM video_candidates
                    WHERE slot_id = ? AND status IN ('candidate', 'error') AND is_manual = 0
                    """,
                    (slot_id,),
                )
            existing_max = conn.execute(
                "SELECT COALESCE(MAX(rank_order), 0) AS mx FROM video_candidates WHERE slot_id = ?",
                (slot_id,),
            ).fetchone()
            next_rank = int(existing_max["mx"]) + 1 if existing_max else 1

            for item in candidates:
                rank_val = int(item.get("rank_order") or next_rank)
                next_rank = max(next_rank, rank_val) + 1
                conn.execute(
                    """
                    INSERT INTO video_candidates (
                        slot_id, rank_order, bvid, url, title_zh, title_vi, author,
                        duration_sec, views, likes, coins, favorites, comments_count,
                        pubdate_ts, score, search_query, status, docx_path, summary_json_path,
                        is_manual, error_message, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                    ON CONFLICT(slot_id, bvid) DO UPDATE SET
                        title_zh = CASE WHEN excluded.title_zh != '' THEN excluded.title_zh ELSE video_candidates.title_zh END,
                        author = CASE WHEN excluded.author != '' THEN excluded.author ELSE video_candidates.author END,
                        duration_sec = CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE video_candidates.duration_sec END,
                        views = MAX(video_candidates.views, excluded.views),
                        likes = MAX(video_candidates.likes, excluded.likes),
                        favorites = MAX(video_candidates.favorites, excluded.favorites),
                        comments_count = MAX(video_candidates.comments_count, excluded.comments_count),
                        score = excluded.score,
                        status = CASE WHEN video_candidates.status = 'rejected' THEN 'candidate' ELSE video_candidates.status END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        slot_id,
                        rank_val,
                        str(item["bvid"]),
                        str(item["url"]),
                        str(item.get("title_zh") or ""),
                        str(item.get("title_vi") or ""),
                        str(item.get("author") or ""),
                        int(item.get("duration_sec") or 0),
                        int(item.get("views") or 0),
                        int(item.get("likes") or 0),
                        int(item.get("coins") or 0),
                        int(item.get("favorites") or 0),
                        int(item.get("comments_count") or 0),
                        int(item.get("pubdate_ts") or 0),
                        float(item.get("score") or 0.0),
                        str(item.get("search_query") or ""),
                        str(item.get("status") or "candidate"),
                        str(item.get("docx_path") or ""),
                        str(item.get("summary_json_path") or ""),
                        1 if item.get("is_manual") else 0,
                        now,
                        now,
                    ),
                )

            conn.execute(
                """
                UPDATE schedule_slots
                SET status = CASE WHEN status = 'planned' THEN 'hunting' ELSE status END,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, slot_id),
            )
        return self.list_candidates_for_slot(slot_id)

    def update_candidate_extraction(
        self,
        candidate_id: int,
        *,
        status: str,
        title_vi: str = "",
        title_zh: str = "",
        author: str = "",
        duration_sec: Optional[int] = None,
        views: Optional[int] = None,
        likes: Optional[int] = None,
        coins: Optional[int] = None,
        favorites: Optional[int] = None,
        comments_count: Optional[int] = None,
        docx_path: str = "",
        summary_json_path: str = "",
        error_message: str = "",
    ) -> Optional[VideoCandidateRecord]:
        now = self._now_iso()
        with self.transaction() as conn:
            cur_row = conn.execute("SELECT * FROM video_candidates WHERE id = ?", (candidate_id,)).fetchone()
            if cur_row is None:
                return None
            slot_id = int(cur_row["slot_id"])

            conn.execute(
                """
                UPDATE video_candidates
                SET status = ?,
                    title_vi = CASE WHEN ? != '' THEN ? ELSE title_vi END,
                    title_zh = CASE WHEN ? != '' THEN ? ELSE title_zh END,
                    author = CASE WHEN ? != '' THEN ? ELSE author END,
                    duration_sec = COALESCE(?, duration_sec),
                    views = COALESCE(?, views),
                    likes = COALESCE(?, likes),
                    coins = COALESCE(?, coins),
                    favorites = COALESCE(?, favorites),
                    comments_count = COALESCE(?, comments_count),
                    docx_path = CASE WHEN ? != '' THEN ? ELSE docx_path END,
                    summary_json_path = CASE WHEN ? != '' THEN ? ELSE summary_json_path END,
                    error_message = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    title_vi,
                    title_vi,
                    title_zh,
                    title_zh,
                    author,
                    author,
                    duration_sec,
                    views,
                    likes,
                    coins,
                    favorites,
                    comments_count,
                    docx_path,
                    docx_path,
                    summary_json_path,
                    summary_json_path,
                    error_message,
                    now,
                    candidate_id,
                ),
            )

            if status == "ready":
                conn.execute(
                    """
                    UPDATE schedule_slots
                    SET status = CASE WHEN status IN ('planned', 'hunting') THEN 'ready_review' ELSE status END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now, slot_id),
                )

        return self.get_candidate_by_id(candidate_id)

    def set_candidate_decision(self, candidate_id: int, decision: str) -> Optional[VideoCandidateRecord]:
        """Mark a candidate 'approved' or 'rejected' and sync parent schedule_slot status."""
        if decision not in {"approved", "rejected", "ready", "candidate"}:
            raise ValueError(f"Unsupported candidate decision: {decision}")
        now = self._now_iso()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM video_candidates WHERE id = ?", (candidate_id,)).fetchone()
            if row is None:
                return None
            slot_id = int(row["slot_id"])

            if decision == "approved":
                conn.execute(
                    """
                    UPDATE video_candidates
                    SET status = CASE WHEN docx_path != '' THEN 'ready' ELSE 'candidate' END,
                        updated_at = ?
                    WHERE slot_id = ? AND status = 'approved' AND id != ?
                    """,
                    (now, slot_id, candidate_id),
                )
                conn.execute(
                    "UPDATE video_candidates SET status = 'approved', updated_at = ? WHERE id = ?",
                    (now, candidate_id),
                )
                conn.execute(
                    "UPDATE schedule_slots SET status = 'approved', updated_at = ? WHERE id = ?",
                    (now, slot_id),
                )
            else:
                conn.execute(
                    "UPDATE video_candidates SET status = ?, updated_at = ? WHERE id = ?",
                    (decision, now, candidate_id),
                )
                if decision == "rejected":
                    approved_left = int(
                        conn.execute(
                            "SELECT COUNT(*) AS c FROM video_candidates WHERE slot_id = ? AND status = 'approved'",
                            (slot_id,),
                        ).fetchone()["c"]
                    )
                    if approved_left == 0:
                        ready_left = int(
                            conn.execute(
                                "SELECT COUNT(*) AS c FROM video_candidates WHERE slot_id = ? AND status = 'ready'",
                                (slot_id,),
                            ).fetchone()["c"]
                        )
                        new_slot_status = "ready_review" if ready_left > 0 else "hunting"
                        conn.execute(
                            "UPDATE schedule_slots SET status = ?, updated_at = ? WHERE id = ?",
                            (new_slot_status, now, slot_id),
                        )
        return self.get_candidate_by_id(candidate_id)

    def get_overview_stats(self) -> Dict[str, Any]:
        with self.transaction() as conn:
            topic_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM topics WHERE is_active = 1").fetchone()["c"]
            )
            kw_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM topic_keywords").fetchone()["c"])
            why_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM topic_keywords WHERE question_type LIKE 'WHY%'").fetchone()["c"]
            )
            how_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM topic_keywords WHERE question_type LIKE 'HOW%'").fetchone()["c"]
            )
            helper_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM helper_keywords").fetchone()["c"])
            title_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM suggested_titles").fetchone()["c"])
            plan_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM weekly_plans").fetchone()["c"])
            slot_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM schedule_slots").fetchone()["c"])
            done_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM schedule_slots WHERE status = 'done'").fetchone()["c"]
            )
            cand_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM video_candidates WHERE status != 'rejected'").fetchone()["c"]
            )
            docx_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM video_candidates WHERE docx_path != '' AND status != 'rejected'"
                ).fetchone()["c"]
            )
            approved_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM video_candidates WHERE status = 'approved'"
                ).fetchone()["c"]
            )
        return {
            "active_topics": topic_cnt,
            "total_keywords": kw_cnt,
            "why_keywords": why_cnt,
            "how_keywords": how_cnt,
            "helper_keywords": helper_cnt,
            "suggested_titles": title_cnt,
            "weekly_plans": plan_cnt,
            "total_slots": slot_cnt,
            "done_slots": done_cnt,
            "video_candidates": cand_cnt,
            "ready_docx": docx_cnt,
            "approved_videos": approved_cnt,
        }

    # ── Row mappers ───────────────────────────────────────────────────────────

    @staticmethod
    def _row_to_topic(row: sqlite3.Row) -> TopicRecord:
        return TopicRecord(
            id=int(row["id"]),
            code=str(row["code"]),
            sort_order=int(row["sort_order"]),
            name_vi=str(row["name_vi"]),
            source_set=str(row["source_set"]),
            priority_group=str(row["priority_group"]),
            stage=str(row["stage"]),
            description_vi=str(row["description_vi"]),
            target_audience=str(row["target_audience"]),
            keywords_zh=list(json.loads(str(row["keywords_zh_json"]))),
            content_angles=list(json.loads(str(row["content_angles_json"]))),
            is_active=bool(row["is_active"]),
        )

    @staticmethod
    def _row_to_plan(row: sqlite3.Row) -> WeeklyPlanRecord:
        return WeeklyPlanRecord(
            id=int(row["id"]),
            week_start_date=str(row["week_start_date"]),
            week_end_date=str(row["week_end_date"]),
            week_number=int(row["week_number"]),
            videos_per_day=int(row["videos_per_day"]),
            total_slots=int(row["total_slots"]),
            status=str(row["status"]),
            sent_at=str(row["sent_at"]) if row["sent_at"] else None,
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _row_to_slot(row: sqlite3.Row) -> ScheduleSlotRecord:
        return ScheduleSlotRecord(
            id=int(row["id"]),
            weekly_plan_id=int(row["weekly_plan_id"]),
            scheduled_date=str(row["scheduled_date"]),
            day_of_week=int(row["day_of_week"]),
            slot_index=int(row["slot_index"]),
            topic_id=int(row["topic_id"]),
            topic_code=str(row["topic_code"]),
            topic_name_vi=str(row["topic_name_vi"]),
            topic_stage=str(row["topic_stage"]),
            topic_priority=str(row["topic_priority"]),
            keyword_zh=str(row["keyword_zh"]),
            suggested_angle_vi=str(row["suggested_angle_vi"]),
            question_type=str(row["question_type"]),
            status=str(row["status"]),
        )

    @staticmethod
    def _row_to_candidate(row: sqlite3.Row) -> VideoCandidateRecord:
        return VideoCandidateRecord(
            id=int(row["id"]),
            slot_id=int(row["slot_id"]),
            rank_order=int(row["rank_order"]),
            bvid=str(row["bvid"]),
            url=str(row["url"]),
            title_zh=str(row["title_zh"]),
            title_vi=str(row["title_vi"]),
            author=str(row["author"]),
            duration_sec=int(row["duration_sec"]),
            views=int(row["views"]),
            likes=int(row["likes"]),
            coins=int(row["coins"]),
            favorites=int(row["favorites"]),
            comments_count=int(row["comments_count"]),
            pubdate_ts=int(row["pubdate_ts"]),
            score=float(row["score"]),
            search_query=str(row["search_query"]),
            status=str(row["status"]),
            docx_path=str(row["docx_path"]),
            summary_json_path=str(row["summary_json_path"]),
            is_manual=bool(row["is_manual"]),
            error_message=str(row["error_message"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
