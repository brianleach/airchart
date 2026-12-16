# Show profiles

The pipeline is not specific to Dial MTV. Everything that is lives in a profile under `profiles/`, and
`profiles/dial-mtv.toml` is the reference example. Pick one with `AIRCHART_PROFILE` (default `dial-mtv`).

## What a profile sets

| Key | Used by | Purpose |
|---|---|---|
| `name` | prompts, logs | the show's name |
| `years` | `dates.py` | dates outside `[first, last]` are rejected |
| `hosts` | reference | the show's presenters |
| `user_agent` | MusicBrainz, Internet Archive, forum fetches | identifies the client, as those services ask |
| `regions.names` | regions, site | each region code and its display name |
| `regions.default` | `pipeline.py` | the region when nothing else says |
| `regions.hints` | `pipeline.py` | regex per region; the uploader's own wording outranks the model |
| `regions.from_year` | `pipeline.py` | with no other evidence, dates from this year on are this region |
| `ranks.expected` | `build.py` | a full countdown; fewer ranks found marks the broadcast partial |
| `ranks.max` | `fuse.py`, `forum.py` | observations above this are discarded as misreads |
| `search.youtube` | `discover.py` | YouTube search queries |
| `search.internet_archive` | `discover.py` | Internet Archive advanced search query |
| `search.keyword` | `discover.py` | a title or description must match this to become a candidate |
| `musicbrainz.max_year` | `resolve.py` | prefer recordings released by this year |
| `prompts.*` | triage, vision, announcements, forum | the show-specific opening of each model prompt |

## Prompt openings are part of the cache key

Each prompt is the profile's opening followed by generic instructions from the code. Cached model answers are keyed
by stage and clip, and vision batches also by `PROMPT_VERSION`. Change a prompt opening after a batch has run and
the cached answers still came from the old prompt. Either leave the opening alone, or bump `PROMPT_VERSION` in
`vision.py` and `audio.py` so the affected stages re-run.

## Adding a show

1. Copy `profiles/dial-mtv.toml` to `profiles/<slug>.toml` and rewrite every value.
2. Point the run at its own data directory, so the two archives never mix:

   ```bash
   export AIRCHART_PROFILE=<slug>
   ```

   Each profile works in `data/<slug>/`, so its caches, candidates, records and export never mix with another show's.

3. Run `discover`, then `extract --triage-only` with a small `AIRCHART_TOKEN_BUDGET`, and read
   `data/<slug>/triage_summary.json` before spending on media.
4. Check the first chart by hand against the footage before running a batch.

## Assumptions that are not in the profile yet

- **Music.** Entries are resolved against MusicBrainz, so a non-music countdown would leave every entry unresolved.
- **Chyron style.** The text gate looks for bright text with a dark drop shadow in the left half of a lower-third
  crop. It held on MTV US and MTV Europe; a show with a different chyron layout may need the gate retuned or turned
  off. See `docs/findings.md` sections 4 and 12.
- **English.** Whisper is told the audio is English.
