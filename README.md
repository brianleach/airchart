<img src="docs/assets/airchart-logo.png" alt="airchart" width="640">

Rebuilds TV countdown charts from surviving broadcast footage. It finds uploads of a show on YouTube and the Internet
Archive, reads each countdown from the on-screen titles and the host's own words, cross-checks the two, resolves
artists and songs to MusicBrainz, and exports a searchable dataset with a link to the second each entry airs.

Everything specific to one show lives in a profile under `profiles/`. The reference example is MTV's *Dial MTV*
(1986 to 1996): see the [live Dial MTV archive](https://brianleach.github.io/airchart/) and
[docs/profiles.md](docs/profiles.md) for adding another show.

## Setup

Requires Python 3.12, [uv](https://docs.astral.sh/uv/) and `ffmpeg` on PATH.

```bash
uv sync --extra audio            # the audio extra installs faster-whisper for local transcription
```

Then give it access to a vision-capable model. Two providers are supported, chosen with `AIRCHART_PROVIDER`:

- **Fireworks** (default): set `FIREWORKS_API_KEY`, exported or in a `.env` at the project root. A Fireworks Nexus
  plan works too; airchart picks up the key `nexus opencode on` writes, so no `.env` is needed.
- **Anthropic**: set `AIRCHART_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`.

Only three steps call a model: triage, reading on-screen text from frames, and pulling ranks out of the transcript.
Downloading, transcription and frame sampling run locally. Every model call counts against a hard token budget you
set; see [docs/costs-and-quota.md](docs/costs-and-quota.md) for what each step costs and how the budget guard works.

## Documentation

- [Live archive](https://brianleach.github.io/airchart/): browse each broadcast's chart and search artists and songs,
  with links to the moment each entry airs. Pages publishes `docs/` from `main`, so the site goes live on merge. To
  preview locally after an export:

  ```bash
  cp data/dial-mtv/out/dial_mtv_charts.json docs/data/dial-mtv/
  python3 -m http.server -d docs
  ```

  `tests/test_site.py` fails when a published copy under `docs/data/` drifts from the export in
  `data/<profile>/out/`.
- [docs/profiles.md](docs/profiles.md): how the show-specific settings live in `profiles/`, with Dial MTV as the
  reference profile, and how to add another show.
- [docs/how-it-works.md](docs/how-it-works.md): the stages, what runs locally, caching, fusion rules, limitations.
- [docs/costs-and-quota.md](docs/costs-and-quota.md): providers and keys, which calls cost tokens, the token budget
  guard, measured cost, and notes on running under a Fireworks Nexus plan.
- [docs/findings.md](docs/findings.md): what was measured on real footage, including the local model bake off, the
  text gate, and the router behaviour that produced wrong chyrons.
- [docs/testing.md](docs/testing.md): unit tests, local smoke tests, and how to prove a rerun is cache-served.

## Pipeline

| Command | Stage | Needs a model |
|---|---|---|
| `airchart discover` | YouTube and Internet Archive search, keyword filter, writes `data/<profile>/candidates.json` | no |
| `airchart add URL...` | add known URLs as candidates (always processed) | no |
| `airchart extract [--ids ...]` | metadata and captions, LLM triage, then download, Whisper, frame sampling and chyron reading | yes |
| `airchart extract --triage-only` | classify candidates and write `data/<profile>/triage_summary.json`, no media download | yes |
| `airchart extract --skip-llm` | only download, Whisper and frame sampling | no |
| `airchart ingest-forum URL_OR_FILE [--region EU]` | parse a forum thread into countdown records | yes |
| `airchart export` | MusicBrainz resolution, cross-source merge, JSON/CSV/SQLite and review queue | no |
| `airchart run URL...` | add, extract and export the given URLs end to end | yes |
| `airchart status` | list failed stages | no |
| `python query.py --artist "Metallica"` | query the exported SQLite (also `--song`, `--date 1989-06`, `--rank`, `--region`) | no |

Each show keeps its own directory under `data/<profile>/`, so two shows never share caches or records. Outputs
land in `data/<profile>/out/` (for Dial MTV, `data/dial-mtv/out/`): `dial_mtv_charts.json`, `dial_mtv_charts.csv`, `dial_mtv.sqlite`,
`review_queue.json` (confidence below 0.75, conflicting dates, rank conflicts, a song at two ranks, unresolved
MusicBrainz) and `validation.json` (agreement between video-derived entries and forum entries for the same
broadcast). `data/<profile>/out/` and the per-clip records in `data/<profile>/records/` are tracked in git, so each
archive is in the repo and `airchart export` rebuilds the export from the records at no token cost.

## How extraction works

Short version, with the details in [docs/how-it-works.md](docs/how-it-works.md):

- **Triage** reads title, description, chapters and YouTube auto-captions and decides whether the upload holds
  countdown footage, which window to download, the date, region and VJ. Only the window plus 60 s each side is
  downloaded, at 480p or less.
- **Local media**: faster-whisper transcribes the clip, then ffmpeg samples one lower-third crop every 2 s plus full
  frames at hard cuts. No model calls, no cost.
- **Text gate**: lower-third frames with no shadowed static text are dropped before the vision call, about 70% of them
  on a typical broadcast. Full-screen frames always pass, because rank bugs are drawn there.
- **Frame OCR**: the remaining frames go to the vision model in batches of 10, with reasoning on. A 19 minute clip is
  about 27 calls instead of 66 without the gate.
- **Chyrons without numbers**: on the 1990 US show the music-video chyron names artist and song but not the rank, which
  only the VJ says. An unnumbered chyron takes a rank only when it matches a spoken announcement within 30 s before to
  6 minutes after it. Rank is never inferred from position.
- **Fusion**: votes per rank across chyrons, Whisper and captions; visual plus audio agreement makes an entry `hybrid`.
- **Merge**: clips with the same region and full air date share a `broadcast_id`; clips without a full date key on
  their own source, so undated clips never collapse together.

## Caching and resume

Every stage writes its artifact to `data/<profile>/cache/<stage>/` and records it in `data/<profile>/state.sqlite`. Reruns skip
finished stages, so an interrupted run resumes without re-downloading or re-calling the model. Vision batches are keyed
by `PROMPT_VERSION` plus a hash of the frame bytes, so bump the version when the prompt or reasoning setting changes.
MusicBrainz responses are cached in `data/<profile>/cache/musicbrainz.sqlite` and requests are spaced 1.1 s apart with backoff
on 503.

## Configuration

| Variable | Default |
|---|---|
| `AIRCHART_PROVIDER` | `fireworks`, or `anthropic` |
| `AIRCHART_TEXT_MODEL` | `auto` on Fireworks, `claude-sonnet-5-5` on Anthropic |
| `AIRCHART_VISION_MODEL` | `auto` on Fireworks, `claude-haiku-5-5` on Anthropic |
| `AIRCHART_FIREWORKS_BASE_URL` | `https://api.fireworks.ai/inference/v1` |
| `AIRCHART_NEXUS_CONFIG` | `~/.config/opencode/opencode.json`, read only when `FIREWORKS_API_KEY` is unset |
| `AIRCHART_WHISPER_MODEL` | `large-v3` (`small` is much faster on CPU and still hears most rank announcements) |
| `AIRCHART_KEEP_MEDIA` | off; set `1` to keep downloaded media after a clip is recorded |
| `AIRCHART_AUDIO_FIRST` | off; `1` to find the countdown window from an audio-only pass on long windowless clips |
| `AIRCHART_COOKIES` | `~/.config/airchart/cookies.txt`, used when present (see below) |
| `AIRCHART_PROFILE` | `dial-mtv`, a file in `profiles/` (see docs/profiles.md) |
| `AIRCHART_HOME` | current directory |
| `AIRCHART_TOKEN_BUDGET` | `50000` tokens, across all runs |

Every paid model call, from any profile, is logged to `data/spend.sqlite` (`airchart spend` shows it), and a call is refused before it is
sent once the total reaches `AIRCHART_TOKEN_BUDGET`. The ledger persists, so restarting a batch never resets it. A
refusal stops the whole batch rather than failing each remaining clip. One measured 19-minute clip cost 118,900 tokens
after the text gate, so size the budget to the number of clips in the batch.

`auto` lets Fireworks route each call to a suitable model. Set the model variables to pin a specific model instead.
Some Fireworks plans, including Nexus, only allow `auto` and reject a pinned model id with `403 FORBIDDEN`.

## Differences from the PRD

- Records carry a `sources` list next to the single `source_type`/`source_url`/`source_timestamp_start` (which hold
  the first source), and each entry has its own `source_url` with a timestamp, so merged clips keep full provenance.
- Dates up to 1996 are accepted: MTV Europe uploads show Dial MTV editions from 1994 and 1995.
- The MusicBrainz year cap (1996) is a preference: when MusicBrainz lists a song only under a later reissue, that
  recording is used rather than leaving the entry unresolved.
- ffmpeg is called through `subprocess` rather than `ffmpeg-python`.

## YouTube bot checks

When YouTube answers "Sign in to confirm you're not a bot", pass cookies from a browser signed in to YouTube. Export
them once as a Netscape `cookies.txt` and save them to `~/.config/airchart/cookies.txt` (or point
`AIRCHART_COOKIES` at the file). Every yt-dlp call uses it. Keep the file private; it is not in the repo.

Two things yt-dlp's command line does for you that its Python API does not: it reads `~/.config/yt-dlp/config` for
`--js-runtimes node`, and it picks a keyring from the desktop environment. airchart passes `js_runtimes: node` when
node is installed, so only the cookies file is needed.

## Tests

```bash
uv run pytest
```

64 tests, no network and no model calls. See [docs/testing.md](docs/testing.md) for what is covered, the local smoke
test, and how to prove a rerun is cache-served.

## License

Code is MIT, see [LICENSE](LICENSE). The chart data in `data/` and `docs/data/` is CC BY 4.0, see
[LICENSE-DATA.md](LICENSE-DATA.md). This is an unofficial fan archive, not affiliated with or endorsed by MTV or
Paramount; it hosts no footage and links to uploads on YouTube.
