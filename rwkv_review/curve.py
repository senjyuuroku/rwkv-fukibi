"""RWKV-Curve when answering: each answer's interval from the model's curve.

The fork's reviewer asks its model, for the card shown, where the forgetting
curve after each of the four answers falls to the target retention
(`predict_many`: `intervals`, and `s90s` for 90%), and has its backend build
the answer states anew with those intervals in place of FSRS's
(qt/aqt/rwkv_scheduler.py `rwkv_curve_scheduling_states`; rslib/src/scheduler/
answering/mod.rs `scheduling_states_with_intervals`). The states are then the
backend's usual ones, worked out with fractional days
(rslib/src/scheduler/states: `button_intervals`, review.rs, learning.rs,
relearning.rs, rescheduling_filter.rs): under 12 hours a learning step of
that many seconds where same-day reviews and the learning queues are on,
otherwise whole days, Hard, Good and Easy each at least a day above the one
before, with fuzz and, up to 90 days, the load balancer. The chosen answer's
S90 becomes the card's stability (`rwkv_s90`).

Stock Anki takes the states the reviewer hands it as they are, so the add-on
builds them here by the fork's rules and the answer writes them. What the
states take from Anki's own: each answer's FSRS memory state (difficulty and,
until the S90 replaces it, stability), and the lapse count and leech mark the
add-on's other rules have settled (patch.py). The fuzz is the fork's draw
(`StdRng::seed_from_u64(card id + reps)`, rand 0.9: ChaCha12 seeded by PCG32,
rebuilt below) and its ranges, which are stock Anki's; the load balancer is
the fork's (rslib/src/scheduler/states/load_balancer.rs), counted from the
collection as Anki counts it when it builds its queue.

Nothing here writes anything.
"""

from __future__ import annotations

import datetime
import math
import os
import struct
from typing import Any, Sequence

from . import fuzz as _fuzz

BUTTONS = ("again", "hard", "good", "easy")
SUB_DAY_LIMIT_DAYS = 0.5  # button_intervals.rs
SECONDS_PER_DAY = 86_400.0
MAX_LOAD_BALANCE_INTERVAL = 90
_F32_STRUCT = struct.Struct("f")
MINIMUM_EASE_FACTOR = _F32_STRUCT.unpack(_F32_STRUCT.pack(1.3))[0]
EASE_AGAIN = _F32_STRUCT.unpack(_F32_STRUCT.pack(-0.2))[0]
EASE_HARD = _F32_STRUCT.unpack(_F32_STRUCT.pack(-0.15))[0]
EASE_EASY = _F32_STRUCT.unpack(_F32_STRUCT.pack(0.15))[0]
COUNT_POWER = _F32_STRUCT.unpack(_F32_STRUCT.pack(2.15))[0]

_F32 = struct.Struct("f")
_U32 = struct.Struct("<I")
_M32 = 0xFFFF_FFFF
_M64 = 0xFFFF_FFFF_FFFF_FFFF


def f32(value: float) -> float:
    return _F32.unpack(_F32.pack(value))[0]


def _round(value: float) -> int:
    """Rust's `f32::round() as u32`: halves away from zero, 0 below zero."""
    return max(0, int(math.floor(value + 0.5)))


def _as_u32(value: float) -> int:
    """Rust's `as u32` of a float: towards zero, saturating."""
    if value != value or value <= 0:
        return 0
    return min(int(value), _M32)


# ---- the fork's random draws (rand 0.9, rand_chacha 0.9) ---------------------


def _rotl(value: int, by: int) -> int:
    return ((value << by) | (value >> (32 - by))) & _M32


def _first_word(seed: int) -> int:
    """The first u32 of `StdRng::seed_from_u64(seed)`: the key from PCG32,
    then word 0 of ChaCha12's block 0 (counter and stream 0)."""
    state = seed & _M64
    key = []
    for _ in range(8):
        state = (state * 6364136223846793005 + 11634580027462260723) & _M64
        xorshifted = (((state >> 18) ^ state) >> 27) & _M32
        rot = state >> 59
        key.append(((xorshifted >> rot) | (xorshifted << ((32 - rot) & 31))) & _M32)
    start = [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574, *key, 0, 0, 0, 0]
    x = list(start)

    def quarter(a: int, b: int, c: int, d: int) -> None:
        x[a] = (x[a] + x[b]) & _M32
        x[d] = _rotl(x[d] ^ x[a], 16)
        x[c] = (x[c] + x[d]) & _M32
        x[b] = _rotl(x[b] ^ x[c], 12)
        x[a] = (x[a] + x[b]) & _M32
        x[d] = _rotl(x[d] ^ x[a], 8)
        x[c] = (x[c] + x[d]) & _M32
        x[b] = _rotl(x[b] ^ x[c], 7)

    for _ in range(6):  # 12 rounds
        quarter(0, 4, 8, 12)
        quarter(1, 5, 9, 13)
        quarter(2, 6, 10, 14)
        quarter(3, 7, 11, 15)
        quarter(0, 5, 10, 15)
        quarter(1, 6, 11, 12)
        quarter(2, 7, 8, 13)
        quarter(3, 4, 9, 14)
    return (x[0] + start[0]) & _M32


def _unit(word: int) -> float:
    """rand's f32 in [0, 1) from a u32: 23 bits as the mantissa of [1, 2), less one."""
    return _F32.unpack(_U32.pack((word >> 9) | 0x3F80_0000))[0] - 1.0


def fuzz_seed(card_id: int, reps: int) -> int | None:
    """`get_fuzz_seed(card, false)`: the card's id plus its answers so far.
    None where Anki runs its unit tests (`ANKI_TEST_MODE`): no fuzz then."""
    if os.environ.get("ANKI_TEST_MODE") is not None:
        return None
    return (int(card_id) + int(reps)) & _M64


def fuzz_factor(seed: int | None) -> float | None:
    """`get_fuzz_factor`: `StdRng::seed_from_u64(seed).random_range(0.0..1.0)`."""
    return None if seed is None else _unit(_first_word(seed))


def _next_down(value: float) -> float:
    bits = _U32.unpack(_F32.pack(value))[0]
    return _F32.unpack(_U32.pack(bits - 1))[0] if value > 0 else value


def weighted_index(weights: Sequence[float], seed: int) -> int | None:
    """`WeightedIndex::<f32>::new(weights).sample(&mut StdRng::seed_from_u64(seed))`."""
    if not weights or any(not w >= 0 for w in weights):
        return None
    total = f32(weights[0])
    cumulative = []
    for w in weights[1:]:
        cumulative.append(total)
        total = f32(total + f32(w))
    if total == 0 or math.isinf(total):
        return None
    # UniformFloat::new(0, total): the scale is made smaller until the largest draw stays below
    scale = total
    largest = f32(1.0 - 2.0**-23)
    while f32(f32(scale * largest) + 0.0) > total:
        scale = _next_down(scale)
    chosen = f32(f32(_unit(_first_word(seed)) * scale) + 0.0)
    index = 0
    while index < len(cumulative) and cumulative[index] <= chosen:
        index += 1
    return index


# ---- the load balancer (the fork's) ------------------------------------------------


# Anki's queues (CardQueue): any of them counts, as `get_all_cards_due_in_range`
# reads the table. Named, so that the counts can use Anki's index on
# (did, queue, due) instead of a scan of the whole table.
_QUEUES = "(-3, -2, -1, 0, 1, 2, 3, 4)"

# Last-used static load-balancer metadata, keyed by (col_id, deck_sig, conf_sig).
# `decks.kind` holds each deck's preset id and filtered flag (not daily counts),
# and `deck_config.config` holds maxIvl and easyDaysPercentages, so the signature
# is invariant across answers yet changes immediately on any deck/preset edit.
_META_CACHE: tuple[int, Any, Any, Any, tuple[int, dict[int, list[int]], dict[int, list[float]], dict[int, str], frozenset[int]]] | None = None


def _balancer_meta(col: Any, epoch: int | None = None) -> tuple[int, dict[int, list[int]], dict[int, list[float]], dict[int, str], frozenset[int]]:
    global _META_CACHE
    cached = _META_CACHE
    if epoch is not None and cached is not None and cached[0] == id(col) and cached[1] == epoch:
        return cached[4]
    deck_sig = col.db.all("select id, kind from decks")
    conf_sig = col.db.all("select id, config from deck_config")
    if cached is not None and cached[0] == id(col) and cached[2] == deck_sig and cached[3] == conf_sig:
        if epoch is not None:
            _META_CACHE = (id(col), epoch, deck_sig, conf_sig, cached[4])
        return cached[4]
    configs = {int(conf["id"]): conf for conf in col.decks.all_config()}
    cache_days = max(
        (_fuzz.fuzz_bounds(float(MAX_LOAD_BALANCE_INTERVAL), 1, int(conf.get("rev", {}).get("maxIvl", 36500)))[1] + 1 for conf in configs.values()),
        default=MAX_LOAD_BALANCE_INTERVAL + 1,
    )
    decks_of: dict[int, list[int]] = {}  # preset -> its decks (not filtered ones: their cards are not counted)
    for deck in col.decks.all():
        if not deck.get("dyn"):
            decks_of.setdefault(int(deck.get("conf", 1)), []).append(int(deck["id"]))
    easy_days: dict[int, list[float]] = {}
    for conf_id, conf in configs.items():
        percentages = conf.get("easyDaysPercentages") or []
        easy_days[conf_id] = [float(p) for p in percentages] if len(percentages) == 7 else [1.0] * 7
    decks_csv = {conf_id: ",".join(str(did) for did in dids) for conf_id, dids in decks_of.items()}
    all_decks = frozenset(did for dids in decks_of.values() for did in dids)
    meta = (cache_days, decks_of, easy_days, decks_csv, all_decks)
    _META_CACHE = (id(col), epoch, deck_sig, conf_sig, meta)
    return meta


class LoadBalancer:
    """The fork's `LoadBalancer`, as its queue builder makes it: the cards
    due on each of the coming days (`due >= today`, any queue, as
    `get_all_cards_due_in_range` reads them), grouped by the preset of the
    deck they are in, and each preset's Easy Days.

    Made for each card shown. The fork counts every day of every preset when
    it builds its queue; what an answer needs are the days of its fuzz range
    in the card's own preset and the days of the card's siblings, so those are
    counted, when first asked for, through Anki's indexes (by deck, queue and
    due date; by note). The numbers are the same as a count of everything."""

    def __init__(self, col: Any, epoch: int | None = None):
        self.col = col
        self.today = int(col.sched.today)
        self.next_day_at = int(col.sched.day_cutoff)
        self.cache_days, self.decks_of, self.easy_days, self._decks_csv, self._all_decks = _balancer_meta(col, epoch)
        self._any: dict[int, bool] = {}  # whether a preset has a card due on any of the days
        self._counts: dict[int, dict[int, int]] = {}  # preset -> day (from today) -> cards, as far as asked
        self._siblings: dict[int, set[int]] = {}  # note -> the days its cards are due on

    def _decks(self, conf_id: int | None = None) -> str:
        if conf_id is not None:
            return self._decks_csv.get(conf_id, "")
        return ",".join(str(did) for did in self._all_decks)

    def _has_cards(self, conf_id: int) -> bool:
        if conf_id not in self._any:
            decks = self._decks(conf_id)
            self._any[conf_id] = bool(decks) and bool(
                self.col.db.scalar(f"select 1 from cards where did in ({decks}) and queue in {_QUEUES} and due >= ? and due < ? limit 1", self.today, self.today + self.cache_days)
            )
        return self._any[conf_id]

    def _day_counts(self, conf_id: int, first: int, last: int) -> list[int]:
        """Cards of the preset due on each day from `first` to `last` (days from today)."""
        known = self._counts.setdefault(conf_id, {})
        missing = [day for day in range(first, last + 1) if day not in known]
        if missing:
            low, high = missing[0], missing[-1]
            rows = dict(
                self.col.db.all(
                    f"select due, count() from cards where did in ({self._decks(conf_id)}) and queue in {_QUEUES} and due >= ? and due <= ? group by due",
                    self.today + low,
                    self.today + high,
                )
            )
            for day in range(low, high + 1):
                known[day] = int(rows.get(self.today + day, 0))
        return [known[day] for day in range(first, last + 1)]

    def _sibling_days(self, note_id: int) -> set[int]:
        """The days a card of the note is due on, in any preset (the card itself included)."""
        if note_id not in self._siblings:
            decks = self._all_decks
            rows = self.col.db.all("select did, due from cards where nid = ? and due >= ? and due < ?", note_id, self.today, self.today + self.cache_days)
            self._siblings[note_id] = {int(due) - self.today for did, due in rows if int(did) in decks}
        return self._siblings[note_id]

    def _weekday(self, interval: int) -> int:
        when = self.next_day_at + (interval - 1) * 86_400
        return datetime.datetime.fromtimestamp(when).weekday()  # local time, Monday 0, as chrono's

    def find_interval(self, interval: float, minimum: int, maximum: int, conf_id: int, seed: int | None, note_id: int | None) -> int | None:
        if interval > MAX_LOAD_BALANCE_INTERVAL or minimum > MAX_LOAD_BALANCE_INTERVAL:
            return None
        before, after = _fuzz.fuzz_bounds(interval, minimum, maximum)
        easy = self.easy_days.get(conf_id)
        if easy is None or not self._has_cards(conf_id):
            return None
        if after >= self.cache_days:
            raise IndexError("beyond the days the load balancer counts")  # (as the fork's slice would)
        counts = self._day_counts(conf_id, before, after)
        weekdays = [self._weekday(i + before) for i in range(len(counts))]
        easy_mods = _easy_days_modifiers(easy, weekdays, counts)
        sibling = [1.0] * len(counts)
        if note_id is not None:
            for day in sorted(self._sibling_days(note_id)):
                for step, value in zip(range(-5, 6), (1.0, 0.8, 0.6, 0.4, 0.2, 0.000001, 0.2, 0.4, 0.6, 0.8, 1.0)):
                    target = day + step - before
                    if 0 <= target < len(sibling):
                        sibling[target] = f32(sibling[target] * f32(value))
        weights = []
        for index, count in enumerate(counts):
            target = index + before
            if count == 0:
                weights.append(1.0)
                continue
            count_weight = f32(f32(1.0 / f32(count)) ** COUNT_POWER)
            base = f32(1.0 / f32(target)) if target else math.inf
            interval_weight = f32(base * f32(base * base))
            weights.append(f32(f32(f32(count_weight * interval_weight) * sibling[index]) * easy_mods[index]))
        if seed is None:
            return None
        chosen = weighted_index(weights, seed)
        return None if chosen is None else before + chosen


def _load_modifier(percentage: float) -> float:
    if percentage == 1.0:
        return 1.0
    if percentage == 0.0:
        return 0.0001
    return 0.5


def _easy_days_modifiers(easy: list[float], weekdays: list[int], counts: list[int]) -> list[float]:
    total_count = sum(counts)
    total_percents = 0.0
    for weekday in weekdays:
        total_percents = f32(total_percents + f32(_load_modifier(easy[weekday])))
    out = []
    for weekday, count in zip(weekdays, counts):
        modifier = _load_modifier(easy[weekday])
        if modifier == 0.5:  # Reduced: Minimum where this day would be above its share
            others = f32(float(total_count - count))
            share = f32(others / f32(total_percents - 0.5)) if f32(total_percents - 0.5) != 0 else (math.inf if others > 0 else math.nan)
            modifier = 0.0001 if f32(f32(float(count)) / 0.5) > share else 1.0
        out.append(f32(modifier))
    return out


# ---- the fork's states, with the curve's intervals -----------------------------------


class Context:
    """What the fork's `StateContext` holds that the curve's states depend on."""

    def __init__(self, conf: dict[str, Any], *, same_day: bool, skip_learning_queues: bool, in_filtered_deck: bool, factor: float | None, balancer: LoadBalancer | None, seed: int | None, note_id: int | None, conf_id: int):
        new, lapse, rev = conf.get("new", {}), conf.get("lapse", {}), conf.get("rev", {})
        self.steps = [f32(float(v)) for v in new.get("delays", [1.0, 10.0])]
        self.relearn_steps = [f32(float(v)) for v in lapse.get("delays", [10.0])]
        self.maximum = int(rev.get("maxIvl", 36500))
        self.minimum_lapse = int(lapse.get("minInt", 1))
        self.initial_ease = f32(float(new.get("initialFactor", 2500)) / 1000)
        fork = conf.get("jschoreels.fsrs") or {}
        minimum_secs = fork.get("fsrs_minimum_interval_secs") if isinstance(fork, dict) else None
        self.minimum_secs = int(minimum_secs) if isinstance(minimum_secs, int) and not isinstance(minimum_secs, bool) and minimum_secs > 0 else 1
        self.uses_learning_queues = not skip_learning_queues
        self.sub_day = same_day and self.uses_learning_queues  # fractional intervals: always, for the curve
        self.in_filtered_deck = in_filtered_deck
        self.factor = factor
        self.balancer = balancer
        self.seed = seed
        self.note_id = note_id
        self.conf_id = conf_id

    def limits(self, minimum: int) -> tuple[int, int]:
        maximum = max(1, self.maximum)
        return min(max(minimum, 1), maximum), maximum

    def with_fuzz(self, interval: float, minimum: int, maximum: int) -> tuple[int, int]:
        """`with_review_fuzz_and_delta`: the days, and how far fuzz (or the load balancer) moved them."""
        minimum = min(minimum, maximum)
        plain = min(max(_round(interval), minimum), maximum)
        if self.balancer is not None:
            found = self.balancer.find_interval(interval, minimum, maximum, self.conf_id, self.seed, self.note_id)
            if found is not None:
                return found, found - plain
        if self.factor is None:
            return plain, 0
        lower, upper = _fuzz.fuzz_bounds(interval, minimum, maximum)
        days = int(math.floor(f32(float(lower) + f32(self.factor * float(1 + upper - lower)))))
        return days, days - plain


def _index(steps: list[float], remaining: int) -> int | None:
    remaining %= 1000
    if remaining == 0 or not steps:
        return None
    total = len(steps)
    return min(max(total - remaining, 0), total - 1)


def _secs(steps: list[float], index: int) -> int | None:
    return _as_u32(f32(steps[index] * 60.0)) if 0 <= index < len(steps) else None


def _round_in_days(secs: int) -> int:
    if secs > 86_400:
        return _round(f32(f32(float(secs)) / 86_400.0)) * 86_400
    return secs


def again_delay(steps: list[float]) -> int | None:
    return _secs(steps, 0)


def hard_delay(steps: list[float], remaining: int) -> int | None:
    index = _index(steps, remaining)
    if index is None:
        return None
    current = _secs(steps, index)
    if current is None:
        current = _secs(steps, 0)
    if current is None:
        return None
    if index != 0:
        return current
    following = _secs(steps, 1)
    if following is not None:
        return _round_in_days((current + following) // 2)
    return _round_in_days(min(current * 3 // 2, current + 86_400))


def good_delay(steps: list[float], remaining: int) -> int | None:
    index = _index(steps, remaining)
    return None if index is None else _secs(steps, index + 1)


def remaining_for_good(steps: list[float], remaining: int) -> int:
    index = _index(steps, remaining)
    return 0 if index is None else max(len(steps) - (index + 1), 0)


def button_intervals(ctx: Context, unrounded: Sequence[float | None], previous: int | None) -> list[tuple[str, int, int] | None]:
    """The fork's `button_intervals`: for each answer ("secs", seconds, 0) or
    ("days", days, fuzz delta), None where a step decides. `previous`: the
    review's interval before (`DayRule::Review`); None to graduate."""
    out: list[tuple[str, int, int] | None] = [None, None, None, None]
    previous_secs = 0
    previous_days: int | None = None
    for index, interval in enumerate(unrounded):
        if interval is None:
            continue
        interval = f32(interval)
        if ctx.sub_day and interval < SUB_DAY_LIMIT_DAYS:
            secs = max(_as_u32(f32(interval * SECONDS_PER_DAY)), max(ctx.minimum_secs, 1), previous_secs)
            previous_secs = secs
            out[index] = ("secs", secs, 0)
            continue
        floor = 1 if previous_days is None else previous_days + 1
        if previous is not None and index == 0:
            low, high = ctx.limits(max(ctx.minimum_lapse, floor))
            days, delta = max(_round(min(max(interval, float(low)), float(high))), 1), 0
        elif previous is not None:
            low, high = ctx.limits(max(_fuzz.minimum_after_review(interval, previous, ctx.maximum), floor))
            days, delta = ctx.with_fuzz(interval, low, high)
        else:
            low, high = ctx.limits(floor)
            days, delta = ctx.with_fuzz(float(max(_round(interval), 1)), low, high)
        previous_days = days
        out[index] = ("days", days, delta)
    return out


def _memory_of(state: Any) -> Any:
    """The FSRS memory state Anki's own state for an answer holds."""
    return _fuzz._memory(state)


def _set_memory(target: Any, memory: Any) -> None:
    if memory is not None:
        target.memory_state.CopyFrom(memory)


def _review(proto: Any, *, days: int, elapsed: int, ease: float, lapses: int, leeched: bool, memory: Any) -> Any:
    review = type(proto)()
    review.scheduled_days = days
    review.elapsed_days = elapsed
    review.ease_factor = ease
    review.lapses = lapses
    review.leeched = leeched
    _set_memory(review, memory)
    return review


def _learning(proto: Any, *, remaining: int, secs: int, elapsed: int, memory: Any) -> Any:
    learning = type(proto)()
    learning.remaining_steps = remaining
    learning.scheduled_secs = secs
    learning.elapsed_secs = elapsed
    _set_memory(learning, memory)
    return learning


def build(states: Any, intervals: Sequence[float | None], s90s: Sequence[float | None], ctx: Context, *, count_review_lapse: bool) -> dict[str, tuple[int, int]] | None:
    """Puts the fork's answer states for these curve intervals into
    `states` (Anki's own, as the reviewer holds them), and each answer's S90
    as its stability. Returns, for the answers that lead to a review state,
    the days and how far fuzz moved them; None if nothing was changed (a
    preview, or a state the fork does not schedule this way)."""
    if states.current.HasField("normal"):
        current = states.current.normal
    elif states.current.HasField("filtered") and states.current.filtered.HasField("rescheduling"):
        current = states.current.filtered.rescheduling.original_state
    else:
        return None  # a preview: left alone, no S90 (the fork's preview.rs)
    answers = [getattr(states, name) for name in BUTTONS]
    memories = [_memory_of(state) for state in answers]
    normal_type = type(current)
    review_proto = normal_type().review
    learning_proto = normal_type().learning
    made: list[Any] = [None, None, None, None]
    told: dict[str, tuple[int, int]] = {}

    def anki_review(index: int) -> Any:
        own = _fuzz.own_state(answers[index])
        if own is None:
            return None
        if own.HasField("review"):
            return own.review
        if own.HasField("relearning"):
            return own.relearning.review
        return None

    kind = current.WhichOneof("kind")
    if kind == "review":
        here = current.review
        relearn = ctx.relearn_steps
        again_step = ctx.uses_learning_queues and again_delay(relearn) is not None
        out = button_intervals(ctx, [None if again_step else intervals[0], intervals[1], intervals[2], intervals[3]], int(here.scheduled_days))
        # Again: FSRS's interval for after relearning is the curve's (failing_review_interval)
        low, high = ctx.limits(ctx.minimum_lapse)
        stored = max(_round(min(max(f32(intervals[0]), float(low)), float(high))), 1)
        anki_again = anki_review(0)
        lapses = int(here.lapses) + (1 if count_review_lapse else 0)
        leeched = count_review_lapse and anki_again is not None and bool(anki_again.leeched)  # Anki's threshold, and the young rule (patch.py)
        again_review = _review(review_proto, days=stored, elapsed=0, ease=max(f32(here.ease_factor + EASE_AGAIN), MINIMUM_EASE_FACTOR), lapses=lapses, leeched=leeched, memory=memories[0])
        delay = again_delay(relearn) if ctx.uses_learning_queues else None
        state = normal_type()
        if delay is not None or (out[0] is not None and out[0][0] == "secs"):
            secs = delay if delay is not None else out[0][1]
            state.relearning.learning.CopyFrom(_learning(learning_proto, remaining=len(relearn), secs=secs, elapsed=0, memory=memories[0]))
            state.relearning.review.CopyFrom(again_review)
        else:
            state.review.CopyFrom(again_review)
            told["again"] = (stored, 0)
        made[0] = state
        eases = (max(f32(here.ease_factor + EASE_HARD), MINIMUM_EASE_FACTOR), f32(here.ease_factor), f32(here.ease_factor + EASE_EASY))
        for index in (1, 2, 3):
            how = out[index]
            if how is None:
                continue
            state = normal_type()
            ease = eases[index - 1]
            if how[0] == "days":
                state.review.CopyFrom(_review(review_proto, days=how[1], elapsed=0, ease=ease, lapses=int(here.lapses), leeched=bool(here.leeched), memory=memories[index]))
                told[BUTTONS[index]] = (how[1], how[2])
            else:
                state.relearning.learning.CopyFrom(_learning(learning_proto, remaining=0, secs=how[1], elapsed=0, memory=memories[index]))
                state.relearning.review.CopyFrom(_review(review_proto, days=1, elapsed=0, ease=ease, lapses=int(here.lapses), leeched=bool(here.leeched), memory=memories[index]))
            made[index] = state
    elif kind in ("new", "learning"):
        steps = ctx.steps
        remaining = len(steps) if kind == "new" else int(current.learning.remaining_steps)
        queues = ctx.uses_learning_queues
        decided = [
            queues and again_delay(steps) is not None,
            queues and hard_delay(steps, remaining) is not None,
            queues and good_delay(steps, remaining) is not None,
            False,
        ]
        out = button_intervals(ctx, [None if decided[i] else intervals[i] for i in range(4)], None)
        for index in range(4):
            state = normal_type()
            memory = memories[index]
            if decided[index]:
                if index == 0:
                    learning = _learning(learning_proto, remaining=len(steps), secs=again_delay(steps), elapsed=0, memory=memory)
                elif index == 1:
                    learning = _learning(learning_proto, remaining=remaining, secs=hard_delay(steps, remaining), elapsed=0, memory=memory)
                else:
                    learning = _learning(learning_proto, remaining=remaining_for_good(steps, remaining), secs=good_delay(steps, remaining), elapsed=0, memory=memory)
                state.learning.CopyFrom(learning)
            else:
                how = out[index]
                left = len(steps) if index == 0 else 0
                if how[0] == "secs":
                    state.learning.CopyFrom(_learning(learning_proto, remaining=left, secs=how[1], elapsed=0, memory=memory))
                else:
                    state.review.CopyFrom(_review(review_proto, days=how[1], elapsed=0, ease=ctx.initial_ease, lapses=0, leeched=False, memory=memory))
                    told[BUTTONS[index]] = (how[1], how[2])
            made[index] = state
    elif kind == "relearning":
        here = current.relearning
        steps = ctx.relearn_steps
        remaining = int(here.learning.remaining_steps)
        queues = ctx.uses_learning_queues
        decided = [
            queues and again_delay(steps) is not None,
            queues and hard_delay(steps, remaining) is not None,
            queues and good_delay(steps, remaining) is not None,
            False,
        ]
        out = button_intervals(ctx, [None if decided[i] else intervals[i] for i in range(4)], None)
        base = here.review
        for index in range(4):
            state = normal_type()
            memory = memories[index]
            elapsed_days = 0 if index == 3 else int(base.elapsed_days)
            review = _review(review_proto, days=int(base.scheduled_days), elapsed=elapsed_days, ease=f32(base.ease_factor), lapses=int(base.lapses), leeched=bool(base.leeched), memory=memory)
            if index == 0:
                low, high = ctx.limits(ctx.minimum_lapse)
                again_days = max(_round(min(max(f32(intervals[0]), float(low)), float(high))), 1)
            if decided[index]:
                if index == 0:
                    review.scheduled_days = again_days
                    review.elapsed_days = 0
                    learning = _learning(learning_proto, remaining=len(steps), secs=again_delay(steps), elapsed=0, memory=memory)
                elif index == 1:
                    review.elapsed_days = 0
                    learning = _learning(learning_proto, remaining=remaining, secs=hard_delay(steps, remaining), elapsed=int(here.learning.elapsed_secs), memory=memory)
                else:
                    review.elapsed_days = 0
                    learning = _learning(learning_proto, remaining=remaining_for_good(steps, remaining), secs=good_delay(steps, remaining), elapsed=0, memory=memory)
                state.relearning.learning.CopyFrom(learning)
                state.relearning.review.CopyFrom(review)
            else:
                how = out[index]
                left = len(steps) if index == 0 else 0
                elapsed_secs = int(here.learning.elapsed_secs) if index in (1, 2) else 0
                if how[0] == "secs":
                    review.scheduled_days = 1
                    state.relearning.learning.CopyFrom(_learning(learning_proto, remaining=left, secs=how[1], elapsed=elapsed_secs, memory=memory))
                    state.relearning.review.CopyFrom(review)
                else:
                    review.scheduled_days = how[1]
                    state.review.CopyFrom(review)
                    told[BUTTONS[index]] = (how[1], how[2])
            made[index] = state
    else:
        return None

    filtered = not states.current.HasField("normal")
    for index, state in enumerate(made):
        if state is None:
            continue
        s90 = s90s[index] if index < len(s90s) else None
        if s90 is not None and math.isfinite(s90) and s90 > 0:
            for part in (_inner(state, "review"), _inner(state, "learning")):
                if part is not None and part.HasField("memory_state"):
                    if part.memory_state.difficulty <= 0:
                        part.memory_state.difficulty = 5.0
                    part.memory_state.stability = float(s90)
        target = answers[index]
        if filtered and ctx.in_filtered_deck and not state.HasField("review"):
            # a rescheduling filtered deck keeps the card while it is not a review card
            wrapped = type(target)()
            wrapped.filtered.rescheduling.original_state.CopyFrom(state)
            custom = target.custom_data
            target.CopyFrom(wrapped)
            if custom:
                target.custom_data = custom
        else:
            target.normal.CopyFrom(state)
    return told


def _inner(state: Any, name: str) -> Any:
    """The review or learning part of a normal state."""
    if name == "review":
        if state.HasField("review"):
            return state.review
        if state.HasField("relearning"):
            return state.relearning.review
        return None
    if state.HasField("learning"):
        return state.learning
    if state.HasField("relearning"):
        return state.relearning.learning
    return None
