"""Permanent custom keyword storage: instant local JSON + background sync to private GitHub repo."""

from __future__ import annotations

import base64
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core.config import Settings

_STORE_LOCK = threading.Lock()
_CACHE_LOADED = False
_CACHE_ITEMS: List[Dict[str, Any]] = []
_GITHUB_FILE_PATH = "custom_keywords.json"


def _now_iso(offset_hours: int = 7) -> str:
    return datetime.now(timezone(timedelta(hours=offset_hours))).isoformat(timespec="seconds")


def _local_path(cfg: Settings) -> Path:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    return cfg.data_dir / _GITHUB_FILE_PATH


def _gh_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "telegram-super-miniapp-store",
    }


def _save_local(cfg: Settings, items: List[Dict[str, Any]]) -> None:
    path = _local_path(cfg)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_local(cfg: Settings) -> List[Dict[str, Any]]:
    path = _local_path(cfg)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("items", []) if isinstance(raw, dict) else []
        return [x for x in items if isinstance(x, dict) and x.get("keyword_zh")]
    except Exception:
        return []


def sync_from_cloud(cfg: Settings) -> int:
    """Pull custom_keywords.json from private GitHub data repo on startup (if configured)."""
    global _CACHE_LOADED, _CACHE_ITEMS
    local_items = _load_local(cfg)
    cloud_items: Optional[List[Dict[str, Any]]] = None

    token = (cfg.github_data_token or "").strip()
    repo = (cfg.github_data_repo or "").strip()
    if token and repo:
        url = f"https://api.github.com/repos/{repo}/contents/{_GITHUB_FILE_PATH}"
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=15.0) as c:
                r = c.get(url)
                if r.status_code == 200:
                    payload = r.json()
                    content_b64 = payload.get("content", "")
                    if content_b64:
                        decoded = base64.b64decode(content_b64).decode("utf-8")
                        parsed = json.loads(decoded)
                        arr = parsed.get("items", []) if isinstance(parsed, dict) else []
                        cloud_items = [x for x in arr if isinstance(x, dict) and x.get("keyword_zh")]
                        print(f"[KeywordStore] Synced {len(cloud_items)} permanent keywords from GitHub ({repo})")
                elif r.status_code == 404:
                    cloud_items = []
                    print(f"[KeywordStore] Cloud store initialized empty ({repo})")
        except Exception as exc:
            print(f"[KeywordStore] Warning reading cloud store: {exc}")

    # Merge cloud + local deduplicated by (topic_code, keyword_zh)
    merged: List[Dict[str, Any]] = []
    seen = set()
    for src in (cloud_items if cloud_items is not None else [], local_items):
        for item in src:
            key = (str(item.get("topic_code", "")).upper(), str(item.get("keyword_zh", "")).strip().lower())
            if key in seen or not key[1]:
                continue
            seen.add(key)
            merged.append(item)

    with _STORE_LOCK:
        _CACHE_ITEMS = merged
        _CACHE_LOADED = True
        _save_local(cfg, merged)
    return len(merged)


def push_to_cloud_sync(cfg: Settings, items_snapshot: List[Dict[str, Any]]) -> bool:
    """Persist custom_keywords.json to private GitHub repo (retries once on SHA conflict)."""
    token = (cfg.github_data_token or "").strip()
    repo = (cfg.github_data_repo or "").strip()
    if not token or not repo:
        return False

    url = f"https://api.github.com/repos/{repo}/contents/{_GITHUB_FILE_PATH}"
    body_text = json.dumps({"version": 1, "items": items_snapshot}, ensure_ascii=False, indent=2)
    b64 = base64.b64encode(body_text.encode("utf-8")).decode("ascii")

    for attempt in range(2):
        try:
            with httpx.Client(headers=_gh_headers(token), timeout=20.0) as c:
                sha = None
                get_r = c.get(url)
                if get_r.status_code == 200:
                    sha = get_r.json().get("sha")
                payload: Dict[str, Any] = {
                    "message": f"Sync {len(items_snapshot)} custom keywords",
                    "content": b64,
                }
                if sha:
                    payload["sha"] = sha
                put_r = c.put(url, json=payload)
                if put_r.status_code in (200, 201):
                    return True
                if put_r.status_code == 409 and attempt == 0:
                    continue
                print(f"[KeywordStore] GitHub sync failed: {put_r.status_code} {put_r.text[:200]}")
                return False
        except Exception as exc:
            print(f"[KeywordStore] GitHub sync error: {exc}")
            return False
    return False


def _ensure_loaded(cfg: Settings) -> None:
    global _CACHE_LOADED, _CACHE_ITEMS
    if _CACHE_LOADED:
        return
    with _STORE_LOCK:
        if not _CACHE_LOADED:
            _CACHE_ITEMS = _load_local(cfg)
            _CACHE_LOADED = True


def list_custom_keywords(cfg: Settings, topic_code: Optional[str] = None) -> List[Dict[str, Any]]:
    _ensure_loaded(cfg)
    with _STORE_LOCK:
        items = list(_CACHE_ITEMS)
    if topic_code:
        tc = topic_code.strip().upper()
        items = [x for x in items if str(x.get("topic_code", "")).upper() == tc]
    return items


def add_custom_keywords(
    cfg: Settings,
    topic_code: str,
    new_entries: List[Dict[str, Any]],
    existing_zh_set: Optional[set] = None,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Add deduplicated custom keywords to memory + local file; returns (added_items, full_snapshot)."""
    _ensure_loaded(cfg)
    tc = topic_code.strip().upper()
    existing_norm = {s.strip().lower() for s in (existing_zh_set or set()) if s}

    added: List[Dict[str, Any]] = []
    with _STORE_LOCK:
        for it in _CACHE_ITEMS:
            if str(it.get("topic_code", "")).upper() == tc:
                existing_norm.add(str(it.get("keyword_zh", "")).strip().lower())

        now = _now_iso(cfg.timezone_offset_hours)
        for entry in new_entries:
            zh = str(entry.get("keyword_zh") or "").strip()
            vi = str(entry.get("meaning_vi") or "").strip()
            if not zh:
                continue
            norm = zh.lower()
            if norm in existing_norm:
                continue
            existing_norm.add(norm)
            qtype = str(entry.get("question_type") or "HOW? (Cách làm)").strip()
            if qtype.upper().startswith("WHY"):
                qtype = "WHY? (Tư duy)"
            else:
                qtype = "HOW? (Cách làm)"
            rec = {
                "id": f"kw_{uuid.uuid4().hex[:10]}",
                "topic_code": tc,
                "keyword_zh": zh,
                "meaning_vi": vi or zh,
                "question_type": qtype,
                "source": str(entry.get("source") or "AI").strip(),
                "seed_input": str(entry.get("seed_input") or "").strip(),
                "created_at": now,
            }
            _CACHE_ITEMS.insert(0, rec)
            added.append(rec)

        if added:
            _save_local(cfg, _CACHE_ITEMS)
        snapshot = list(_CACHE_ITEMS)
    return added, snapshot


def delete_custom_keyword(cfg: Settings, topic_code: str, kw_id: str) -> tuple[bool, List[Dict[str, Any]]]:
    """Delete a custom keyword by ID; returns (deleted, full_snapshot)."""
    _ensure_loaded(cfg)
    tc = topic_code.strip().upper()
    with _STORE_LOCK:
        before = len(_CACHE_ITEMS)
        _CACHE_ITEMS[:] = [
            x for x in _CACHE_ITEMS
            if not (str(x.get("id")) == kw_id and str(x.get("topic_code", "")).upper() == tc)
        ]
        deleted = len(_CACHE_ITEMS) < before
        if deleted:
            _save_local(cfg, _CACHE_ITEMS)
        snapshot = list(_CACHE_ITEMS)
    return deleted, snapshot


def is_cloud_persistence_enabled(cfg: Settings) -> bool:
    return bool((cfg.github_data_token or "").strip() and (cfg.github_data_repo or "").strip())
