# Costs, quota and keys

Most people running this are on a Fireworks Nexus plan, not paying per-token API billing. This document explains
which calls cost anything, how the Nexus plan meters them, and how to keep a batch from surprising you.

## What costs tokens

Only three calls per clip are paid:

| Call | Count per 19 minute clip |
|---|---|
| Triage | 1 (or 1 per candidate with `--triage-only`, about 4,700 tokens) |
| Frame OCR | 1 per 10 frames sent, about 27 after the text gate |
| Rank extraction | 1 |

Download, Whisper transcription, frame sampling and the text gate are local and free. MusicBrainz lookups are free
and rate limited to one request every 1.1 seconds.

## Keys

The key is read in this order:

1. `FIREWORKS_API_KEY`, exported in the shell.
2. `FIREWORKS_API_KEY` from a `.env` at the project root, or at `AIRCHART_HOME` if that points elsewhere.
3. The key `nexus opencode on` writes into `~/.config/opencode/opencode.json`.

An exported variable always wins over `.env`. `.env` is gitignored.

Nexus mints keys that expire after about a week. When a run starts failing with 401, rerun `nexus opencode on` to mint
a fresh one, or replace the `.env` value. A key from a Fireworks account does not rotate and is the right choice for a
long unattended batch.

To use Anthropic instead, set `AIRCHART_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`.

## Which model

Nexus plans reach the Nexus router only. `auto` is the only workable model id:

- A pinned id such as `accounts/fireworks/models/glm-5p3-flash` returns `403 FORBIDDEN: not included`.
- `firerouter/auto` also returns 403 on a Nexus plan.
- `auto` picks per request, and the served model is recorded in the spend ledger.

## How the Nexus plan meters usage

The plan reports two windows, monthly and a 5 hour session, each as a percentage of its cap. Overage is a separate
flag:

- `overageStatus: OVERAGE_STATUS_ACTIVE` means overage is permitted once a cap is reached.
- `suspendState: CREDIT_DEPLETED` with `ownsWallet: true` means the account's own wallet holds no credits.

The important part, from the Nexus CLI source (`lib/fireworks/credit-standing.mjs`):

```js
export function isPlanLimitReached(usedPercent) {
  return typeof usedPercent === "number" && ... usedPercent >= 100;
}
export function resolveActiveCreditIndicator(snapshot) {
  const limit = reachedPlanLimit(snapshot);
  if (!limit) return null;   // under cap: no credit indicator, nothing is being drawn
  ...
}
```

So the depleted wallet only matters after a meter reaches 100%. While the meters are below 100%, calls are served by
the plan and nothing is billed per token. When a cap is reached, the CLI reports "credits used up" and points at
`https://nexus.fireworks.ai/settings/billing`. With an empty wallet that means calls stop rather than silently
billing, which is the failure mode to expect at the cap.

Check the meters with `nexus status`, or read the cached snapshot:

```bash
cat ~/.nexus/statusline-refresh/credit-standing-*.json
```

```json
{"monthlyUsedPercent": 2.312, "sessionUsedPercent": 9.312,
 "overageStatus": "OVERAGE_STATUS_ACTIVE", "suspendState": "CREDIT_DEPLETED", "ownsWallet": true}
```

`monthlyUsedPercent: 2.312` means 2.3 percent of the monthly cap, not 231 percent. The snapshot refreshes on a 60
second timer from the OpenCode status line, or when `nexus status` runs.

## Measured cost of one clip

June 1 1990, US, 19 minutes, after the text gate sent 269 of 655 frames:

| Call type | Calls | Prompt tokens | Completion tokens |
|---|---|---|---|
| Frame OCR | 27 | 79,903 | 29,218 |
| Rank extraction | 1 | 3,532 | 6,247 |
| **Total** | **28** | **83,435** | **35,465** |

Total 118,900 tokens.

A cleaner measurement came from a later batch of three shorter clips, 13, 6 and 2.5 minutes. It cost 126,677 tokens
including one retry of a clip that failed at the frame stage, and moved the monthly meter by 0.406 points and the 5
hour session meter by 2.03 points. That is roughly 0.32 monthly points per 100k tokens, which implies a monthly cap
near 30 million tokens. An earlier single-clip reading of 1.6 points was confounded by probe calls made in the same
window, so use this figure.

Without the text gate those clips would have sent every sampled frame, roughly 2.5 times the vision calls.

Planning numbers, measured on about 22 minutes of footage:

- About 5,000 tokens per minute of source video, including triage and rank extraction. The second batch
  measured about 6,600 per minute on 53 minutes of footage, so budget on the higher figure.
- A 19 minute broadcast: about 119k tokens, roughly 0.4 monthly points.
- 14 fully dated broadcasts: about 1.7M tokens, roughly 5 monthly points.
- All 53 kept candidates, about 18 hours of footage: about 5 to 6M tokens, roughly 17 to 20 monthly points.

The meter is coarse and rounds, so treat the point figures as approximate and the token figures as measured.

## The token budget guard

Every paid call is checked against a hard token cap before it is sent.

- `AIRCHART_TOKEN_BUDGET` defaults to 50,000 tokens, counted across all runs, not per run.
- Usage is written to `data/spend.sqlite`, which persists across restarts.
- `airchart spend` prints tokens used, remaining, and a breakdown by call type.
- A refusal stops the whole batch instead of logging a failure for every remaining clip.
- A cut-off reply that is retried is recorded too, because it is billed in full.

The most a batch can overshoot is one call. Calls run 1k to 4k tokens, but a single call may use up to 16k, or 32k on
the one retry after a truncated reply.

Set the cap per batch, sized to the clips you intend to run:

```bash
AIRCHART_TOKEN_BUDGET=470000 uv run airchart extract --ids yt:aaa yt:bbb yt:ccc
AIRCHART_TOKEN_BUDGET=470000 uv run airchart spend
```

Remember that the ledger is cumulative. A cap of 470,000 after 118,900 already spent leaves 351,100 for the batch.

A budget of `0` refuses every call, which is a useful way to prove a rerun is fully cache-served:

```bash
AIRCHART_TOKEN_BUDGET=0 uv run airchart run "<url>"
```
