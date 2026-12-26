"""The fork's workload simulations (I14, O9): the desired-retention simulator
(`simulate_rwkv_workload`), the comparison of RWKV-Curve with FSRS on a
simulated learner (`compare_rwkv_and_fsrs_workload`, the deck options'
"Compare RWKV with FSRS") and the forecast of the coming days
(`forecast_rwkv_workload`), as the fork's qt/aqt/rwkv_scheduler.py gathers
their inputs and handles their outputs. The simulations themselves are the
fork's Rust functions, which the engine runs (`simulate_workload`,
`compare_workloads`, `forecast_workload`: engine/README.md).

What the fork gathers in its backend (`rwkv_review_input_rows_for_search`,
rslib/src/scheduler/rwkv.rs) is gathered here from the collection: the cards
the search finds, in a review queue or new, of a deck whose preset uses RWKV
(the card's own deck: home for a card in a filtered deck), each with its
note, own deck, preset, the deck's desired retention, the preset's grade
order and batch size, interval, ease, answers, lapses, and the question the
fork asks about it now: today's day, whole days from its last review to the
end of today and the seconds since (a new card: since it was made). The
comparison adds the card's due day, FSRS memory state and its preset's FSRS
parameters and historical retention.

Nothing is written. The engine that runs a simulation is a copy of the
running one: its state is saved and read by another engine process, so that
reviewing goes on meanwhile; the copy is stopped when the simulation ends,
and killed at once by a Cancel.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, NamedTuple, Sequence

from . import history, reschedule, searches, settings

MIN_DR, MAX_DR = 30, 99  # the fork's _RWKV_WORKLOAD_MIN_DR, _MAX_DR
BUCKET_COUNT = 20  # _RWKV_SIMULATOR_BUCKET_COUNT
PRIOR_WEIGHT = 4.0
DEFAULT_GRADE_SECONDS = (8.0, 8.0, 8.0, 8.0)
MAX_TAKEN_MILLIS = 600_000
DEFAULT_TARGET = 0.9  # _RWKV_DEFAULT_TARGET_RETENTION
TABLE = "search_stats_rwkv_review_retrievability"  # _RWKV_REVIEW_RETRIEVABILITY_CACHE_TABLE
CURVE_KINDS = ("sm118", "sm130th", "legacy", "sm92")  # the models with a curve (models.py)
# the fork's words (ftl/core/deck-config.ftl, qt/aqt/rwkv_scheduler.py)
NEEDS_CURVE = (
    "RWKV workload simulation needs RWKV-Curve. Turn on RWKV-Curve in a preset (as its scheduler "
    "or as RWKV-Instant's fallback) and save to simulate RWKV workload."
)
NOT_READY = "RWKV state cache is not ready. Build it first."
NOT_AVAILABLE = "RWKV backend is not available"
NOT_STARTED = "RWKV workload simulation has not been started"
INTERRUPTED = "RWKV workload simulation interrupted"
INSTANT_FORECAST = "RWKV-Instant forecasts are not available in this add-on"
LEARNER_FSRS, LEARNER_RWKV = 0, 1
SCENARIOS = ("steady", "temporary_drop", "persistent_drop", "temporary_improvement")
_TIMEOUT = 3600.0  # seconds the engine may go without a line (progress or reply)


class Unavailable(ValueError):
    """The fork's RwkvWorkloadUnavailableError: no model with a curve."""


# ---- the answer model: the fork's _rwkv_simulator_review_model --------------------------------


def fallback_grade_probabilities(retrievability: float) -> tuple[float, float, float, float]:
    r = min(max(retrievability, 0.0), 1.0) if math.isfinite(retrievability) else 0.9
    again = min(max(1.0 - r, 0.02), 0.85)
    success = 1.0 - again
    hard_share = min(max((0.95 - r) / 0.45, 0.10), 0.45)
    easy_share = min(max((r - 0.75) / 0.25, 0.05), 0.35)
    if hard_share + easy_share > 0.90:
        scale = 0.90 / (hard_share + easy_share)
        hard_share *= scale
        easy_share *= scale
    hard = success * hard_share
    easy = success * easy_share
    good = max(0.0, success - hard - easy)
    total = again + hard + good + easy
    return again / total, hard / total, good / total, easy / total


def bucket(retrievability: float) -> int:
    if not math.isfinite(retrievability):
        return BUCKET_COUNT - 1
    return min(BUCKET_COUNT - 1, max(0, int(retrievability * BUCKET_COUNT)))


def ui_bucket(retrievability: float) -> int:
    if not math.isfinite(retrievability):
        return BUCKET_COUNT - 1
    clamped = max(0.0, min(1.0, retrievability))
    return BUCKET_COUNT - 1 - int(min(clamped * 100.0, 99.9999) / 5.0)


def _probability(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 1


@dataclass(frozen=True)
class ReviewModel:
    """The fork's `_RwkvSimulatorReviewModel`: seconds per grade, the share of
    each grade by bucket of predicted recall, and the review-time fields of
    its `SimulateFsrsWorkloadResponse`."""

    grade_seconds: tuple[float, float, float, float]
    bucket_probabilities: dict[int, tuple[float, float, float, float]]
    fields: dict[str, Any] = field(default_factory=dict)

    def engine_settings(self) -> dict[str, Any]:
        return {
            "grade_seconds": list(self.grade_seconds),
            "bucket_probabilities": [[int(b), *map(float, p)] for b, p in sorted(self.bucket_probabilities.items())],
        }


def review_model_rows(col: Any) -> list[tuple[Any, Any, Any]]:
    """(prediction, rating, time) of every answer the stored predictions
    (I11) cover, as the fork reads them; none where they are not there."""
    try:
        return col.db.all(
            f"select cache.prediction, r.ease, r.time from {TABLE} cache join revlog r on r.id = cache.revlog_id "
            "where cache.prediction between 0 and 1 and r.ease between 1 and 4 and r.type in (0, 1, 2, 3, 4, 5) and not (r.type = 3 and r.factor = 0)"
        )
    except Exception:
        return []


def _time_coeffs(samples: Sequence[tuple[float, float]], fallback: float) -> tuple[float, float, float, float, float]:
    if len(samples) < 2:
        return (fallback, 0.0, 0.0, 0.0, 0.0)
    xs = [1.0 - max(0.0, min(1.0, r)) for r, _ in samples]
    ys = [seconds for _, seconds in samples]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator <= 1e-9:
        return (mean_y, 0.0, 0.0, 0.0, 0.0)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator
    intercept = mean_y - slope * mean_x
    if math.isfinite(intercept) and math.isfinite(slope):
        return (intercept, slope, 0.0, 0.0, 0.0)
    return (fallback, 0.0, 0.0, 0.0, 0.0)


def _time_for_bucket(index: int, coeffs: Sequence[float], fallback: float) -> float:
    r = max(0.0, min(1.0, 1.0 - (index + 0.5) * 0.05))
    predicted = coeffs[0] + coeffs[1] * (1.0 - r)
    return predicted if math.isfinite(predicted) and predicted > 0.0 else fallback


def _success_probabilities(index: int, counts: Sequence[float]) -> tuple[float, float, float]:
    r = max(0.0, min(1.0, 1.0 - (index + 0.5) * 0.05))
    fallback = fallback_grade_probabilities(r)[1:]
    total = sum(fallback)
    prior = tuple(v / total for v in fallback) if total > 0 else (1 / 3, 1 / 3, 1 / 3)
    smoothed = [counts[i] + prior[i] * PRIOR_WEIGHT for i in range(3)]
    whole = sum(smoothed)
    if whole <= 0:
        return prior  # type: ignore[return-value]
    return tuple(v / whole for v in smoothed)  # type: ignore[return-value]


def review_model(rows: Sequence[tuple[Any, Any, Any]]) -> ReviewModel:
    counts: dict[int, list[float]] = {}
    seconds_sum = [0.0, 0.0, 0.0, 0.0]
    seconds_count = [0, 0, 0, 0]
    timed: list[tuple[float, int, float]] = []
    for p, ease, taken in rows:
        if not isinstance(p, (int, float)) or isinstance(p, bool) or not isinstance(ease, int) or isinstance(ease, bool) or ease not in (1, 2, 3, 4):
            continue
        r = float(p)
        if not _probability(r):
            continue
        counts.setdefault(bucket(r), [0.0, 0.0, 0.0, 0.0])[ease - 1] += 1.0
        if isinstance(taken, int) and not isinstance(taken, bool) and 0 < taken < MAX_TAKEN_MILLIS:
            seconds = taken / 1000.0
            seconds_sum[ease - 1] += seconds
            seconds_count[ease - 1] += 1
            timed.append((r, ease, seconds))
    probabilities: dict[int, tuple[float, float, float, float]] = {}
    for index, grade_counts in counts.items():
        fallback = fallback_grade_probabilities((index + 0.5) / BUCKET_COUNT)
        smoothed = [count + fallback[i] * PRIOR_WEIGHT for i, count in enumerate(grade_counts)]
        total = sum(smoothed)
        if total > 0:
            probabilities[index] = tuple(v / total for v in smoothed)  # type: ignore[assignment]
    grade_seconds = tuple(seconds_sum[i] / seconds_count[i] if seconds_count[i] else DEFAULT_GRADE_SECONDS[i] for i in range(4))
    # the review-time fields (_rwkv_simulator_review_time_fields)
    by_grade: list[list[tuple[float, float]]] = [[], [], [], []]
    sample_counts = [0] * BUCKET_COUNT
    success_counts = [[0.0, 0.0, 0.0] for _ in range(BUCKET_COUNT)]
    for r, ease, seconds in timed:
        at = ui_bucket(r)
        sample_counts[at] += 1
        by_grade[ease - 1].append((r, seconds))
        if ease > 1:
            success_counts[at][ease - 2] += 1.0
    coeffs = [_time_coeffs(by_grade[i], grade_seconds[i]) for i in range(4)]
    per_grade = [[_time_for_bucket(b, coeffs[i], grade_seconds[i]) for b in range(BUCKET_COUNT)] for i in range(4)]
    totals = [0.0, 0.0, 0.0, 0.0]
    for grade_counts in counts.values():
        for i, count in enumerate(grade_counts):
            totals[i] += count
    whole = sum(totals)
    weights = [t / whole for t in totals] if whole > 0 else [0.25, 0.25, 0.25, 0.25]
    fields = {
        "review_time_r_bucket_count": BUCKET_COUNT,
        "review_time_s_bucket_count": 1,
        "review_time_again_seconds": per_grade[0],
        "review_time_hard_seconds": per_grade[1],
        "review_time_good_seconds": per_grade[2],
        "review_time_easy_seconds": per_grade[3],
        "review_time_sample_counts": sample_counts,
        "review_time_again_coeffs": list(coeffs[0]),
        "review_time_hard_coeffs": list(coeffs[1]),
        "review_time_good_coeffs": list(coeffs[2]),
        "review_time_easy_coeffs": list(coeffs[3]),
        "review_time_grade_weights": weights,
        "review_time_transition_probs": [w for _ in range(4) for w in weights],
        "review_time_transition_counts": [0] * 16,
        "review_time_success_grade_probs": [p for b in range(BUCKET_COUNT) for p in _success_probabilities(b, success_counts[b])],
        "review_time_success_grade_counts": [int(sum(c)) for c in success_counts],
    }
    return ReviewModel(grade_seconds, probabilities, fields)  # type: ignore[arg-type]


# ---- the request -------------------------------------------------------------------------------


@dataclass
class Request:
    """The fields of the fork's `SimulateFsrsReviewRequest` the simulations read."""

    search: str = ""
    days_to_simulate: int = 365
    new_limit: int = 0
    review_limit: int = 0
    max_interval: int = 36500
    new_cards_ignore_review_limit: bool = False
    review_order: int = 0
    suspend_after_lapse_count: int | None = None
    params: list[float] = field(default_factory=list)
    historical_retention: float = 0.0
    desired_retention: float = 0.9
    workload_preset_label: str = ""
    rwkv_workload_sample_limit: int = 0
    rwkv_workload_target_step: int = 1
    rwkv_workload_state_update_interval: int = 1
    # rwkv_comparison: None, or (learner, scenario, repetitions, compare_both_learners)
    comparison: tuple[int, int, int, bool] | None = None


def request_from(value: Any) -> Request:
    """A Request from the fork's message, stock Anki's (without the fork's
    fields), a mapping with the fork's field names, or a Request."""
    if isinstance(value, Request):
        return value
    get: Callable[[str, Any], Any]
    if isinstance(value, Mapping):
        get = lambda name, default: value.get(name, default)  # noqa: E731
    else:

        def get(name: str, default: Any) -> Any:
            if name in ("suspend_after_lapse_count", "rwkv_comparison") and hasattr(value, "HasField"):
                try:
                    if not value.HasField(name):
                        return None
                except ValueError:
                    return None
            return getattr(value, name, default)

    comparison = get("rwkv_comparison", None)
    if comparison is not None:
        cget = (lambda n, d: comparison.get(n, d)) if isinstance(comparison, Mapping) else (lambda n, d: getattr(comparison, n, d))
        comparison = (int(cget("learner", 0) or 0), int(cget("scenario", 0) or 0), int(cget("repetitions", 0) or 0), bool(cget("compare_both_learners", False)))
    lapses = get("suspend_after_lapse_count", None)
    return Request(
        search=str(get("search", "") or ""),
        days_to_simulate=int(get("days_to_simulate", 365) or 0),
        new_limit=int(get("new_limit", 0) or 0),
        review_limit=int(get("review_limit", 0) or 0),
        max_interval=int(get("max_interval", 36500) or 0),
        new_cards_ignore_review_limit=bool(get("new_cards_ignore_review_limit", False)),
        review_order=int(get("review_order", 0) or 0),
        suspend_after_lapse_count=None if lapses is None else int(lapses),
        params=[float(x) for x in (get("params", ()) or ())],
        historical_retention=float(get("historical_retention", 0.0) or 0.0),
        desired_retention=float(get("desired_retention", 0.9) or 0.0),
        workload_preset_label=str(get("workload_preset_label", "") or ""),
        rwkv_workload_sample_limit=int(get("rwkv_workload_sample_limit", 0) or 0),
        rwkv_workload_target_step=int(get("rwkv_workload_target_step", 1) or 0),
        rwkv_workload_state_update_interval=int(get("rwkv_workload_state_update_interval", 1) or 0),
        comparison=comparison,
    )


# ---- the cards (the fork's backend rows and `_rwkv_simulation_inputs`) ------------------------


class Input(NamedTuple):
    card: int
    spec: dict[str, Any]  # the card as the engine's workload requests take it
    batch: int  # the preset's batch size: the fork's inputs come grouped by it
    new: bool
    queue: int
    due: int
    home: int  # the card's own deck


def fsrs_parameters(conf: Mapping[str, Any]) -> list[float]:
    """The preset's FSRS-6 parameters as stored (the fork resolves the
    preset's own version; FSRS-7 is not here), [] for none."""
    for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights"):
        value = conf.get(key)
        if value:
            return [float(x) for x in value]
    return []


def _memory(data: Any) -> tuple[float, float, float] | None:
    if not data or '"s"' not in data:
        return None
    try:
        parsed = json.loads(data)
    except ValueError:
        return None
    s, d = parsed.get("s"), parsed.get("d")
    if isinstance(s, (int, float)) and isinstance(d, (int, float)):
        return (float(s), float(d), float(s))
    return None


def inputs(col: Any, search: str, *, include_new: bool, comparison: bool = False, include_disabled: bool = False, enabled_by_default: bool = False, now: float | None = None) -> list[Input]:
    """The new cards and the review cards with a last review the search finds,
    as the fork's simulations take them, in the fork's order."""
    now_s = int(time.time() if now is None else now)
    found = set(col.find_cards(search)) if search else set(col.db.list("select id from cards"))
    include_new = include_new or searches.includes_new(search)
    today = int(col.sched.today)
    next_day_at = int(col.sched.day_cutoff)
    configs = {int(conf["id"]): conf for conf in col.decks.all_config()}
    decks = {int(deck["id"]): deck for deck in col.decks.all()}
    queues = "(type in (1, 2, 3) and queue = 2)" + (" or (type = 0 and queue = 0)" if include_new else "")
    cols = "id, nid, did, odid, type, queue, due, odue, ivl, factor, reps, lapses, data"
    if search and len(found) <= 5000:
        if not found:
            rows = []
        else:
            id_list = ",".join(str(int(c)) for c in found)
            rows = col.db.all(f"select {cols} from cards where id in ({id_list}) and ({queues}) order by id")
    else:
        rows = [row for row in col.db.all(f"select {cols} from cards where {queues} order by id") if row[0] in found]
    last = searches._last_review_secs(col, [(row[0], row[12]) for row in rows if row[4] != 0])
    grouped: dict[int, list[Input]] = {}
    for cid, nid, did, odid, ctype, queue, due, odue, ivl, factor, reps, lapses, data in rows:
        home = int(odid or did)
        deck = decks.get(home)
        if deck is None or deck.get("dyn"):
            continue
        conf = configs.get(int(deck.get("conf", 1))) or configs.get(1)
        if conf is None:
            continue
        rules = settings.preset_settings(conf, enabled_by_default)
        if not (rules.enabled or settings.curve_enabled(conf)) and not include_disabled:
            continue
        if ctype == 0:
            elapsed_seconds = max(0, now_s - cid // 1000)
            elapsed_days = elapsed_seconds // 86_400
        else:
            lrt = last.get(cid)
            if lrt is None:
                continue  # no elapsed days: not simulated (`_rwkv_simulation_inputs`)
            elapsed_days = max(0, next_day_at - lrt) // 86_400
            elapsed_seconds = max(0, now_s - lrt)
        own_due = odue if odid else due
        spec: dict[str, Any] = {
            "card": cid,
            "note": nid,
            "deck": home,
            "preset": int(conf.get("id", 1)),
            "state": "new" if ctype == 0 else ("learning" if ctype == 1 else "relearning" if ctype == 3 else "review"),
            "day": today,
            "elapsed_days": elapsed_days,
            "elapsed_seconds": elapsed_seconds,
            "target": reschedule.target_of(deck, conf),
            "enforce_grade_order": settings.enforce_grade_order(conf),
            "ivl": ivl,
            "factor": factor,
            "reps": reps,
            "lapses": lapses,
        }
        if comparison:
            spec["due_day"] = own_due - today
            spec["fsrs_memory"] = None if ctype == 0 else _memory(data)
            spec["fsrs_parameters"] = fsrs_parameters(conf)
            spec["historical_retention"] = float(conf.get("historicalRetention", 0.9))
        grouped.setdefault(rules.batch_size, []).append(Input(cid, spec, rules.batch_size, ctype == 0, queue, own_due, home))
    return [item for batch in grouped.values() for item in batch]


def sample(items: Sequence[Input], limit: int) -> list[Input]:
    """The fork's `_sample_rwkv_simulation_inputs`: evenly by card id."""
    if limit <= 0 or len(items) <= limit:
        return list(items)
    ordered = sorted(items, key=lambda item: item.card)
    total = len(ordered)
    if limit == 1:
        return [ordered[total // 2]]
    return [ordered[round(index * (total - 1) / (limit - 1))] for index in range(limit)]


def target_drs(min_dr: int, max_dr: int, step: int) -> list[int]:
    if min_dr > max_dr:
        return []
    values = list(range(min_dr, max_dr + 1, max(1, int(step))))
    if values[-1] != max_dr:
        values.append(max_dr)
    return values


def progress_total(step: int) -> int:
    drs = target_drs(MIN_DR, MAX_DR, step)
    return len(drs) + 1 if drs else 0


def sampled_limit(limit: int, scale: float) -> int:
    if limit <= 0:
        return 0
    if scale <= 1.0:
        return limit
    return max(1, int(round(limit / scale)))


def review_count_cap(review_limit: int, new_limit: int, days: int) -> int:
    return min(2**32 - 1, (max(0, review_limit) + max(0, new_limit)) * max(0, days))


# ---- what a simulation answers (the fork's SimulateFsrsWorkloadResponse, as a dict) -------------


def empty_response() -> dict[str, Any]:
    return {"cost": {}, "memorized": {}, "weighted_memorized": {}, "review_count": {}, "reviewless_end_memorized": 0.0, "reviewless_end_weighted_memorized": 0.0}


def apply_output(response: dict[str, Any], output: Mapping[str, Any]) -> None:
    """`_apply_rwkv_workload_output`: the engine's reply into the response."""
    response["reviewless_end_memorized"] = float(output["reviewless_end_memorized"])
    response["reviewless_end_weighted_memorized"] = float(output["reviewless_end_weighted_memorized"])
    for dr, memorized, weighted, cost, reviews in output["points"]:
        response["memorized"][int(dr)] = float(memorized)
        response["weighted_memorized"][int(dr)] = float(weighted)
        response["cost"][int(dr)] = float(cost)
        response["review_count"][int(dr)] = int(reviews)


def scale_response(response: dict[str, Any], scale: float, cap: int | None = None) -> None:
    """`_scale_rwkv_workload_response`."""
    if scale != 1.0:
        response["reviewless_end_memorized"] *= scale
        response["reviewless_end_weighted_memorized"] *= scale
        for name in ("memorized", "weighted_memorized", "cost"):
            for key, value in list(response[name].items()):
                response[name][key] = value * scale
    for key, value in list(response["review_count"].items()):
        count = max(0, int(round(value * scale)))
        if cap is not None:
            count = min(count, cap)
        response["review_count"][key] = min(2**32 - 1, count)


# ---- the engine a simulation runs in -----------------------------------------------------------


def curve_available(session: Any) -> bool:
    """The fork's `rwkv_workload_simulation_available`: the model has a curve."""
    return session is not None and getattr(session, "model", None) in CURVE_KINDS


def copy_engine(session: Any, log_name: str = "workload-engine.log") -> Any:
    """A second engine with the running one's state: every answer given so
    far, read from a file the running engine writes (and which is removed
    at once). Raises ValueError with the fork's words where there is none."""
    from .engine import Engine

    if session is None:
        raise ValueError(NOT_AVAILABLE)
    if not curve_available(session):
        raise Unavailable(NEEDS_CURVE)
    with session._busy:
        if not session.ready or session.engine is None:
            raise ValueError(NOT_READY)
        session.sync_for_search()  # every answer is in the engine before its state is copied
        if os.name != "nt" and session.count == session.saved_count and not session._saved_ahead and os.path.exists(session.state_path):
            path = session.state_path
            remove = False
        else:
            path = os.path.join(session.state_dir, f"workload-{os.getpid()}-{threading.get_ident()}.state")
            session.engine.save(path)
            remove = True
        model, precision, day0, instant, folder = session.model, session.config["precision"], session.day0, session.instant_model, session.state_dir
    try:
        engine = Engine(model, precision, day0, log_path=os.path.join(folder, log_name), run_dir=folder, instant_model=instant)
        try:
            engine.load(path)
        except Exception:
            engine.close(wait=0)
            raise
    finally:
        if remove:
            try:
                os.remove(path)
            except OSError:
                pass
    return engine


# ---- the simulations ---------------------------------------------------------------------------

Progress = Callable[[int, int], None]


def _now_ms() -> int:
    """When the cards are asked about (the tests hold it still)."""
    return int(time.time() * 1000)


def simulation_settings(request: Request, scale: float, model: ReviewModel) -> dict[str, Any]:
    """What the fork passes to `simulate_workload_from_warm_up` (sampled limits)."""
    return {
        "min_dr": MIN_DR,
        "max_dr": MAX_DR,
        "step": max(1, request.rwkv_workload_target_step or 1),
        "days": max(0, request.days_to_simulate),
        "review_limit": sampled_limit(max(0, request.review_limit), scale),
        "new_limit": sampled_limit(max(0, request.new_limit), scale),
        "new_cards_ignore_review_limit": bool(request.new_cards_ignore_review_limit),
        "max_interval": max(1, request.max_interval),
        "review_order": int(request.review_order),
        # (the fork reads the field without asking whether it is set: 0 when it is not)
        "suspend_after_lapses": request.suspend_after_lapse_count or 0,
        "state_update_interval": max(1, request.rwkv_workload_state_update_interval or 1),
        **model.engine_settings(),
    }


def simulate(col: Any, engine: Any, request: Request, *, progress: Progress | None = None, enabled_by_default: bool = False, now_ms: int | None = None, model: ReviewModel | None = None) -> dict[str, Any]:
    """The fork's `simulate_rwkv_workload` on `engine`: the response as a dict."""
    tell = progress or (lambda _c, _t: None)
    now_ms = _now_ms() if now_ms is None else now_ms
    everything = inputs(col, request.search, include_new=request.new_limit > 0, enabled_by_default=enabled_by_default, now=now_ms / 1000)
    chosen = sample(everything, max(0, request.rwkv_workload_sample_limit))
    scale = len(everything) / len(chosen) if chosen else 1.0
    response = empty_response()
    tell(0, 0)
    if not chosen:
        return response
    model = model or review_model(review_model_rows(col))
    response.update({key: (list(value) if isinstance(value, list) else value) for key, value in model.fields.items()})
    line = simulation_settings(request, scale, model)
    total = progress_total(line["step"])
    tell(0, total)
    output = engine.simulate_workload([item.spec for item in chosen], now_ms, progress=lambda reply: tell(int(reply.get("current", 0)), int(reply.get("total", 0))), timeout=_TIMEOUT, **line)
    apply_output(response, output)
    cap = review_count_cap(request.review_limit, request.new_limit if request.new_cards_ignore_review_limit else 0, max(0, request.days_to_simulate))
    scale_response(response, scale, cap)
    tell(total, total)
    response["inputs"] = {"total": len(everything), "sampled": len(chosen), "scale": scale}
    return response


def background(col: Any, sampled: set[int], today: int, next_day_at: int, presets: Mapping[int, int] | None = None, reviews: Sequence[history.Review] | None = None) -> list[dict[str, Any]]:
    """The fork's `_rwkv_comparison_background`: the answers of the last 365
    whole days to other cards, each with the model's inputs of the history
    walk (its day and elapsed time), to be repeated as they fell in the day,
    beside the card's latest real answer."""
    reviews = history.reviews(col) if reviews is None else reviews
    presets = history.deck_presets(col) if presets is None else presets
    zero = history.day0(col)
    day_of = lambda ms: max(0, (ms // 1000 - zero) // 86_400)  # noqa: E731 (the engine's day_offset)
    last_seen: dict[int, int] = {}
    walked = []
    latest: dict[int, tuple[int, int, int, int, int]] = {}
    for r in reviews:
        day = day_of(r.id)
        before = last_seen.get(r.card)
        if before is not None:
            elapsed_days, elapsed_seconds = max(0, day - day_of(before)), max(0, (r.id - before) // 1000)
        elif r.kind == 0 and 100_000_000_000 < r.card <= r.id:
            elapsed_seconds = max(0, (r.id - r.card) // 1000)
            elapsed_days = elapsed_seconds // 86_400
        else:
            elapsed_days = elapsed_seconds = -1
        last_seen[r.card] = r.id
        walked.append((r, day, elapsed_days, elapsed_seconds))
        latest[r.card] = (day - today, r.id // 1000, r.note, r.deck, presets.get(r.deck, 1))
    start = today - 365
    day_start = next_day_at - 86_400
    out = []
    for r, day, elapsed_days, elapsed_seconds in walked:
        if r.card in sampled or day < start or day >= today:
            continue
        last_day, last_seconds, note, deck, preset = latest[r.card]
        out.append(
            {
                "card": r.card,
                "note": note,
                "deck": deck,
                "preset": preset,
                "rating": r.rating,
                "ms": r.ms,
                "kind": history.KINDS[r.kind],
                "day_offset": today,
                "elapsed_days": elapsed_days,
                "elapsed_seconds": elapsed_seconds,
                "pattern_day": day - start,
                "second_of_day": (r.id // 1000 - day_start) % 86_400,
                "last_review_day": last_day,
                "last_review_second": last_seconds - day_start,
            }
        )
    return out


def comparison_cards(items: Sequence[Input], request: Request) -> list[dict[str, Any]]:
    """The fork's rows for `compare_workloads_from_warm_up`: a preset's
    parameters, else the request's; the preset's historical retention, else
    the request's, else 0.9."""
    out = []
    for item in items:
        spec = dict(item.spec)
        spec["fsrs_parameters"] = spec.get("fsrs_parameters") or list(request.params)
        spec["historical_retention"] = spec.get("historical_retention") or request.historical_retention or 0.9
        out.append(spec)
    return out


def comparison_settings(request: Request, learner: int, scale: float, model: ReviewModel, background_reviews: list[dict[str, Any]]) -> dict[str, Any]:
    _learner, scenario, repetitions, _both = request.comparison or (0, 0, 1, False)
    return {
        "min_dr": MIN_DR,
        "max_dr": MAX_DR,
        "step": max(1, request.rwkv_workload_target_step),
        "days": int(request.days_to_simulate),
        "review_limit": float(request.review_limit) / scale,
        "new_limit": float(request.new_limit) / scale,
        "new_cards_ignore_review_limit": bool(request.new_cards_ignore_review_limit),
        "max_interval": max(1, int(request.max_interval)),
        "review_order": int(request.review_order),
        "suspend_after_lapses": request.suspend_after_lapse_count,
        "learner": "rwkv" if learner == LEARNER_RWKV else "fsrs",
        "scenario": SCENARIOS[scenario] if 0 <= scenario < len(SCENARIOS) else SCENARIOS[0],
        "repetitions": max(1, int(repetitions)),
        "output_scale": scale,
        **model.engine_settings(),
        "background": background_reviews,
    }


SCORES = ("fsrs_scored_by_fsrs", "rwkv_scored_by_fsrs", "fsrs_scored_by_rwkv", "rwkv_scored_by_rwkv")


def compare(col: Any, engine: Any, request: Request, *, progress: Progress | None = None, enabled_by_default: bool = False, now_ms: int | None = None, model: ReviewModel | None = None, reviews: Sequence[history.Review] | None = None) -> dict[str, Any]:
    """The fork's `compare_rwkv_and_fsrs_workload` on `engine`: its
    `RwkvComparisonResponse` as a dict."""
    tell = progress or (lambda _c, _t: None)
    now_ms = _now_ms() if now_ms is None else now_ms
    learner, _scenario, repetitions, both = request.comparison or (0, 0, 1, False)
    everything = inputs(col, request.search, include_new=request.new_limit > 0, comparison=True, enabled_by_default=enabled_by_default, now=now_ms / 1000)
    chosen = sample(everything, max(0, request.rwkv_workload_sample_limit))
    response: dict[str, Any] = {"total_cards": len(everything), "sampled_cards": len(chosen), "estimated_fsrs_states": 0, "background_reviews": 0}
    learners = [learner]
    if both:
        learners.append(LEARNER_FSRS if learner == LEARNER_RWKV else LEARNER_RWKV)
        response["other_learner"] = {"total_cards": len(everything), "sampled_cards": len(chosen), "estimated_fsrs_states": 0, "background_reviews": 0}
    results = [response] + ([response["other_learner"]] if both else [])
    if not chosen:
        for result in results:
            for name in ("fsrs", "rwkv", *SCORES):
                result[name] = empty_response()
        return response
    scale = len(everything) / len(chosen)
    model = model or review_model(review_model_rows(col))
    repetitions = max(1, int(repetitions))
    if repetitions > 100:
        raise ValueError("Comparison repetitions must be between 1 and 100")
    count = len(target_drs(MIN_DR, MAX_DR, max(1, request.rwkv_workload_target_step)))
    per_learner = 1 + count * repetitions * 2
    total = per_learner * len(learners)
    tell(0, total)
    cards = comparison_cards(chosen, request)
    timing = col.sched._timing_today()
    replayed = background(col, {item.card for item in chosen}, int(timing.days_elapsed), int(timing.next_day_at), reviews=reviews)
    for index, (which, result) in enumerate(zip(learners, results)):
        line = comparison_settings(request, which, scale, model, replayed)
        tell(index * per_learner, total)  # (a Cancel that came while the engine had nothing to stop is heard here)
        reply = engine.compare_workloads(cards, now_ms, progress=lambda r, index=index: tell(index * per_learner + int(r.get("current", 0)), total), timeout=_TIMEOUT, **line)
        for name in SCORES:
            result[name] = empty_response()
            apply_output(result[name], reply[name])
        source = ("fsrs_scored_by_rwkv", "rwkv_scored_by_rwkv") if which == LEARNER_RWKV else ("fsrs_scored_by_fsrs", "rwkv_scored_by_fsrs")
        result["fsrs"] = json.loads(json.dumps(result[source[0]]), object_hook=_int_keys)
        result["rwkv"] = json.loads(json.dumps(result[source[1]]), object_hook=_int_keys)
        result["estimated_fsrs_states"] = int(reply["estimated_fsrs_states"])
        result["background_reviews"] = len(replayed)
    tell(total, total)
    return response


def _int_keys(mapping: dict[str, Any]) -> dict[Any, Any]:
    return {int(k) if k.isdigit() else k: v for k, v in mapping.items()}


# ---- the requests of the deck options' comparison, one for each preset (simulator-workload.ts) -----


def escape_search_text(text: str) -> str:
    """The page's `escapeSearchText` (ts/routes/deck-options/lib.ts)."""
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("*", "\\*").replace("_", "\\_").replace(":", "\\:")


def subtree_presets(col: Any, deck_id: int) -> list[dict[str, Any]]:
    """The presets of the deck and its subdecks (`subtreeConfigIds`), by name."""
    ids = {int(col.decks.get(did).get("conf", 1)) for did in col.decks.deck_and_child_ids(deck_id) if col.decks.get(did) and not col.decks.get(did).get("dyn")}
    configs = [col.decks.get_config(conf_id) for conf_id in ids]
    return sorted((conf for conf in configs if conf), key=lambda conf: str(conf.get("name", "")))


def preset_requests(col: Any, deck_id: int, base: Request) -> list[tuple[str, Request]]:
    """`workloadRequests("rwkv")`: the base request for each preset of the
    deck's tree, named "<preset> (RWKV)"."""
    deck = col.decks.get(deck_id)
    out = []
    for conf in subtree_presets(col, deck_id):
        name = str(conf.get("name", ""))
        request = Request(**{**base.__dict__})
        request.params = fsrs_parameters(conf)
        request.desired_retention = float(conf.get("desiredRetention", 0.9))
        request.search = f'deck:"{escape_search_text(deck["name"])}" preset:"{escape_search_text(name)}" -is:suspended'
        request.workload_preset_label = name
        request.historical_retention = float(conf.get("historicalRetention", 0.9))
        out.append((f"{name} (RWKV)", request))
    return out


# ---- one simulation at a time, in the background (the fork's RwkvWorkloadJob) -------------------


@dataclass
class Job:
    cancel: threading.Event = field(default_factory=threading.Event)
    done: bool = False
    result: Any = None
    error: str | None = None
    current: int = 0
    total: int = 0
    engine: Any = None
    started: float = field(default_factory=time.monotonic)
    seconds: float = 0.0


class Jobs:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.job: Job | None = None

    def start(self, work: Callable[[Job], Any]) -> Job:
        """Cancels the running one, then runs `work(job)` in a thread."""
        self.cancel()
        job = Job()
        with self._lock:
            self.job = job

        def run() -> None:
            try:
                job.result = work(job)
            except Exception as err:
                job.error = INTERRUPTED if job.cancel.is_set() else (str(err) or type(err).__name__)
            finally:
                engine, job.engine = job.engine, None
                if engine is not None:
                    engine.close(wait=0)
                job.seconds = time.monotonic() - job.started
                job.done = True

        threading.Thread(target=run, name="rwkv-workload-simulation", daemon=True).start()
        return job

    def progress(self, job: Job, current: int, total: int) -> None:
        if job.cancel.is_set():
            raise InterruptedError(INTERRUPTED)
        job.current, job.total = max(0, int(current)), max(0, int(total))

    def cancel(self) -> None:
        with self._lock:
            job = self.job
        if job is not None and not job.done:
            job.cancel.set()
            engine = job.engine
            if engine is not None:
                # The copy holds nothing to keep: it is stopped outright. (Its `cancel`
                # request is heard only where the fork's function reports progress,
                # which for a comparison of a whole collection can be many seconds
                # apart.) The job's request then ends with "the engine stopped"; a
                # Cancel before the engine was there is heard by the job itself, before
                # each request.
                try:
                    engine.close(wait=0)
                except Exception:
                    pass

    def state(self) -> tuple[int, int]:
        job = self.job
        return (0, 0) if job is None else (job.current, job.total)

    def result(self) -> Any:
        """None while running; raises ValueError with what went wrong."""
        job = self.job
        if job is None:
            raise ValueError(NOT_STARTED)
        if not job.done:
            return None
        if job.error is not None:
            raise ValueError(job.error)
        return job.result


def run(job: Job, jobs: Jobs, col: Any, session: Any, request: Request, *, enabled_by_default: bool = False) -> dict[str, Any]:
    """A simulation or a comparison (by `request.comparison`) on a copy of
    the session's engine."""
    jobs.progress(job, 0, 0)
    job.engine = copy_engine(session)
    if job.cancel.is_set():  # (cancelled while the copy was being made)
        raise InterruptedError(INTERRUPTED)
    tell = lambda current, total: jobs.progress(job, current, total)  # noqa: E731
    if request.comparison is not None:
        return compare(col, job.engine, request, progress=tell, enabled_by_default=enabled_by_default)
    return simulate(col, job.engine, request, progress=tell, enabled_by_default=enabled_by_default)


# ---- the forecast of the coming days (Curve; `forecast_rwkv_workload`) ---------------------------

FORECAST_SCHEDULERS = {0: "rwkv", 1: "fsrs", 2: "sm2"}
BAND_KEYS = ("mean", "p1", "p5", "p50", "p95", "p99")
METRICS = ("due", "done", "new", "lapses", "seconds")


def _forecast_group(deck: Mapping[str, Any] | None, deck_id: int, conf: Mapping[str, Any], today: int) -> dict[str, int]:
    def per_day(section: str, default: int) -> int:
        value = conf.get(section)
        limit = value.get("perDay") if isinstance(value, dict) else None
        return max(0, int(limit)) if isinstance(limit, (int, float)) and not isinstance(limit, bool) else default

    def done_today(key: str) -> int:
        value = deck.get(key) if isinstance(deck, Mapping) else None
        if isinstance(value, (list, tuple)) and len(value) == 2 and value[0] == today:
            return max(0, int(value[1]))
        return 0

    return {"group": deck_id, "review_limit": per_day("rev", 9999), "new_limit": per_day("new", 20), "reviews_done_today": done_today("revToday"), "new_done_today": done_today("newToday")}


def instant_in_use(col: Any, enabled_by_default: bool) -> bool:
    return any(settings.preset_settings(conf, enabled_by_default).enabled for conf in col.decks.all_config())


def forecast(col: Any, engine: Any, *, search: str = "", days: int = 30, paths: int = 200, seed: int = 0, state_update_interval: int = 1, fast: bool = False, max_interval: int = 36500, progress: Progress | None = None, enabled_by_default: bool = False, now_ms: int | None = None, model: ReviewModel | None = None) -> dict[str, Any]:
    """The fork's `forecast_rwkv_workload` for collections without
    RWKV-Instant (its Curve forecast): each card by its preset's scheduler
    (RWKV, else FSRS where it is on, else SM-2) at its deck's desired
    retention, with each deck's limits."""
    started = time.monotonic()
    now_ms = _now_ms() if now_ms is None else now_ms
    today = int(col.sched.today)
    items = inputs(col, search, include_new=True, comparison=True, include_disabled=True, enabled_by_default=enabled_by_default, now=now_ms / 1000)
    decks = {int(deck["id"]): deck for deck in col.decks.all()}
    configs = {int(conf["id"]): conf for conf in col.decks.all_config()}
    all_cfg = col.all_config()
    fsrs_on = bool(all_cfg.get("fsrs", False))
    ignore = bool(all_cfg.get("newCardsIgnoreReviewLimit", False))
    groups: dict[int, dict[str, int]] = {}
    home_info: dict[int, tuple[dict[str, Any], str]] = {}
    cards = []
    counts: dict[str, int] = {}
    for item in items:
        info = home_info.get(item.home)
        if info is None:
            deck = decks.get(item.home)
            conf = (configs.get(int(deck.get("conf", 1))) or configs.get(1)) if deck and not deck.get("dyn") else col.decks.config_dict_for_deck_id(item.home)
            if conf is None:
                conf = col.decks.config_dict_for_deck_id(item.home)
            active = settings.preset_settings(conf, enabled_by_default).enabled or settings.curve_enabled(conf)
            scheduler = "rwkv" if active else "fsrs" if fsrs_on else "sm2"
            info = home_info[item.home] = (conf, scheduler)
        conf, scheduler = info
        if item.home not in groups:
            groups[item.home] = _forecast_group(decks.get(item.home), item.home, conf, today)
        retention = item.spec["target"]
        if not (_probability(retention) and 0 < retention < 1):
            retention = conf.get("desiredRetention")
        if not (_probability(retention) and 0 < retention < 1):
            retention = 0.9
        if item.new:
            due_day: int | None = 0
        elif item.queue in (2, 3):
            due_day = max(0, item.due - today)
        else:
            due_day = None
        spec = dict(item.spec)
        spec.update(due_day=due_day, group=item.home, desired_retention=float(retention), scheduler=scheduler, historical_retention=spec.get("historical_retention") or 0.9)
        cards.append(spec)
        counts[scheduler] = counts.get(scheduler, 0) + 1
    output: dict[str, Any] = {"paths": paths, "days": [], "groups": [], "estimated_fsrs_states": 0}
    if cards:
        model = model or review_model(review_model_rows(col))
        tell = progress or (lambda _c, _t: None)
        output = engine.forecast_workload(
            cards,
            now_ms,
            progress=lambda reply: tell(int(reply.get("current", 0)), int(reply.get("total", 0))),
            timeout=_TIMEOUT,
            days=days,
            paths=paths,
            seed=int(seed) & 0xFFFFFFFF,
            groups=list(groups.values()),
            default_review_limit=9999,
            default_new_limit=0,
            new_cards_ignore_review_limit=ignore,
            max_interval=max_interval,
            review_order=0,
            suspend_after_lapses=None,
            state_update_interval=state_update_interval,
            single_step_answers=bool(fast),
            **model.engine_settings(),
        )
    result: dict[str, Any] = {
        "version": 1,
        "days": int(days),
        "paths": int(output["paths"]),
        "seed": int(seed),
        "cards": len(cards),
        "cards_by_scheduler": counts,
        "estimated_fsrs_states": int(output["estimated_fsrs_states"]),
        "daily": [{"day": int(row["day"]), **{metric: dict(zip(BAND_KEYS, map(float, row[metric]))) for metric in METRICS}} for row in output["days"]],
        "groups": [{"deck_id": int(group["group"]), "due_mean": [float(v) for v in group["due_mean"]], "done_mean": [float(v) for v in group["done_mean"]], "new_mean": [float(v) for v in group["new_mean"]]} for group in output["groups"]],
    }
    result["elapsed_ms"] = (time.monotonic() - started) * 1000
    result["state_update_interval"] = max(1, int(state_update_interval))
    result["fast"] = bool(fast)
    result["model"] = "curve"
    return result
