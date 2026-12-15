"""Phase 2: metadata and existing captions first, then an LLM pass to classify each candidate."""

import json
import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from yt_dlp import YoutubeDL

from . import config, llm
from .dates import parse_date
from .state import State

log = logging.getLogger(__name__)

META_FIELDS = ["id", "title", "description", "upload_date", "duration", "chapters", "webpage_url", "extractor_key", "uploader"]


def fetch_metadata(url: str) -> dict:
    with YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    meta = {k: info.get(k) for k in META_FIELDS}
    meta["has_captions"] = bool(info.get("subtitles") or info.get("automatic_captions"))
    return meta


def parse_json3(raw: dict) -> list[dict]:
    segs = []
    for ev in raw.get("events", []):
        text = "".join(s.get("utf8", "") for s in ev.get("segs") or []).strip()
        if text:
            start = ev.get("tStartMs", 0) / 1000
            segs.append({"start": start, "end": start + ev.get("dDurationMs", 0) / 1000, "text": text})
    return segs


def fetch_captions(url: str, workdir: Path) -> list[dict]:
    workdir.mkdir(parents=True, exist_ok=True)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noprogress": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["en", "en-US", "en-GB", "en-orig"],
        "subtitlesformat": "json3",
        "outtmpl": str(workdir / "captions.%(ext)s"),
    }
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = sorted(workdir.glob("captions*.json3"))
    return parse_json3(json.loads(files[0].read_text())) if files else []


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def transcript_text(segments: list[dict]) -> str:
    return "\n".join(f"[{fmt_ts(s['start'])}] {s['text']}" for s in segments)


class PrelimEntry(BaseModel):
    rank: int
    artist: str
    song: str
    evidence_seconds: float | None


class Triage(BaseModel):
    contains_dial_mtv: bool
    segment_kind: Literal["full_countdown", "partial_countdown", "single_video_intro", "promo_or_mention", "unrelated"]
    region: Literal["US", "EU", "unknown"]
    air_date: str | None = Field(description="YYYY-MM-DD, YYYY-MM or YYYY; null when nothing supports a date")
    date_source: Literal["title", "description", "transcript", "none"]
    date_evidence: str
    vj: str | None
    countdown_start_seconds: float | None
    countdown_end_seconds: float | None
    preliminary_entries: list[PrelimEntry]
    worth_media_extraction: bool
    reasoning: str


SYSTEM = """You triage archival video uploads for a dataset of MTV's "Dial MTV" viewer-request countdown \
(US 1986-1991, hosted by VJs such as Adam Curry and Kevin Seal; MTV Europe 1991-1993, hosted by Ray Cokes and others).
Decide whether the upload contains actual Dial MTV countdown footage, as opposed to a passing mention, a single music
video that happened to air on the show, or something unrelated. Report the countdown window if the transcript shows it.
List only countdown positions that the title, description or transcript actually state, with the transcript time.
Auto-captions of VHS audio are noisy: keep artist and song text as heard; do not invent missing ranks.
Give an air date only when the text supports it and say where it came from. Set worth_media_extraction when the
video likely shows on-screen countdown graphics or VJ rank announcements worth reading frame by frame."""


def triage_one(state: State, cand: dict) -> dict:
    sid, url = cand["source_id"], cand["url"]
    meta = state.cached("metadata", sid, lambda: fetch_metadata(url))
    captions = []
    if meta.get("has_captions"):
        try:
            captions = state.cached("captions", sid, lambda: fetch_captions(url, config.MEDIA / "captions" / sid.replace(":", "_")))
        except Exception as exc:  # captions are a hint; triage still has title and description
            log.warning("%s: captions unavailable (%s)", sid, exc)

    def classify() -> dict:
        chapters = "\n".join(f"[{fmt_ts(c['start_time'])}] {c['title']}" for c in meta.get("chapters") or [])
        prompt = (
            f"Title: {meta.get('title')}\nUploader: {meta.get('uploader')}\nUpload date: {meta.get('upload_date')}\n"
            f"Duration: {meta.get('duration')} s\n\nDescription:\n{meta.get('description') or '(none)'}\n\n"
            f"Chapters:\n{chapters or '(none)'}\n\nAuto-caption transcript:\n{transcript_text(captions) or '(none)'}"
        )
        return llm.structured(config.TEXT_MODEL, SYSTEM, prompt, Triage).model_dump()

    result = state.cached("triage", sid, classify)
    # The schema asks for YYYY-MM-DD, YYYY-MM or YYYY, but the model sometimes writes prose around the date
    # ("1992-07-21, stated in the description"). Reduce it to the date it names, or drop it.
    result["air_date"] = parse_date(result["air_date"]) if result.get("air_date") else None
    result["regex_date"] = parse_date(f"{meta.get('title') or ''}\n{meta.get('description') or ''}")
    return result
