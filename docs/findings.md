# Findings

Measurements taken 2026-12-14 on a 32 core AMD Ryzen AI MAX+ 395 with 125 GiB of RAM and no working CUDA driver, so
all local inference is CPU or the ROCm-backed iGPU through Ollama. Everything below was measured on this machine, not
estimated, unless a line says otherwise.

## 1. yt-dlp needs `yt-dlp-ejs` to download YouTube

Without it, every YouTube extraction printed:

```
WARNING: Signature solving failed: Some (or all) formats may be missing.
WARNING: n challenge solving failed
```

Metadata still resolved, so the failure is easy to miss until a download produces no usable format. `deno` was not
installed; `node` and `bun` were, but the runtime alone was not enough because the challenge solver script was also
missing. Adding `yt-dlp-ejs` as a dependency fixed it with no warnings. A 480p AV1 download of a 180 second window
produced an 11.6 MB file.

## 2. The Nexus router is not deterministic, and reasoning matters

`auto` picks a model per request. Across repeated identical requests it served either `glm-5p3-flash` or
`deepseek-v4p1-flash-1017-ultrafast`. It cannot be pinned: pinned ids and `firerouter/auto` both return 403 on a
Nexus plan.

On a clear chyron reading "Kiss / Rise To It", with reasoning on:

| Setting | Runs correct |
|---|---|
| `reasoning_effort=low`, 4 frame batches | 6 of 6 |
| `reasoning_effort=medium`, 4 frame batches | 6 of 6 |
| `reasoning_effort=low`, single frame | 6 of 6 |

With `reasoning_effort=none`, every run that the router sent to deepseek was wrong or partial, 5 of 5. Examples of the
wrong answers on that same frame: "Mr. Mister / Is It Love", "- / Live To Tell", "- / Rise To It". `glm-5p3-flash`
was correct even with reasoning off.

What it means: never set reasoning off for frame OCR. The initial implementation did exactly that to avoid truncated
JSON, and it produced wrong artist names. `vision.py` now uses `effort="low"`, and `PROMPT_VERSION` was bumped so the
bad cached readings could never be reused.

A genuinely faint chyron (legibility 0.08 to 0.10) is still read inconsistently: one run claimed "Madonna / Express
Yourself", five runs said nothing. That reading enters at confidence 0.1 and lands in the review queue rather than the
chart.

## 3. Local vision models are not good enough for VHS chyrons

Tested through Ollama on the GPU, one frame per call, using the pipeline's own system prompt and schema. Ground truth
was "Kiss / Rise To It", plus three frames that must not produce a reading.

| Model | Clear chyron | Invented text on other frames | Speed |
|---|---|---|---|
| `qwen3.8:27b` | "Aha / Aha To It" | yes, "Tangerine Dream" | 6.9 s/frame |
| `qwen3.5:27b` | "Alis / Rise To It" | no | 11 to 42 s/frame |
| `qwen3.6:35b-a3b` | "Alice / Rise To It" | yes, "Tanger / Headed for a Heartbreak" | 3.9 to 15.8 s/frame |
| `gemma4:e4b` | "Mercury / Hot In The Shade" | crashed on 2 of 4 frames | 13.5 to 14.1 s/frame |
| `gemma4:26b` | runner crash | runner crash | n/a |
| `gemma4-nothink` | runner crash | runner crash | n/a |
| `qwen2.5vl:7b` | same answer for all four frames, `legibility: 2.00` | yes, degenerate | 7.7 s/frame |

Every model that ran gets the artist wrong. Two also invent artists on frames with no text, which would enter the
archive as real entries. The gemma runner crash reproduces on a plain "say ok" request, so it is an Ollama or model
problem, not the schema.

At 4 to 40 seconds per frame, a 553 frame clip would also take 40 minutes to 6 hours of local compute, against about 4
minutes on Fireworks.

What it means: local vision is free but not usable yet. The zero cost path today is the text gate plus a small Fireworks
budget.

## 4. A local text gate cuts about 60 percent of the vision cost

Goal: stop paying to look at frames that cannot contain a chyron. Ground truth came from hand labelling all 553
lower-third frames of the June 1 1990 broadcast: 42 frames carry a song chyron, covering 9 songs.

| Approach | Frames kept | Chyron frames found | Songs found |
|---|---|---|---|
| Tesseract, raw crop | 12.1% | 14 of 42 | 6 of 9 |
| Tesseract, cleaned and upscaled | 5.4% | 15 of 42 | 5 of 9 |
| **Shadowed static text (shipped)** | **30.2%** | **39 of 42** | **9 of 9** |
| Same, stricter threshold | 21.0% | 37 of 42 | 9 of 9 |

Tesseract cannot read text this degraded, so OCR based gating loses whole songs. The shipped method exploits how MTV
drew the chyron: bright glyph pixels with a dark drop shadow, in the left half, holding still for several seconds. A
frame is kept when enough of those pixels also appear in a sample within 6 seconds.

Full-screen frames are never gated. They carry the on-screen "#5 This Week" and "#2 This Week" rank bugs, which the
lower-third crop does not contain at all.

Cost effect on the clip: 655 frames down to 269, about 66 vision calls down to 27.

Caveat: tuned on one 1990 US broadcast, then checked against one MTV Europe clip (see section 12).

## 12. The text gate also holds on MTV Europe graphics

Hand-labelled the 74 lower-third frames of the 1993-04-29 MTV Europe clip. Its chyrons are drawn differently from the
US show: a pink and purple MTV bar across the right of the picture rather than left-aligned drop-shadow text.

| | |
|---|---|
| Lower-third frames | 74 |
| Kept by the gate | 18 |
| Chyron frames | 7, covering 3 songs (Snow "Informer", Guns N' Roses "Deadhorse", Bon Jovi "Bed of Roses") |
| Chyron frames kept | 6 of 7 |
| Songs kept | 3 of 3 |

The one missed chyron frame, at 2:18, repeats "Bed of Roses", which the gate kept at 2:00 and 2:22, so no song was
lost. The false positives are 12 frames of the MTV Europe call-in number overlay ("44 483 461 061"), which costs a
handful of vision calls and cannot produce a chart entry because it carries no artist or song.

What it means: the gate is safe to run on the MTV Europe half of the queue, which is about a third of it.

## 13. Triage survey of the whole queue

`extract --triage-only` over all 53 kept candidates, text only, no video downloaded.

| | |
|---|---|
| Calls | 52 (one candidate was already cached) |
| Tokens | 231,715, about 4,460 per candidate |
| Plan meter | monthly 4.07% to 4.77%, about 0.3 points per 100k tokens, matching the earlier estimate |
| Contains Dial MTV | 32 of 53 |
| Worth media extraction | 25 of 53, 21 of them not yet in the archive |
| Known footage to process | about 155 minutes, plus 3 Internet Archive items of unknown length |

21 of 53 candidates were promos, idents, interviews or single music videos, so running the full pipeline on the whole
queue would have spent roughly 40% of the media budget on clips with no chart. At about 5,000 tokens per minute of
footage, triage first paid for itself several times over.

Two problems surfaced:

- The model sometimes wrote prose around the air date, for example `1992-07-21, stated in the description (...)`.
  That string flowed straight into the record's `air_date`, which would have broken broadcast merging and the site's
  date display. Triage now reduces the value to the date it names with the same parser used for titles, and drops it
  when there is none. Covered by a test that fails when the reduction is removed.
- YouTube returned `429 Too Many Requests` for 5 caption downloads, so those uploads were triaged on title and
  description alone. Four verdicts are consistent with their titles. `yt:__RakRjOx8M`, "Faster Pussycat - Dial MTV
  October 1989", was judged a single video intro and could flip with captions.

## 5. A placeholder act reached the chart

The first end-to-end run produced this entry:

```
#9  not stated | not stated   audio_transcript  0.5
```

Cause: YouTube auto-captions heard "number nine" but no act, and the triage call wrote that out as an entry. Any
placeholder artist or song is now dropped for chyrons, Whisper and captions alike. After the fix the chart had 7 clean
entries and the placeholder disappeared.

The fix was verified without spending anything: re-running with `AIRCHART_TOKEN_BUDGET=0` refused any model call,
which proves the rebuild came entirely from cache.

## 6. Whisper is local and cheap in time, not tokens

`large-v3` weights are 3.09 GB, cached under `~/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3`.

| Measurement | Value |
|---|---|
| 180 s of audio, model load included | 54.2 s |
| Effective speed | about 3.3x realtime |
| 19 minute clip, extrapolated | about 6 minutes of CPU |
| Cost | zero tokens |

Correction: that measurement was wrong. The preflight clip was a music video and produced 0 segments, because voice
activity detection skipped almost all of it. On real VJ speech in a batch run, `large-v3` with default threads ran at
about 0.57x realtime: a 26 minute window took 45.5 minutes, roughly 75% of that batch's wall time. A benchmark on
180 s of VJ audio, taken while a batch competed for CPU, measured 0.55x realtime with 4 threads and 0.91x with 16.

## 7. First full clip, verified against hand labelling

June 1 1990, US, Adam Curry, "rank 9 to 2" upload:

```
#2  Mötley Crüe   - Don't Go Away Mad   audio_transcript  0.49  00:14:00
#3  L.A. Guns     - The Ballad of Jayne hybrid          1.00  00:10:38
#4  MC Hammer     - U Can't Touch This  hybrid          1.00  00:10:06
#5  Kiss          - Rise to It          hybrid          1.00  00:09:21
#6  Whitesnake   - Now You're Gone      hybrid          1.00  00:05:06
#7  Faith No More - Epic                hybrid          1.00  00:04:44
#8  Aerosmith    - What It Takes        hybrid          1.00  00:00:43
partial broadcast, missing ranks 1, 9, 10
```

Every rank the VJ announced is correct and carries a timestamp. Ranks 3 to 8 have both a chyron and a spoken
announcement, so they agree at 1.00. Rank 2 is audio only and sits in the review queue at 0.49, which is the review
queue working as intended.

Two chyrons were read correctly and deliberately left out of the chart:

- Great White, "Babe, I'm Gonna Leave You" at 0:14, no rank on screen. It precedes the rank 8 announcement at 0:43, so
  it is almost certainly rank 9, but the pipeline does not infer rank from position.
- Winger, "Headed For A Heartbreak" at 13:56, no rank on screen, no matching announcement.

What it means: the pipeline prefers a missing rank to a guessed one, and the missing ranks are reported in the
broadcast notes.

## 8. First batch of three clips

Three clips in one `extract` run, chosen to cover a US 1988 partial countdown, a US 1990 clip and an MTV Europe 1993
clip. Total cost 126,677 tokens, including one retry.

| Clip | Length | Frames sent | Entries | Result |
|---|---|---|---|---|
| `yt:vtCjBaWFt88` 1988-08-15 US | 13 min | 158 of 417 | 3 | ranks 8 to 10 only, partial countdown |
| `yt:ie6mTfR633Y` 1990-04-16 US | 6 min | 15 of 130 | 9 | ranks 1 to 9, recap slate read correctly |
| `yt:KbnnKL2_vZo` 1993-04-29 EU | 2.5 min | 28 of 84 | 5 | ranks 1 to 5, MTV Europe graphics |

The 1990 clip confirms the recap slate path: full-screen rank lists at 5:20 were read as ranks 9 and 8 for Janet
Jackson and Danger Danger, which I verified by looking at the frame. The EU clip is the first evidence that the text
gate does not destroy MTV Europe graphics, but its recall is unmeasured because that clip was not hand labelled.

## 9. ffmpeg scene sampling failed on a clip with no hard cut

`yt:ie6mTfR633Y` failed at the frame stage with:

```
[mjpeg] Non full-range YUV is non-standard, set strict_std_compliance to at most unofficial to use it.
Error while opening encoder
```

Cause: no frame in that clip crossed the 0.4 scene threshold, the highest score was 0.338. With no frames selected,
the mjpeg encoder was initialised without a known pixel range and ffmpeg 9 refused it, so the command failed instead
of writing zero files. A clip with no hard cut is a normal input, not an error.

Fix: force `format=yuvj420p` before the encoder in `scene_frames`. Covered by a test that builds a static colour clip
and asserts an empty list; removing the fix makes that test fail.

The failure was recorded in the state database, so the rerun retried only that clip, and triage was served from cache.

## 10. Whisper can attribute a caller's favourite to a chart position

The 1988 clip's chart put Aerosmith "Rag Doll" at both rank 9 and rank 10, with rank 10 at confidence 0.952. The
transcript shows why:

```
[725.3] Right now at number ten is their new one with the specially fabricated bass ...
[739.5] Hi, my name is Kathy Poplar ... my favorite video is Ragdoll by Aerosmith.
```

A caller naming a favourite is not a chart position. The announcements call turned the rank 10 sentence into
Aerosmith "Rag Doll", and the chyron at 12:50 then anchored to it. The actual rank 10 is Cheap Trick "Don't Be Cruel":
its chyron at 12:20 was read correctly, and the auto-captions list it at rank 10, but captions carry no timestamp so
the chyron could not anchor to them, and the higher confidence Aerosmith cluster won.

Two separate gaps, both now fixed:

- The announcement prompt now says a caller's favourite is not a countdown position, and that a rank whose act the VJ
  does not name is skipped. `audio.PROMPT_VERSION` is part of the announcements cache key, so the change took effect
  without clearing the cache by hand.
- A song at two ranks in one broadcast now goes to the review queue as `duplicate_song`.

Rerunning the clip cost 4,288 tokens, one announcements call, since frames, triage and Whisper were cached. The new
prompt returned no announcements at all for this clip, which is correct: the only ranked sentence never names the act.
The chart now reads rank 8 Van Halen, rank 9 Aerosmith "Rag Doll", rank 10 Cheap Trick "Don't Be Cruel", matching the
transcript and the chyrons. All three sit at 0.5 confidence because they rest on auto-captions alone, so they are in
the review queue rather than presented as certain.

## 11. Things that did not work as expected

- `--skip-llm` writes no record, so it warms the cache but produces no chart rows.
- `airchart spend` prints the default 50,000 budget unless `AIRCHART_TOKEN_BUDGET` is set in the same shell as the
  command. Pass it again to see the right remaining figure.
- Test fakes were writing rows into the real `data/spend.sqlite` until `tests/conftest.py` isolated `config.DATA` for
  every test.

## 14. Second batch: seven clips, one region bug, first cross-clip merge

Eight dated clips under an 820,000 token cap. The cap stopped the batch on the last clip, the May 1994 upload, after
the ledger reached 821,395: the guard refused the next call before sending it and overshot by one call, 1,395 tokens.

| | |
|---|---|
| Clips finished | 7 of 8 |
| Calls | 86, 353,957 tokens, 82 of them frame OCR |
| Router | 75 calls to `deepseek-v4p1-flash-1214-ultrafast`, 11 to `glm-5p3-flash` |
| Archive after the batch | 9 broadcasts, 61 entries, up from 4 and 24 |

The deepseek build behind `auto` changed from `1017` to `1214` between the first and second batches, with
no change on our side.

The best result is 1989-08-30 with Adam Curry, a complete top 12 with 9 entries confirmed by both chyron and voice.

The three uploads of 1992-07-21 exposed a region bug. One was titled "Mr. Big - Just Take My Heart (1992) (Dial MTV)"
and described as "MTV Europe - Dial MTV (July 21, 1992)", but triage tagged it US, so it would have become a separate
US broadcast. The uploader's own "MTV Europe" label now outranks the model's region. After the fix, all three uploads
merged into one EU broadcast with five entries; Guns N' Roses at number one is confirmed by chyron and voice, and the
four others rest on the uploader's description, so they stay unconfirmed. The rebuild ran at a token budget of zero.

The 1987-04-24 "vidcheck" clip produced one entry. The vision model read two chyrons correctly, Eddie Money
"Endless Night" and Sammy Hagar "Winner Takes It All", but neither carries a rank and the VJ named none, so by design
neither became an entry.

## 15. Third Dial MTV batch: the rest of the YouTube queue

Eleven clips under a 1,550,000 token cap. It spent 424,106 tokens: 12 announcement calls and 47 frame batches.
The archive went from 9 broadcasts and 61 entries to 20 and 98.

| Clip | Date | Region | Entries |
|---|---|---|---|
| `yt:XLf0uOfcDGw` | 1989-06-26 | US | 10 |
| `yt:rGMPKRa9Je0` | 1990-05 | US | 9 |
| `yt:7C2CJSvPCG0` | 1991 | US | 1 |
| `yt:FHmear8AlgA` | 1991 | EU | 1 |
| `yt:uIviUblVi0Q` | 1991 | EU | 0 |
| `yt:SVMiw6R0n-M` | 1993 | EU | 4 |
| `yt:xXcDAmzyrqs` | 1993 | EU | 2 |
| `yt:ys5smXKV4b0` | 1993 | EU | 2 |
| `yt:DusDrKSP89E` | undated | US | 4 |
| `yt:aYB1k2CFh7s` | undated | US | 1 |
| `yt:pG14OCQlSJI` | 1994 | EU | 3 |

The two long US broadcasts are complete charts with no unconfirmed entries. The short MTV Europe fragments
and the undated clips mostly yield partial charts. Two things to look at later:

- `yt:uIviUblVi0Q` is a broadcast with zero entries. It is a mixed VHS reel where triage found a countdown window
  but neither voice nor titles produced a rank.
- `yt:pG14OCQlSJI`, "Dial MTV May 1994", was the clip triage itself flagged as outside the documented run. It came
  out as 1994 EU with 3 entries, which fits MTV Europe carrying the name past 1993.

Whisper ran on `large-v3-turbo` with 16 threads for this batch. It kept up with the 11 clips in under 15 minutes of
transcription, against roughly 45 minutes per 26 minutes of audio for the default `large-v3` with 4 threads.
## 16. YouTube's bot check on the Top 20 triage

Triage of 121 Top 20 candidates classified 75 and failed 46: 45 YouTube uploads returned "Sign in to confirm you're
not a bot" and one Internet Archive item timed out. A paced retry without cookies recovered only the Internet Archive
item; the YouTube block was on the IP, not the request rate.

The legitimate fix is cookies from a signed-in browser, which is what yt-dlp's own error message recommends. No
client spoofing, and no retry loops: a block should stop the run, not be hammered.

Two API-versus-CLI traps cost time:

- yt-dlp's Python API defaults to the `deno` JavaScript runtime. The CLI read `--js-runtimes node` from
  `~/.config/yt-dlp/config`, so it worked while the API got only storyboard formats. airchart now passes
  `js_runtimes: node` when node is installed.
- yt-dlp chooses a keyring from the desktop environment, which on this Hyprland box fell back to the basic keyring,
  and the explicit path crashed on a stale deleted keyring item. Exporting cookies once with `secret-tool` plus
  yt-dlp's own decryptor avoided both; airchart then just reads a `cookies.txt` file.

With cookies and the node runtime, one previously blocked upload triaged cleanly (1984-03-09, full countdown).

## 17. Top 20 batch 1: the profile generalises

Three dated Top 20 clips, 54 minutes of footage, 295,919 tokens. Each came back with a full twenty-entry chart.

| Broadcast | Entries | Confirmed by voice and title |
|---|---|---|
| 1984-03-09, Mark Goodman | 20 | 14 |
| 1986, Mark Goodman | 20 | 16 |
| 1995-03-18, Daisy Fuentes | 20 | 0 |

Two findings:

- The 1995 show has no song-title lower-third. The only on-screen text on the kept frames was host and guest name
  cards. Late Top 20 charts will be voice-only, so the text gate spends a few vision calls on name cards and finds
  little else.
- The duplicate-song guard added after the Dial MTV 1988 caller bug fired on its own: Dionne Farris "I Know" appeared
  at both 16 and 17 in the 1995 chart and went to the review queue.

## 18. Top 20 batch 2 and dual-airing uploads

Thirteen dated Top 20 clips, 91 minutes of footage, 517,232 tokens. One was skipped by triage as a partial countdown,
leaving 12. The archive now holds 14 broadcasts and 196 entries.

Five more complete twenty-entry charts (1994, 1996-09-14, 1996-10-19, 1997-04-19, 1997-11-22). The two 1990-04-21
uploads merged into one 13-entry broadcast, and the 1987-01-10 vidcheck gave 10 entries.

Two findings:

- Late-90s Top 20 charts are mostly unconfirmed. With no song-title chyron, 18 or 19 of each 20 entries rest on voice
  alone at confidence 0.5 and land in the review queue. That is the show, not the pipeline: it has no on-screen
  titles to corroborate.
- Some uploads list a US air date in the title and an MTV Europe repeat in the description. The uploader region hint
  matched the description and tagged two US broadcasts as EU. The Top 20 profile now applies region hints to the
  title only (`hints_scope = "title"`), where "(US)" appears. Rebuilding from cache at zero budget fixed both.

## 19. Top 20 batch 3, audio-first test, cleanup

The remaining short Top 20 YouTube clips (22 selected) added twelve broadcasts: four more complete twenty-entry charts
(1990-02-24, 1991-09, 1996-09-07, 1996-12-07) plus 1996-10-19 and others. One clip failed in scene sampling because
ffmpeg wrote one more frame than showinfo timestamps; `zip(strict=True)` raised. It now pairs from the start and
ignores the tail, and the retried clip gave 19 entries.

- **Empty broadcasts** (clips that yield no entries, such as "Channel Surfing on December 31st, 1990") are no longer
  exported. Dial MTV goes from 20 to 19 broadcasts and Top 20 from 28 to 27; the records stay.
- **Audio-first test** on `yt:h1U7q9WUltg` (46 minutes, no window): audio-only download 43 MB, local transcript,
  one window call (27,841 tokens) found 192-2787 s, then only that video window was fetched. 349 of 1389 frames went
  to vision and the chart had 13 entries. The window covered most of the clip because it is a partial countdown with
  commercials, so the savings on multi-hour recordings should be much larger.
- **Cleanup:** a finished clip's media directory and its download/frames cache entries are deleted after its record is
  written (`AIRCHART_KEEP_MEDIA=1` keeps them). Cleaning existing clips freed 3.2 GB.

## 20. Long and Internet Archive queues with audio-first

The remaining Dial MTV and Top 20 queues ran with `AIRCHART_AUDIO_FIRST=1` under a 10M token cap. The Top 20 batch
stopped at 10,003,933 tokens on its last clip and was finished with a small bump. Dial MTV added two 1991 IA
broadcasts (21 broadcasts, 106 entries); Top 20 went from 33 to 44 broadcasts and from 417 to 506 entries.

Audio-first found windows for most items, but three long YouTube recordings had no countdown detectable in the
transcript (`yt:N5FCUS7H84s` 82 min, `yt:hTriOc8cfq4` 214 min, `yt:l4WZ1G1Knwg` 315 min); they were processed whole,
which is where most of the token spend went (2,789 of 9,527 frames sent for the 315-minute one) and yielded 11, 3 and
3 entries. `yt:xHrNK_unr8I` is a mixed "Prime Time" tape whose only countdown line is "Number 11" at the very end; the
2-second window it found is correct for that tape.

Two Internet Archive items could not be processed: `ia:vts-01-1_20201109_2102` (Dial MTV) and
`ia:vts-01-1_20201111_2159` (Top 20) are DVD-folder uploads of many `VTS_01_*.mp4` files; yt-dlp picks the 1-second
`VIDEO_TS.mp4` intro, which has no audio stream. They need part-level handling. One IA download also timed out once and
succeeded on retry.

## 21. Queues finished

Both queues are done: every clip worth extracting has a record, or was skipped by triage as not holding a countdown.

| Show | Broadcasts | Entries |
|---|---|---|
| Dial MTV | 22 | 116 |
| MTV Top 20 Video Countdown | 45 | 526 |

The two DVD-folder Internet Archive items were processed by concatenating their `VTS_01_N.mp4` parts first:
`ia:vts-01-1_20201111_2159` (Top 20, 12-19-1986, 52 min) gave a full 20-entry chart, and
`ia:vts-01-1_20201109_2102` (Dial MTV, 1986-04-18, 2.5 h) gave 10 entries. The Top 20 1996-10-19 item that had
timed out downloaded on retry.

Total ledger for both archives: 10,910,306 tokens across 2,188 calls.
