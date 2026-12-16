"""Phase 3-4: resolve entities, merge clips of the same broadcast, export JSON/CSV/SQLite and the review queue."""

import csv
import hashlib
import json
import sqlite3
from pathlib import Path

from rapidfuzz import fuzz

from . import config, profile
from .dates import is_full_date
from .resolve import resolve
from .state import State



def broadcast_id(region: str, air_date: str | None, source_id: str) -> str:
    # An undated or partly dated clip cannot be matched to other clips, so it keys on its own source.
    basis = f"{region}|{air_date}" if is_full_date(air_date) else f"{region}|undated|{source_id}"
    return hashlib.sha1(basis.encode()).hexdigest()[:16]


def timestamp_url(url: str, seconds: float | None) -> str:
    if seconds is None:
        return url
    s = int(seconds)
    if "youtube.com" in url:
        return f"{url}&t={s}s"
    if "archive.org" in url:
        return f"{url}?start={s}"
    return url


def hms(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def load_records() -> list[dict]:
    records = []
    for p in sorted((config.DATA / "records").glob("*.json")):
        data = json.loads(p.read_text())
        records.extend(data if isinstance(data, list) else [data])
    return records


def same_song(a: dict, b: dict) -> bool:
    if a.get("musicbrainz_id") and a.get("musicbrainz_id") == b.get("musicbrainz_id"):
        return True
    return fuzz.token_set_ratio(f"{a['artist_normalized']} {a['song_normalized']}".lower(),
                                f"{b['artist_normalized']} {b['song_normalized']}".lower()) >= 85


def merge(records: list[dict], state: State) -> tuple[list[dict], list[dict], dict]:
    broadcasts: dict[str, dict] = {}
    review: list[dict] = []
    validation = {"compared": 0, "agreed": 0, "pairs": []}
    for rec in records:
        bid = broadcast_id(rec["region"], rec["air_date"], rec["source_id"])
        source = {"source_type": rec["source_type"], "source_url": rec["source_url"],
                  "source_timestamp_start": hms(rec.get("source_timestamp_start")), "source_id": rec["source_id"]}
        b = broadcasts.setdefault(bid, {
            "broadcast_id": bid, "region": rec["region"], "air_date": rec["air_date"],
            "date_confidence": rec["date_confidence"], "vj": rec.get("vj"), "sources": [], "entries": {}, "notes": [],
        })
        b["sources"].append(source)
        b["vj"] = b["vj"] or rec.get("vj")
        b["notes"].extend(n for n in rec.get("notes", []) if n not in b["notes"])
        if rec.get("date_conflicts"):
            review.append({"reason": "conflicting_dates", "broadcast_id": bid, "source_url": rec["source_url"],
                           "chosen": rec["air_date"], "other": rec["date_conflicts"]})
        for e in rec["entries"]:
            entry = {
                "rank": e["rank"], "artist_raw": e["artist_raw"], "song_raw": e["song_raw"],
                **{k: v for k, v in resolve(state, e["artist_raw"], e["song_raw"]).items() if k != "first_release"},
                "extraction_method": e["extraction_method"], "confidence": e["confidence"],
                "source_url": timestamp_url(rec["source_url"], e.get("t")), "source_timestamp": hms(e.get("t")),
            }
            prev = b["entries"].get(e["rank"])
            if prev is None:
                b["entries"][e["rank"]] = entry
                continue
            agree = same_song(prev, entry)
            forum_pair = {prev["extraction_method"], entry["extraction_method"]}
            if "forum_text" in forum_pair and len(forum_pair) == 2:
                validation["compared"] += 1
                validation["agreed"] += agree
                validation["pairs"].append({"broadcast_id": bid, "rank": e["rank"], "agree": agree,
                                            "a": f"{prev['artist_raw']} - {prev['song_raw']}",
                                            "b": f"{entry['artist_raw']} - {entry['song_raw']}"})
            winner = max(prev, entry, key=lambda x: x["confidence"])
            if agree:
                winner["confidence"] = round(min(1.0, winner["confidence"] + 0.1), 3)
                winner.setdefault("corroborating_urls", []).append((entry if winner is prev else prev)["source_url"])
            else:
                review.append({"reason": "rank_conflict", "broadcast_id": bid, "rank": e["rank"],
                               "candidates": [prev, entry]})
            b["entries"][e["rank"]] = winner

    out = []
    for b in broadcasts.values():
        entries = [b["entries"][r] for r in sorted(b["entries"])]
        if not entries:
            continue  # a clip that yielded nothing adds no chart data; keep its record, not an empty broadcast
        expected = max([profile.active().expected_ranks, *(e["rank"] for e in entries)])
        missing = [r for r in range(1, expected + 1) if r not in b["entries"]]
        notes = list(b["notes"])
        if missing:
            notes.append(f"partial broadcast, missing ranks {', '.join(map(str, missing))}")
        if len(b["sources"]) > 1:
            notes.append(f"merged from {len(b['sources'])} sources")
        first = b["sources"][0]
        out.append({
            "broadcast_id": b["broadcast_id"], "region": b["region"], "air_date": b["air_date"],
            "date_confidence": b["date_confidence"], "vj": b["vj"],
            "source_type": first["source_type"], "source_url": first["source_url"],
            "source_timestamp_start": first["source_timestamp_start"], "sources": b["sources"],
            "entries": entries, "notes": "; ".join(notes),
        })
        for e in entries:
            if e["confidence"] < config.REVIEW_THRESHOLD:
                review.append({"reason": "low_confidence", "broadcast_id": b["broadcast_id"], "entry": e})
            elif e["musicbrainz_id"] is None:
                review.append({"reason": "unresolved_musicbrainz", "broadcast_id": b["broadcast_id"], "entry": e})
        # A video holds one position per countdown, so the same song at two ranks means at least one is misread.
        for i, a in enumerate(entries):
            for later in entries[i + 1 :]:
                if same_song(a, later):
                    review.append({"reason": "duplicate_song", "broadcast_id": b["broadcast_id"],
                                   "ranks": [a["rank"], later["rank"]], "candidates": [a, later]})
    out.sort(key=lambda b: (b["air_date"] or "9999", b["region"], b["broadcast_id"]))
    validation["agreement_rate"] = round(validation["agreed"] / validation["compared"], 3) if validation["compared"] else None
    return out, review, validation


CSV_FIELDS = ["broadcast_id", "region", "air_date", "date_confidence", "vj", "rank", "artist_raw", "artist_normalized",
              "song_raw", "song_normalized", "musicbrainz_id", "extraction_method", "confidence", "source_url",
              "source_timestamp", "notes"]


def write_sqlite(path: Path, broadcasts: list[dict]) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE broadcasts (broadcast_id TEXT PRIMARY KEY, region TEXT, air_date TEXT, date_confidence TEXT,
                                 vj TEXT, notes TEXT);
        CREATE TABLE sources (broadcast_id TEXT REFERENCES broadcasts, source_type TEXT, source_url TEXT,
                              source_timestamp_start TEXT);
        CREATE TABLE entries (broadcast_id TEXT REFERENCES broadcasts, rank INTEGER, artist_raw TEXT,
                              artist_normalized TEXT, song_raw TEXT, song_normalized TEXT, musicbrainz_id TEXT,
                              extraction_method TEXT, confidence REAL, source_url TEXT, source_timestamp TEXT);
        CREATE INDEX entries_artist ON entries(artist_normalized COLLATE NOCASE);
        CREATE INDEX entries_song ON entries(song_normalized COLLATE NOCASE);
        CREATE INDEX entries_rank ON entries(rank);
        CREATE INDEX broadcasts_date ON broadcasts(air_date);
    """)
    for b in broadcasts:
        db.execute("INSERT INTO broadcasts VALUES (?,?,?,?,?,?)",
                   (b["broadcast_id"], b["region"], b["air_date"], b["date_confidence"], b["vj"], b["notes"]))
        for s in b["sources"]:
            db.execute("INSERT INTO sources VALUES (?,?,?,?)",
                       (b["broadcast_id"], s["source_type"], s["source_url"], s["source_timestamp_start"]))
        for e in b["entries"]:
            db.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (b["broadcast_id"], e["rank"], e["artist_raw"], e["artist_normalized"], e["song_raw"],
                        e["song_normalized"], e["musicbrainz_id"], e["extraction_method"], e["confidence"],
                        e["source_url"], e["source_timestamp"]))
    db.commit()
    db.close()


def export_prefix() -> str:
    """File-name stem for this show's export: dial-mtv becomes dial_mtv, so Dial MTV keeps its old names."""
    return profile.active().slug.replace("-", "_")


def export(state: State, out_dir: Path | None = None) -> dict:
    out_dir = out_dir or config.OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = export_prefix()
    broadcasts, review, validation = merge(load_records(), state)
    (out_dir / f"{prefix}_charts.json").write_text(json.dumps(broadcasts, indent=2, ensure_ascii=False))
    with open(out_dir / f"{prefix}_charts.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for b in broadcasts:
            for e in b["entries"]:
                w.writerow({**{k: b[k] for k in ("broadcast_id", "region", "air_date", "date_confidence", "vj", "notes")}, **e})
    write_sqlite(out_dir / f"{prefix}.sqlite", broadcasts)
    (out_dir / "review_queue.json").write_text(json.dumps(review, indent=2, ensure_ascii=False))
    (out_dir / "validation.json").write_text(json.dumps(validation, indent=2, ensure_ascii=False))
    return {"broadcasts": len(broadcasts), "entries": sum(len(b["entries"]) for b in broadcasts),
            "review_items": len(review), "forum_agreement": validation["agreement_rate"], "out_dir": str(out_dir)}
