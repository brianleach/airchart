"""Paths, model choices and thresholds, overridable through environment variables."""

import os
from pathlib import Path

from . import dotenv

# A .env at the working directory, then at DIAL_MTV_HOME if it points elsewhere. Exported variables always win.
dotenv.load(Path.cwd() / ".env")
ROOT = Path(os.environ.get("DIAL_MTV_HOME", Path.cwd()))
dotenv.load(ROOT / ".env")
DATA = ROOT / "data"
CACHE = DATA / "cache"
MEDIA = DATA / "media"
OUT = DATA / "out"
CANDIDATES = DATA / "candidates.json"

PROVIDER = os.environ.get("DIAL_MTV_PROVIDER", "fireworks")
FIREWORKS_BASE_URL = os.environ.get("DIAL_MTV_FIREWORKS_BASE_URL", "https://api.fireworks.ai/inference/v1")
# `nexus opencode on` keeps a Fireworks key here, so the pipeline runs without a separate key to manage.
NEXUS_CONFIG = Path(os.environ.get("DIAL_MTV_NEXUS_CONFIG", Path.home() / ".config" / "opencode" / "opencode.json"))

# Nexus tokens only reach the Nexus router, so a pinned Fireworks model id is rejected; the router picks per call.
# The PRD names Sonnet for text reasoning and Haiku for high-volume frame OCR.
_PROVIDER_MODELS = {"fireworks": {"text": "auto", "vision": "auto"},
                    "anthropic": {"text": "claude-sonnet-5-5", "vision": "claude-haiku-5-5"}}
_models = _PROVIDER_MODELS.get(PROVIDER, _PROVIDER_MODELS["fireworks"])
TEXT_MODEL = os.environ.get("DIAL_MTV_TEXT_MODEL", _models["text"])
VISION_MODEL = os.environ.get("DIAL_MTV_VISION_MODEL", _models["vision"])
WHISPER_MODEL = os.environ.get("DIAL_MTV_WHISPER_MODEL", "large-v3")

# Hard cap on model tokens across all runs, counted in data/spend.sqlite. Every call is refused once the ledger
# reaches it, so a batch can never bill more than this plus one call. Raise it deliberately, per batch.
TOKEN_BUDGET = int(os.environ.get("DIAL_MTV_TOKEN_BUDGET", "50000"))

FRAME_INTERVAL_S = 2.0  # 0.5 fps
LOWER_THIRD = 0.35
SCENE_THRESHOLD = 0.4
SCENE_MIN_GAP_S = 6.0
VLM_BATCH = 10
REVIEW_THRESHOLD = 0.75
MAX_RANK = 12

# MusicBrainz asks clients to identify themselves; this names the tool without personal contact details.
USER_AGENT = "DialMTVArchive/0.1 (archival research script)"
MB_MAX_YEAR = 1996
