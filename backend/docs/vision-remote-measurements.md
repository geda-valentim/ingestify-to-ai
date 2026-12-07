# Vision on Modal: local Florence-2 measurements (F0)

Measured on 2026-12-06 to ground the defaults of the remote vision engine
(`/images/describe` and `/images/ocr` on the `ingestify-vision` Modal app).
No product code changed. Faces are out of scope: they stay local.

## How it was measured

- Host GPU: **NVIDIA GeForce RTX 5060 Ti, 16 GB** (Blackwell), shared at the
  time with production work (about 12 GB in use, 23-28 % utilisation: a
  `llama-server`, Whisper workers and the live worker-vision process). The numbers
  include that contention.
- Inside the running `worker-vision` container (`docker exec`), in a separate Python
  process, with the production code path:
  `workers.vision.factory._build_describer("florence2", get_settings())`, then
  `load()`, `describe()`, `ocr()`. Production settings applied:
  `florence-community/Florence-2-base-ft@0b03b6f1`, dtype `float16` (from `auto`),
  caption task `<MORE_DETAILED_CAPTION>`, `num_beams=3`, `max_new_tokens=1024`,
  torch `2.13.0+cu129`.
- Images generated with PIL inside the container: 4 synthetic scenes (1024x768,
  shapes on a gradient) and 4 text images (1240x877, 3 to 6 lines of 40 px text).
  One extra stress image: a dense A4 page at 200 dpi (1654x2339, 60 lines of 22 px
  text). No API call, no DB or Redis write. Total GPU time under 2 minutes.
- Times are wall clock with `torch.cuda.synchronize()` around each call, so they
  include image decode and pre/post-processing (what a Modal call would bill).
- Two full runs; the tables show run 2, run 1 agreed within 10 %.

## Results (local GPU)

| What | Time |
|---|---|
| `import torch` + vision modules | 2.4 s |
| Model load (`load()`: processor + weights to GPU; files already in page cache) | 8.0 s |
| First inference after load (CUDA kernel warm-up) | 3.4 s (run 1: 4.2 s) |
| **describe, warm**, 8 images | min 0.47, median 0.73, max 0.86 s |
| **ocr, warm**, 8 images | min 0.17, median 0.46, max 1.13 s |
| describe, dense A4 page | 0.62 s (1.15 s first) |
| **ocr, dense A4 page** (hits `max_new_tokens`: 40 of 60 lines, 3156 chars) | 7.3 - 8.6 s |

| VRAM (torch allocator) | MiB |
|---|---|
| Allocated after load | 452 |
| Peak allocated during inference (also on the dense page) | 651 |
| Peak reserved | 686 |

Per-process VRAM is therefore about 0.7 GB plus the CUDA context (0.3-0.5 GB):
about 1.1-1.2 GB. The 1.8 GB footprint in `shared/engines/features.py` is a safe
value; the 3.8 GB that `shared/engine_control/catalog.py` reserves for this model
is the known `endswith("base")` bug (the id ends with `-ft`), fixed in F1.

Observations:

- OCR time grows with the amount of text (about 5 ms per output character on this
  GPU, region tokens included). A page full of text is capped by
  `max_new_tokens=1024`, so the worst case of one OCR call is bounded: about 9 s
  locally.
- Describe time is almost flat (0.5-0.9 s): beam search with a caption length that
  does not depend much on the image.
- OCR on images without text returns short garbage (`"0.0.1.0"`, `"O"`). That is
  model behaviour, not a regression; it is the same locally and remotely.

## What production already shows about Modal (read-only SELECT)

From `engine_usage` (Whisper on L4, `modal_1..4`), 740 succeeded attempts:

| spawn -> exec start | p50 | p80 | p95 | p99 | max |
|---|---|---|---|---|---|
| all attempts | 2.7 s | 7.6 s | 14.9 s | 35.4 s | 74.5 s |
| on a cold container (290) | 7.5 s | 10.6 s | 28.2 s | - | 74.5 s |

The cold start the container reports (`@enter` model load) is p50 1.9 s,
p95 2.7 s; the provider boot is invisible to it, as `pricing.cold_start_floor`
already says. All four Modal engines run with the defaults
(`cold_start_seconds` 30, `default_speed` 10, `scaledown_window` 60, margin 0.2).

## Estimating T4 from this GPU

T4 (Turing, 2018: 320 GB/s, about 65 TFLOPS fp16 tensor, clocks down under load)
against the RTX 5060 Ti (448 GB/s, newer kernels). Florence-2-base decoding is
small-batch autoregressive work, bound by memory bandwidth and kernel launches,
not by FLOPS. Factor used: **x2.5 for p95** (x2 typical). T4 has no bfloat16:
`VISION_TORCH_DTYPE=auto` must resolve to float16 there (it already does on this
host), never bfloat16.

| per image on T4 (estimate) | typical | p95 |
|---|---|---|
| describe | 1.5 s | 2.2 s |
| ocr, ordinary image (a few lines) | 1.2 s | 2.8 s |
| ocr, full page (token cap) | 17 s | 22 s |
| model load + first inference in `@enter` | - | 15-20 s |

## Proposed config for the vision engine binding

Pricing today is per media second (`hold_usd` needs `media_seconds`); vision needs
a per-image unit. Proposed values:

| Key | Value | Why |
|---|---|---|
| `gpu_type` | `T4` | decision 2; 16 GB is far more than 1.2 GB |
| cpu / memory | 2 cores / 4 GiB | image decode + one process; the audio memory formula (`4 + E x (0.5 + 0.45 x max_h)`) does not apply |
| `cold_start_seconds` | **45** | cold spawn->exec p95 28 s (L4, Whisper image) + load and warm-up about 15 s on T4 |
| per-image seconds p95 (new, e.g. `image_seconds_p95`) | **4** | covers describe and ordinary OCR p95 on T4 with margin |
| per-image worst case (for the function timeout) | **30** | dense OCR at the token cap, about 22 s on T4 |
| function `timeout` | `30 x max_images_per_call + 300` | same slack as `pricing.TIMEOUT_SLACK_SECONDS` |
| `scaledown_window` | **60** (keep the default) | see the cost note below |
| `margin` | 0.2 (default) | |
| remote attempt deadline (`max_wait_seconds`) | **15 + 45 + n x 4**, at least 64 s for one image | same shape as `hold_usd` with E = 1 |
| synchronous API wait | keep **60 s** | a cold remote attempt is p95 about 45-50 s; past 60 s the client polls (`wait=false`, decision 6) |

Rate on T4 with 2 cores and 4 GiB, at the `gpus.py` prices (`PRICES_AS_OF`
2026-10-04, not verified): 0.000164 + 2 x 0.0000131 + 4 x 0.00000222 =
**US$ 0.000199/s (US$ 0.72/h)**.

- Hold for one image, cold: (4 + 15 + 45) x 0.000199 x 1.2 = **US$ 0.0153**.
- Hold for 10 images in one call: US$ 0.0239.
- Actual for one warm image (about 5 s billed): about US$ 0.001.
- Idle tail after a burst (`scaledown_window` 60 s): about US$ 0.012, ten times
  the image itself. A shorter window (for example 20 s) cuts that, at the cost of
  more cold starts. Keep 60 s until the ledger shows the burst pattern.

## Things that change the plan

1. **The overflow threshold of 15 items is low for this workload.** Locally a warm
   item takes 0.5-1 s, so 15 queued items drain in about 10-15 s, faster than one
   cold Modal attempt (p95 about 45 s). Overflow at 15 items would pay for
   containers that finish after the local queue is already empty. Overflow helps
   only when the local backlog is longer than about one cold start: about 50-60
   ordinary images, or about 5 dense OCR pages. Suggestion: keep the setting
   configurable as decided, but default it to about 50 items, or express it as
   estimated local seconds (queued items x 1 s, dense OCR counted higher) with a
   default of 45 s.
2. Local model load is about 8 s, plus 3-4 s for the first inference. The Modal
   `@enter` must run one warm-up inference, otherwise the first image of every cold
   container pays those 3-4 s inside the billed and deadline-bound call.
3. Per-process VRAM is about 1.2 GB, not 1.8 GB and not 3.8 GB. F1 fixes the 3.8 GB.
