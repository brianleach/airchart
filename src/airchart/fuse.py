"""Combine chyron, audio and caption observations of one video into one ranked list."""

from rapidfuzz import fuzz

from . import profile

AGREE = 80
# A ranked video's chyron appears just after the VJ names it and again near its end.
CHYRON_BEFORE_S, CHYRON_AFTER_S = 30, 360
HYBRID_BONUS = 0.15
# Whisper and auto-captions emit these when a rank was heard but the act was not. That is a missing value,
# not an entry, so it must never reach the chart as if it were a song.
PLACEHOLDERS = {"", "-", "?", "n/a", "na", "none", "not stated", "unidentified", "unknown", "unreadable"}
METHOD = {
    "lower_third": "chyron_vlm",
    "full_frame": "chyron_vlm",
    "recap_slate": "chyron_vlm",
    "whisper": "audio_transcript",
    "captions": "audio_transcript",
    "forum": "forum_text",
}


def same_entry(a: dict, b: dict) -> bool:
    return fuzz.token_set_ratio(f"{a['artist']} {a['song']}".lower(), f"{b['artist']} {b['song']}".lower()) >= AGREE


def attach_chyrons(chyrons: list[dict], anchors: list[dict]) -> list[dict]:
    """Give an unnumbered chyron the rank of the spoken announcement it matches and follows."""
    out = []
    for c in chyrons:
        near = [a for a in anchors if a["t"] is not None and a["t"] - CHYRON_BEFORE_S <= c["t"] <= a["t"] + CHYRON_AFTER_S
                and same_entry(a, c)]
        if near:
            anchor = min(near, key=lambda a: abs(c["t"] - a["t"]))
            out.append({**c, "rank": anchor["rank"]})
    return out


def usable(artist: str | None, song: str | None) -> bool:
    return bool(artist and song
                and artist.strip().lower() not in PLACEHOLDERS
                and song.strip().lower() not in PLACEHOLDERS)


def observations(vlm: list[dict], announcements: list[dict], prelim: list[dict], offset: float) -> list[dict]:
    obs, unranked = [], []
    for r in vlm:
        if not usable(r.get("artist"), r.get("song")):
            continue
        o = {"rank": r.get("rank"), "artist": r["artist"], "song": r["song"], "t": r["t"] + offset,
             "conf": float(r.get("legibility") or 0.5), "origin": r["kind"]}
        (obs if o["rank"] else unranked).append(o)
    spoken = []
    for a in announcements:
        if not usable(a.get("artist"), a.get("song")):
            continue
        spoken.append({"rank": a["rank"], "artist": a["artist"], "song": a["song"], "t": a["seconds"] + offset,
                       "conf": float(a["confidence"]), "origin": "whisper"})
    for p in prelim:
        if not usable(p.get("artist"), p.get("song")):
            continue
        # Auto-captions are an unreviewed audio transcript; weight them below Whisper and chyrons.
        spoken.append({"rank": p["rank"], "artist": p["artist"], "song": p["song"], "t": p.get("evidence_seconds"),
                       "conf": 0.5, "origin": "captions"})
    obs += spoken + attach_chyrons(unranked, spoken)
    return [o for o in obs if 1 <= o["rank"] <= profile.active().max_ranks]


def fuse(obs: list[dict]) -> list[dict]:
    entries = []
    for rank in sorted({o["rank"] for o in obs}):
        at_rank = sorted((o for o in obs if o["rank"] == rank), key=lambda o: -o["conf"])
        clusters: list[list[dict]] = []
        for o in at_rank:
            for c in clusters:
                if same_entry(c[0], o):
                    c.append(o)
                    break
            else:
                clusters.append([o])
        total = sum(o["conf"] for o in at_rank) or 1.0
        best = max(clusters, key=lambda c: sum(o["conf"] for o in c))
        methods = {METHOD[o["origin"]] for o in best}
        visual = [o for o in best if METHOD[o["origin"]] == "chyron_vlm"]
        rep = max(visual or best, key=lambda o: o["conf"])
        agreement = sum(o["conf"] for o in best) / total
        conf = max(o["conf"] for o in best) * agreement
        method = "hybrid" if len(methods) > 1 else methods.pop()
        if method == "hybrid":
            conf = min(1.0, conf + HYBRID_BONUS)
        times = [o["t"] for o in best if o["t"] is not None]
        entries.append({
            "rank": rank,
            "artist_raw": rep["artist"],
            "song_raw": rep["song"],
            "extraction_method": method,
            "confidence": round(conf, 3),
            "t": min(times) if times else None,
            "alternatives": [{"artist": c[0]["artist"], "song": c[0]["song"], "support": len(c)} for c in clusters if c is not best],
        })
    return entries
