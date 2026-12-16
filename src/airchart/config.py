"""Paths, model choices and thresholds, overridable through environment variables."""

import logging
import os
import shutil
from pathlib import Path

from . import dotenv, profile

# The project was called dial-mtv before it was generalised; old variable names keep working for now.
LEGACY_PREFIX, PREFIX = "DIAL_MTV_", "AIRCHART_"


def adopt_legacy_env() -> list[str]:
    """Copy each DIAL_MTV_* variable to its AIRCHART_* name unless that is already set, and warn once."""
    adopted = []
    for key in [k for k in os.environ if k.startswith(LEGACY_PREFIX)]:
        new = PREFIX + key[len(LEGACY_PREFIX):]
        if new not in os.environ:
            os.environ[new] = os.environ[key]
            adopted.append(key)
    if adopted:
        logging.getLogger(__name__).warning(
            "%s is deprecated; rename to %s", ", ".join(sorted(adopted)),
            ", ".join(PREFIX + k[len(LEGACY_PREFIX):] for k in sorted(adopted)))
    return adopted


# A .env at the working directory, then at AIRCHART_HOME if it points elsewhere. Exported variables always win.
dotenv.load(Path.cwd() / ".env")
adopt_legacy_env()
ROOT = Path(os.environ.get("AIRCHART_HOME", Path.cwd()))
dotenv.load(ROOT / ".env")
adopt_legacy_env()
# Each show profile keeps its own working directory under data/<profile>/, so two shows never share caches,
# media, candidates or records. The spend ledger is the exception: one ledger and budget across all profiles.
SLUG = profile.active().slug
DATA = ROOT / "data" / SLUG
CACHE = DATA / "cache"
MEDIA = DATA / "media"
OUT = DATA / "out"
RECORDS = DATA / "records"
CANDIDATES = DATA / "candidates.json"
SPEND = ROOT / "data" / "spend.sqlite"

PROVIDER = os.environ.get("AIRCHART_PROVIDER", "fireworks")
FIREWORKS_BASE_URL = os.environ.get("AIRCHART_FIREWORKS_BASE_URL", "https://api.fireworks.ai/inference/v1")
# `nexus opencode on` keeps a Fireworks key here, so the pipeline runs without a separate key to manage.
NEXUS_CONFIG = Path(os.environ.get("AIRCHART_NEXUS_CONFIG", Path.home() / ".config" / "opencode" / "opencode.json"))

# Nexus tokens only reach the Nexus router, so a pinned Fireworks model id is rejected; the router picks per call.
# The PRD names Sonnet for text reasoning and Haiku for high-volume frame OCR.
_PROVIDER_MODELS = {"fireworks": {"text": "auto", "vision": "auto"},
                    "anthropic": {"text": "claude-sonnet-5-5", "vision": "claude-haiku-5-5"}}
_models = _PROVIDER_MODELS.get(PROVIDER, _PROVIDER_MODELS["fireworks"])
TEXT_MODEL = os.environ.get("AIRCHART_TEXT_MODEL", _models["text"])
VISION_MODEL = os.environ.get("AIRCHART_VISION_MODEL", _models["vision"])
WHISPER_MODEL = os.environ.get("AIRCHART_WHISPER_MODEL", "large-v3")
# faster-whisper defaults to 4 threads, which left 29 of 32 cores idle and ran at 0.57x realtime. 16 threads
# measured 3x faster. Cap at the core count so small machines are not oversubscribed.
WHISPER_THREADS = int(os.environ.get("AIRCHART_WHISPER_THREADS", str(min(16, os.cpu_count() or 4))))

# Hard cap on model tokens across all runs and profiles, counted in data/spend.sqlite. Every call is refused once the ledger
# reaches it, so a batch can never bill more than this plus one call. Raise it deliberately, per batch.
TOKEN_BUDGET = int(os.environ.get("AIRCHART_TOKEN_BUDGET", "50000"))

# A Netscape cookies.txt exported from a signed-in browser. yt-dlp uses it to authenticate as you, which is the
# documented way past YouTube's "confirm you're not a bot" check. Keep the file private.
COOKIES = Path(os.environ.get("AIRCHART_COOKIES", Path.home() / ".config" / "airchart" / "cookies.txt"))

# For long recordings with no known countdown window: download audio only, transcribe locally, ask the text model
# for the countdown window, then download just that part of the video. Saves most of the video download and vision cost.
AUDIO_FIRST = os.environ.get("AIRCHART_AUDIO_FIRST", "").lower() in ("1", "true", "yes")

# Delete a clip's downloaded video, audio and frames once its record is written. Set to 1 to keep them for re-fusion.
KEEP_MEDIA = os.environ.get("AIRCHART_KEEP_MEDIA", "").lower() in ("1", "true", "yes")


def yt_dlp_options() -> dict:
    """Shared yt-dlp options: the signed-in cookies file when present, and node as a JS runtime.

    yt-dlp defaults to deno for challenge solving, which is not installed here; its own CLI picks up
    `--js-runtimes node` from ~/.config/yt-dlp/config, but the Python API does not read that file."""
    opts = {}
    if COOKIES.exists():
        opts["cookiefile"] = str(COOKIES)
    if shutil.which("node"):
        opts["js_runtimes"] = {"node": {}}
    return opts


FRAME_INTERVAL_S = 2.0  # 0.5 fps
LOWER_THIRD = 0.35
SCENE_THRESHOLD = 0.4
SCENE_MIN_GAP_S = 6.0
VLM_BATCH = 10
REVIEW_THRESHOLD = 0.75
