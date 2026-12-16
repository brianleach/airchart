import json
import shutil
import subprocess
from pathlib import Path

import pytest

from airchart import build, config, discover, media
from airchart.dates import parse_date
from airchart.fuse import fuse, observations
from airchart.pipeline import choose_date
from airchart.resolve import best_match, clean_ocr, fold
from airchart.state import State


@pytest.mark.parametrize("text,expected", [
    ("Dial MTV - rank 9 to 2 - June 1st 1990", "1990-06-01"),
    ("Faster Pussycat - Dial MTV 4/16/90", "1990-04-16"),
    ("MTV Europe - Dial MTV hosted by Rebecca de Ruvo (April 29, 1993)", "1993-04-29"),
    ("Dial MTV promo (1990.11.11)", "1990-11-11"),
    ("Dial MTV October 1989", "1989-10"),
    ("Dial MTV (1993)", "1993"),
    ("Dial MTV 2023 reunion", None),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


def test_classify_rejects_reactions_and_keeps_title_matches():
    assert discover.classify("Dial MTV reaction!", "", 300) == (False, "negative keyword in title")
    assert discover.classify("Dial MTV (1993)", "", 46) == (True, "title match")
    assert discover.classify("MTV 1989", "taped off dial mtv", 600) == (True, "description match")
    assert discover.classify("Dial MTV", "", 10)[0] is False


def test_state_caches_and_records_failure(tmp_path):
    s = State(tmp_path / "s.sqlite", tmp_path / "cache")
    calls = []
    assert s.cached("stage", "k", lambda: calls.append(1) or {"v": 1}) == {"v": 1}
    assert s.cached("stage", "k", lambda: calls.append(1) or {"v": 2}) == {"v": 1}
    assert calls == [1]
    with pytest.raises(ValueError):
        s.cached("stage", "bad", lambda: (_ for _ in ()).throw(ValueError("boom")))
    assert s.failures() == [("stage", "bad", "ValueError: boom")]


def test_broadcast_id_keeps_undated_clips_apart():
    assert build.broadcast_id("US", "1990-06-01", "yt:a") == build.broadcast_id("US", "1990-06-01", "yt:b")
    assert build.broadcast_id("US", "1990-06", "yt:a") != build.broadcast_id("US", "1990-06", "yt:b")
    assert build.broadcast_id("US", None, "yt:a") != build.broadcast_id("US", None, "yt:b")


def test_clean_ocr_fixes_vhs_digits_only_inside_words():
    assert clean_ocr("M0TLEY CRUE") == "MOTLEY CRUE"
    assert clean_ocr("UB40") == "UB40"
    assert clean_ocr("GUNS N ROSES") == "GUNS N' Roses"
    assert fold("Mötley Crüe") == fold("MOTLEY CRUE")


def rec(title, artist, year, rid="x"):
    return {"id": rid, "title": title, "first-release-date": f"{year}-01-01",
            "artist-credit": [{"name": artist, "joinphrase": ""}]}


def test_best_match_prefers_period_release_and_rejects_weak_matches():
    recs = [rec("Dr. Feelgood", "Mötley Crüe", 2005, "late"), rec("Dr. Feelgood", "Mötley Crüe", 1989, "orig")]
    m = best_match("MOTLEY CRUE", "DR FEELGOOD", recs)
    assert m["musicbrainz_id"] == "orig" and m["artist_normalized"] == "Mötley Crüe"
    assert best_match("Metallica", "One", [rec("Enter Sandman", "Metallica", 1991)]) is None
    assert best_match("Faster Pussycat", "House of Pain", [rec("House of Pain", "Faster Pussycat", 2001, "re")])["musicbrainz_id"] == "re"
    assert best_match("White Snake", "Now You're Gone", [rec("Now You’re Gone", "Whitesnake", 1990)]) is not None


def obs(rank, artist, song, conf, origin, t=0.0):
    return {"rank": rank, "artist": artist, "song": song, "conf": conf, "origin": origin, "t": t}


def test_fuse_majority_and_hybrid():
    out = fuse([
        obs(1, "Warrant", "Cherry Pie", 0.9, "lower_third", 100),
        obs(1, "Warrant", "Cherry Pie", 0.8, "lower_third", 102),
        obs(1, "Poison", "Unskinny Bop", 0.3, "lower_third", 104),
        obs(1, "Warrant", "Cherry Pi", 0.7, "whisper", 95),
        obs(2, "Poison", "Unskinny Bop", 0.6, "captions", 50),
    ])
    first, second = out
    assert (first["artist_raw"], first["extraction_method"], first["t"]) == ("Warrant", "hybrid", 95)
    assert first["alternatives"] == [{"artist": "Poison", "song": "Unskinny Bop", "support": 1}]
    assert second["extraction_method"] == "audio_transcript" and second["confidence"] == 0.6


def test_unnumbered_chyron_takes_rank_from_matching_announcement():
    vlm = [
        {"rank": None, "artist": "Aerosmith", "song": "What It Takes", "t": 70, "legibility": 0.95, "kind": "lower_third"},
        {"rank": None, "artist": "Great White", "song": "Babe I'm Gonna Leave You", "t": 30, "legibility": 0.9, "kind": "lower_third"},
        {"rank": None, "artist": "Aerosmith", "song": "What It Takes", "t": 900, "legibility": 0.9, "kind": "lower_third"},
    ]
    spoken = [{"rank": 8, "artist": "Aerosmith's", "song": "What It Takes", "seconds": 47, "confidence": 0.8}]
    obs = observations(vlm, spoken, [], offset=100)
    assert sorted((o["origin"], o["rank"], o["t"]) for o in obs) == [("lower_third", 8, 170), ("whisper", 8, 147)]
    (entry,) = fuse(obs)
    assert (entry["artist_raw"], entry["extraction_method"]) == ("Aerosmith", "hybrid")


def test_choose_date_prefers_onscreen_full_date_and_flags_conflicts():
    triage = {"regex_date": "1990-06", "air_date": "1991-02-02", "date_source": "transcript"}
    date, kind, conflicts = choose_date(triage, [{"onscreen_date": "June 1, 1990"}])
    assert (date, kind) == ("1990-06-01", "exact")
    assert conflicts == ["1991-02-02"]


def record(sid, url, method, artist, song, conf, date="1990-06-01"):
    return {"source_id": sid, "source_type": "youtube", "source_url": url, "region": "US", "air_date": date,
            "date_confidence": "inferred_from_title", "date_conflicts": [], "vj": None,
            "source_timestamp_start": None, "notes": [],
            "entries": [{"rank": 3, "artist_raw": artist, "song_raw": song, "extraction_method": method,
                         "confidence": conf, "t": 61, "alternatives": []}]}


def test_merge_combines_clips_and_flags_rank_conflicts(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "resolve", lambda state, a, s: {"artist_normalized": a, "song_normalized": s,
                                                              "musicbrainz_id": None, "match_score": None})
    a = record("yt:a", "https://www.youtube.com/watch?v=a", "chyron_vlm", "Poison", "Unskinny Bop", 0.9)
    b = record("yt:b", "https://www.youtube.com/watch?v=b", "forum_text", "Poison", "Unskinny Bop", 0.9)
    c = record("yt:c", "https://www.youtube.com/watch?v=c", "chyron_vlm", "Warrant", "Cherry Pie", 0.5)
    out, review, validation = build.merge([a, b, c], None)
    assert len(out) == 1
    b0 = out[0]
    assert [s["source_id"] for s in b0["sources"]] == ["yt:a", "yt:b", "yt:c"]
    e = b0["entries"][0]
    assert e["source_url"] == "https://www.youtube.com/watch?v=a&t=61s" and e["confidence"] == 1.0
    assert "missing ranks 1, 2, 4" in b0["notes"]
    assert validation["compared"] == 1 and validation["agreement_rate"] == 1.0
    assert [r["reason"] for r in review] == ["rank_conflict", "unresolved_musicbrainz"]


def test_placeholder_caption_entry_never_reaches_the_chart():
    # Seen in the June 1 1990 clip: auto-captions heard "number nine" but no act, and "not stated" became a song.
    prelim = [{"rank": 9, "artist": "not stated", "song": "not stated", "evidence_seconds": None},
              {"rank": 4, "artist": "MC Hammer", "song": "U Can't Touch This", "evidence_seconds": 606}]
    out = fuse(observations([], [], prelim, 0.0))
    assert [e["rank"] for e in out] == [4]
    assert out[0]["artist_raw"] == "MC Hammer"


def test_placeholder_announcement_and_chyron_are_dropped():
    assert fuse(observations([], [{"rank": 3, "artist": "Unknown", "song": "unknown", "seconds": 10,
                                   "confidence": 0.9}], [], 0.0)) == []
    assert fuse(observations([{"rank": 5, "artist": "", "song": "Rise To It", "t": 0, "legibility": 0.9,
                               "kind": "lower_third"}], [], [], 0.0)) == []


def test_same_song_at_two_ranks_goes_to_review(monkeypatch):
    # Seen on the 1988 clip: a caller's favourite put Aerosmith "Rag Doll" at both rank 9 and rank 10.
    monkeypatch.setattr(build, "resolve", lambda state, a, s: {"artist_normalized": a, "song_normalized": s,
                                                              "musicbrainz_id": f"mb:{a}:{s}", "match_score": 99})
    rec = record("yt:a", "https://www.youtube.com/watch?v=a", "chyron_vlm", "Aerosmith", "Rag Doll", 0.95)
    rec["entries"].append({"rank": 4, "artist_raw": "Aerosmith", "song_raw": "Rag Doll",
                           "extraction_method": "audio_transcript", "confidence": 0.9, "t": 80, "alternatives": []})
    rec["entries"].append({"rank": 5, "artist_raw": "Poison", "song_raw": "Unskinny Bop",
                           "extraction_method": "chyron_vlm", "confidence": 0.9, "t": 90, "alternatives": []})
    _, review, _ = build.merge([rec], None)
    dupes = [r for r in review if r["reason"] == "duplicate_song"]
    assert [d["ranks"] for d in dupes] == [[3, 4]]


def test_announcements_are_cached_under_the_prompt_version(monkeypatch, tmp_path):
    from airchart import audio, pipeline
    stages = []

    class RecordingState:
        def load(self, stage, key):
            return None

        def cached(self, stage, key, fn):
            stages.append(stage)
            return {"announcements": [], "vj_name": None, "spoken_date_clues": []} if "announce" in stage else (
                [{"start": 0.0, "end": 1.0, "text": "x"}] if "whisper" in stage else
                {"path": str(tmp_path / "v.mp4"), "offset": 0.0} if stage == "download" else [])

    monkeypatch.setattr(pipeline.importlib.util, "find_spec", lambda name: True)
    monkeypatch.setattr(pipeline.media, "extract_audio", lambda v, w: w)
    monkeypatch.setattr(pipeline.vision, "read_frames", lambda state, frames: [])
    monkeypatch.setattr(pipeline.textgate, "keep", lambda frames: frames)
    pipeline.extract_media(RecordingState(), {"source_id": "yt:a", "url": "u"}, None, use_llm=True)
    assert f"announcements_{config.WHISPER_MODEL}_{audio.PROMPT_VERSION}" in stages


def test_undated_forum_charts_stay_separate(monkeypatch):
    monkeypatch.setattr(build, "resolve", lambda state, a, s: {"artist_normalized": a, "song_normalized": s,
                                                              "musicbrainz_id": None, "match_score": None})
    a = record("forum:k:0:0", "f.txt", "forum_text", "Poison", "Unskinny Bop", 0.9, date="1990-06")
    b = record("forum:k:0:1", "f.txt", "forum_text", "Warrant", "Cherry Pie", 0.9, date="1990-06")
    out, _, _ = build.merge([a, b], None)
    assert len(out) == 2


def test_export_writes_all_formats(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(build, "resolve", lambda state, a, s: {"artist_normalized": a, "song_normalized": s,
                                                              "musicbrainz_id": "mb", "match_score": 99})
    (tmp_path / "records").mkdir()
    (tmp_path / "records" / "a.json").write_text(json.dumps(
        record("yt:a", "https://www.youtube.com/watch?v=a", "chyron_vlm", "Poison", "Unskinny Bop", 0.9)))
    summary = build.export(None, tmp_path / "out")
    assert summary["broadcasts"] == 1 and summary["entries"] == 1
    for name in ["dial_mtv_charts.json", "dial_mtv_charts.csv", "dial_mtv.sqlite", "review_queue.json"]:
        assert (tmp_path / "out" / name).exists()
    assert "Unskinny Bop" in (tmp_path / "out" / "dial_mtv_charts.csv").read_text()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_scene_frames_returns_nothing_for_a_clip_without_a_hard_cut(tmp_path):
    # Seen on yt:ie6mTfR633Y: no scene score reached the threshold, and ffmpeg 9 failed instead of writing zero files.
    video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x240:d=3:r=25",
                    "-pix_fmt", "yuv420p", str(video)], check=True)
    assert media.scene_frames(video, tmp_path / "frames") == []


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_lower_third_frames_carry_video_time(tmp_path):
    video = tmp_path / "v.mp4"
    # A color change every 4 s: mpdecimate should keep only frames where the picture changes.
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x240:d=4:r=25",
                    "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=4:r=25", "-filter_complex",
                    "[0:v][1:v]concat=n=2:v=1", str(video)], check=True)
    frames = media.lower_third_frames(video, tmp_path / "frames")
    assert [f["t"] for f in frames] == [0.0, 4.0]
    assert all(Path(f["full_path"]).exists() for f in frames)


@pytest.mark.parametrize("model_air_date,expected", [
    # Seen in the triage survey: the model wrapped the date in an explanation.
    ('1992-07-21 — stated in the description ("MTV Europe - Dial MTV (July 21, 1992)")', "1992-07-21"),
    ("1987 (from description only; no month or day given)", "1987"),
    ("1990-06-01", "1990-06-01"),
    ("no date given", None),
    (None, None),
])
def test_triage_air_date_is_reduced_to_a_date(monkeypatch, model_air_date, expected):
    from airchart import triage

    class CachedState:
        def cached(self, stage, key, fn):
            if stage == "metadata":
                return {"title": "t", "description": "", "has_captions": False}
            return {"air_date": model_air_date, "date_source": "description"}

    assert triage.triage_one(CachedState(), {"source_id": "yt:a", "url": "u"})["air_date"] == expected


def test_uploader_mtv_europe_label_overrides_the_model_region():
    from airchart.pipeline import infer_region
    # Seen on yt:78wrNqLu-Mo: described as "MTV Europe - Dial MTV (July 21, 1992)" but triaged as US,
    # which split one broadcast across two regions.
    text = "Mr. Big - Just Take My Heart (1992) (Dial MTV)\nMTV Europe - Dial MTV (July 21, 1992)"
    assert infer_region({"region": "US"}, "1992-07-21", text) == ("EU", True)
    assert infer_region({"region": "US"}, "1990-06-01", "Dial MTV with Adam Curry") == ("US", False)
    assert infer_region({"region": "EU"}, "1993-04-29", "MTV Europe - Dial MTV") == ("EU", False)


def test_cached_transcript_is_used_without_the_whisper_library(monkeypatch, tmp_path):
    # Seen during the rename: `uv sync` without the audio extra removed faster-whisper, and rebuilding from cache
    # silently dropped every spoken rank although the transcripts were on disk.
    from airchart import pipeline
    from airchart.state import State

    state = State(tmp_path / "s.sqlite", tmp_path / "cache")
    state.cached("download", "yt:a", lambda: {"path": str(tmp_path / "v.mp4"), "offset": 0.0})
    transcript = [{"start": 1.0, "end": 2.0, "text": "number one"}]
    state.cached(f"whisper_{config.WHISPER_MODEL}", "yt:a", lambda: transcript)
    state.cached("frames", "yt:a", lambda: [])
    seen = {}
    monkeypatch.setattr(pipeline.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(pipeline.audio, "announcements", lambda t: seen.setdefault("t", t) and
                        {"announcements": [], "vj_name": None, "spoken_date_clues": []})
    monkeypatch.setattr(pipeline.vision, "read_frames", lambda s, f: [])
    monkeypatch.setattr(pipeline.textgate, "keep", lambda f: f)
    result = pipeline.extract_media(state, {"source_id": "yt:a", "url": "u"}, None, use_llm=True)
    assert result["transcript_segments"] == 1 and seen["t"] == transcript


def test_transcribe_passes_the_configured_threads(monkeypatch):
    from airchart import audio
    seen = {}

    class FakeWhisper:
        def __init__(self, name, **kwargs):
            seen["name"], seen["kwargs"] = name, kwargs

        def transcribe(self, *a, **k):
            return [], None

    import faster_whisper
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    monkeypatch.setattr(audio, "load_wav", lambda p: [])
    monkeypatch.setattr(config, "WHISPER_THREADS", 16)
    audio.transcribe("x.wav")
    assert seen["kwargs"]["cpu_threads"] == 16


def test_yt_dlp_calls_pass_the_cookies_file_when_present(monkeypatch, tmp_path):
    from airchart import config, discover, media, triage
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setattr(config, "COOKIES", cookies)
    seen = {}

    class FakeYDL:
        def __init__(self, opts): seen["opts"] = opts
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, *a, **k): return {"entries": []}
        def download(self, urls): seen["urls"] = urls

    for mod in (discover, triage, media):
        monkeypatch.setattr(mod, "YoutubeDL", FakeYDL)
    discover.youtube_search("q", 1)
    assert seen["opts"]["cookiefile"] == str(cookies)
    triage.fetch_metadata("u")
    assert seen["opts"]["cookiefile"] == str(cookies)
    with pytest.raises(RuntimeError, match="produced no file"):  # the fake writes no video; opts were still passed
        media.download("u", tmp_path / "d", None)
    assert seen["opts"]["cookiefile"] == str(cookies)


def test_audio_first_finds_the_window_and_slices_the_transcript(monkeypatch, tmp_path):
    from airchart import pipeline
    from airchart.state import State

    state = State(tmp_path / "s.sqlite", tmp_path / "cache")
    monkeypatch.setattr(config, "AUDIO_FIRST", True)
    audio_file = tmp_path / "audio.m4a"; audio_file.write_bytes(b"x")
    monkeypatch.setattr(pipeline.media, "download_audio", lambda url, dest: {"path": str(audio_file)})
    monkeypatch.setattr(pipeline.media, "extract_audio", lambda src, wav: wav)
    transcript = [{"start": 0.0, "end": 1.0, "text": "ads"},
                  {"start": 100.0, "end": 101.0, "text": "number one"},
                  {"start": 300.0, "end": 301.0, "text": "after"}]
    monkeypatch.setattr(pipeline.audio, "transcribe", lambda wav: transcript)
    monkeypatch.setattr(pipeline.audio, "find_window", lambda segs: {"start_seconds": 90.0, "end_seconds": 250.0, "reason": ""})
    windows = []
    def fake_download(url, dest, window):
        windows.append(window)
        return {"path": str(tmp_path / "v.mp4"), "offset": max(0.0, window[0] - pipeline.media.WINDOW_PAD_S)}
    monkeypatch.setattr(pipeline.media, "download", fake_download)
    monkeypatch.setattr(pipeline.media, "lower_third_frames", lambda v, d: [])
    monkeypatch.setattr(pipeline.media, "scene_frames", lambda v, d: [])
    monkeypatch.setattr(pipeline.vision, "read_frames", lambda s, f: [])
    monkeypatch.setattr(pipeline.textgate, "keep", lambda f: f)
    seen = {}
    monkeypatch.setattr(pipeline.audio, "announcements", lambda t: seen.setdefault("t", t) and
                        {"announcements": [], "vj_name": None, "spoken_date_clues": []})
    result = pipeline.extract_media(state, {"source_id": "yt:a", "url": "u"}, None, use_llm=True)
    assert windows == [(90.0, 250.0)]
    assert result["offset"] == 30.0
    assert [s["start"] for s in seen["t"]] == [70.0, 270.0]


def test_cleanup_deletes_media_and_media_cache_but_keeps_records(tmp_path, monkeypatch):
    from airchart import pipeline
    from airchart.state import State

    state = State(tmp_path / "s.sqlite", tmp_path / "cache")
    media = tmp_path / "media" / "yt_a"
    (media / "video").mkdir(parents=True)
    (media / "video" / "video.mp4").write_bytes(b"x")
    monkeypatch.setattr(pipeline.config, "MEDIA", tmp_path / "media")
    state.cached("download", "yt:a", lambda: {"path": "p", "offset": 0.0})
    state.cached("whisper_large-v3", "yt:a", lambda: [{"start": 0, "end": 1, "text": "hi"}])
    pipeline.cleanup_source(state, "yt:a")
    assert not media.exists()
    assert state.load("download", "yt:a") is None
    assert state.load("whisper_large-v3", "yt:a") == [{"start": 0, "end": 1, "text": "hi"}]

    monkeypatch.setattr(pipeline.config, "KEEP_MEDIA", True)
    media.mkdir(parents=True)
    pipeline.cleanup_source(state, "yt:a")
    assert media.exists()


def test_empty_broadcasts_are_not_exported(monkeypatch):
    monkeypatch.setattr(build, "resolve", lambda state, a, s: {"artist_normalized": a, "song_normalized": s,
                                                              "musicbrainz_id": "mb", "match_score": 99})
    rec = record("yt:a", "https://www.youtube.com/watch?v=a", "chyron_vlm", "Poison", "Unskinny Bop", 0.9)
    rec["entries"] = []
    out, review, _ = build.merge([rec], None)
    assert out == [] and review == []


def test_ia_vts_parts_lists_the_dvd_parts_in_order(monkeypatch):
    from airchart import media

    class Resp:
        ok = True
        def json(self):
            return {"files": [
                {"name": "MTV 1986-04-18/Disc 1/VIDEO_TS/VIDEO_TS.mp4"},
                {"name": "MTV 1986-04-18/Disc 1/VIDEO_TS/VTS_01_2.mp4"},
                {"name": "MTV 1986-04-18/Disc 1/VIDEO_TS/VTS_01_1.mp4"},
                {"name": "notes.txt"},
            ]}
    monkeypatch.setattr(media.requests, "get", lambda *a, **k: Resp())
    parts = media.ia_vts_parts("https://archive.org/details/vts-01-1_20201109_2102")
    assert [p.rsplit("/", 1)[-1] for p in parts] == ["VTS_01_1.mp4", "VTS_01_2.mp4"]
    assert media.ia_vts_parts("https://www.youtube.com/watch?v=x") == []
