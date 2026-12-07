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
| **ocr, dense A4 page** (40 of 60 lines returned, 3156 chars) | 7.3 - 8.6 s |

The 8 small images are too few for a percentile: "max" is the maximum of 8.
Production task durations below are the better distribution.

| VRAM (torch allocator) | MiB |
|---|---|
| Allocated after load | 452 |
| Peak allocated during inference (also on the dense page) | 651 |
| Peak reserved | 686 |

`nvidia-smi --query-compute-apps` shows the live worker-vision process (model
loaded, serving production) at **1206 MiB**: the 0.65 GB of the allocator plus
the CUDA context. The 1.8 GB footprint in `shared/engines/features.py` is a safe
value; the 3.8 GB that `shared/engine_control/catalog.py` reserves for this model
is the known `endswith("base")` bug (the id ends with `-ft`), fixed in F1.

Observations:

- OCR time grows with the amount of text (2.5-5 ms per output character on this
  GPU, region tokens included; each line also emits 8 location tokens). The dense
  page returned only 40 of its 60 lines, which is consistent with the output
  stopping at `max_new_tokens=1024` (inferred, the token count was not read). If
  so, the worst case of one OCR call is bounded at about 9 s locally; the
  production maximum below (9.5 s) agrees.
- Describe time is almost flat (0.5-0.9 s): beam search with a caption length that
  does not depend much on the image.
- OCR on images without text returns short garbage (`"0.0.1.0"`, `"O"`). That is
  model behaviour, not a regression; it is the same locally and remotely.

## Production task durations (worker-vision logs, read only)

Celery "succeeded in" times of worker-vision over its current lifetime (about 5 h,
about 30 000 tasks). They include download, decode and Celery overhead, on real
user images:

| task | n | p50 | p80 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| describe_image_task | 15 145 | 0.34 s | 0.44 s | 0.56 s | 0.68 s | 12.2 s |
| ocr_image_task | 15 114 | 0.38 s | 0.78 s | 1.94 s | 4.55 s | 9.5 s |

Real describe calls are faster than the synthetic bench (likely shorter caption
tasks or smaller images per request); real OCR has the long tail the dense page
predicts.

## What production already shows about Modal (read-only SELECT)

From `engine_usage` (Whisper on L4, `modal_1..4`), 740 succeeded attempts:

| spawn -> exec start | p50 | p80 | p95 | p99 | max |
|---|---|---|---|---|---|
| all attempts | 2.7 s | 7.6 s | 14.9 s | 35.4 s | 74.5 s |
| on a cold container (290) | 7.5 s | 10.6 s | 28.2 s | - | 74.5 s |

From the reservation (`created_at`) on, the dispatcher adds little:
`created_at -> spawned_at` p50 1.9 s, p95 2.7 s (max 44.8 s), and
`created_at -> exec start` on a cold container is p50 9.3 s, p80 12.7 s,
**p95 32.3 s**, p99 73.9 s. Time spent in the backlog before the reservation is not
in these numbers.

The cold start the container reports (`@enter` model load) is p50 1.9 s,
p95 2.7 s; the provider boot is invisible to it, as `pricing.cold_start_floor`
already says. All four Modal engines run with the defaults
(`cold_start_seconds` 30, `default_speed` 10, `scaledown_window` 60, margin 0.2).

## Estimating T4 from this GPU

**Assumption, not measured:** T4 (Turing, 2018) is about x2 slower than this
Blackwell card for Florence-2-base decoding, which is small-batch autoregressive
work bound by memory bandwidth and kernel launches more than by FLOPS. Factor used:
**x2.5 for the slow end** (x2 typical). The first Modal benchmark or the first
ledger rows must replace it. The hardware reasoning is from general knowledge,
not checked in this session. Turing has no native bfloat16: check that
`VISION_TORCH_DTYPE=auto` resolves to float16 on the T4 image (it does on this
host).

| per image on T4 (estimate = local x factor) | typical (x2) | slow end (x2.5) |
|---|---|---|
| describe (bench max 0.86 s, production p95 0.56 s) | 1.5 s | 2.2 s |
| ocr, ordinary image (bench max 1.13 s, production p95 1.94 s) | 1.2 s | 4.9 s |
| ocr, full page (token cap, about 9 s locally) | 17 s | 22 s |
| model load + first inference in `@enter` | - | 15-20 s |

## Proposed config for the vision engine binding

Pricing today is per media second (`hold_usd` needs `media_seconds`); vision needs
a per-image unit. Proposed values:

| Key | Value | Why |
|---|---|---|
| `gpu_type` | `T4` | decision 2; 16 GB is far more than 1.2 GB |
| cpu / memory | 2 cores / 4 GiB | image decode + one process. **Not possible today:** `pricing.memory_gib()` applies the audio formula `4 + E x (0.5 + 0.45 x max_h)` = 6.3 GiB at the default `max_media_seconds` and raises below it. A later slice needs a vision branch there, or prices at 6.3 GiB (the rate moves by under 3 %) |
| `cold_start_seconds` | **45** | cold `created_at -> exec start` p95 32 s (L4, Whisper image) + model load and warm-up inference about 15 s on T4 (estimate) |
| per-image seconds, slow end (new key, e.g. `image_seconds_p95`) | **4** | covers describe and ordinary OCR on T4 at x2.5 |
| per-image worst case (for the function timeout) | **30** | dense OCR at the token cap, about 22 s on T4 |
| function `timeout` | `30 x max_images_per_call + 300` | same slack as `pricing.TIMEOUT_SLACK_SECONDS` |
| `scaledown_window` | **60** (keep the default) | see the cost note below |
| `margin` | 0.2 (default) | |
| remote attempt deadline | **77 s for one image**: `(n x 4 + 15 + 45) x 1.2` | with E = 1 the deadline is `reserved / rate`, and the reservation includes the margin |
| synchronous API wait | keep **60 s** | see the warning below; past it the client polls (`wait=false`, decision 6) |

`max_wait_seconds` is not a key in the code today; this document reads it as the
remote attempt deadline above (77 s for one image).

**Warning: the remote deadline (77 s) is longer than the synchronous wait
(60 s).** A cold remote attempt on the default synchronous path can make the API
return 504 while the attempt still runs and bills; at the ledger's cold p95 (32 s
to exec start, plus about 15 s of load and 2-5 s of work) most cold attempts fit
in 60 s, but the p99 (74 s to exec start) does not. Either the synchronous path
does not place on remote (only `wait=false` and the backlog overflow do), or the
504 path must leave the job pollable and keep its result.

Rate on T4 with 2 cores and 4 GiB, at the `gpus.py` prices (`PRICES_AS_OF`
2026-10-04, not verified): 0.000164 + 2 x 0.0000131 + 4 x 0.00000222 =
**US$ 0.000199/s (US$ 0.72/h)**. At 6.3 GiB: US$ 0.000204/s.

- Hold for one image, cold: (4 + 15 + 45) x 0.000199 x 1.2 = **US$ 0.0153**.
- Hold for 10 images in one call: (40 + 15 + 45) x 0.000199 x 1.2 = US$ 0.0239.
- Actual for one warm image (about 5 s billed): about US$ 0.001.
- Idle tail after a burst (`scaledown_window` 60 s): about US$ 0.012, ten times
  the image itself. A shorter window (for example 20 s) cuts that, at the cost of
  more cold starts. Keep 60 s until the ledger shows the burst pattern.

## Recommendations for the owner

These do not change the accepted plan; they are for the owner to decide.

1. **The overflow threshold of 15 items is low for this workload.** In production
   a vision task takes p50 0.3-0.4 s and p95 0.6-1.9 s, so 15 queued items drain
   in about 6-15 s, faster than one cold Modal attempt (p95 about 45-50 s from
   reservation to result). Overflow at 15 items would pay for containers that
   finish after the local queue is already empty. Overflow helps only when the
   local backlog is longer than about one cold start: roughly 60-100 ordinary
   items, or about 5 dense OCR pages. Suggestion: keep the setting configurable as
   decided, but default it to about 60 items, or express it as estimated local
   seconds with a default of 45 s.
2. Local model load is about 8 s, plus 3-4 s for the first inference. The Modal
   `@enter` should run one warm-up inference, otherwise the first image of every
   cold container pays those 3-4 s inside the billed and deadline-bound call.
3. Per-process VRAM is 1.2 GB (measured on the live process), not 1.8 GB and not
   3.8 GB. F1 fixes the 3.8 GB.
4. See the warning above: the remote deadline for one image (77 s) is longer than
   the 60 s synchronous wait.

## F1: where these defaults now live in the code

F1 made the Modal app, pricing and wire protocol a per-feature choice. At F1
vision was not yet enabled on Modal (F3 registers the vision app and enables
the binding; see below).

- **App registry.** `workers/engines/modal_apps/apps.py` maps each feature to
  its app: name, class, method, state Dict, protocol module and fingerprint
  files. Only `ingestify-whisper` is registered. The registry is not shipped
  into any image, so the Whisper fingerprint did not change.
  `tests/test_modal_app_registry.py` pins the Whisper inputs.
- **Pricing.** In `shared/engines/pricing.py`, one transcription attempt is
  measured in media seconds and one vision attempt in images (`UNITS`).
  Transcription still reads the engine's top-level keys. Vision reads
  `config["feature_settings"]["vision"]`, and then the engine-wide keys
  `prices`, `prices_as_of`, `margin` and `scaledown_window`.

| Key in `feature_settings.vision` | Default | Used for |
|---|---|---|
| `image_seconds` | 4 | the hold and the deadline, per image |
| `max_image_seconds` | 30 | the function timeout, per image |
| `max_images` | 10 | images per call: function timeout and hold limit |
| `cold_start_seconds` | 45 | the cold-start floor of every vision attempt |
| `memory_mb` | 4096, which is also the minimum | the decorator's memory |
| `scaledown_window`, `margin` | the engine-wide value | as for transcription |

With these defaults:

- One image holds (4 + 15 + 45) × rate × 1.2, so the deadline is 76.8 s.
- The function timeout is 30 × 10 + 300 = 600 s.

`validate_engine_config` refuses unknown sections, unknown keys and values
outside their bounds.

## F2: one Florence-2 pass for local and remote

- **Shared core.** `workers/engines/florence_core.py` holds the load, the image
  guard, the generation pass and the caption/OCR parsing. It imports nothing
  from `shared`, `api` or `workers.vision`, and imports torch, transformers and
  PIL only inside its functions, like `whisper_core.py`. The local
  `Florence2Describer` runs through it and maps its coded failures to the same
  `VisionError` classes and messages. `tests/test_florence_core.py` pins the
  local outputs and checks that `florence_core.describe`/`ocr` give the same dicts.
- **Model (owner decision).** Remote vision loads exactly the local model:
  `florence_core.MODEL_ID` = `florence-community/Florence-2-base-ft` at
  `MODEL_REVISION` = `0b03b6f15a4a211370fb204aee4e7dd48887ea37`, the defaults of
  `shared/config.py`, which production uses. Never `microsoft/Florence-2-*` or
  another variant. The test fails if the two pins diverge. The vision app slice
  must load these constants, not a value of its own.
- **Same output needs the same settings.** Locally `VISION_TORCH_DTYPE=auto`
  resolves to float16 on CUDA, with 1024 new tokens, 3 beams and
  `<MORE_DETAILED_CAPTION>` as the default caption task. The remote call must
  send the same values.

## F3: the Modal vision app, `ingestify-vision`

Vision now has its own Modal app. Nothing is deployed by this slice; deploys
are run by an operator (`scripts/engines.py modal-deploy --engine modal_N
--feature vision`) or by engine control (`deploy` / `apply_profile` with the
`vision-modal` profile).

- **A second app, the Whisper app unchanged.** The vision files are new files
  next to the Whisper ones: `vision_files.py` (what the image ships),
  `vision_protocol.py` (the wire contract), `vision_runner.py` (what the
  container does), `vision_image.py` (the image) and `vision_app.py` (the deploy
  target). No file the Whisper app ships or hashes was edited, and
  `expected_fingerprint("transcription", ...)` is identical before and after F3,
  so no account goes to `needs_redeploy`.
- **Model (owner decision).** The image downloads
  `florence-community/Florence-2-base-ft` at commit
  `0b03b6f15a4a211370fb204aee4e7dd48887ea37` (`florence_core.MODEL_ID` /
  `MODEL_REVISION`, the local worker's) into a Hugging Face cache at build time.
  The container loads it by repo id and revision with `local_files_only=True`
  and `trust_remote_code=False`, in float16 on CUDA, like the local worker.
  `tests/test_modal_vision_app.py` fails if the app, the deploy spec, the
  weights command or the load call name another repo or commit.
- **Weights in the image, not in a Modal Volume.** The plan said "a Modal
  volume like the Whisper app does"; the Whisper app in fact bakes its weights
  into the image, and the vision app does the same. A baked image is immutable
  and covered by the fingerprint; a Volume would need a paid run to fill it
  after every deploy and could drift from the deployed code.
- **Dependencies.** `requirements-vision-modal.in` pins the local worker-vision
  versions (torch 2.13.0+cu129, torchvision 0.28.0+cu129, transformers 5.24.1,
  pillow 11.3.0, ...). `requirements-vision-modal.lock` holds every transitive
  pin with its sha256, torch from the cu129 index; regenerate it with
  `scripts/engines.py modal-lock --feature vision`. Only HTTP client libraries
  pulled by huggingface_hub differ from the local image.
- **GPU.** T4 by default (the binding's `gpu_type`), one input per container,
  `min_containers=0` in the decorator, `retries=0`.
- **Batching.** One call carries up to `max_images` images (default 10), each
  with its own operation (`describe` or `ocr`), so one cold start is shared.
  A bad image gets an error entry with the local error code
  (`UNSUPPORTED_IMAGE_FORMAT`, `IMAGE_TOO_LARGE`, `UNSUPPORTED_TASK`,
  `VISION_INFERENCE_FAILED`) and the other images are still processed. The
  deadline and the cancel flag are checked between images. Usage counts the
  images in `units.images`.
- **Fingerprint version.** The vision deploy spec always uses fingerprint
  version 2 (autoscaler settings are not hashed), so scaling a vision pool
  never needs a redeploy.
- **Engine control, per feature.** The Modal descriptor lists `transcription`
  and `vision`; the catalog has a `vision-modal` profile (1.8 GB), approved
  only while the local worker runs the same model and commit. Deploy, plan and
  the budget-expiry scale-down use the feature's app, lock and runner method.
  A control profile's `memory_mb` for vision goes into
  `feature_settings.vision.memory_mb`, never into the engine-wide
  `control_memory_mb` / `control_fingerprint_version` keys, which belong to
  transcription (`pricing.control_config`).
- **Rollout.** At the next API boot the execution-profile seed creates the
  catalog default for `vision-modal` (a T4, one worker, memory unset = 4096
  MiB), unbound to any engine. Nothing is deployed and no route changes.
- **Not in this slice.** Vision routes still keep vision local
  (`routing.REMOTE_ROUTABLE_FEATURES` is transcription only); the executor path
  that sends vision items to the app, the overflow threshold, `wait=false` and
  the faces queue come in later slices.

## F4: describe and OCR through the vision backlog, and `wait=false`

`/images/describe` and `/images/ocr` (JSON and `/upload`) now go through the
durable backlog when the `vision` route is active, like `/transcribe`.
Without an active vision route nothing changes: the request is sent to the
vision queue directly and waits on the Celery result, as before. Production has
no vision route, so this slice changes no production behaviour until an operator
creates one.

- **Entry.** The API creates the job, writes the image to the shared handoff
  directory and calls `dispatch.submit(feature="vision", ...)`. The backlog row
  has `subject_type="job"`: every request already is a real `Job`, so claim,
  settle, cancel, `GET /jobs/{id}` (`queue_reason`) and the sweeper work
  unchanged. No schema change was needed; the existing `vision_request` subject
  stays for `/images/analyze`, which is still placed inline (`place_now`).
- **Payload.** `dispatch.vision_payload`: the image path (never the bytes), the
  operation (`describe` or `ocr`), the caption task, `units.images = 1` (the unit
  a remote executor prices, F1) and the vision queue as `today_queue`.
  `dispatch.local_task` maps the operation to one of the two vision tasks; any
  other value is refused, so a stored payload cannot name an arbitrary task.
- **Placement and budget.** The dispatcher places vision items like any other
  item: steps in order, capacity from the binding, the engine's budget, the
  step's `spend_cap` and the user's monthly remote limit (shared across
  features, decision 4) in `_place`. Remote use follows the route's
  `remote_allowed_for` (decision 3).
- **Overflow (decision 5).** The existing step condition `when.min_backlog` is
  the overflow threshold: a route like `[local] -> [modal_1..4, when
  {min_backlog: 15}]` sends work to Modal only while at least 15 vision items
  wait. No new option was added. Nothing is pre-warmed.
- **Local worker.** The vision task claims the reservation before it writes any
  state. A lost claim on a backlog item is acknowledged without running and
  keeps the image for the attempt that will run; a job already completed or
  cancelled is settled by the claim and its image removed. Every failure is
  terminal (the vision task has always had `max_retries=0`); only a worker that
  died (`lost`) or a reservation nobody claimed goes back to the backlog. After
  it settles, the task kicks the dispatcher.
- **Waiting (decision 6).** `wait=true` (the default) keeps the synchronous
  contract: 200 with the result, or 504 with `job_id`/`poll_url` after
  `VISION_REQUEST_TIMEOUT_SECONDS`. A backlogged request waits on the job in
  Redis (status, then result) instead of a Celery result, without holding a
  database connection. A typed failure writes `error_code` and `http_status`
  into the job's Redis status, so the waiting request answers with the same
  status and code as the direct path. `wait=false` answers 202 with
  `JobCreatedResponse` at once (always JSON); the result is polled at
  `GET /jobs/{job_id}` and `GET /jobs/{job_id}/result`.
- **Image lifetime.** The daily orphan sweep keeps the handoff directory of
  any job with an open vision backlog row, since an item can wait longer than
  the sweep's one hour.
- **Throughput note for the route.** Production runs about 1.7 vision tasks per
  second at 0.3-0.4 s each. With a backlog each item needs a placement, and the
  dispatcher kick is deduplicated to one per 500 ms (the periodic tick is 5 s);
  a kick inside the window schedules one trailing tick 500 ms later instead of
  being dropped. Give the local vision binding a capacity of at least 2 (one item running, one
  already published), and measure the queue before the route is made active.
- **Not in this slice.** The remote gate stays closed: the dispatcher refuses a
  remote engine for an item without `media_seconds` (`not_probed`; F5 sizes
  vision items by `units.images` instead), and
  `routing.REMOTE_ROUTABLE_FEATURES` is transcription only. The executor path
  that sends vision items to the Modal app, and the faces queue, come in later
  slices.

## F5: worker-remote runs vision items on `ingestify-vision`

- **Where.** `workers/engines/remote.py` keeps one executor for every feature:
  claim (CHECK 2), credentials, spawn, deadline, settle, ledger, engine health.
  What is specific to an image lives in `workers/engines/remote_vision.py`.
- **Request.** The image is read from its job's handoff directory
  (`<temp>/images/<job_id>/`; any other path is refused). It is sent as a
  batch in the vision wire format: `{id: job_id, operation, suffix, data}`.
  The options are the local worker's settings: `VISION_CAPTION_TASK` (or the
  request's task), `VISION_MAX_NEW_TOKENS`, `VISION_NUM_BEAMS` and
  `VISION_MAX_IMAGE_PIXELS`, clamped to the bounds of the wire format. Vision
  has no live text.
- **Batching.** One backlog row is one request with one image
  (`units.images = 1`), so a call carries one image. The ledger links one
  usage row to one backlog row, so several jobs are never joined into one
  call. A burst spreads over the accounts by the route's priority, one slot
  per account. The batch format stays ready for an item that carries more
  images.
- **Deadline.** The deadline is the reservation: `reserved / rate` =
  `(N x image_seconds + 15 + cold_start_seconds) x (1 + margin)`. The
  configured vision cold start (45 s by default) is always included, as in
  #144. With the defaults, one image gets 76.8 s.
- **Success.** The job ends through `vision_tasks.complete_job`, the same tail
  as the local task. The result is stored in Redis and MinIO, the job is
  completed, and the model is reported as the pinned repo and revision, with
  `device: modal:<gpu>` and `dtype: float16`.
- **Image errors.** The container can report an image with one of the four
  Florence codes (`UNSUPPORTED_TASK`, `IMAGE_TOO_LARGE`,
  `UNSUPPORTED_IMAGE_FORMAT`, `VISION_INFERENCE_FAILED`). The job then fails
  with that code, the `VisionError` HTTP status and the bare message,
  exactly as the local worker reports it, and a waiting request answers with
  the same code. The usage is settled as failed with that code. It is
  terminal and not counted, the seconds that ran are charged, and the engine
  is not blamed. `VISION_INFERENCE_FAILED` may be the container's fault (GPU
  memory), so it does not clear the engine's failure count either.
- **worker-remote settings.** The compose file passes `VISION_MAX_IMAGE_PIXELS`,
  `VISION_MAX_NEW_TOKENS`, `VISION_NUM_BEAMS`, `VISION_CAPTION_TASK` and
  `MINIO_BUCKET_RESULTS` to worker-remote, with the same defaults as
  worker-vision. Overrides in `.env` then apply to both. worker-remote needs
  to be recreated for this, but that is not urgent, because the defaults are
  the same.
- **Engine errors.** These are unchanged (Appendix J). A `TIMEOUT` is
  cancelled at the deadline, counted and requeued. `AUTH`, `QUOTA` and
  `CAPACITY` keep the item off the engine without counting it.
  `INPUT_REJECTED` (for example, an option the wire format refuses, or an
  image gone from the temp volume) fails the job at once. The error message
  now carries its code once: a provider detail that already starts with the
  code is no longer prefixed again ("INPUT_REJECTED: INPUT_REJECTED: ...").
  This also applies to transcription.
- **Image lifetime.** The handoff directory is removed, and then
  `purge_source` applies, only when the item is settled for good: success,
  image error, cancelled job, or terminal failure. When the item goes back to
  the backlog, the image stays, because the next attempt can run locally.
- **Dispatcher.** The `not_probed` refusal no longer applies to a vision
  item that carries `units.images` in its payload, because that is its size.
  Every other item still needs `media_seconds` before it can go remote, as
  before.
- **Not in this slice.** Remote routing for vision stays closed:
  `routing.REMOTE_ROUTABLE_FEATURES` is still transcription only, so the API
  refuses a vision route with a Modal step. Opening it, the overflow route
  and the faces queue come in later slices.

## F6: the vision route takes Modal steps (overflow)

The operator steps (bindings, deploy of `ingestify-vision` on modal_1..4, the
route, verification and rollback) are in
[docs/runbooks/vision-remote.md](../../docs/runbooks/vision-remote.md). Nothing
is enabled in production by this slice.

- **Gate open.** `routing.REMOTE_ROUTABLE_FEATURES` now holds `transcription`
  and `vision`. `document_conversion` stays local-only.
- **Overflow (decision 5).** This uses the existing step condition
  `when.min_backlog`. A remote step of a vision route that is saved without
  `when` gets `{min_backlog: 15}` (`routing.VISION_OVERFLOW_MIN_BACKLOG`). This
  follows the same pattern as the default `scale_out_after_seconds` of a
  `fill_first` step. The threshold is set per route (`min_backlog=N`, or
  `min_wait=S` for a time-based rule). It is not a setting. The dispatcher
  compares the number of `waiting` vision items with `>=` and lowers the count
  by one for each placement in a tick. So with 15 waiting items, only the
  oldest one overflows, and the rest wait for the local worker.
- **Vision-only validation** (CLI and admin API, both through
  `routing.validate`). A vision route with a remote step needs a local step,
  also with `remote_allowed_for=all`, because `/images/analyze` is placed
  inline on local engines only. A vision step cannot mix local and remote
  engines, because the remote step's threshold would also hold back the local
  engine.
- **Who overflows (decision 3).** This is the route's `remote_allowed_for`,
  `admins` by default. The dispatcher decides it again at each placement, so a
  user without `engines.remote.use` always waits for the local worker.
- **Budget (decision 4).** Vision spend counts against each account's
  `limit_usd` and the user's monthly remote cap, which are shared with
  transcription. Nothing changed here.
- **`/images/analyze`, `mode=full`, faces (decision 1).** These are unchanged
  and local: `place_now` never places a remote engine. Faces never use the
  vision route. The separate local faces queue is built in F7 (below).
- **Whisper deploys.** Adding a vision binding to an account does not change
  its transcription fingerprint, so the runbook's `set-capacity modal_N vision`
  step leaves transcription deployed. A test covers this.
- **Tests.** `tests/test_vision_overflow.py` covers the following end to end,
  through the real `/images/describe` entry, `routing.put_route`, the
  dispatcher, worker-remote with a fake `modal`, and the real job-result
  reader:
  - the local worker is saturated;
  - with threshold - 1 waiting items, nothing goes remote;
  - at the threshold, the oldest item goes to `modal_1`;
  - the result comes back with `wait=false` (`GET /jobs/{id}/result`) and
    with `wait=true` (the request's own poll);
  - a non-admin's items never overflow.

## F7: standalone faces on its own local queue

Decision 1 applied: standalone faces (`POST /images/faces`, profile
`image-faces-v1`) stays local and no longer competes with Florence-2.

- **Queue and worker.** The new setting `FACES_QUEUE` (default
  `ingestify-faces`) is served by the new compose service `worker-faces`:
  - `--concurrency=1` and `DEVICE=cpu`, with no Florence preload and no GPU
    reservation;
  - per-replica caps `FACES_WORKER_CPUS` (1.0) and `FACES_WORKER_MEM_LIMIT`
    (2g, equal to `memswap_limit`), the same style as worker-vision's caps on
    slave01;
  - `FACES_WORKER_REPLICAS` (1);
  - built with the default CPU dependency set (`requirements-vision.txt`),
    the only set that includes `requirements-faces.txt`.

  `image_full_tasks.dispatch()` sends an `image-faces-v1` run to that queue.
  `mode=full` (v1 and v2) stays on the vision queue, because v2 runs Florence
  and its facial stages in one task.
- **No engine, no remote.** A faces run never calls `place_now`, so it never
  holds the local vision engine slot that describe/OCR use, and a vision route
  with Modal steps cannot place it. This is a deviation from "Full never
  bypasses accounting on a configured route": faces costs nothing and runs on
  no engine, so it has no reservation to account. `FACES_QUEUE` maps to no
  feature (`feature_for_queue`), so worker-faces is never counted as vision
  capacity. The backlog payload, the local task allowlist and the
  `ingestify-vision` protocol all refuse any face operation.
- **Readiness.** worker-faces publishes its own heartbeat
  (`faces:worker:heartbeat`, same TTL as the vision one). Standalone faces
  readiness (`GET /images/faces/capabilities`, the 503 `FACE_UNAVAILABLE`) reads
  it. `image-full-v2` keeps reading worker-vision's heartbeat. When no faces
  worker is running, the API answers 503 instead of queueing a job nobody
  consumes.
- **Rollback.** Set `FACES_QUEUE=ingestify-vision` on the api and the workers
  and `FACES_WORKER_REPLICAS=0`, in the same `up` (a bare `docker compose stop`
  does not survive the next `up -d`). Readiness then reads the vision heartbeat
  again. worker-faces always consumes the fixed queue `ingestify-faces`, never
  `FACES_QUEUE`, so even left running it cannot take Florence tasks or publish
  the vision heartbeat.
- **Tests.** `tests/test_faces_queue.py`.
