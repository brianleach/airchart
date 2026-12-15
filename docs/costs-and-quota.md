# Costs, keys and the token budget

airchart calls a model for three steps and runs everything else locally. Which provider and plan you use is up to
you. This document covers what each step costs in tokens, how keys are found, and the budget guard that stops a batch
from spending more than you allow.

airchart was built in part to evaluate Fireworks Nexus, which is why Fireworks is the default provider and why the
last section documents how a Nexus plan meters usage. None of that is required to run it.

## What costs tokens

Only three calls per clip use a model:

| Call | Count per 19 minute clip |
|---|---|
| Triage | 1 (or 1 per candidate with `--triage-only`, about 4,700 tokens) |
| Frame OCR | 1 per 10 frames sent, about 27 after the text gate |
| Rank extraction | 1 |

Download, Whisper transcription, frame sampling and the text gate run locally. MusicBrainz lookups are free and rate
limited to one request every 1.1 seconds.

## Providers and keys

Set `AIRCHART_PROVIDER` to choose. Both use the same prompts, schemas and budget guard.

**Fireworks** (`fireworks`, the default). The key is read in this order:

1. `FIREWORKS_API_KEY`, exported in the shell.
2. `FIREWORKS_API_KEY` from a `.env` at the project root, or at `AIRCHART_HOME` if that points elsewhere.
3. The key `nexus opencode on` writes into `~/.config/opencode/opencode.json`, for Nexus plan users.

An exported variable always wins over `.env`. `.env` is gitignored. The default model is `auto`, which lets Fireworks
route each call; set `AIRCHART_TEXT_MODEL` and `AIRCHART_VISION_MODEL` to pin specific models.

**Anthropic** (`anthropic`). Set `ANTHROPIC_API_KEY`. The defaults are `claude-sonnet-5-5` for text and
`claude-haiku-5-5` for frame OCR, and both can be overridden the same way. This path is covered by unit tests against
a fake client; the measurements in this repo were all taken on Fireworks.

## The token budget guard

Every model call is checked against a hard token cap before it is sent, whichever provider you use.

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

The ledger is cumulative. A cap of 470,000 after 118,900 already spent leaves 351,100 for the batch.

A budget of `0` refuses every call, which is a useful way to prove a rerun is fully cache-served:

```bash
AIRCHART_TOKEN_BUDGET=0 uv run airchart run "<url>"
```

## Measured cost

Measured on Fireworks `auto`. Token counts depend on the model, so treat these as a guide for other providers.

June 1 1990, US, 19 minutes, after the text gate sent 269 of 655 frames:

| Call type | Calls | Prompt tokens | Completion tokens |
|---|---|---|---|
| Frame OCR | 27 | 79,903 | 29,218 |
| Rank extraction | 1 | 3,532 | 6,247 |
| **Total** | **28** | **83,435** | **35,465** |

Total 118,900 tokens. Without the text gate the same clip would have sent every sampled frame, about 66 vision calls.

Planning numbers:

- About 5,000 to 6,600 tokens per minute of source video, including triage and rank extraction. The higher figure
  came from a batch of seven clips, 53 minutes of footage, so budget on it.
- A 19 minute broadcast: about 119k tokens.
- 14 fully dated broadcasts: about 1.7M tokens.
- All 53 kept candidates, about 18 hours of footage: about 5 to 6M tokens. Triage first: in practice only 25 of the
  53 held a countdown worth extracting.

## Fireworks Nexus plans

This section records how a Nexus plan behaved while this project was being built. It only matters if you run on one.

**Model access.** A Nexus plan reaches the Nexus router only, so `auto` is the only workable model id there:

- A pinned id such as `accounts/fireworks/models/glm-5p3-flash` returns `403 FORBIDDEN: not included`.
- `firerouter/auto` also returns 403.
- `auto` picks per request, and the served model is recorded in the spend ledger.

**Keys.** Nexus mints keys that expire after about a week. When a run starts failing with 401, rerun
`nexus opencode on` to mint a fresh one, or set `FIREWORKS_API_KEY` to a key that does not rotate.

**Metering.** The plan reports two windows, monthly and a 5 hour session, each as a percentage of its cap. Overage is
a separate flag:

- `overageStatus: OVERAGE_STATUS_ACTIVE` means overage is permitted once a cap is reached.
- `suspendState: CREDIT_DEPLETED` with `ownsWallet: true` means the account's own wallet holds no credits.

The Nexus CLI source (`lib/fireworks/credit-standing.mjs`) only treats credits as being drawn once a meter reaches
100%:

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

So the depleted wallet only matters after a meter reaches 100%. Below that, calls are served by the plan. At the cap
the CLI reports "credits used up" and points at `https://nexus.fireworks.ai/settings/billing`; with an empty wallet,
expect calls to stop rather than bill.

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

**Measured meter movement.** A batch of three clips cost 126,677 tokens and moved the monthly meter by 0.406 points,
roughly 0.32 points per 100k tokens, which implies a monthly cap near 30 million tokens on the plan used here. A later
triage survey of 231,715 tokens moved it about 0.7 points, consistent with that rate. The meter is coarse, so treat
point figures as approximate and token figures as measured. At that rate, the 19 minute broadcast above is about 0.4
monthly points and the whole 18 hour queue roughly 17 to 20.
