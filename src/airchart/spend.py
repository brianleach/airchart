"""Token ledger and hard budget for paid model calls, persisted so a restarted batch cannot reset it."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from . import config


class BudgetExceeded(RuntimeError):
    pass


def db_path() -> Path:
    return config.DATA / "spend.sqlite"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS calls (
        at TEXT NOT NULL, provider TEXT NOT NULL, requested TEXT NOT NULL, served TEXT,
        purpose TEXT NOT NULL, prompt_tokens INTEGER NOT NULL, completion_tokens INTEGER NOT NULL)""")
    return db


def used() -> int:
    with connect() as db:
        row = db.execute("SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM calls").fetchone()
    return int(row[0])


def check(purpose: str) -> None:
    """Refuse the call before it is made once the ledger has reached the budget."""
    spent = used()
    if spent >= config.TOKEN_BUDGET:
        raise BudgetExceeded(
            f"token budget reached: {spent:,} of {config.TOKEN_BUDGET:,} used, refusing {purpose}. "
            "Review `airchart spend`, then raise AIRCHART_TOKEN_BUDGET deliberately to continue."
        )


def record(provider: str, requested: str, served: str | None, purpose: str, usage: dict) -> None:
    with connect() as db:
        db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?)", (
            datetime.now(UTC).isoformat(), provider, requested, served, purpose,
            int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)))


def summary() -> dict:
    with connect() as db:
        rows = db.execute("""SELECT purpose, COUNT(*), SUM(prompt_tokens), SUM(completion_tokens)
                             FROM calls GROUP BY purpose ORDER BY purpose""").fetchall()
    total = sum((p or 0) + (c or 0) for _, _, p, c in rows)
    return {"budget": config.TOKEN_BUDGET, "used": total, "remaining": max(0, config.TOKEN_BUDGET - total),
            "by_purpose": {purpose: {"calls": n, "prompt_tokens": p or 0, "completion_tokens": c or 0}
                           for purpose, n, p, c in rows}}
