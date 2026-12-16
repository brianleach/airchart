"""Per-candidate orchestration: triage, then media extraction, then a fused per-video record."""

import importlib.util
import json
import logging
from pathlib import Path

from . import audio, config, media, profile, textgate, vision
from .dates import is_full_date, parse_date
from .fuse import fuse, observations
from .state import State
from .triage import triage_one

log = logging.getLogger(__name__)


def media_dir(sid: str) -> Path:
    return config.MEDIA / sid.replace(":", "_")


def extract_media(state: State, cand: dict, window: tuple[float, float] | None, use_llm: bool) -> dict:
    sid, url = cand["source_id"], cand["url"]
    d = media_dir(sid)
    full_transcript: list[dict] | None = None
    if config.AUDIO_FIRST and window is None and use_llm:
        audio_file = state.cached("audio_download", sid, lambda: media.download_audio(url, d / "audio_dl"))
        wav = d / "audio.wav"
        full_transcript = state.cached(f"whisper_full_{config.WHISPER_MODEL}", sid,
                                       lambda: audio.transcribe(str(media.extract_audio(Path(audio_file["path"]), wav))))
        found = state.cached("window", sid, lambda: audio.find_window(full_transcript))
        if found:
            window = (found["start_seconds"], found["end_seconds"])
            log.info("%s: audio-first found a countdown window at %.0f-%.0fs", sid, window[0], window[1])
        else:
            log.info("%s: audio-first found no countdown window, keeping the whole recording", sid)
    dl = state.cached("download", sid, lambda: media.download(url, d / "video", window))
    video = Path(dl["path"])

    transcript: list[dict] = []
    whisper_stage = f"whisper_{config.WHISPER_MODEL}"
    if full_transcript is not None:
        # The full transcript is in recording time; slice it to the downloaded video and shift to its timebase, which
        # is what announcements and fusion expect.
        offset = dl["offset"]
        end = window[1] + media.WINDOW_PAD_S if window else float("inf")
        transcript = [{**s, "start": s["start"] - offset, "end": s["end"] - offset}
                      for s in full_transcript if offset <= s["start"] <= end]
    else:
        # A cached transcript needs no library: only a fresh transcription does. Without this, an environment missing
        # the audio extra silently dropped every spoken rank from records rebuilt out of cache.
        cached = state.load(whisper_stage, sid)
        if cached is not None:
            transcript = cached
        elif importlib.util.find_spec("faster_whisper"):
            wav = d / "audio.wav"
            transcript = state.cached(whisper_stage, sid,
                                      lambda: audio.transcribe(str(media.extract_audio(video, wav))))
        else:
            log.warning("faster-whisper not installed (uv sync --extra audio); skipping audio for %s", sid)

    frames = state.cached("frames", sid, lambda: media.lower_third_frames(video, d / "frames")
                          + media.scene_frames(video, d / "frames"))
    result = {"offset": dl["offset"], "frames": len(frames), "transcript_segments": len(transcript),
              "vlm": [], "announcements": {"announcements": [], "vj_name": None, "spoken_date_clues": []}}
    if use_llm:
        candidates = textgate.keep(frames)
        log.info("%s: %d of %d frames go to the vision model", sid, len(candidates), len(frames))
        result["vlm"] = vision.read_frames(state, candidates)
        if transcript:
            result["announcements"] = state.cached(f"announcements_{config.WHISPER_MODEL}_{audio.PROMPT_VERSION}", sid,
                                                   lambda: audio.announcements(transcript))
    return result


def cleanup_source(state: State, sid: str) -> None:
    """Delete a finished clip's video, audio and frames and the cache entries that pointed at them.

    Records, transcripts and vision readings stay, so the archive is unaffected; a rerun would fetch the media again.
    """
    if config.KEEP_MEDIA:
        return
    import shutil

    shutil.rmtree(media_dir(sid), ignore_errors=True)
    for stage in ("download", "audio_download", "frames"):
        state.artifact_path(stage, sid).unlink(missing_ok=True)
        state.db.execute("DELETE FROM artifacts WHERE stage=? AND key=?", (stage, sid))
    state.db.commit()


def choose_date(triage: dict, vlm: list[dict]) -> tuple[str | None, str, list[str]]:
    onscreen = [p for r in vlm if r.get("onscreen_date") and (p := parse_date(r["onscreen_date"]))]
    candidates = []
    if onscreen:
        candidates.append((max(onscreen, key=onscreen.count), "exact"))
    if triage.get("regex_date"):
        candidates.append((triage["regex_date"], "inferred_from_title"))
    if triage.get("air_date"):
        kind = "inferred_from_title" if triage["date_source"] in ("title", "description") else "inferred_from_context"
        candidates.append((triage["air_date"], kind))
    if not candidates:
        return None, "unknown", []
    # Prefer a full date at the strongest evidence level, then any partial date.
    full = [c for c in candidates if is_full_date(c[0])]
    value, kind = (full or candidates)[0]
    distinct = sorted({c[0] for c in candidates})
    conflicts = [v for v in distinct if not (value.startswith(v) or v.startswith(value))]
    return value, kind, conflicts


def infer_region(triage: dict, air_date: str | None, text: str) -> tuple[str, bool]:
    show = profile.active()
    # The uploader's own wording outranks the model, which tagged a clip titled and described as MTV Europe as US
    # and split one broadcast in two.
    if named := show.region_from_text(text):
        return named, triage.get("region") != named
    if triage.get("region") in show.regions:
        return triage["region"], False
    if show.late_region and air_date and int(air_date[:4]) >= show.late_region[0]:
        return show.late_region[1], True
    return show.default_region, True


def process(state: State, cand: dict, use_llm: bool = True) -> dict | None:
    sid = cand["source_id"]
    triage = triage_one(state, cand) if use_llm else None
    manual = cand.get("manual", False)
    if triage and not manual and not (triage["contains_dial_mtv"] and triage["worth_media_extraction"]):
        if triage["contains_dial_mtv"] and triage["preliminary_entries"]:
            log.info("%s: no media extraction; keeping %d entries from text", sid, len(triage["preliminary_entries"]))
            return make_record(cand, triage, None, observations([], [], triage["preliminary_entries"], 0.0), [], None)
        log.info("%s: triage says skip (%s)", sid, triage["segment_kind"])
        return None
    window = None
    if triage and triage.get("countdown_start_seconds") is not None and triage.get("countdown_end_seconds"):
        window = (triage["countdown_start_seconds"], triage["countdown_end_seconds"])
    m = extract_media(state, cand, window, use_llm)
    if not use_llm:
        return {"source_id": sid, "media": {k: v for k, v in m.items() if k != "vlm"}}

    obs = observations(m["vlm"], m["announcements"]["announcements"], triage["preliminary_entries"], m["offset"])
    return make_record(cand, triage, window, obs, m["vlm"], m["announcements"].get("vj_name"))


def make_record(cand: dict, triage: dict, window: tuple[float, float] | None, obs: list[dict], vlm: list[dict],
                spoken_vj: str | None) -> dict:
    sid = cand["source_id"]
    air_date, date_conf, conflicts = choose_date(triage, vlm)
    show = profile.active()
    # Some uploads list a US air date in the title and an MTV Europe repeat date in the description. When a profile
    # says so, only the title is trusted for the uploader's region label.
    hint_text = cand.get("title") or ""
    if not show.hints_in_title_only:
        hint_text += f"\n{cand.get('description') or ''}"
    region, region_inferred = infer_region(triage, air_date, hint_text)
    notes = []
    if region_inferred:
        notes.append("region inferred")
    if conflicts:
        notes.append(f"conflicting date evidence: {', '.join(conflicts)}")
    record = {
        "source_id": sid,
        "source_type": cand["source_type"],
        "source_url": cand["url"],
        "region": region,
        "air_date": air_date,
        "date_confidence": date_conf,
        "date_conflicts": conflicts,
        "vj": triage.get("vj") or spoken_vj,
        "source_timestamp_start": window[0] if window else None,
        "segment_kind": triage["segment_kind"],
        "entries": fuse(obs),
        "notes": notes,
    }
    records = config.DATA / "records"
    records.mkdir(parents=True, exist_ok=True)
    (records / f"{sid.replace(':', '_')}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    return record
