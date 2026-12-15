"""Phase 3: clean OCR noise and resolve artist/song to MusicBrainz, cached and rate-limited."""

import re
import time
import unicodedata

import requests
import requests_cache
from rapidfuzz import fuzz

from . import config, profile
from .state import State

MB_URL = "https://musicbrainz.org/ws/2/recording"
LUCENE_SPECIAL = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
MIN_SCORE = 80
MAX_ATTEMPTS = 6

_session: requests_cache.CachedSession | None = None
_last_call = 0.0


def session() -> requests_cache.CachedSession:
    global _session
    if _session is None:
        config.CACHE.mkdir(parents=True, exist_ok=True)
        _session = requests_cache.CachedSession(str(config.CACHE / "musicbrainz"), backend="sqlite", expire_after=-1)
        _session.headers["User-Agent"] = profile.active().user_agent
    return _session


def clean_ocr(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "").strip().strip("\"'`")
    t = t.replace("|", "I")
    t = re.sub(r"(?<=[A-Za-z])0(?=[A-Za-z])", "O", t)  # M0TLEY -> MOTLEY; leaves UB40, 1999
    t = re.sub(r"(?<=[A-Za-z])1(?=[A-Za-z])", "I", t)
    t = re.sub(r"\bN\s+ROSES\b", "N' Roses", t, flags=re.I)
    t = re.sub(r"\s+", " ", t)
    return t


def fold(text: str) -> str:
    """Accent- and punctuation-insensitive form for comparison (Motley Crue == Mötley Crüe)."""
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", "", t.replace("&", " and "))


def _throttle() -> None:
    global _last_call
    wait = 1.1 - (time.monotonic() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.monotonic()


def _get(params: dict) -> dict:
    cached = session().get(MB_URL, params=params, only_if_cached=True, timeout=30)
    if cached.status_code == 200:
        return cached.json()
    # MusicBrainz answers 503 both for per-client overuse and when its global limiter trips; back off and retry.
    for attempt in range(MAX_ATTEMPTS):
        _throttle()
        resp = session().get(MB_URL, params=params, timeout=30)
        if resp.status_code != 503:
            resp.raise_for_status()
            return resp.json()
        time.sleep(max(float(resp.headers.get("retry-after", 1)), 2**attempt))
    resp.raise_for_status()
    return {}


def _q(text: str) -> str:
    return LUCENE_SPECIAL.sub(r"\\\1", text)


def score(artist: str, song: str, rec: dict) -> float:
    credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in rec.get("artist-credit", []))
    a, c = fold(artist), fold(credit)
    artist_score = max(fuzz.token_set_ratio(a, c), fuzz.ratio(a.replace(" ", ""), c.replace(" ", "")))
    return 0.5 * artist_score + 0.5 * fuzz.ratio(fold(song), fold(rec.get("title", "")))


def _year(rec: dict) -> int | None:
    d = rec.get("first-release-date") or ""
    return int(d[:4]) if d[:4].isdigit() else None


def best_match(artist: str, song: str, recordings: list[dict]) -> dict | None:
    good = [r for r in recordings if score(artist, song, r) >= MIN_SCORE]
    # MusicBrainz often dates a song's only listed recording to a later reissue, so the year cap is a preference.
    period = [r for r in good if (_year(r) or 0) <= profile.active().musicbrainz_max_year]
    ranked = sorted(period or good, key=lambda r: (-score(artist, song, r), _year(r) or 9999))
    if not ranked or score(artist, song, ranked[0]) < MIN_SCORE:
        return None
    rec = ranked[0]
    return {
        "artist_normalized": "".join(c.get("name", "") + c.get("joinphrase", "") for c in rec["artist-credit"]),
        "song_normalized": rec["title"],
        "musicbrainz_id": rec["id"],
        "match_score": round(score(artist, song, rec), 1),
        "first_release": rec.get("first-release-date"),
    }


def lookup(artist: str, song: str) -> dict | None:
    queries = [
        f'recording:"{_q(song)}" AND artist:"{_q(artist)}"',
        f"recording:({_q(song)}) AND artist:({_q(artist)})",
        # Misheard or misspaced artist names ("White Snake") only match when the artist is scored locally.
        f'recording:"{_q(song)}"',
    ]
    for q in queries:
        match = best_match(artist, song, _get({"query": q, "fmt": "json", "limit": 25}).get("recordings", []))
        if match:
            return match
    return None


def resolve(state: State, artist_raw: str, song_raw: str) -> dict:
    artist, song = clean_ocr(artist_raw), clean_ocr(song_raw)
    try:
        match = state.cached("musicbrainz", f"{fold(artist)}|{fold(song)}", lambda: {"match": lookup(artist, song)})["match"]
    except requests.RequestException:
        # Left uncached, so the next export retries; the entry lands in the review queue as unresolved meanwhile.
        match = None
    if match:
        return match
    return {"artist_normalized": artist, "song_normalized": song, "musicbrainz_id": None, "match_score": None}
