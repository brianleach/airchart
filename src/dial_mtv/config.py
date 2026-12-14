"""Paths, model choices and thresholds, overridable through environment variables."""

import os
from pathlib import Path

ROOT = Path(os.environ.get("DIAL_MTV_HOME", Path.cwd()))
DATA = ROOT / "data"
CACHE = DATA / "cache"
MEDIA = DATA / "media"
OUT = DATA / "out"
CANDIDATES = DATA / "candidates.json"

# The PRD names Sonnet for text reasoning and Haiku for high-volume frame OCR.
TEXT_MODEL = os.environ.get("DIAL_MTV_TEXT_MODEL", "claude-sonnet-5-5")
VISION_MODEL = os.environ.get("DIAL_MTV_VISION_MODEL", "claude-haiku-5-5")
WHISPER_MODEL = os.environ.get("DIAL_MTV_WHISPER_MODEL", "large-v3")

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
