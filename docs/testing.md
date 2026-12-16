# Testing

## Unit tests

```bash
uv run pytest -q
```

64 tests, about two seconds. No network and no model calls, so they are safe to run on a metered key.

Covered:

- date parsing, candidate classification
- state caching, failure recording, resume
- broadcast merging, undated clips staying separate
- fusion voting, hybrid detection, unnumbered chyrons taking a spoken rank
- placeholder rejection for chyrons, Whisper and captions
- MusicBrainz matching and OCR cleanup
- export writing all four formats
- the Fireworks client: schema on the wire, image data URLs, truncation retry, refusal surfacing, key fallback,
  missing key, unknown provider, Anthropic dispatch
- the token budget: recording, refusal before sending, retry refusal, ledger persistence, batch stopping
- `.env` parsing, precedence and junk lines
- the text gate, using ffmpeg generated frames

The ffmpeg dependent tests skip cleanly when ffmpeg is missing.

`tests/conftest.py` points `config.DATA` at a temporary directory for every test, so no test can write to the real
`data/spend.sqlite` or a profile's `data/<profile>/state.sqlite`.

## Checking that a test actually guards something

For each new guard, break the guard and confirm a test fails:

```bash
sed -i 's/MIN_STATIC_PX = 10/MIN_STATIC_PX = 0/' src/airchart/textgate.py
uv run pytest -q tests/test_textgate.py     # must fail
git checkout src/airchart/textgate.py
```

This was done for the text gate thresholds, the neighbour window, the full-frame pass-through and the placeholder
filter. A guard whose test still passes when the guard is removed is not tested.

## Local smoke test, no model calls

```bash
mkdir -p /tmp/airchart-smoke && cd /tmp/airchart-smoke
export AIRCHART_HOME=/tmp/airchart-smoke
uv --project ~/code/airchart run airchart status     # exits silently, creates the state DB
uv --project ~/code/airchart run airchart add "https://www.youtube.com/watch?v=..."
uv --project ~/code/airchart run airchart export     # writes data/dial-mtv/out with zero rows
```

This exercises argument parsing, the state database and the whole export path without spending anything.

## Proving a rerun is cache-served

Set the token budget to zero. Any attempt to call the model is refused before it is sent, so a run that completes did
so entirely from cache:

```bash
AIRCHART_TOKEN_BUDGET=0 uv run airchart run "<url>"
uv run airchart spend        # used must be unchanged
```

This is how the placeholder fix was applied to an existing record without paying for a second run.

## Checking spend

```bash
AIRCHART_TOKEN_BUDGET=470000 uv run airchart spend
```

The ledger is cumulative across runs. To measure one batch, note `used` before and after.

## What is not covered

- `discover.py`, `forum.py`, `triage.py`, `vision.py` and `audio.py` have no unit tests. They are network or model
  bound, and a fixture for `forum.py` would be the highest value addition.
- There is no CI configuration.
- The text gate is hand-labelled on one 1990 US broadcast and one 1993 MTV Europe clip, not on the whole queue.
- The Nexus plan meter is read from a cached file, not from a test.
