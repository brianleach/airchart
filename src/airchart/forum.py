"""Optional seed: parse a forum thread or text transcript of countdowns into records."""

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

import requests
from pydantic import BaseModel

from . import config, llm, profile
from .dates import parse_date
from .state import State

CHUNK_CHARS = 60_000


class ForumEntry(BaseModel):
    rank: int
    artist: str
    song: str


class ForumCountdown(BaseModel):
    region: Literal[tuple([*profile.active().regions, "unknown"])]  # type: ignore[valid-type]
    air_date: str | None
    date_text: str
    vj: str | None
    entries: list[ForumEntry]
    notes: str | None


class ForumParse(BaseModel):
    countdowns: list[ForumCountdown]


SYSTEM = profile.active().prompts["forum"] + """
transcripts. Return one countdown per dated chart the text lists, with every rank it gives. Copy the artist and song
as written. air_date is YYYY-MM-DD when the post gives a full date, otherwise YYYY-MM or YYYY, and date_text quotes the
date as written. Ignore discussion that does not list a chart."""


def fetch_text(source: str) -> str:
    if Path(source).exists():
        raw = Path(source).read_text()
    else:
        resp = requests.get(source, headers={"User-Agent": profile.active().user_agent}, timeout=60)
        resp.raise_for_status()
        raw = resp.text
    if "<html" in raw[:2000].lower():
        raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
        raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", raw)
        raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"[ \t]+", " ", raw)


def chunks(text: str) -> list[str]:
    out, cur = [], ""
    for para in text.split("\n"):
        if len(cur) + len(para) > CHUNK_CHARS and cur:
            out.append(cur)
            cur = ""
        cur += para + "\n"
    return out + ([cur] if cur.strip() else [])


def ingest(state: State, source: str, region: str | None) -> list[dict]:
    text = fetch_text(source)
    key = hashlib.sha256(text.encode()).hexdigest()[:16]
    records = []
    for i, chunk in enumerate(chunks(text)):
        parsed = state.cached("forum", f"{key}-{i}", lambda c=chunk: llm.structured(config.TEXT_MODEL, SYSTEM, c, ForumParse).model_dump())
        for j, cd in enumerate(parsed["countdowns"]):
            air_date = cd["air_date"] or parse_date(cd["date_text"])
            show = profile.active()
            late = show.late_region
            fallback = late[1] if late and air_date and int(air_date[:4]) >= late[0] else show.default_region
            reg = region or (cd["region"] if cd["region"] != "unknown" else fallback)
            records.append({
                # One id per chart, so undated charts from one thread never share a broadcast_id.
                "source_id": f"forum:{key}:{i}:{j}",
                "source_type": "forum_transcript",
                "source_url": source,
                "region": reg,
                "air_date": air_date,
                "date_confidence": "exact" if air_date and len(air_date) == 10 else ("unknown" if not air_date else "inferred_from_context"),
                "date_conflicts": [],
                "vj": cd["vj"],
                "source_timestamp_start": None,
                "entries": [
                    {"rank": e["rank"], "artist_raw": e["artist"], "song_raw": e["song"], "extraction_method": "forum_text",
                     "confidence": 0.9, "t": None, "alternatives": []}
                    for e in cd["entries"] if 1 <= e["rank"] <= profile.active().max_ranks
                ],
                "notes": [cd["notes"]] if cd["notes"] else [],
            })
    out = config.DATA / "records" / f"forum_{key}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(records, indent=2, ensure_ascii=False))
    return records
