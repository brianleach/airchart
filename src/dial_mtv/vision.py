"""Read countdown chyrons from sampled frames with a vision model, in cached batches."""

import hashlib
from pathlib import Path

from pydantic import BaseModel, Field

from . import config, llm
from .state import State

# Bumped whenever the prompt or the reasoning setting changes: the batch cache key is this plus the frame bytes,
# so stale readings from an earlier prompt or effort are never reused.
PROMPT_VERSION = "v2"


class FrameReading(BaseModel):
    frame_index: int
    has_countdown_graphic: bool = Field(description="True only for a Dial MTV countdown rank graphic or recap slate")
    rank: int | None
    artist: str | None
    song: str | None
    onscreen_date: str | None = Field(description="Any date or day shown on screen, verbatim")
    other_text: str | None
    legibility: float = Field(description="0-1: how clearly the text could be read")


class SlateRow(BaseModel):
    rank: int
    artist: str
    song: str


class FrameBatch(BaseModel):
    frames: list[FrameReading]
    recap_rows: list[SlateRow] = Field(description="Rows from any full countdown list slate visible in these frames")
    recap_frame_index: int | None


SYSTEM = """You read on-screen text from degraded VHS captures of MTV's "Dial MTV" countdown show (1986-1993).
Each frame is labelled with an index and timestamp. Lower-third frames are crops of the bottom of the picture,
where MTV placed the music-video chyron (artist, song title, album, label) and, on Dial MTV, the countdown position.
For each frame report what is legibly written. Always report artist and song from a music-video chyron, with or
without a number. Report a rank only when a countdown number is visibly on screen; never infer one. Correct obvious VHS OCR
artifacts only where the letters are unambiguous; otherwise transcribe what you see. Never guess unreadable text:
use null and a low legibility score."""


def batch_key(frames: list[dict]) -> str:
    h = hashlib.sha256(PROMPT_VERSION.encode())
    for f in frames:
        h.update(Path(f["path"]).read_bytes())
    return h.hexdigest()[:24]


def read_batch(frames: list[dict]) -> dict:
    content: list[dict] = []
    for i, f in enumerate(frames):
        label = "lower-third crop" if f["kind"] == "lower_third" else "full frame"
        content.append({"type": "text", "text": f"Frame {i} at {f['t']:.0f}s ({label}):"})
        content.append(llm.image_block(Path(f["path"])))
    content.append({"type": "text", "text": f"Report one entry per frame, indices 0-{len(frames) - 1}."})
    # Degraded VHS text needs deliberation: with reasoning off, the router's cheaper model returned partial or
    # wrong artist names on a chyron it reads correctly otherwise. max_tokens is large enough to absorb the thinking.
    return llm.structured(config.VISION_MODEL, SYSTEM, content, FrameBatch, effort="low").model_dump()


def read_frames(state: State, frames: list[dict]) -> list[dict]:
    """Return one reading per frame that showed a chyron or countdown graphic, each carrying its video time."""
    readings = read_batches(state, frames)
    slates = {r["t"] for r in readings if r["kind"] == "lower_third" and r.get("has_countdown_graphic")}
    full = [{"path": f["full_path"], "t": f["t"], "kind": "full_frame"} for f in frames
            if f["t"] in slates and f.get("full_path")]
    return readings + read_batches(state, full)


def read_batches(state: State, frames: list[dict]) -> list[dict]:
    readings = []
    for start in range(0, len(frames), config.VLM_BATCH):
        batch = frames[start : start + config.VLM_BATCH]
        result = state.cached("vlm", batch_key(batch), lambda b=batch: read_batch(b))
        for r in result["frames"]:
            # Unnumbered chyrons are kept too: fusion ties them to the rank the VJ announced.
            if 0 <= r["frame_index"] < len(batch) and (r["has_countdown_graphic"] or (r["artist"] and r["song"])):
                f = batch[r["frame_index"]]
                readings.append({**r, "t": f["t"], "kind": f["kind"]})
        idx = result.get("recap_frame_index")
        t = batch[idx]["t"] if idx is not None and 0 <= idx < len(batch) else batch[0]["t"]
        for row in result.get("recap_rows") or []:
            readings.append({**row, "t": t, "kind": "recap_slate", "legibility": 0.8, "onscreen_date": None})
    return readings
