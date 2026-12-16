"""Transcribe the countdown audio with faster-whisper and pull out the VJ's rank announcements."""

import re

from pydantic import BaseModel

from . import config, llm, profile
from .triage import fmt_ts

RANK_WORDS = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d{1,2})"
RANK_CUE = re.compile(
    rf"\b(?:number\s+{RANK_WORDS}|at\s+{RANK_WORDS}|top\s+(?:ten|10)|most\s+requested|countdown|dial\s*mtv)\b", re.I
)
CONTEXT_S = 45


def load_wav(path: str):
    """Read the 16 kHz mono PCM that media.extract_audio writes. faster-whisper 1.2.1's decoder passes a
    metadata_errors argument that PyAV 19 no longer accepts."""
    import wave

    import numpy as np

    with wave.open(path, "rb") as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0


def transcribe(wav_path: str) -> list[dict]:
    from faster_whisper import WhisperModel  # heavy import; only the audio stage needs it

    model = WhisperModel(config.WHISPER_MODEL, device="auto", compute_type="auto", cpu_threads=config.WHISPER_THREADS)
    segments, _ = model.transcribe(load_wav(wav_path), language="en", vad_filter=True, beam_size=5)
    return [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segments]


def cue_windows(segments: list[dict]) -> list[dict]:
    """Segments within CONTEXT_S of a rank cue: the VJ often names the song a sentence before or after the number."""
    cue_times = [s["start"] for s in segments if RANK_CUE.search(s["text"])]
    return [s for s in segments if any(abs(s["start"] - t) <= CONTEXT_S for t in cue_times)]


class Announcement(BaseModel):
    rank: int
    artist: str
    song: str
    seconds: float
    confidence: float


class Announcements(BaseModel):
    announcements: list[Announcement]
    vj_name: str | None
    spoken_date_clues: list[str]


# Part of the announcements cache key: bump it whenever SYSTEM changes, so an answer from an older prompt is not reused.
PROMPT_VERSION = "v2"

SYSTEM = profile.active().prompts["announcements"] + """
Extract each countdown position the VJ announces (for example "at number four, it's Def Leppard with Pour Some Sugar
On Me"), with the transcript time of the announcement. Speech recognition garbles band names: give your best
reading of the artist and song as spoken and lower the confidence when you are reconstructing. Skip positions that are
not announced. Exclude ranks the VJ gives for an older chart (for example a "redial" video that was "number five one
year ago today"): only the current countdown counts.
Viewers phone in and name their favourite video ("my favorite video is Ragdoll by Aerosmith"). A caller's favourite is
not a countdown position, even when it comes right after the VJ says a rank. Take the artist and song for a position
only from what the VJ says about that position; if the VJ gives the rank but not the act, skip that position.
Also report the VJ's name if they say it, and any spoken clues to the air date (day of week, holidays,
upcoming concerts or film releases)."""


class Window(BaseModel):
    start_seconds: float | None
    end_seconds: float | None
    reason: str = ""


WINDOW_SYSTEM = f"""You read Whisper transcripts of archival broadcasts of {profile.active().name}. Locate the countdown
segment and report its start and end in seconds from the start of the recording: from just before the first countdown
position to just after the last one, or the end of the recording if it cuts off. Ignore commercials, interviews and
standalone music videos outside the countdown. If there is no countdown, return null for both."""


def find_window(segments: list[dict]) -> dict | None:
    """Ask the text model where the countdown sits in a full-length transcript."""
    if not segments:
        return None
    text = "\n".join(f"[{fmt_ts(s['start'])} = {s['start']:.0f}s] {s['text']}" for s in segments)
    found = llm.structured(config.TEXT_MODEL, WINDOW_SYSTEM, text, Window).model_dump()
    if found["start_seconds"] is None or found["end_seconds"] is None or found["end_seconds"] <= found["start_seconds"]:
        return None
    return found


def announcements(segments: list[dict]) -> dict:
    window = cue_windows(segments)
    if not window:
        return {"announcements": [], "vj_name": None, "spoken_date_clues": []}
    text = "\n".join(f"[{fmt_ts(s['start'])} = {s['start']:.0f}s] {s['text']}" for s in window)
    return llm.structured(config.TEXT_MODEL, SYSTEM, text, Announcements).model_dump()
