"""Phase 1: find Dial MTV candidates on YouTube and the Internet Archive."""

import json
import logging
import re

import requests
from yt_dlp import YoutubeDL

from . import config
from .state import State

log = logging.getLogger(__name__)

YOUTUBE_QUERIES = [
    '"Dial MTV"',
    *[f'"Dial MTV" {y}' for y in range(1986, 1994)],
    '"Dial MTV" Adam Curry',
    '"Dial MTV" Kevin Seal',
    '"Dial MTV" Ray Cokes',
    '"Dial MTV" countdown',
]
IA_QUERY = '("dial mtv" OR "dial-mtv") AND mediatype:(movies OR texts)'

POSITIVE = re.compile(r"dial[\s-]*mtv", re.I)
NEGATIVE = re.compile(
    r"\b(reacts?|reaction|remix(ed)?|cover|karaoke|lyrics?|nightcore|tiktok|shorts?|fortnite|roblox|ai[- ]generated)\b",
    re.I,
)
MIN_DURATION_S = 30


def classify(title: str, description: str, duration: float | None) -> tuple[bool, str]:
    if NEGATIVE.search(title or ""):
        return False, "negative keyword in title"
    if duration is not None and duration < MIN_DURATION_S:
        return False, "too short"
    if POSITIVE.search(title or ""):
        return True, "title match"
    if POSITIVE.search(description or ""):
        return True, "description match"
    return False, "no Dial MTV mention"


def youtube_search(query: str, n: int) -> list[dict]:
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    return [
        {
            "id": e.get("id"),
            "title": e.get("title") or "",
            "description": e.get("description") or "",
            "duration": e.get("duration"),
            "uploader": e.get("channel") or e.get("uploader"),
        }
        for e in info.get("entries") or []
        if e and e.get("id")
    ]


def internet_archive_search(rows: int = 500) -> list[dict]:
    resp = requests.get(
        "https://archive.org/advancedsearch.php",
        params={
            "q": IA_QUERY,
            "fl[]": ["identifier", "title", "description", "date", "mediatype"],
            "rows": rows,
            "output": "json",
        },
        headers={"User-Agent": config.USER_AGENT},
        timeout=60,
    )
    resp.raise_for_status()
    docs = resp.json()["response"]["docs"]
    out = []
    for d in docs:
        desc = d.get("description") or ""
        out.append(
            {
                "id": d["identifier"],
                "title": d.get("title") or "",
                "description": " ".join(desc) if isinstance(desc, list) else desc,
                "mediatype": d.get("mediatype"),
                "date": d.get("date"),
            }
        )
    return out


def youtube_candidate(e: dict, query: str) -> dict:
    return {
        "source_id": f"yt:{e['id']}",
        "source_type": "youtube",
        "url": f"https://www.youtube.com/watch?v={e['id']}",
        "title": e["title"],
        "description": e["description"],
        "duration": e.get("duration"),
        "uploader": e.get("uploader"),
        "queries": [query],
    }


def ia_candidate(d: dict) -> dict:
    return {
        "source_id": f"ia:{d['id']}",
        "source_type": "internet_archive",
        "url": f"https://archive.org/details/{d['id']}",
        "title": d["title"],
        "description": d["description"],
        "duration": None,
        "mediatype": d.get("mediatype"),
        "queries": [IA_QUERY],
    }


def load_candidates() -> dict[str, dict]:
    if config.CANDIDATES.exists():
        return {c["source_id"]: c for c in json.loads(config.CANDIDATES.read_text())}
    return {}


def save_candidates(cands: dict[str, dict]) -> None:
    config.CANDIDATES.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(cands.values(), key=lambda c: (not c.get("keep"), c["source_id"]))
    config.CANDIDATES.write_text(json.dumps(ordered, indent=2, ensure_ascii=False))


def add(cands: dict[str, dict], cand: dict) -> None:
    existing = cands.get(cand["source_id"])
    if existing:
        existing["queries"] = sorted(set(existing["queries"]) | set(cand["queries"]))
        return
    if cand.get("manual"):
        cand["keep"], cand["filter_reason"] = True, "manual seed"
    else:
        cand["keep"], cand["filter_reason"] = classify(cand["title"], cand["description"], cand.get("duration"))
    cands[cand["source_id"]] = cand


def discover(state: State, per_query: int = 50, include_ia: bool = True) -> dict[str, dict]:
    cands = load_candidates()
    for q in YOUTUBE_QUERIES:
        try:
            results = state.cached("search_youtube", f"{q}|{per_query}", lambda q=q: youtube_search(q, per_query))
        except Exception as exc:
            log.warning("YouTube search failed for %s: %s", q, exc)
            continue
        for e in results:
            add(cands, youtube_candidate(e, q))
        log.info("%s: %d results", q, len(results))
    if include_ia:
        try:
            for d in state.cached("search_ia", IA_QUERY, internet_archive_search):
                add(cands, ia_candidate(d))
        except Exception as exc:
            log.warning("Internet Archive search failed: %s", exc)
    save_candidates(cands)
    return cands


def add_manual(urls: list[str]) -> list[str]:
    cands = load_candidates()
    ids = []
    for url in urls:
        if m := re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url):
            cand = youtube_candidate({"id": m.group(1), "title": "", "description": ""}, "manual")
        elif m := re.search(r"archive\.org/details/([^/?#]+)", url):
            cand = ia_candidate({"id": m.group(1), "title": "", "description": ""})
            cand["queries"] = ["manual"]
        else:
            raise ValueError(f"Unsupported URL: {url}")
        cand["manual"] = True
        add(cands, cand)
        cands[cand["source_id"]]["keep"] = True
        ids.append(cand["source_id"])
    save_candidates(cands)
    return ids
