"""Cloud-ready unified configuration for Hugging Face Spaces (Docker) & local development."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Set

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    outputs_dir: Path = PROJECT_ROOT / "outputs"
    sqlite_path: Path = PROJECT_ROOT / "data" / "tiktok_assistant.db"
    bilibili_cookies_file: Path = PROJECT_ROOT / "data" / "bilibili_cookies.json"
    youtube_cookies_file: Path = PROJECT_ROOT / "data" / "youtube_cookies.txt"

    # AI Keys
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.7-flash"
    groq_api_key: str = ""
    groq_whisper_model: str = "whisper-large-v3-turbo"

    # Telegram Bot & Mini App
    telegram_bot_token: str = ""
    telegram_allowed_user_ids: str = ""
    space_url: str = ""  # e.g. https://<user>-<space>.hf.space
    webhook_secret: str = ""

    # Optional Cloud Persistence (Private GitHub Data Repo / Supabase) & Apify Douyin Scanner
    supabase_url: str = ""
    supabase_key: str = ""
    github_data_token: str = ""
    github_data_repo: str = ""
    apify_token: str = ""

    # Engine tuning
    max_comments: int = 40
    max_videos: int = 0
    page_delay_sec: float = 0.6
    request_timeout_sec: float = 20.0
    timezone_offset_hours: int = 7
    headless_browser: bool = True

    @property
    def allowed_user_id_set(self) -> Set[int]:
        return {int(x.strip()) for x in (self.telegram_allowed_user_ids or "").split(",") if x.strip().isdigit()}


def _materialize_secret_files(data_dir: Path) -> None:
    """Write BILIBILI_COOKIES_JSON and YOUTUBE_COOKIES_B64 Space Secrets to data/ cleanly on startup."""
    data_dir.mkdir(parents=True, exist_ok=True)

    bili_raw = os.getenv("BILIBILI_COOKIES_JSON", "").strip()
    bili_path = data_dir / "bilibili_cookies.json"
    if bili_raw:
        try:
            # Accept either raw JSON or base64-encoded JSON
            if not (bili_raw.startswith("{") or bili_raw.startswith("[")):
                bili_raw = base64.b64decode(bili_raw).decode("utf-8")
            parsed = json.loads(bili_raw)
            bili_path.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            print(f"[Config] Cảnh báo BILIBILI_COOKIES_JSON không hợp lệ: {exc}")

    yt_b64 = os.getenv("YOUTUBE_COOKIES_B64", "").strip()
    yt_path = data_dir / "youtube_cookies.txt"
    if yt_b64:
        try:
            decoded = base64.b64decode(yt_b64).decode("utf-8", errors="ignore")
            if decoded.strip():
                yt_path.write_text(decoded, encoding="utf-8")
        except Exception as exc:
            print(f"[Config] Cảnh báo YOUTUBE_COOKIES_B64 không hợp lệ: {exc}")


def get_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    data_dir = Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "data")))
    outputs_dir = Path(os.getenv("OUTPUTS_DIR", str(PROJECT_ROOT / "outputs")))
    data_dir.mkdir(parents=True, exist_ok=True)
    outputs_dir.mkdir(parents=True, exist_ok=True)
    _materialize_secret_files(data_dir)

    space_url = (os.getenv("SPACE_URL") or os.getenv("RENDER_EXTERNAL_URL") or os.getenv("APP_URL") or "").strip().rstrip("/")
    if not space_url:
        # Auto-detect Hugging Face Space URL from HF built-in SPACE_HOST env var!
        hf_host = (os.getenv("SPACE_HOST") or "").strip()
        if hf_host:
            space_url = f"https://{hf_host}" if not hf_host.startswith("http") else hf_host.rstrip("/")

    return Settings(
        project_root=PROJECT_ROOT,
        data_dir=data_dir,
        outputs_dir=outputs_dir,
        sqlite_path=data_dir / "tiktok_assistant.db",
        bilibili_cookies_file=data_dir / "bilibili_cookies.json",
        youtube_cookies_file=data_dir / "youtube_cookies.txt",
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.7-flash").strip() or "gemini-3.7-flash",
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_whisper_model=os.getenv("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo",
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_allowed_user_ids=os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").strip(),
        space_url=space_url,
        webhook_secret=os.getenv("WEBHOOK_SECRET", "").strip(),
        supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        supabase_key=os.getenv("SUPABASE_KEY", "").strip(),
        github_data_token=os.getenv("GITHUB_DATA_TOKEN", "").strip(),
        github_data_repo=os.getenv("GITHUB_DATA_REPO", "").strip(),
        apify_token=os.getenv("APIFY_TOKEN", "").strip(),
        max_comments=_env_int("MAX_COMMENTS", 40),
        max_videos=_env_int("MAX_VIDEOS", 0),
        timezone_offset_hours=_env_int("TIMEZONE_OFFSET_HOURS", 7),
        headless_browser=_env_bool("HEADLESS_BROWSER", True),
    )
