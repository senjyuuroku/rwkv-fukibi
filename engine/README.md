# `rwkv-sim` Engine

`rwkv-sim` is a standalone Rust executable wrapping the RWKV recall and forgetting-curve inference crate (`rslib/src/rwkv`) of [JSchoreels/anki](https://github.com/JSchoreels/anki) behind a line-delimited JSON protocol over stdin/stdout. `rwkv-fukibi` spawns it as a background subprocess (`rwkv_review/engine.py`).

## Source & Patches

`engine/build.sh` checks out `JSchoreels/anki` at the commit pinned in `engine/CORE_COMMIT` (`b9fa84c87ec07b85c6d803290ca62c08c5d60060`, `26.11b1+fsrs7.build.124`), applies all patches in `engine/patches/`, and builds the release binary (`lto = true`, `codegen-units = 1`, mimalloc global allocator).

| Patch | Addition | Purpose |
|---|---|---|
| `0001-predict-current-many-from-warm-up.patch` | Adds `RwkvInference::predict_current_many_from_warm_up` and `RwkvRuntime::predict_current_many_from_warm_up` | Computes current curve recall, interval, and S90 in a single forward pass without simulating the 4 hypothetical answer buttons or cloning card states (~10× faster for RWKV-Curve searches and bulk rescheduling; bit-identical to `predict_many`). Modifies no existing upstream functions. |

### Engine Modules

| File | Responsibility |
|---|---|
| `src/main.rs` | CLI parsing, mimalloc allocator setup, and `collect_memory()` (`mi_collect(true)` arena purging). |
| `src/run.rs` | Card bookkeeping (`Book`), NDJSON dispatch (`extract_op_fast`), `review`/`query` (including bare-ID fast path), streaming `BufWriter` JSON output, and weight/time-head linking. |
| `src/predict.rs` | `predict`, `predict_current`, `after`, `answer_times`, `answer_time_features`, `answer_history`, `answer`, `undo`, and `history_predictions`. |
| `src/store.rs` | Binary snapshot `save`/`load` (1 MiB buffered I/O) and SQLite incremental `checkpoint`/`restore`. |
| `src/memorised.rs` | Day-by-day memorised recall replay (`memorised_begin`/`memorised_end`, `RWKVMEM1` binary format). |
| `src/workload.rs` | `simulate_workload`, `compare_workloads`, `forecast_workload`, and `forecast_instant_workload`. |

---

## Building

```bash
# Build for the current host
./engine/build.sh

# Cross-compile on Linux (requires protoc, rustup, ziglang==0.13.0, cargo-zigbuild)
./engine/build.sh x86_64-unknown-linux-musl
./engine/build.sh x86_64-pc-windows-gnu

# macOS / iOS targets (run on macOS with Xcode, protoc, and rustup)
./engine/build.sh aarch64-apple-darwin
./engine/build.sh x86_64-apple-darwin
./engine/build.sh aarch64-apple-ios
```

Release targets built by `.github/workflows/engines.yml` and stored on the `engines` branch:

| Binary | Rust Target |
|---|---|
| `rwkv-sim-linux-x86_64` | `x86_64-unknown-linux-musl` (static) |
| `rwkv-sim-windows-x86_64.exe` | `x86_64-pc-windows-gnu` |
| `rwkv-sim-macos-aarch64` | `aarch64-apple-darwin` (ad-hoc signed) |
| `rwkv-sim-macos-x86_64` | `x86_64-apple-darwin` (ad-hoc signed) |
| `rwkv-sim-ios-aarch64` | `aarch64-apple-ios` (ad-hoc signed) |

### Bundled Model Weights

Copied verbatim from `JSchoreels/anki`'s `qt/aqt/rwkv_inference/` directory (see [WEIGHTS-NOTICE.md](../WEIGHTS-NOTICE.md) for weight terms):

| File | Size / Role | Fork Path |
|---|---|---|
| `sm113.bin` + `sm113.time_head.f32.bin` | Small — RWKV-Instant *(default)* | `sm113/weights.f32.bin`, `sm113/time_head.f32.bin` |
| `sm118.bin` + `sm118.time_head.f32.bin` | Small — two-head (Curve + Instant) | `sm118/weights.f32.bin`, `sm118/time_head.f32.bin` |
| `sm130io.bin` + `sm130io.time_head.f32.bin` | Tiny — 6-layer RWKV-Instant | `sm130io/weights.f32.bin`, `sm130io/time_head.f32.bin` |
| `sm130th.bin` + `sm130th.time_head.f32.bin` | Tiny — 6-layer two-head | `sm130th/weights.f32.bin`, `sm130th/time_head.f32.bin` |
| `sm99.bin` + `sm99.time_head.f32.bin` | Big — RWKV-Instant | `sm99/weights.f32.bin`, `sm99/time_head.f32.bin` |
| `legacy.bin` + `legacy.time_head.f32.bin` | Big — two-head (`SM91s2`) | `RWKV_trained_on_5000_10000.bin`, `RWKV_trained_on_5000_10000.time_head.f32.bin` |
| `sm92.bin` + `sm92.time_head.f32.bin` | Preserved legacy Small two-head | `sm92/weights.f32.bin`, `sm92/time_head.f32.bin` |

---

## CLI Usage

```text
rwkv-sim run --model WEIGHTS [--kind sm113] [--precision compact_lowrank]
             [--day0 EPOCH_SECS] [--target 0.9] [--meta meta.json]
             [--load STATE] [--input FILE] [--predictions FILE.csv]
             [--instant-model WEIGHTS --instant-kind sm113]
             [--time-head FILE] [--instant-time-head FILE] [--undo-frames 128]
```

| Flag | Description |
|---|---|
| `--model`, `--kind` | Primary weights file and model kind (`sm113`, `sm118`, `sm130io`, `sm130th`, `sm99`, `legacy`, `sm92`, plus older/next-family fork kinds); when `--kind` is omitted it is inferred from the `--model` filename stem. Instant-only models expose recall and button probabilities without a forgetting curve. |
| `--precision` | State quantization: `compact_lowrank` *(add-on default: rank-2/4 int6 for Big/Small, int8 for Tiny)*, `compact_cards_int4`, `int8` *(CLI default)*, `f32`, or legacy/explicit compact policies (`compact_cards_int8`, `compact_lowrank_int8`, `compact_lowrank_int6`, `cards_int4_notes_int8`). |
| `--day0` | Collection day-0 epoch timestamp in seconds. |
| `--target` | Default desired retention for requests that omit `target` (default `0.9`). |
| `--instant-model`, `--instant-kind` | Optional companion Instant model (`RwkvRuntime::load_paired`): recall/button probabilities come from the companion model (or the Tiny SM170 ensemble for Tiny pairs) while curve/intervals/S90 come from the primary model. |
| `--time-head`, `--instant-time-head` | Paths to the primary and companion models' answer-time head weights (`<model>.time_head.f32.bin`), staged alongside each weights file in a temporary directory during model load and cleaned up immediately afterward. |
| `--undo-frames` | Maximum rollback frames kept for `undo` (default `128`; `0` disables rollback frames). |
| `--load` | Pre-load a binary state snapshot before reading requests. |
| `--input` | Read NDJSON requests from a file instead of stdin. |
| `--predictions` | Write pre-review recall predictions as CSV (`revlog_id,card_id,p_recall`). |
| `--meta` | JSON metadata file supplying `day0`, `deck_presets`, and `default_preset`. |

---

## NDJSON Protocol (v2)

One JSON object per line on stdin (with a single-pass fast path when `"op"` is the first key); one JSON line per replying request on stdout in order (plus intermediate `{"op":"progress",…}` lines during long-running `memorised_end`, `history_predictions`, and workload ops). Invalid lines return `{"error": "…", "line": N}`. `review` and `cancel` produce no reply.

All timestamps (`t`) are epoch milliseconds. Floating-point outputs are model `f32` values widened to `f64::from(v)` for exact round-trip JSON serialization; non-finite values serialize as `null`. Four-element arrays correspond to `[Again, Hard, Good, Easy]`.

### Operations

| Operation | Purpose |
|---|---|
| `hello` | Returns `protocol: 2`, `version`, `operations`, `capabilities` (`["predict_fields"]`), `model`, `curve`, `paired`, `answer_times`, `undo_frames`. |
| `review` | Fire-and-forget review ingestion (`card`, `note`, `deck`, `preset`, `t`, `rating`, `ms`, `kind`, optional `id`/`created`/`day_offset`/`elapsed_days`/`elapsed_seconds`). Batched up to 16,384; small flushes (≤ 8) preserve rollback frames. |
| `query` | Batch recall prediction for `"cards": [id | CardSpec, …]` or `"all"` at time `t` (2,048 cards/batch; bare IDs bypass `CardSpec` allocation). |
| `predict` | Full 4-button prediction (`p_recall`, `buttons`, `curve_recall`, `interval`, `s90`, `intervals`, `s90s`). With `"fields": ["curve_recall", "interval", "s90"]`, dispatches to the single-step `predict_current_many_from_warm_up` fast path. |
| `after` | Post-answer recall projections for each of the 4 buttons at requested `offsets` in seconds (e.g., `[0, 600]`). |
| `answer_times` | Predicted per-button median answer times, fast-answer probabilities, and expected time (requires `--time-head`). Companion ops: `answer_time_features`, `answer_history`. |
| `answer` | Synchronous review application with optional `undo` framing and `record` mode (`"none"`, `"before"`, `"after"`, `"query_before"`, `"query_after"`). |
| `undo` | Reverts the latest answers by `ids` or `count`, restoring state bit-for-bit. |
| `save` / `load` | Binary state snapshot persistence (forward/backward compatible with protocol v1 files). |
| `checkpoint` / `restore` | Incremental SQLite warm-up checkpoints (`RwkvRuntime::write_warm_up_state_checkpoint`). |
| `history_predictions` | Stateless forward replay predictions over a list of reviews without mutating live state. |
| `memorised_begin` / `memorised_end` | Streams chronological reviews and writes daily `u16` quantized recall curves (`RWKVMEM1`). |
| `simulate_workload`, `compare_workloads`, `forecast_workload`, `forecast_instant_workload` | Stateless Monte Carlo / retention-curve simulations on the current state, emitting `{"op":"progress",…}` lines (≤ 10/s) and honoring `{"op":"cancel"}`. |
| `stats` / `reset` / `cancel` | Returns engine counters and Linux RSS (`memory`); resets live state; cancels an in-flight long operation. |

### Memory Management

Because `rwkv-sim` uses **mimalloc** as its global allocator, `collect_memory()` invokes `mi_collect(true)` after large replay flushes (≥ 1,024 reviews), `load`, `restore`, `reset`, and workload runs, returning transient inference/replay arenas to the OS immediately (~44% RSS reduction after replay on the benchmark collection).

---

## Verification

`test/test_library.py` (`engine_protocol` and `engine_predict_fields`) validates every operation:

- Bit-exact equality between `predict` with `fields: ["curve_recall", "interval", "s90"]` and full `predict` across precisions, single models, and pairs.
- Exact `after` recall against real `answer` → `query` → `undo` sequences.
- Byte-for-byte state equivalence on `undo`, `checkpoint`/`restore`, and `save`/`load`.
- Reproduction of upstream `sm92-time-vectors.json.gz` (407 rows) for `answer_time_features` within `1e-6`.
- Cross-platform regression vectors in `test/expected_protocol.json`, `test/expected_predictions.json`, `test/expected_predictions_models.json`, and `test/expected_workload.json`.
