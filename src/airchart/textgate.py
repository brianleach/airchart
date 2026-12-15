"""Drop lower-third frames that cannot hold a chyron before they are sent to the paid vision model.

MTV drew music-video chyrons as bright text with a dark drop shadow in the left half of the picture, and the text
holds still for several seconds while the video behind it moves. A frame is kept when enough shadowed-text pixels
also appear in a neighbouring sample. On a hand-labelled 19-minute broadcast this kept 30% of lower-third frames,
39 of 42 chyron frames and all 9 songs.
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np

W, H = 480, 126
BRIGHT, DARK = 160, 80
SHADOW_OFFSETS = ((1, 1), (2, 2), (1, 0), (0, 1))
NEIGHBOUR_S = 6.0
MIN_STATIC_PX = 10


def gray(path: str) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-vf", f"scale={W}:{H},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(H, W).astype(np.int16)


def text_pixels(g: np.ndarray) -> np.ndarray:
    """Bright pixels with a dark pixel just below or right of them, in the left half where the chyron sits."""
    g = g[:, : W // 2]
    bright = g >= BRIGHT
    shadow = np.zeros_like(bright)
    for dy, dx in SHADOW_OFFSETS:
        below = np.zeros_like(bright)
        below[: g.shape[0] - dy, : g.shape[1] - dx] = g[dy:, dx:] <= DARK
        shadow |= below
    return bright & shadow


def grow(mask: np.ndarray) -> np.ndarray:
    """One-pixel dilation, so VHS jitter between samples does not break the overlap."""
    padded = np.pad(mask, 1)
    out = np.zeros_like(mask)
    for dy in range(3):
        for dx in range(3):
            out |= padded[dy : dy + mask.shape[0], dx : dx + mask.shape[1]]
    return out


def static_text(frames: list[dict]) -> list[int]:
    """Shadowed-text pixels each frame shares with its nearest samples, in sample order."""
    with ThreadPoolExecutor(16) as pool:
        masks = list(pool.map(lambda f: text_pixels(gray(f["path"])), frames))
    scores = []
    for i, mask in enumerate(masks):
        best = 0
        for j in (i - 1, i + 1):
            if 0 <= j < len(frames) and abs(frames[j]["t"] - frames[i]["t"]) <= NEIGHBOUR_S:
                best = max(best, int((mask & grow(masks[j])).sum()))
        scores.append(best)
    return scores


def keep(frames: list[dict]) -> list[dict]:
    """Lower-third frames likely to hold a chyron; full frames pass through, since recap slates are drawn
    full-screen in a different style."""
    lower = sorted((f for f in frames if f["kind"] == "lower_third"), key=lambda f: f["t"])
    scores = static_text(lower) if lower else []
    kept = [f for f, s in zip(lower, scores, strict=True) if s >= MIN_STATIC_PX]
    return kept + [f for f in frames if f["kind"] != "lower_third"]
