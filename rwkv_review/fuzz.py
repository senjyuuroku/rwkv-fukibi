"""By how many days Anki's fuzz moved an answer's interval.

The fork can show it beside the interval on each answer button ("10d (+2d)"):
its backend keeps, in every review state it makes, the difference between
the interval it settled on and the one it would have used without fuzz
(rslib/src/scheduler/states/fuzz.rs, `with_review_fuzz_and_delta`:
`fuzzed - (interval.round() as u32).clamp(minimum, maximum)`), whether the
fuzz was a random draw or the load balancer's choice of day.

Stock Anki's states do not carry that number. The interval without fuzz can
be worked out again, though: with FSRS from the stability the state holds
for after the answer, the desired retention and the preset's decay; without
FSRS from the card's interval and ease and the preset's multipliers. The
minimum and maximum that go with it are those of stock Anki's own code for
each kind of answer (upstream rslib/src/scheduler/states: review.rs,
learning.rs, relearning.rs), which this follows. Nothing here asks Anki for
anything or needs its windows.

Where it cannot be told (see `deltas`), None is given, and nothing is shown.
"""

from __future__ import annotations

import math
import struct
from typing import Any

from . import fsrs

BUTTONS = ("again", "hard", "good", "easy")

_F32 = struct.Struct("f")


def _f32(value: float) -> float:
    """The value as Anki's single-precision arithmetic has it."""
    if value > 3.4028234663852886e38:
        return math.inf
    if value < -3.4028234663852886e38:
        return -math.inf
    return _F32.unpack(_F32.pack(value))[0]


def _round(value: float) -> int:
    """Rust's `round() as u32`: halves away from zero, nothing below zero."""
    if not math.isfinite(value):
        return 0 if value != value or value < 0 else 2**31 - 1
    return max(0, int(math.floor(value + 0.5)))


# Anki's fuzz: a day, plus a share of the interval's days in each range
# (upstream rslib/src/scheduler/states/fuzz.rs).
_RANGES = ((2.5, 7.0, 0.15), (7.0, 20.0, 0.1), (20.0, math.inf, 0.05))


def fuzz_span(interval: float) -> float:
    """How far, in days, fuzz may move an interval either way. None below 2.5 days."""
    if interval < 2.5:
        return 0.0
    span = 1.0
    for start, end, factor in _RANGES:
        span = _f32(span + _f32(factor) * max(min(interval, end) - start, 0.0))
    return span


def fuzz_bounds(interval: float, minimum: int, maximum: int) -> tuple[int, int]:
    """The days Anki's fuzz chooses among for an interval (`constrained_fuzz_bounds`)."""
    minimum = min(minimum, maximum)
    interval = min(max(interval, float(minimum)), float(maximum))
    span = fuzz_span(interval)
    lower = min(max(_round(_f32(interval - span)), minimum), maximum)
    upper = min(max(_round(_f32(interval + span)), minimum), maximum)
    if upper == lower and 2 < upper < maximum:
        upper = lower + 1
    return lower, upper


def minimum_after_review(interval: float, previous: int, maximum: int) -> int:
    """The least a passed review's interval may be, by the interval before
    (`minimum_review_fuzz_interval`): fuzz must not undo its growth."""
    _, upper = fuzz_bounds(interval, 1, maximum)
    if _round(interval) > previous:
        return previous + 1
    if previous <= upper:
        return previous  # hardly grown: not shortened by fuzz, at least
    return 0  # it shrank (other parameters, another desired retention)


def _limits(minimum: int, maximum: int) -> tuple[int, int]:
    """`min_and_max_review_intervals`."""
    maximum = max(1, maximum)
    return min(max(minimum, 1), maximum), maximum


def without_fuzz(interval: float, minimum: int, maximum: int) -> int:
    """The interval Anki uses where it applies no fuzz."""
    minimum = min(minimum, maximum)
    return min(max(_round(interval), minimum), maximum)


def days_for(stability: float, target: float, decay: float) -> float:
    """FSRS's interval: the days after which recall has fallen to the target.
    Step by step in single precision, as Anki's FSRS works it out: a day
    more or less hangs on it where the interval ends near a half."""
    d = _f32(decay) if decay > 0.0 else _f32(fsrs.DEFAULT_PARAMETERS[20])
    power = _f32(1.0 / _f32(-d))
    factor = _f32(_f32(_f32(0.9) ** power) - 1.0)
    if not factor:
        return float(stability)
    return _f32(_f32(stability / factor) * _f32(_f32(_f32(target) ** power) - 1.0))


def decay_of(conf: dict[str, Any]) -> float:
    """The decay of a preset's FSRS parameters (Anki's defaults where it has none)."""
    for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights"):
        if conf.get(key):
            parameters = fsrs.filled(conf[key])
            if parameters:
                return parameters[20]
    return fsrs.DEFAULT_PARAMETERS[20]


def own_state(state: Any) -> Any:
    """A state as it is in the card's own deck: the state itself, or the one
    a rescheduling filtered deck keeps for it. None for a preview."""
    if state.HasField("normal"):
        return state.normal
    if state.HasField("filtered") and state.filtered.HasField("rescheduling"):
        return state.filtered.rescheduling.original_state
    return None


def review_of(state: Any) -> Any:
    """The review state an answer leads to, if it leads to one at once."""
    own = own_state(state)
    return own.review if own is not None and own.HasField("review") else None


def _memory(state: Any) -> Any:
    """The FSRS memory state an answer leads to."""
    own = own_state(state)
    if own is None:
        return None
    for name in ("review", "learning"):
        if own.HasField(name):
            inner = getattr(own, name)
            return inner.memory_state if inner.HasField("memory_state") else None
    if own.HasField("relearning"):
        inner = own.relearning.learning
        return inner.memory_state if inner.HasField("memory_state") else None
    return None


class _Told:
    """One answer's interval as Anki made it: the value fuzz started from and its bounds."""

    def __init__(self, interval: float, minimum: int, maximum: int):
        self.minimum, self.maximum = _limits(minimum, maximum)
        self.interval = interval
        self.plain = without_fuzz(interval, self.minimum, self.maximum)
        self.lower, self.upper = fuzz_bounds(interval, self.minimum, self.maximum)

    def delta(self, days: int) -> int | None:
        if not min(self.lower, self.plain) <= days <= max(self.upper, self.plain):
            return None  # not an interval Anki's fuzz makes of this one: changed by something else
        return days - self.plain


def deltas(states: Any, conf: dict[str, Any], target: float, fsrs_on: bool, known: dict[str, tuple[int, int]] | None = None) -> list[int | None]:
    """For Again, Hard, Good and Easy: by how many days fuzz moved the
    interval of the review state the answer leads to. 0: no fuzz was applied.
    None: the answer leads to no review state (a learning step, a preview),
    or it cannot be told.

    `states`: the scheduling states the reviewer holds for a card. `conf`:
    the preset of the card's own deck. `target`: the desired retention that
    holds for it. `known`: for answers whose state the add-on made itself,
    the days it set and how far fuzz moved them.

    What cannot be told. Easy on a card in learning or relearning steps with
    FSRS: Anki keeps it a day above the interval it would give Good, fuzz
    included, and that interval is not in the states; where Good's range of
    fuzz reaches Easy's interval, nothing is given. An interval that is not
    one Anki's fuzz can make of the recomputed one (custom scheduling, or a
    card whose desired retention or parameters are not the preset's) gives
    nothing either."""
    out: list[int | None] = [None, None, None, None]
    current = own_state(states.current)
    if current is None:
        return out
    after = [review_of(getattr(states, name)) for name in BUTTONS]
    maximum = max(1, int(conf.get("rev", {}).get("maxIvl", 36500)))
    with_fsrs = fsrs_on and all(review is None or review.HasField("memory_state") for review in after)
    told: list[_Told | None | int] = [None, None, None, None]  # an int: no fuzz, that many days moved

    def by_fsrs(index: int) -> float | None:
        memory = _memory(getattr(states, BUTTONS[index]))
        return days_for(memory.stability, target, decay_of(conf)) if memory is not None else None

    if current.HasField("review"):
        before = int(current.review.scheduled_days)
        if with_fsrs:
            if after[0] is not None:
                told[0] = 0  # Again without a relearning step: FSRS's days as they are
            floor = 1
            for index in (1, 2, 3):
                interval = by_fsrs(index)
                if after[index] is None or interval is None:
                    break
                told[index] = _Told(interval, max(minimum_after_review(interval, before, maximum), floor), maximum)
                floor = int(after[index].scheduled_days) + 1
        elif not fsrs_on:
            rev, lapse = conf.get("rev", {}), conf.get("lapse", {})
            scheduled = _f32(max(float(before), 1.0))
            multiplier = _f32(float(rev.get("ivlFct", 1.0)))
            ease = _f32(float(current.review.ease_factor))
            hard_factor = _f32(float(rev.get("hardFactor", 1.2)))
            easy_bonus = _f32(float(rev.get("ease4", 1.3)))
            if after[0] is not None:
                failed = _f32(scheduled * _f32(float(lapse.get("mult", 0.0))))
                told[0] = _Told(failed, int(lapse.get("minInt", 1)), maximum)
            late = int(current.review.elapsed_days) - before
            if late < 0:
                # answered before its day (a filtered deck, or a card the model
                # found due): Anki's rule for early reviews has no fuzz
                for index in (1, 2, 3):
                    told[index] = 0 if after[index] is not None else None
            elif after[1] is not None and after[2] is not None:
                late = float(late)
                hard = _Told(_f32(_f32(scheduled * hard_factor) * multiplier), 0 if hard_factor <= 1.0 else before + 1, maximum)
                good_minimum = before + 1 if hard_factor <= 1.0 else int(after[1].scheduled_days) + 1
                good = _Told(_f32(_f32(_f32(scheduled + _f32(late / 2.0)) * ease) * multiplier), good_minimum, maximum)
                easy = _Told(_f32(_f32(_f32(_f32(scheduled + late) * ease) * easy_bonus) * multiplier), int(after[2].scheduled_days) + 1, maximum)
                told[1], told[2], told[3] = hard, good, easy
    elif current.HasField("new") or current.HasField("learning") or current.HasField("relearning"):
        relearning = current.HasField("relearning")
        if with_fsrs:
            for index in (0, 1, 2):
                interval = by_fsrs(index)
                if after[index] is not None and interval is not None:
                    told[index] = _Told(float(max(_round(interval), 1)), 1, maximum)
            good, easy = by_fsrs(2), by_fsrs(3)
            if after[3] is not None and good is not None and easy is not None:
                # Easy stays a day above what Good would get, fuzz included
                lower, upper = fuzz_bounds(good, *_limits(1, maximum))
                wanted = max(_round(easy), 1)
                if lower == upper or upper + 1 <= wanted:
                    told[3] = _Told(float(wanted), lower + 1 if lower == upper else 1, maximum)
        elif not fsrs_on:
            if relearning:
                # the interval was settled when the card was failed
                for index in range(4):
                    told[index] = 0 if after[index] is not None else None
            else:
                ints = list(conf.get("new", {}).get("ints", [1, 4])) + [1, 4]
                for index in (0, 1, 2):
                    if after[index] is not None:
                        told[index] = _Told(float(max(int(ints[0]), 1)), 1, maximum)
                if after[3] is not None:
                    told[3] = _Told(float(int(ints[1])), 1, maximum)

    for index, name in enumerate(BUTTONS):
        review = after[index]
        if review is None:
            continue
        days = int(review.scheduled_days)
        if known and name in known:
            # the add-on's own state, if nothing has changed it since
            if known[name][0] == days:
                out[index] = known[name][1]
            continue
        how = told[index]
        if isinstance(how, int):
            out[index] = how
        elif how is not None:
            out[index] = how.delta(days)
    return out


def label(delta: int | None) -> str:
    """The fork's text beside an interval: " (+2d)", nothing for no fuzz."""
    return f" ({delta:+d}d)" if delta else ""
