# How the pipeline works

`airchart` turns surviving Dial MTV uploads into a chart dataset. Each stage writes an artifact to
`data/<profile>/cache/<stage>/` and records it in `data/<profile>/state.sqlite`, so an interrupted run resumes without re-downloading or
re-calling the model.

## Stages

```
discover  ->  candidates.json
   |
   v
triage    ->  is this a countdown?  which window?  date, region, VJ  (paid: 1 call per upload)
   |
   v
media     ->  download window, Whisper transcript, frame sampling   (local, free)
   |
   v
text gate ->  drop lower-third frames that cannot hold a chyron      (local, free)
   |
   v
vision    ->  read chyrons and recap slates                          (paid: 1 call per 10 frames)
   |
   v
announce  ->  pull ranks out of VJ speech                            (paid: 1 call per clip)
   |
   v
fuse      ->  vote per rank across chyron, Whisper and captions
   |
   v
merge     ->  group clips by broadcast, resolve to MusicBrainz, export
```

| Stage | Command | Runs where | Paid |
|---|---|---|---|
| Discover | `airchart discover` | YouTube search via yt-dlp, Internet Archive API | no |
| Add | `airchart add URL...` | local | no |
| Triage | `airchart extract` | Fireworks (or Anthropic) | yes, 1 call |
| Download | part of `extract` | yt-dlp, 480p or less, only the countdown window | no |
| Transcribe | part of `extract` | local faster-whisper | no |
| Sample frames | part of `extract` | ffmpeg | no |
| Text gate | part of `extract` | local numpy on frames | no |
| Frame OCR | part of `extract` | Fireworks vision model | yes, 1 call per 10 frames |
| Rank extraction | part of `extract` | Fireworks text model | yes, 1 call |
| Export | `airchart export` | local, MusicBrainz over network | no |
| Query | `python query.py` | local SQLite | no |

`extract --triage-only` stops after triage and writes `data/<profile>/triage_summary.json`, one row per candidate with the
segment kind, window, date and whether extraction is worth it. It is the cheap way to rank a large queue: triage
reads text only, so it costs about 4,700 tokens per upload against roughly 5,000 tokens per minute of footage for
the full pipeline.

`extract --skip-llm` runs download, transcription and frame sampling with no model calls at all. It writes no record,
so it warms the cache rather than producing chart rows.

## Triage

The model reads the title, description, chapters and YouTube auto-captions and returns a date with its evidence, the
region, the VJ, the countdown window in seconds, and any ranks the upload already states. Only the countdown window
plus 60 seconds each side is downloaded.

Candidates added with `airchart add` are marked `manual` and skip the "is this worth extracting" decision, because a
human already said it was.

## Media

- Download at most 480p: VHS sources hold nothing above that.
- Whisper `large-v3` transcribes 16 kHz mono audio locally, for zero tokens. On real VJ speech with default threads
  it runs at about 0.57x realtime, so a 26 minute window takes about 45 minutes and dominates a batch's wall time.
- One lower-third crop every 2 seconds, plus one full frame per 6 seconds at hard cuts. `mpdecimate` drops frames with
  no visible change, which removes held slates and freeze frames but keeps nearly every crop on moving VHS footage.

## Cleanup

When a clip finishes and its record is written, its media directory (video, audio and sampled frames) is deleted,
along with the cache entries that pointed at it. Records, transcripts and vision readings stay. Set
`AIRCHART_KEEP_MEDIA=1` to keep the media for re-fusion.

## Long recordings without a window

When triage cannot find a countdown window (common on multi-hour broadcasts and Internet Archive items) and
`AIRCHART_AUDIO_FIRST=1`, the pipeline downloads audio only, transcribes it locally, asks the text model for the
countdown start and end from the transcript, then downloads just that part of the video. The transcript is sliced to
the downloaded window before rank extraction and fusion. This trades a little text-model input for most of the video
download and vision cost.

## Text gate

Most sampled frames contain no text at all: they are the middle of a music video. MTV drew its music-video chyron as
bright text with a dark drop shadow in the left half of the picture, and the text holds still for several seconds while
the video behind it moves. `textgate.py` keeps a lower-third frame only when enough shadowed-text pixels also appear
in a neighbouring sample within 6 seconds.

Full-screen frames always pass, because countdown rank bugs and recap slates are drawn full-screen in a different
style. On the June 1 1990 broadcast the gate kept 269 of 655 frames, and no song was lost. See `findings.md` for the
measurements and the alternatives that failed.

## Vision

Frames go to the model in batches of 10 with a pydantic schema as `response_format.json_schema`. The schema carries
`legibility` from 0 to 1, and readings whose artist and song are placeholders are discarded before fusion.

Reasoning stays on (`effort="low"`). With reasoning off, the router's cheaper model returned partial or wrong artist
names on a chyron it reads correctly otherwise.

`PROMPT_VERSION` in `vision.py` is part of the cache key. Bump it whenever the prompt or the reasoning setting
changes, otherwise stale readings from an earlier prompt are silently reused.

## Fusion

Every observation carries a rank, an artist, a song, a time, a confidence and an origin:

- `lower_third`, `full_frame`, `recap_slate` become `chyron_vlm`.
- `whisper` and `captions` become `audio_transcript`.
- `forum` becomes `forum_text`.

Observations are clustered per rank with fuzzy matching. The winning cluster is the one with the most total
confidence. Agreement between visual and audio evidence makes the entry `hybrid` and adds a bonus. Entries below 0.75,
conflicting dates, rank conflicts and unresolved MusicBrainz matches go to `review_queue.json`.

An unnumbered chyron takes a rank only when it matches a spoken announcement within 30 seconds before to 360 seconds
after it. This matters on the 1990 US show, where the chyron names the act but only the VJ says the rank. A chyron
that matches nothing stays out of the chart rather than being guessed.

Placeholder values (`not stated`, `unknown`, `n/a` and similar) are dropped for all three origins. YouTube
auto-captions emit them whenever a rank was heard but the act was not.

## Where the archive lives

| Path | In git | Why |
|---|---|---|
| `data/<profile>/records/` | yes | one fused record per clip; the paid result, and `export` rebuilds everything from it |
| `data/<profile>/out/` | yes | the exported archive: JSON, CSV, SQLite, review queue |
| `docs/data/<profile>/` | yes | the copy the published site reads, since Pages serves `docs/` from the branch |
| `data/<profile>/cache/` | no | per-stage artifacts, some carry absolute local paths |
| `data/<profile>/media/` | no | downloaded video, audio and frames, hundreds of MB |
| `data/<profile>/state.sqlite` | no | local run state |
| `data/spend.sqlite` | no | the token ledger, shared by every profile |
| `data/<profile>/candidates.json` | no | the discovery queue, rewritten on every `discover` |

`export` is deterministic: running it twice on the same records produces byte-identical files, so the export only
changes in git when the records change. Anyone with the repo can rebuild it from the records with
`airchart export`, at no token cost.

## Merge and export

Clips with the same region and a full air date share a `broadcast_id` and are merged, keeping every source.
Clips without a full date key on their own source, so undated clips never collapse together.

`data/<profile>/out/` receives:

- `dial_mtv_charts.json`, `dial_mtv_charts.csv`, `dial_mtv.sqlite`
- `review_queue.json`, everything below the confidence threshold or in conflict, plus any song that appears at two
  ranks in one broadcast (`duplicate_song`)
- `validation.json`, agreement between video-derived and forum-derived entries for the same broadcast

`EXPECTED_RANKS` treats the show as a top 10, so a partial clip reports only the missing ranks within 1 to 10.

## Known limitations

- Rank is never inferred from position. A chyron with no number and no matching announcement is left out.
- The text gate is tuned on one 1990 US broadcast and spot-checked on one 1993 MTV Europe clip, where it kept
  all three songs and 6 of 7 chyron frames.
- A clip that starts mid countdown loses the ranks announced before the clip begins.
- Forum ingestion needs a model call per 60,000 characters and has no fixture-based test.
- `discover`, `forum`, `triage`, `vision` and `audio` have no unit tests; only the pure functions and the new guards
  are covered.
