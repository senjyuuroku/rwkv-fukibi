"""The fork's FSRS tools in the deck options, worked out without its backend.

- `new_card_intervals`: the FSRS card's "New card intervals at graduation"
  table. The fork asks its backend (`GetFsrsNewCardIntervals`,
  rslib/src/scheduler/service/mod.rs): the answers to a new card that stands
  at its last learning step, and what follows Again and Good. Here the same
  steps are taken in Python: FSRS-6 as the fork's fsrs-rs computes it
  (model_v6.rs, in single precision), and the fork's answer states
  (rslib/src/scheduler/states: learning.rs, review.rs, button_intervals.rs,
  steps.rs, fuzz.rs), without fuzz or load balancer, as the fork's preview
  has them. The labels are Anki's own (`describe_next_states`).
- `copy_schedule`: "Apply Schedule to All Presets" (apply-schedule.ts),
  applied to the presets of a deck options save.
- `maximum_interval_*`: the fork's text form of "Maximum interval" (`1y`).

FSRS-7 is not here: the fork's numbers for an FSRS-7 preset are FSRS-7's.
Nothing is written to the collection by this module.
"""

from __future__ import annotations

import copy
import json
import math
import struct
from typing import Any, Iterable, NamedTuple

# ---- single precision, as the fork's Rust computes ------------------------------

_F32 = struct.Struct("f")
_F32_MAX = 3.4028234663852886e38


def f32(value: float) -> float:
    if value != value:
        return value
    if value > _F32_MAX:
        return math.inf
    if value < -_F32_MAX:
        return -math.inf
    return _F32.unpack(_F32.pack(value))[0]


def _round(value: float) -> float:
    """Rust's `f32::round`: halves away from zero."""
    if not math.isfinite(value):
        return value
    return math.floor(value + 0.5) if value >= 0 else -math.floor(-value + 0.5)


def _u32(value: float) -> int:
    """Rust's `as u32`: truncated, negative and NaN to 0."""
    if value != value or value <= 0:
        return 0
    if not math.isfinite(value) or value >= 0xFFFFFFFF:
        return 0xFFFFFFFF
    return int(value)


def _pow(a: float, b: float) -> float:
    try:
        return f32(math.pow(a, b))
    except (OverflowError, ValueError):
        return math.inf if a > 1 else 0.0


def _exp(a: float) -> float:
    try:
        return f32(math.exp(a))
    except OverflowError:
        return math.inf


# ---- FSRS-6, as the fork's fsrs-rs (src/model_v6.rs, model.rs) -----------------------

FSRS6_DEFAULT_PARAMETERS = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
    1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
]  # fmt: skip
S_MIN, S_MAX, D_MIN, D_MAX = f32(0.0001), 36_500.0, 1.0, 10.0
INIT_S_MAX = 100.0
FSRS5_DEFAULT_DECAY = 0.5


def usable(params: Iterable[float]) -> bool:
    """The fork's `params_usable_in_current_fsrs` for FSRS-6 (and older) sets."""
    values = list(params)
    return len(values) in (17, 19, 21) and all(math.isfinite(float(x)) for x in values)


def selected_parameters(fsrs_params_6: Iterable[float], fsrs_params_5: Iterable[float] = (), fsrs_params_4: Iterable[float] = ()) -> list[float]:
    """The parameters the fork's `fsrs_params()` takes for an FSRS-6 preset:
    the first usable of FSRS-6's, 5's, 4.5's, else FSRS-6's defaults."""
    for params in (fsrs_params_6, fsrs_params_5, fsrs_params_4):
        values = [f32(float(x)) for x in params]
        if usable(values):
            return values
    return [f32(x) for x in FSRS6_DEFAULT_PARAMETERS]


def model_parameters(selected: list[float]) -> list[float]:
    """`FSRS::new`: filled to 21 (check_and_fill_parameters_fsrs6) and clipped
    (clip_fsrs6_parameters, one relearning step, short-term on)."""
    w = [f32(x) for x in selected]
    if len(w) == 17:
        w[4] = f32(w[5] * 2.0 + w[4])
        inner = f32(w[5] * 3.0 + 1.0)
        w[5] = f32(f32(math.log(inner)) / 3.0) if inner > 0.0 else 0.001
        w[6] = f32(w[6] + 0.5)
        w += [0.0, 0.0, 0.0, FSRS5_DEFAULT_DECAY]
    elif len(w) == 19:
        w += [0.0, FSRS5_DEFAULT_DECAY]
    if len(w) != 21:
        raise ValueError(f"{len(w)} FSRS parameters")
    clamps = [
        (S_MIN, INIT_S_MAX), (S_MIN, INIT_S_MAX), (S_MIN, INIT_S_MAX), (S_MIN, INIT_S_MAX),
        (D_MIN, D_MAX), (0.001, 4.0), (0.001, 4.0), (0.001, 0.75), (0.0, 4.5), (0.0, 0.8),
        (0.001, 3.5), (0.001, 5.0), (0.001, 0.25), (0.001, 0.9), (0.0, 4.0), (0.0, 1.0),
        (1.0, 6.0), (0.0, 2.0), (0.0, 2.0), (0.01, 0.8), (0.1, 0.8),
    ]  # fmt: skip
    return [f32(min(max(x, f32(low)), f32(high))) for x, (low, high) in zip(w, clamps)]


class Memory(NamedTuple):
    stability: float
    difficulty: float


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _forgetting_curve(w: list[float], t: float, s: float) -> float:
    s = max(s, S_MIN)
    decay = f32(-w[20])
    factor = f32(_pow(0.9, f32(1.0 / decay)) - 1.0)
    t = _round(max(t, 0.0))
    return _pow(f32(f32(t / s) * factor + 1.0), decay)


def next_interval(w: list[float], stability: float, desired_retention: float) -> float:
    stability = max(stability, S_MIN)
    retention = _clamp(f32(desired_retention), f32(0.0001), f32(0.9999))
    decay = f32(-w[20])
    power = f32(1.0 / decay)
    factor = f32(_pow(0.9, power) - 1.0)
    return _clamp(f32(f32(stability / factor) * f32(_pow(retention, power) - 1.0)), 0.0, S_MAX)


def _init_difficulty(w: list[float], rating: int) -> float:
    return f32(f32(w[4] - _exp(f32(w[5] * (rating - 1)))) + 1.0)


def _next_state(w: list[float], state: Memory, delta_t: float, rating: int) -> Memory:
    delta_t = _round(max(delta_t, 0.0))
    s = _clamp(state.stability, S_MIN, S_MAX)
    d = _clamp(state.difficulty, D_MIN, D_MAX)
    r = _forgetting_curve(w, delta_t, s)
    if delta_t == 0.0:
        sinc = f32(_exp(f32(w[17] * f32(f32(rating - 3.0) + w[18]))) * _pow(s, f32(-w[19])))
        stability = f32(s * (max(sinc, 1.0) if rating >= 2 else sinc))
    elif rating == 1:
        new_s_min = f32(s / _exp(f32(w[17] * w[18])))
        new_s = f32(f32(f32(w[11] * _pow(d, f32(-w[12]))) * f32(_pow(f32(s + 1.0), w[13]) - 1.0)) * _exp(f32(f32(1.0 - r) * w[14])))
        stability = min(new_s, new_s_min)
    else:
        hard = w[15] if rating == 2 else 1.0
        easy = w[16] if rating == 4 else 1.0
        grown = f32(f32(f32(f32(f32(_exp(w[8]) * f32(11.0 - d)) * _pow(s, f32(-w[9]))) * f32(_exp(f32(f32(1.0 - r) * w[10])) - 1.0)) * hard) * easy)
        stability = f32(s * f32(grown + 1.0))
    stability = _clamp(stability, S_MIN, S_MAX)
    delta_d = f32(-w[6] * f32(rating - 3.0))
    new_d = f32(d + f32(f32(f32(10.0 - d) / 9.0) * delta_d))
    reverted = f32(f32(w[7] * _init_difficulty(w, 4)) + f32(f32(1.0 - w[7]) * new_d))
    return Memory(stability, _clamp(reverted, D_MIN, D_MAX))


class ItemState(NamedTuple):
    memory: Memory
    interval: float  # days, not rounded


def next_states(w: list[float], memory: Memory | None, desired_retention: float, days_elapsed: float) -> list[ItemState]:
    """`next_states_with_elapsed_days`: Again, Hard, Good, Easy."""
    out = []
    for rating in (1, 2, 3, 4):
        if memory is None:
            state = Memory(_clamp(w[rating - 1], S_MIN, S_MAX), _clamp(_init_difficulty(w, rating), D_MIN, D_MAX))
        else:
            state = _next_state(w, memory, days_elapsed, rating)
        out.append(ItemState(state, next_interval(w, state.stability, desired_retention)))
    return out


# ---- the fork's answer states (rslib/src/scheduler/states) ------------------------------

DAY = 86_400


class Learn(NamedTuple):
    remaining: int
    secs: int
    memory: Memory | None


class Review(NamedTuple):
    days: int
    memory: Memory | None


class Relearn(NamedTuple):
    learn: Learn
    review: Review


class FuzzConfig(NamedTuple):
    base: float = 1.0
    short: float = 0.15
    mid: float = 0.10
    long: float = 0.05


NO_FUZZ = FuzzConfig(0.0, 0.0, 0.0, 0.0)


def review_fuzz_config(stored: Any) -> FuzzConfig:
    """The fork's collection key `reviewFuzz` (F13); its defaults are Anki's ranges."""
    if not isinstance(stored, dict):
        return FuzzConfig()
    if stored.get("enabled", True) is False:
        return NO_FUZZ
    default = FuzzConfig()
    values = []
    for name, fallback in (("base", default.base), ("factor_short", default.short), ("factor_mid", default.mid), ("factor_long", default.long)):
        value = stored.get(name, fallback)
        values.append(f32(float(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback)
    return FuzzConfig(*values)


class Steps:
    """steps.rs: learning steps in minutes."""

    def __init__(self, minutes: Iterable[float]) -> None:
        self.steps = [f32(float(m)) for m in minutes]

    def _index(self, remaining: int) -> int | None:
        remaining %= 1000
        if remaining == 0 or not self.steps:
            return None
        total = len(self.steps)
        return min(max(total - remaining, 0), total - 1)

    def _secs(self, index: int) -> int | None:
        return _u32(f32(self.steps[index] * 60.0)) if 0 <= index < len(self.steps) else None

    def again(self) -> int | None:
        return self._secs(0)

    def hard(self, remaining: int) -> int | None:
        index = self._index(remaining)
        if index is None:
            return None
        current = self._secs(index)
        if current is None:
            current = self._secs(0)
        if current is None:
            return None
        if index != 0:
            return current
        following = self._secs(1)
        if following is not None:
            return _in_days((current + following) // 2)
        return _in_days(min(current * 3 // 2, current + DAY))

    def good(self, remaining: int) -> int | None:
        index = self._index(remaining)
        return None if index is None else self._secs(index + 1)

    def remaining_for_good(self, remaining: int) -> int:
        index = self._index(remaining)
        return 0 if index is None else max(len(self.steps) - (index + 1), 0)

    def remaining_for_failed(self) -> int:
        return len(self.steps)


def _in_days(secs: int) -> int:
    if secs > DAY:
        return _u32(_round(f32(secs / DAY))) * DAY
    return secs


class Context(NamedTuple):
    w: list[float]
    desired_retention: float
    learn_steps: Steps
    relearn_steps: Steps
    maximum_interval: int
    minimum_lapse_interval: int
    minimum_interval_secs: int
    short_term_with_steps: bool
    learning_queues_disabled: bool
    allow_short_term: bool
    fuzz: FuzzConfig

    def uses_learning_queues(self) -> bool:
        return not self.learning_queues_disabled

    def short_term_queue(self) -> bool:
        return self.allow_short_term and self.short_term_with_steps and self.uses_learning_queues()

    def min_max(self, minimum: int) -> tuple[int, int]:
        maximum = max(self.maximum_interval, 1)
        return min(max(minimum, 1), maximum), maximum


def _fuzz_delta(interval: float, fuzz: FuzzConfig) -> float:
    if interval < 2.5:
        return 0.0
    delta = fuzz.base
    for (start, end), factor in (((2.5, 7.0), fuzz.short), ((7.0, 20.0), fuzz.mid), ((20.0, _F32_MAX), fuzz.long)):
        delta = f32(delta + f32(factor * max(f32(min(interval, end) - start), 0.0)))
    return delta


def _fuzz_upper(interval: float, minimum: int, maximum: int, fuzz: FuzzConfig) -> int:
    """constrained_fuzz_bounds(...).1"""
    minimum = min(minimum, maximum)
    interval = _clamp(interval, float(minimum), float(maximum))
    delta = _fuzz_delta(interval, fuzz)
    lower = min(max(_u32(_round(f32(interval - delta))), minimum), maximum)
    upper = min(max(_u32(_round(f32(interval + delta))), minimum), maximum)
    if upper == lower and 2 < upper < maximum:
        upper = lower + 1
    return upper


def _minimum_review_fuzz_interval(interval: float, previous: int, maximum: int, fuzz: FuzzConfig) -> int:
    rounded = _u32(_round(interval))
    upper = _fuzz_upper(interval, 1, maximum, fuzz)
    if rounded > previous:
        return previous + 1
    if previous <= upper:
        return previous
    return 0


def _unfuzzed(interval: float, minimum: int, maximum: int) -> int:
    minimum = min(minimum, maximum)
    return min(max(_u32(_round(interval)), minimum), maximum)


def _button_intervals(ctx: Context, unrounded: list[float | None], previous_interval: int | None) -> list[tuple[str, int] | None]:
    """button_intervals.rs; `previous_interval` None: DayRule::Graduating."""
    sub_day = ctx.short_term_queue()
    previous_secs = 0
    previous_days: int | None = None
    out: list[tuple[str, int] | None] = [None] * 4
    for index, interval in enumerate(unrounded):
        if interval is None:
            continue
        if sub_day and interval < 0.5:
            secs = max(_u32(f32(interval * 86_400.0)), max(ctx.minimum_interval_secs, 1), previous_secs)
            previous_secs = secs
            out[index] = ("secs", secs)
            continue
        floor = 1 if previous_days is None else previous_days + 1
        if previous_interval is not None and index == 0:
            minimum, maximum = ctx.min_max(max(ctx.minimum_lapse_interval, floor))
            days = max(_u32(_round(_clamp(interval, float(minimum), float(maximum)))), 1)
        elif previous_interval is not None:
            minimum = max(_minimum_review_fuzz_interval(interval, previous_interval, ctx.maximum_interval, ctx.fuzz), floor)
            minimum, maximum = ctx.min_max(minimum)
            days = _unfuzzed(interval, minimum, maximum)
        else:
            minimum, maximum = ctx.min_max(floor)
            days = _unfuzzed(max(_round(interval), 1.0), minimum, maximum)
        previous_days = days
        out[index] = ("days", days)
    return out


def _graduate(remaining: int, interval: tuple[str, int], memory: Memory) -> Learn | Review:
    kind, value = interval
    return Learn(remaining, value, memory) if kind == "secs" else Review(value, memory)


def _learn_next(state: Learn, ctx: Context, fsrs: list[ItemState]) -> list[Any]:
    steps = ctx.learn_steps
    queues = ctx.uses_learning_queues()
    again_step = queues and steps.again() is not None
    hard_step = queues and steps.hard(state.remaining) is not None
    good_step = queues and steps.good(state.remaining) is not None
    intervals = _button_intervals(
        ctx,
        [None if again_step else fsrs[0].interval, None if hard_step else fsrs[1].interval, None if good_step else fsrs[2].interval, fsrs[3].interval],
        None,
    )
    if again_step:
        again: Any = Learn(steps.remaining_for_failed(), steps.again() or 0, fsrs[0].memory)
    else:
        again = _graduate(steps.remaining_for_failed(), intervals[0], fsrs[0].memory)  # type: ignore[arg-type]
    if hard_step:
        hard: Any = Learn(state.remaining, steps.hard(state.remaining) or 0, fsrs[1].memory)
    else:
        hard = _graduate(0, intervals[1], fsrs[1].memory)  # type: ignore[arg-type]
    if good_step:
        good: Any = Learn(steps.remaining_for_good(state.remaining), steps.good(state.remaining) or 0, fsrs[2].memory)
    else:
        good = _graduate(0, intervals[2], fsrs[2].memory)  # type: ignore[arg-type]
    easy = _graduate(0, intervals[3], fsrs[3].memory)  # type: ignore[arg-type]
    return [again, hard, good, easy]


def _review_next(state: Review, ctx: Context, fsrs: list[ItemState]) -> list[Any]:
    queues = ctx.uses_learning_queues()
    again_step = queues and ctx.relearn_steps.again() is not None
    intervals = _button_intervals(ctx, [None if again_step else fsrs[0].interval, fsrs[1].interval, fsrs[2].interval, fsrs[3].interval], state.days)
    minimum, maximum = ctx.min_max(ctx.minimum_lapse_interval)
    failed = _clamp(fsrs[0].interval, float(minimum), float(maximum))
    again_review = Review(max(_u32(_round(failed)), 1), fsrs[0].memory)
    delay = ctx.relearn_steps.again() if queues else None
    if delay is not None:
        again: Any = Relearn(Learn(ctx.relearn_steps.remaining_for_failed(), delay, fsrs[0].memory), again_review)
    elif intervals[0] is not None and intervals[0][0] == "secs":
        again = Relearn(Learn(ctx.relearn_steps.remaining_for_failed(), intervals[0][1], fsrs[0].memory), again_review)
    else:
        again = again_review

    def passing(interval: tuple[str, int] | None, memory: Memory) -> Any:
        assert interval is not None
        kind, value = interval
        if kind == "days":
            return Review(value, memory)
        return Relearn(Learn(0, value, memory), Review(1, memory))

    return [again, passing(intervals[1], fsrs[1].memory), passing(intervals[2], fsrs[2].memory), passing(intervals[3], fsrs[3].memory)]


def _follow(state: Any, ctx: Context) -> list[Any]:
    """`next_followup_states`: the four answers after `state`."""
    if isinstance(state, Learn):
        memory, elapsed = state.memory, 0.0 if state.secs == 0 else f32(state.secs / 86_400.0)
        return _learn_next(state, ctx, next_states(ctx.w, memory, ctx.desired_retention, elapsed))
    if isinstance(state, Review):
        return _review_next(state, ctx, next_states(ctx.w, state.memory, ctx.desired_retention, float(state.days)))
    # (a new card's answers are never a relearning state)
    raise ValueError("unexpected state")


class Preview(NamedTuple):
    base: list[Any]  # Again, Hard, Good, Easy for a new card at its last learning step
    after_again: list[Any]
    after_good: list[Any]


def preview(ctx: Context) -> Preview:
    first = Learn(1 if ctx.learn_steps.steps else 0, 0, None)
    base = _learn_next(first, ctx, next_states(ctx.w, None, ctx.desired_retention, 0.0))
    return Preview(base, _follow(base[0], ctx), _follow(base[2], ctx))


def _proto(state: Any) -> Any:
    from anki import scheduler_pb2

    S = scheduler_pb2.SchedulingState
    if isinstance(state, Learn):
        return S(normal=S.Normal(learning=S.Learning(remaining_steps=state.remaining, scheduled_secs=state.secs)))
    if isinstance(state, Review):
        return S(normal=S.Normal(review=S.Review(scheduled_days=state.days, ease_factor=2.5)))
    return S(
        normal=S.Normal(
            relearning=S.Relearning(
                review=S.Review(scheduled_days=state.review.days, ease_factor=2.5),
                learning=S.Learning(remaining_steps=state.learn.remaining, scheduled_secs=state.learn.secs),
            )
        )
    )


def describe(col: Any, states: list[Any]) -> list[str]:
    """The answer buttons' labels for four states, as Anki writes them."""
    from anki import scheduler_pb2

    message = scheduler_pb2.SchedulingStates(
        current=scheduler_pb2.SchedulingState(normal=scheduler_pb2.SchedulingState.Normal(new=scheduler_pb2.SchedulingState.New())),
        again=_proto(states[0]),
        hard=_proto(states[1]),
        good=_proto(states[2]),
        easy=_proto(states[3]),
    )
    return list(col._backend.describe_next_states(message))


def labels(col: Any, ctx: Context) -> list[str]:
    """The fork's eight rows: Again, Hard, Good, Easy, Again -> Good,
    Again -> Again, Good -> Again, Good -> Good."""
    seen = preview(ctx)
    base = describe(col, seen.base)
    after_again = describe(col, seen.after_again)
    after_good = describe(col, seen.after_good)
    return base + [after_again[2], after_again[0], after_good[0], after_good[2]]


def parse_steps(text: str) -> list[float] | None:
    """Anki's steps as the page shows them ("1m 10m 1d"), in minutes; None if not that."""
    out = []
    for part in text.split():
        unit = part[-1:].lower()
        try:
            amount = float(part[:-1] if unit in "smhd" else part)
        except ValueError:
            return None
        if not math.isfinite(amount) or amount < 0:
            return None
        minutes = amount * {"s": 1 / 60, "m": 1.0, "h": 60.0, "d": 1440.0}.get(unit, 1.0)
        if not math.isfinite(minutes):
            return None
        out.append(minutes)
    return out


def context(
    conf: dict[str, Any],
    *,
    params: list[float] | None,
    desired_retention: float,
    short_term_with_steps: bool,
    learning_queues_disabled: bool,
    fuzz: FuzzConfig,
    learn_steps: list[float] | None = None,
    relearn_steps: list[float] | None = None,
    maximum_interval: int | None = None,
) -> Context:
    """The preview's context for a preset (`conf`: Anki's dict of it), with
    what the page shows instead of what is saved where it is given."""
    raw = selected_parameters(params if params else conf.get("fsrsParams6") or [], conf.get("fsrsParams5") or [], conf.get("fsrsWeights") or [])
    fork = conf.get("jschoreels.fsrs") if isinstance(conf.get("jschoreels.fsrs"), dict) else {}
    minimum_secs = fork.get("fsrs_minimum_interval_secs", 1)
    minimum_secs = int(minimum_secs) if isinstance(minimum_secs, int) and not isinstance(minimum_secs, bool) and minimum_secs > 0 else 1
    return Context(
        w=model_parameters(raw),
        desired_retention=f32(float(desired_retention)),
        learn_steps=Steps(learn_steps if learn_steps is not None else conf["new"]["delays"]),
        relearn_steps=Steps(relearn_steps if relearn_steps is not None else conf["lapse"]["delays"]),
        maximum_interval=int(maximum_interval if maximum_interval is not None else conf["rev"]["maxIvl"]),
        minimum_lapse_interval=int(conf["lapse"].get("minInt", 1)),
        minimum_interval_secs=minimum_secs,
        short_term_with_steps=short_term_with_steps,
        learning_queues_disabled=learning_queues_disabled,
        allow_short_term=len(raw) >= 19 and raw[17] > 0.0 and raw[18] > 0.0,
        fuzz=fuzz,
    )


# ---- "Maximum interval" as text (minimum-interval.ts) ------------------------------------

_MAX_UNITS = (("y", 365 * DAY), ("m", 30 * DAY), ("w", 7 * DAY), ("d", DAY), ("s", 1))


def maximum_interval_to_string(days: float) -> str:
    seconds = max(1, _round(days)) * DAY
    for suffix, unit in _MAX_UNITS:
        if seconds % unit == 0:
            return f"{int(seconds // unit)}{suffix}"
    return f"{int(seconds // DAY)}d"


def string_to_maximum_interval(text: str) -> int | None:
    import re

    found = re.match(r"^([1-9]\d*)([sdwmy])$", text.strip(), re.I)
    if not found:
        return None
    unit = dict(_MAX_UNITS)[found.group(2).lower()]
    seconds = min(int(found.group(1)) * unit, 36_500 * DAY)
    return min(max(1, math.ceil(seconds / DAY)), 36_500)


# ---- "Apply Schedule to All Presets" (apply-schedule.ts) ------------------------------------

RWKV = "jschoreels.rwkv"
FSRS = "jschoreels.fsrs"
INSTANT = "rwkv_review_instant_order_enabled"
CURVE = "rwkv_review_enabled"
FSRS_VERSION = "fsrs_version"

# "Settings": the fork's modelSettingFields. Those of stock Anki's preset
# message by their names there; the fork's own by where it keeps them.
_STOCK_SETTINGS = ("fsrs_params_4", "fsrs_params_5", "fsrs_params_6", "maximum_review_interval", "historical_retention", "ignore_revlogs_before_date", "param_search")
_FSRS_SETTINGS = (
    "fsrs_params_7",
    "fsrs_minimum_interval_secs",
    "fsrs_dynamic_desired_retention_enabled",
    "fsrs_dynamic_desired_retention_clamp",
    "fsrs_dynamic_desired_retention_params",
    "fsrs_dynamic_desired_retention_weights",
    "fsrs_dynamic_desired_retention_avg_drs",
    "fsrs_dynamic_desired_retention_min",
    "fsrs_dynamic_desired_retention_max",
    "fsrs_dynamic_desired_retention_fsrs_eq_weights",
    "fsrs_dynamic_desired_retention_fsrs_eq_drs",
    "fsrs_dynamic_desired_retention_fixed_target_weights",
    "fsrs_dynamic_desired_retention_fixed_target_drs",
)
_RWKV_SETTINGS = (
    "rwkv_review_enforce_grade_order",
    "rwkv_review_minimum_reviews_per_day",
    "rwkv_review_candidate_refresh_enabled",
    "rwkv_review_precompute_next_card",
    "rwkv_review_refresh_interval",
    "rwkv_review_min_intervening_reviews",
    "rwkv_review_min_elapsed_secs",
)
# apply-schedule.ts withCopiedScheduleAuxData; the readers' defaults
_SAME_DAY_OPTIMIZE, _SAME_DAY_EVALUATE = "fsrs7IncludeSameDayOptimize", "fsrs7IncludeSameDayEvaluate"
_PENALTIES = "fsrs7EnableSchedulingPenalties"
EVALUATION_SEARCH = "fsrsEvaluationSearch"


class CopyOptions(NamedTuple):
    scheduler: bool = True
    fallback: bool = True
    settings: bool = True
    retention: bool = True


def _group(other: dict[str, Any], key: str) -> dict[str, Any]:
    value = other.get(key)
    return dict(value) if isinstance(value, dict) else {}


def _put_group(other: dict[str, Any], key: str, fields: dict[str, Any]) -> None:
    if fields:
        other[key] = fields
    else:
        other.pop(key, None)


def _rwkv_value(other: dict[str, Any], name: str) -> tuple[bool, Any]:
    """A fork field of RWKV as the fork reads it: under "jschoreels.rwkv", or
    where its earlier builds kept it, under "jschoreels.fsrs"."""
    for key in (RWKV, FSRS):
        fields = _group(other, key)
        if name in fields:
            return True, fields[name]
    return False, None


def _set_rwkv(other: dict[str, Any], name: str, present: bool, value: Any) -> None:
    rwkv, fsrs = _group(other, RWKV), _group(other, FSRS)
    fsrs.pop(name, None)  # (an earlier build's place: it would win over a value left out)
    if present:
        rwkv[name] = value
    else:
        rwkv.pop(name, None)
    _put_group(other, RWKV, rwkv)
    _put_group(other, FSRS, fsrs)


def _scheduler(other: dict[str, Any], enabled_by_default: bool) -> str:
    """scheduler-choice.ts `scheduler`: "rwkv-instant", "rwkv-curve" or
    "fsrs", read from what the fork stores. A preset with neither stored is
    FSRS, as the fork reads it, unless the add-on's
    `presets_without_a_choice_use_rwkv` is on."""
    present, instant = _rwkv_value(other, INSTANT)
    curve = _rwkv_value(other, CURVE)[1] is True
    if present:
        return "rwkv-instant" if instant is True else "rwkv-curve" if curve else "fsrs"
    if curve:
        return "rwkv-curve"
    return "rwkv-instant" if enabled_by_default else "fsrs"


def _with_due_date_scheduler(other: dict[str, Any], source: dict[str, Any]) -> None:
    """withDueDateScheduler(updated, dueDateScheduler(source)): RWKV-Curve,
    or the source's FSRS version, which the fork keeps unless it is 7
    (protobuf enum: Six=1, Five=2, Four=3; Seven=0 is omitted)."""
    curve = _rwkv_value(source, CURVE)[1] is True
    _set_rwkv(other, CURVE, curve, True)
    if not curve:
        fields = _group(other, FSRS)
        version = _group(source, FSRS).get(FSRS_VERSION)
        if version in (1, 2, 3) and not isinstance(version, bool):
            fields[FSRS_VERSION] = version
        else:
            fields.pop(FSRS_VERSION, None)
        _put_group(other, FSRS, fields)


def _read_bool(other: dict[str, Any], key: str, fallback: bool) -> bool:
    value = other.get(key)
    return value if isinstance(value, bool) else fallback


def copy_schedule(target: Any, source: Any, options: CopyOptions, enabled_by_default: bool = False) -> bool:
    """withCopiedSchedule and withCopiedScheduleAuxData: copies from the
    preset message `source` into `target` (deck_config_pb2.DeckConfig.Config,
    changed in place). Returns whether `target` changed."""
    before = target.SerializeToString()
    other = _other(target.other)
    src = _other(source.other)
    if options.scheduler:
        choice = _scheduler(src, enabled_by_default)
        if choice == "rwkv-instant":
            _set_rwkv(other, INSTANT, True, True)
        else:
            _with_due_date_scheduler(other, src)
            # off is the fork's default and is left out; written out where the
            # add-on would otherwise read the preset as on (settings.rwkv_fields)
            _set_rwkv(other, INSTANT, bool(enabled_by_default) or _rwkv_value(other, CURVE)[1] is True, False)
    if options.fallback and _scheduler(other, enabled_by_default) == "rwkv-instant":
        _with_due_date_scheduler(other, src)
    if options.settings:
        for name in _STOCK_SETTINGS:
            value = getattr(source, name)
            if isinstance(value, (int, float, str)):
                setattr(target, name, value)
            else:
                del getattr(target, name)[:]
                getattr(target, name).extend(value)
        fsrs, src_fsrs = _group(other, FSRS), _group(src, FSRS)
        for name in _FSRS_SETTINGS:
            if name in src_fsrs:
                fsrs[name] = copy.deepcopy(src_fsrs[name])
            else:
                fsrs.pop(name, None)
        _put_group(other, FSRS, fsrs)
        for name in _RWKV_SETTINGS:
            present, value = _rwkv_value(src, name)
            _set_rwkv(other, name, present, copy.deepcopy(value))
        # the fork's three FSRS options outside its groups
        same_day = _read_bool(src, _SAME_DAY_OPTIMIZE, _read_bool(src, _SAME_DAY_EVALUATE, True))
        if same_day != _read_bool(other, _SAME_DAY_OPTIMIZE, _read_bool(other, _SAME_DAY_EVALUATE, True)) or _SAME_DAY_EVALUATE in other:
            other.pop(_SAME_DAY_EVALUATE, None)
            other[_SAME_DAY_OPTIMIZE] = same_day
        penalties = _read_bool(src, _PENALTIES, False)
        if penalties != _read_bool(other, _PENALTIES, False):
            other[_PENALTIES] = penalties
        search = src.get(EVALUATION_SEARCH) if isinstance(src.get(EVALUATION_SEARCH), str) else ""
        current = other.get(EVALUATION_SEARCH) if isinstance(other.get(EVALUATION_SEARCH), str) else ""
        if search != current:
            other[EVALUATION_SEARCH] = search
    if options.retention:
        target.desired_retention = source.desired_retention
    if other != _other(target.other):
        target.other = json.dumps(other, separators=(",", ":")).encode("utf-8") if other else b""
    return target.SerializeToString() != before


def _other(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def apply_to_request(request: Any, everything: Any, source_name: str, options: CopyOptions, enabled_by_default: bool = False) -> int:
    """Copies the schedule of the preset named `source_name` to every other
    preset of an UpdateDeckConfigsRequest (`request`, changed in place).
    `everything`: the presets as stored (DeckConfigsForUpdate), for those
    the page does not send because it did not change them. The preset the
    page sends last stays last: Anki gives it to the deck. Returns how many
    presets changed."""
    removed = set(request.removed_config_ids)
    sent = list(request.configs)
    stored = [entry.config for entry in everything.all_config if entry.config.id not in removed]
    source = next((config for config in sent if config.name == source_name), None)
    if source is None:
        source = next((config for config in stored if config.name == source_name), None)
    if source is None:
        return 0
    source = copy.deepcopy(source)

    def is_source(config: Any) -> bool:
        return config.id == source.id if source.id else config.name == source_name

    sent_ids = {config.id for config in sent if config.id}
    changed = 0
    extra = []
    for config in request.configs:
        if not is_source(config) and copy_schedule(config.config, source.config, options, enabled_by_default):
            changed += 1
    for config in stored:
        if config.id in sent_ids or is_source(config):
            continue
        updated = copy.deepcopy(config)
        if copy_schedule(updated.config, source.config, options, enabled_by_default):
            extra.append(updated)
            changed += 1
    if extra:
        if request.configs:
            last = copy.deepcopy(request.configs[-1])
            del request.configs[-1]
            for config in extra + [last]:
                request.configs.add().CopyFrom(config)
        else:
            for config in extra:
                request.configs.add().CopyFrom(config)
    return changed
