# Dial MTV archive and chart reconstructor

Finds surviving Dial MTV footage (YouTube, Internet Archive) and forum transcripts, reads the countdowns from
chyrons, VJ audio and captions, resolves artists and songs to MusicBrainz, and exports a searchable dataset
with a source link (and timestamp, where known) on every entry.

## Setup

```bash
uv sync --extra audio            # Python 3.12; the audio extra installs faster-whisper
ant auth login                   # or export ANTHROPIC_API_KEY=...
```

`ffmpeg` must be on PATH.

## Pipeline

| Command | Stage | Needs Claude |
|---|---|---|
| `dial-mtv discover` | YouTube and Internet Archive search, keyword filter, writes `data/candidates.json` | no |
| `dial-mtv add URL...` | add known URLs as candidates (always processed) | no |
| `dial-mtv extract [--ids ...]` | metadata and captions, LLM triage, then download, Whisper, frame sampling and chyron reading | yes |
| `dial-mtv extract --skip-llm` | only download, Whisper and frame sampling | no |
| `dial-mtv ingest-forum URL_OR_FILE [--region EU]` | parse a forum thread into countdown records | yes |
| `dial-mtv export` | MusicBrainz resolution, cross-source merge, JSON/CSV/SQLite and review queue | no |
| `dial-mtv run URL...` | add, extract and export the given URLs end to end | yes |
| `dial-mtv status` | list failed stages | no |
| `python query.py --artist "Metallica"` | query the exported SQLite (also `--song`, `--date 1989-06`, `--rank`, `--region`) | no |

Outputs land in `data/out/`: `dial_mtv_charts.json`, `dial_mtv_charts.csv`, `dial_mtv.sqlite`,
`review_queue.json` (confidence below 0.75, conflicting dates, rank conflicts, unresolved MusicBrainz) and
`validation.json` (agreement between video-derived entries and forum entries for the same broadcast).

## How extraction works

- **Triage** reads title, description, chapters and YouTube auto-captions with Claude Sonnet and decides whether the
  upload holds countdown footage, the countdown window, region, VJ, a date with its evidence, and any ranks already
  stated. Only the countdown window (plus 60 s each side) is downloaded, at 480p or less.
- **Audio**: faster-whisper transcribes the clip; segments near rank cues ("number six", "top two") go to Claude to
  pull out each announced position.
- **Frames**: one lower-third crop (bottom 35%) every 2 s, plus full frames at hard cuts (at most one per 6 s) to catch
  recap slates. `mpdecimate` drops only frames with no visible change (freeze frames, held slates); on moving VHS
  footage it keeps nearly every crop, so a 19-minute clip yields about 650 frames, or 66 Claude Haiku calls of 10.
- **Chyrons without numbers**: on the 1990 US show the music-video chyron names artist and song but not the rank,
  which only the VJ says. An unnumbered chyron that matches an announcement and appears within 6 minutes after it
  takes that rank and confirms the entry (`hybrid`).
- **Fusion** votes per rank across chyrons, Whisper and captions; agreement between visual and audio evidence makes an
  entry `hybrid` and raises its confidence.
- **Merge**: clips with the same region and full air date share a `broadcast_id` and are merged, keeping every source.
  Clips without a full date key on their own source, so undated clips never collapse together.

## Caching and resume

Every stage writes its artifact to `data/cache/<stage>/` and records it in `data/state.sqlite`. Reruns skip
finished stages, so an interrupted run resumes without re-downloading or re-calling the API. VLM batches are keyed by a
hash of the frame bytes. MusicBrainz responses are cached in `data/cache/musicbrainz.sqlite` and requests are spaced
1.1 s apart with backoff on 503.

## Configuration

| Variable | Default |
|---|---|
| `DIAL_MTV_TEXT_MODEL` | `claude-sonnet-5-5` |
| `DIAL_MTV_VISION_MODEL` | `claude-haiku-5-5` |
| `DIAL_MTV_WHISPER_MODEL` | `large-v3` (`small` is much faster on CPU and still hears most rank announcements) |
| `DIAL_MTV_HOME` | current directory |

## Differences from the PRD

- Records carry a `sources` list next to the single `source_type`/`source_url`/`source_timestamp_start` (which hold
  the first source), and each entry has its own `source_url` with a timestamp, so merged clips keep full provenance.
- Dates up to 1996 are accepted: MTV Europe uploads show Dial MTV editions from 1994 and 1995.
- The MusicBrainz year cap (1996) is a preference: when MusicBrainz lists a song only under a later reissue, that
  recording is used rather than leaving the entry unresolved.
- ffmpeg is called through `subprocess` rather than `ffmpeg-python`.

## Tests

```bash
uv run pytest
```
