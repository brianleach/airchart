"""SQLite stage tracker plus on-disk JSON artifacts, so interrupted runs resume without re-spending."""

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import config


def safe_key(key: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", key)[:80]
    if slug == key:
        return slug
    return f"{slug}-{hashlib.sha1(key.encode()).hexdigest()[:10]}"


class State:
    def __init__(self, db_path: Path | None = None, cache_dir: Path | None = None):
        self.cache_dir = cache_dir or config.CACHE
        db_path = db_path or config.DATA / "state.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path, timeout=30)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS artifacts (
                stage TEXT NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL,
                path TEXT, error TEXT, updated_at TEXT NOT NULL,
                PRIMARY KEY (stage, key))"""
        )
        self.db.commit()

    def artifact_path(self, stage: str, key: str) -> Path:
        return self.cache_dir / stage / f"{safe_key(key)}.json"

    def status(self, stage: str, key: str) -> str | None:
        row = self.db.execute("SELECT status FROM artifacts WHERE stage=? AND key=?", (stage, key)).fetchone()
        return row[0] if row else None

    def mark(self, stage: str, key: str, status: str, path: Path | None = None, error: str | None = None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO artifacts VALUES (?,?,?,?,?,?)",
            (stage, key, status, str(path) if path else None, error, datetime.now(UTC).isoformat()),
        )
        self.db.commit()

    def load(self, stage: str, key: str) -> Any | None:
        path = self.artifact_path(stage, key)
        if self.status(stage, key) == "done" and path.exists():
            return json.loads(path.read_text())
        return None

    def cached(self, stage: str, key: str, fn: Callable[[], Any]) -> Any:
        hit = self.load(stage, key)
        if hit is not None:
            return hit
        try:
            value = fn()
        except Exception as exc:
            self.mark(stage, key, "failed", error=f"{type(exc).__name__}: {exc}")
            raise
        path = self.artifact_path(stage, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False))
        tmp.replace(path)
        self.mark(stage, key, "done", path)
        return value

    def failures(self) -> list[tuple[str, str, str]]:
        return self.db.execute("SELECT stage, key, error FROM artifacts WHERE status='failed'").fetchall()
