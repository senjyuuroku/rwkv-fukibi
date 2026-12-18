# Fork Parity Matrix

Feature-by-feature comparison between the [JSchoreels/anki](https://github.com/JSchoreels/anki) fork (at `26.11b1+fsrs7.build.127`, commit `fd2ec2dba`) and **rwkv-fukibi** running on unmodified Anki `26.09.4+`.

**Status legend:**
- **Same** — Matches the fork's behavior and storage format (verified by automated checks in `test/test_library.py` and/or `test/test_app.py`).
- **Differs** — Supported with a documented implementation or storage difference due to stock Anki boundaries.
- **Not in add-on** — Absent, either because stock Anki's Rust backend makes it impossible from an add-on or because it is out of scope.

---

## Summary

| Feature Area | Coverage | Key Notes |
|---|---|---|
| **RWKV-Instant scheduling** | Near-complete | Matches review history, recall due/order rules, limits, daily/subdeck minimums, repeat spacing, sibling burying, interday learning order, new/review mixing, refresh policy (`precompute`, `refresh_interval`, `candidate_refresh`), undo, and sync. New-card gather order by RWKV recall is not supported. |
| **RWKV-Curve scheduling** | Complete (FSRS-6 fallback) | Matches 4-button curve intervals, sub-day intervals (< 12 h), PAVA monotonicity, S90 stability storage, ChaCha12 fuzz, load balancer, preview exclusion, and bulk rescheduling. Does not keep a separate `s_int` field or Dynamic DR per-button targets. |
| **FSRS & general scheduling** | Partial (FSRS-6 only) | Implements skip learning/relearning queues, same-day Again lapse suppression, young-leech filtering, and all FSRS-6 Deck Options tools. No FSRS-7 (34 params / dual stability), Dynamic DR, or custom review fuzz ranges. |
| **Deck Options & Reviewer UI** | Near-complete | Fork-compatible settings in Deck Options (including per-deck and Today-only RWKV-Instant minimums), top-bar **RWKV** status dot and dashboard (Daily recall, Calibration, UM+, State files), Preferences → Review toggles (fuzz delta, RWKV recall overlay), timebox progress bar, pending `…` counts, and first-run preset helper. |
| **Card Info & Statistics** | Complete for RWKV/FSRS-6 | Full Card Info rows (including SM92 answer-time predictions), native *Card Retrievability* RWKV series, local retrievability cache, and full API compatibility with standalone Search Stats Extended. |
| **Searches & Filtered Decks** | Complete where Python sees queries | `prop:rwkv:r`, `prop:rwkv-curve:r`, `is:rwkv:due`, `is:rwkv-curve:due`, `is:fsrs:due`, `is:due` (following RWKV-Instant on active presets), and retrievability-ordered filtered decks work in Browser, Statistics, and Filtered Decks. Not available in Rust-only FSRS search boxes or mobile clients. |
| **Workload Simulations** | Complete (Curve & Comparison) | Deck Options *FSRS / RWKV Efficiency Comparison* and add-on APIs (`simulate`, `compare`, Curve `forecast`) via `aqt.rwkv_scheduler`. RWKV-Instant forecast is not exposed in the add-on UI. |

---

## 1. RWKV-Instant Scheduling

| Feature | Status | Details |
|---|---|---|
| Review history selection (learning starts, Forget resets, cram exclusion, `rwkv_reset_after`) | **Same** | `history.py` |
| Recall due check (`p <= desired_retention`, deck override or preset) | **Same** | `session.py` |
| *Allow same day review for (re)learning steps* | **Same** | `session.py`, `settings.py`, `deckoptions.js` (shown in Deck Options whenever RWKV-Instant or RWKV-Curve is selected). |
| Repeat spacing (min intervening answers + min elapsed seconds, learning cards included) | **Same** | Matches the fork's defaults (`5` reviews / `30` seconds) and enforcement for reviews and interday learning (`session.py`, `patch.py`, `settings.py`). |
| Review sort orders (ascending/descending recall, relative overdueness, and all Anki orders) | **Same** | `session.py` (`_queue`, `_order_key`) |
| Random order resampled on queue refresh | **Same** | `session.py` (`salt`) |
| Daily review limits (preset, deck, today-only, parent caps, *Limits start from top*, *New cards ignore review limit*) | **Same** | `session.py` (`_queue`, `decks`) |
| Daily minimums (preset, deck, today-only) & *Also honor subdeck minimums* (including filtered-deck credit & Custom Study extension tracking) | **Same** | `settings.py`, `session.py`, `patch.py`, `deckoptions.js` (`_queue`, `waiting_in_filtered_decks`, `congratulations_info`) |
| *Same-day reviews ignore review limit* (queue eligibility + `revToday` adjustment in undo step) | **Same** | `session.py`, `patch.py` (applies to review and interday learning cards; shown in Deck Options when RWKV-Instant is enabled). |
| Unscored review cards fall back to Anki due date | **Same** | `session.py` |
| Sibling burying (review & interday learning) | **Same** | `session.py` (`admit`) |
| Interday learning/review order (before / after / mix) | **Same** | `session.py` (`_interday`) |
| New/review mixing (`Intersperser` progress across queue refreshes and undo) | **Same** | `session.py` (`new_card_now`), `patch.py` |
| Refresh policy (`precompute`, `refresh_interval`, `candidate_refresh`, exact mode when precompute off, answered-card score refresh before queue reuse) | **Same** | `session.py` (`_pick`, `_refresh_behind`); when `precompute` is off every review order refreshes before the next card; hidden `rwkv_review_refresh_on_exit` is omitted. |
| Pending `…` counts while building/refreshing stale cache | **Same** | `pending.py`, `__init__.py` |
| Undo / redo rollback & post-sync reconciliation | **Same** | `session.py` (`_rollback`, `_take_back`), `__init__.py` |
| Deck list, overview & reviewer counts | **Same** | Matches the fork's per-deck scoped eligibility (repeat spacing, same-day toggle, daily minimums, filtered subdecks, same-day limit exemptions), `new_count` capping when *New cards ignore review limit* is off, and unburied deck-tree vs. buried queue counts (`session.py`, `patch.py`, `limits.py`, `reviewer.py`). By default capped decks display the actual uncapped due count `N` directly (with a limit tooltip); enabling **Preferences → Review → Show capped review limit beside total due count** restores the fork's `M (/N)` format. |
| Same-day repeat review-log type (`Relearning` / `Filtered`) | **Differs** | Stock Anki writes `type = 1`; `history.fed_type()` maps repeats to the fork's types when feeding the model so model state matches without mutating `revlog`. |
| *Skip learning/relearning queues* (new-card graduation fuzz) | **Differs** | Defaults to **on** when unset (fork: off); intervals match FSRS-6; fuzz uses stock Anki's `fuzz_delta` without the fork's custom fuzz draw/balancer (`settings.py`, `patch.py`). |
| New-card gather order by RWKV recall (`NewCardGatherPriority` 6 & 7) | **Not in add-on** | Stock Anki's protobuf enum ends at 5; new-card selection remains Anki's. |

---

## 2. RWKV-Curve Scheduling

| Feature | Status | Details |
|---|---|---|
| 4-button curve intervals & S90 stability | **Same** | `patch.py` (`_apply_curve`), `curve.py` (also sets S90 on learning states produced by curve sub-day steps). |
| *Enforce Again ≤ Hard ≤ Good ≤ Easy intervals* (PAVA pooling) | **Same** | `settings.py`, `engine` |
| Sub-day intervals (< 12 h as exact seconds when enabled; steps respected) | **Same** | `curve.py` (`button_intervals`) |
| Preview-only filtered decks leave S90 untouched | **Same** | `patch.py` (`_apply_curve`) |
| Fuzz draw (ChaCha12/PCG32) & load balancer (up to 90 days, Easy Days, siblings) | **Differs** | Identical math and output (`curve.py`), computed on demand through SQLite indexes with cached deck/preset metadata. |
| RWKV-Instant fallback scheduler | **Differs** | Supports `FSRS` (FSRS-6) and `RWKV-Curve`; no FSRS-7. |
| Bulk rescheduling (*Deck Options*, *Deck Gear → RWKV*) | **Differs** | Matches card selection, intervals, due dates, S90, FSRS-6 memory initialization, progress UI, and single undo step (`reschedule.py`); does not keep a separate FSRS `s_int` alongside S90. |
| Separate FSRS `s_int` stored alongside RWKV S90 | **Not in add-on** | Stock Anki's `cards.data` schema drops unknown fields on write. |
| Per-button Dynamic DR curve targets | **Not in add-on** | Engine supports `targets`, but the fork's source is FSRS-7 Dynamic DR. |

---

## 3. FSRS & General Scheduling

| Feature | Status | Details |
|---|---|---|
| Same-day Again suppresses extra lapse/leech (reviewer, all decks) | **Differs** | Works in reviewer on all decks including rescheduling filtered decks (`patch.py`); does not affect backend-only Grade Now. |
| *Skip learning/relearning queues* on non-RWKV decks | **Differs** | Defaults to **on** when unset (fork: off); works for normal decks even without an active RWKV session (`patch.py`); fuzz uses stock Anki's `fuzz_delta`. |
| *Only mark if young again* (< 21 d stability/interval leech filter) | **Differs** | Rule matches fork (`patch.py`); stored in `lapse.leechOnlyIfYoung` (syncs cleanly via AnkiWeb; stock Anki drops fork protobuf field 66). |
| *Easy Days → Enable load balancer* | **Same** | `deckoptions.py`, `settings.py` (Anki's `loadBalancerEnabled`). |
| Deck Options FSRS-6 tools (*Apply Schedule to All Presets*, *New card intervals at graduation*, *Optimization Result* + custom decay table, *Optimize/Evaluation Search Filter*, *Check Health*, `1d`/`1w`/`1m`/`1y` max interval, *Save to All Subdecks*) | **Same** | `deckoptions_fsrs.js`, `deckoptions.py`, `fsrs_tools.py`. |
| FSRS-7 scheduler (34 params, dual stabilities, sub-day FSRS-7) | **Not in add-on** | Requires compiled Rust backend support. |
| Dynamic Desired Retention (ADR) & FSRS-7 optimization options | **Not in add-on** | Depends on FSRS-7 backend. |
| Per-card preset overlays & custom review fuzz ranges | **Not in add-on** | Backend-internal in stock Anki. |
| *Intraday learning/review order* | **Differs** | Shown and persisted under `jschoreels.deckoptions` for fork compatibility; no-op in stock Anki. |

---

## 4. Reviewer, Card Info, Searches, Statistics & Add-on APIs

| Feature | Status | Details |
|---|---|---|
| Reviewer timebox bar & pace readout | **Same** | `timebox.py` |
| Fuzz delta next to answer button intervals | **Differs** | Recomputed from stock Anki states (`fuzz.py`); exact for curve/graduating states, omitted only in rare ambiguous learning-Easy cases. |
| Reviewer RWKV recall overlay (question/answer) | **Add-on extra** | `reviewer.py`, `preferences.py` |
| First-run preset setup dialog | **Add-on extra** | `first_run.py` |
| Card Info RWKV rows (recall, button probs, post-review/+10 min recall, Curve/FSRS S90, answer times for all bundled models, retry loop) | **Same** | `cardinfo.py`, `cardinfo.js` (labels in English). |
| Search terms (`prop:rwkv:r`, `prop:rwkv-curve:r`, `is:rwkv:due`, `is:rwkv-curve:due`, `is:fsrs:due`, `is:due` on RWKV-Instant presets) | **Differs** | Exact fork grammar and semantics in Browser, Statistics, and Filtered Decks (`searches.py`); unavailable in Rust-only Deck Options FSRS search boxes and mobile clients. |
| Filtered decks with RWKV searches & retrievability ordering | **Same** | `searches.py`, `filtered_order.py` (preserves fork search text; orders by RWKV → FSRS → SM-2 key). |
| Statistics → *Card Retrievability* (RWKV + FSRS series) | **Same** | `stats_graph.py`, `stats_graph.js` |
| Search Stats Extended compatibility & local retrievability cache | **Differs** | Search Stats Extended is installed separately; `rwkv-fukibi` provides the attached retrievability cache, memorised history, fork `Collection`/`_backend` methods, `aqt.rwkv_scheduler`, and NDJSON streaming support (`retrievability_cache.py`, `memorised.py`, `fsrs_api.py`, `scheduler_api.py`, `stats_graph.py`). *RWKV review gain* is unavailable without in-process fork hooks. |
| Deck Options *FSRS / RWKV Efficiency Comparison (Experimental)* | **Same** | `deckoptions_workload.js`, `workload.py` |
| `Collection` / backend FSRS methods & `aqt.rwkv_scheduler` APIs for companion add-ons | **Differs** | Exposes `card_memory_metrics`, `card_details`, `fsrs_*`, `col._backend.compute_fsrs_review_retrievability_calibration`, `project_rwkv_recall`, `rwkv_recall_projection_available`, `simulate_rwkv_workload`, `compare_rwkv_and_fsrs_workload`, `forecast_rwkv_workload`, and cache/memorised APIs (`fsrs_api.py`, `scheduler_api.py`). RWKV-Instant forecast and FSRS-7 endpoints are omitted. |

---

## What Cannot Be Replicated in a Stock-Anki Add-on

1. **FSRS-7 & Dynamic DR**: Stock Anki's backend hardcodes FSRS-6 and a 2-field `FsrsMemoryState` (`stability`, `difficulty`).
2. **Extra `cards.data` fields (`s_int`, `s_fast`, `rwkv_reset_after`)**: Stock Anki strips unknown keys whenever it rewrites a card's JSON blob.
3. **Custom `revlog.type` on answers**: `scheduler_pb2.CardAnswer` cannot override the review-log entry type written by Rust.
4. **Rust-only search bars & mobile apps**: Queries evaluated exclusively in the Rust backend (or on AnkiDroid/AnkiMobile) do not pass through Python add-on hooks.
5. **In-place modifications to Anki's compiled Rust statistics & backend fuzz constants**: Add-ons can render companion graphs and modify reviewer scheduling states, not alter compiled backend internals.
