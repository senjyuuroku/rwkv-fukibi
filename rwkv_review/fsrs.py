"""What FSRS predicts for each past review, worked out beside stock Anki.

Stock Anki has no call that returns FSRS's prediction for a past review. It
does give what is needed to work it out and to check the result:

- each preset's parameters (deck options), and Anki's defaults where a preset
  has none;
- the optimiser on reviews chosen by the caller
  (`compute_fsrs_params_from_items`), so parameters can be fitted on the
  earlier part of the history and used to predict the later part;
- the memory state after each review (`card_stats`) and FSRS's log loss over a
  search (`evaluate_params_legacy`, `evaluate_params`): the tests compare this
  module's numbers with those.

So the FSRS-6 formulas are written out here (they are public: the fsrs-rs
project of open-spaced-repetition) and applied to the review log the way
Anki's own evaluation reads it. Nothing is written to the collection.

Which reviews FSRS predicts (Anki's rules for training and evaluation):

- A card's history starts at the first answer of its latest run of learning
  answers, after the latest "Forget". A card whose log has no such start (an
  imported card, a log cut short) is left out, and so is a card that starts
  before the preset's "ignore cards reviewed before" date.
- Answers in a filtered deck that does not reschedule, and entries without a
  rating, are not part of the history.
- Time is counted in whole days from Anki's start of day. The history's first
  answer has no prediction, and neither has an answer on the same day as the
  one before it (a learning step, a second try): FSRS takes those in, but
  predicts only a card's first answer of a day.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, NamedTuple

# Anki's parameters for a preset that has none (fsrs-rs, FSRS-6).
DEFAULT_PARAMETERS = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
    1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
]  # fmt: skip
S_MIN, S_MAX = 0.001, 36_500.0
# The history in time order is cut into FOLDS + 1 parts; each part but the
# first is predicted with parameters fitted on the parts before it. The fork
# does the same with the same number (its FSRS_VALIDATION_FOLDS), and so does
# Anki's own evaluate_params.
FOLDS = 5

_ALL_REVLOG_SQL = "select id, cid, ease, factor, type from revlog order by cid, id"
_CARD_DECKS_SQL = "select id, case when odid != 0 then odid else did end from cards"


class CardHistory(NamedTuple):
    card: int
    preset: int
    ids: list[int]  # review log ids, oldest first
    ratings: list[int]
    days: list[int]  # whole days since the answer before (0 for the first)


class Preset(NamedTuple):
    id: int
    name: str
    parameters: list[float]  # 21 numbers, as the formulas below take them
    optimised: bool  # the preset has parameters of its own (else Anki's defaults)
    ignore_before_ms: int


def filled(parameters: Iterable[float]) -> list[float] | None:
    """Parameters of FSRS 4.5, 5 or 6 as the 21 of FSRS-6, as Anki fills them
    in. None for a list of another length."""
    w = [float(x) for x in parameters]
    if len(w) == 17:
        w[4] = w[5] * 2.0 + w[4]
        inner = w[5] * 3.0 + 1.0
        w[5] = math.log(inner) / 3.0 if inner > 0.0 else 0.001
        w[6] += 0.5
        w += [0.0, 0.0, 0.0, 0.5]
    elif len(w) == 19:
        w += [0.0, 0.5]
    return w if len(w) == 21 else None


def presets(col: Any) -> dict[int, Preset]:
    out: dict[int, Preset] = {}
    for conf in col.decks.all_config():
        own = None
        for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights"):
            if conf.get(key):
                own = filled(conf[key])
                break
        date = conf.get("ignoreRevlogsBeforeDate") or ""
        try:
            before = int(datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) if date else 0
        except ValueError:
            before = 0
        out[int(conf["id"])] = Preset(int(conf["id"]), conf["name"], own or list(DEFAULT_PARAMETERS), own is not None, before)
    return out


def histories(col: Any, deck_presets: dict[int, int], known: dict[int, Preset]) -> list[CardHistory]:
    """Every card's history as FSRS reads it; cards FSRS leaves out are not
    in the list."""
    # (Asking for the day makes Anki do its start-of-day housekeeping if it
    # has not yet today, as any look at the scheduler does; history.day0 asks
    # the same at every start of the add-on.)
    next_day_at = col._backend.sched_timing_today().next_day_at
    home = dict(col.db.all(_CARD_DECKS_SQL))
    out: list[CardHistory] = []
    entries: list[tuple[int, int, int, int]] = []
    current = None

    def finish() -> None:
        deck = home.get(current)  # no card: nothing Anki would evaluate
        preset = known.get(deck_presets.get(deck, 1)) if deck is not None else None
        if preset is None:
            return
        start = None
        # backwards from the latest entry, as Anki does
        for index in range(len(entries) - 1, -1, -1):
            _rid, ease, factor, kind = entries[index]
            if kind == 3 and factor == 0:  # a filtered deck that does not reschedule
                continue
            if 1 <= ease <= 4 and kind == 0:
                start = index
            elif kind == 4 and factor == 0:  # Forget
                break
            elif start is not None:
                break
        if start is None or entries[start][0] < preset.ignore_before_ms:
            return
        ids: list[int] = []
        ratings: list[int] = []
        days: list[int] = []
        previous = 0
        for rid, ease, factor, kind in entries[start:]:
            if not (1 <= ease <= 4) or (kind == 3 and factor == 0):
                continue
            ago = max((next_day_at - rid // 1000) // 86_400, 0)
            days.append(max(previous - ago, 0) if ids else 0)
            previous = ago
            ids.append(rid)
            ratings.append(ease)
        if ids:
            out.append(CardHistory(current, preset.id, ids, ratings, days))

    for rid, cid, ease, factor, kind in col.db.all(_ALL_REVLOG_SQL):
        if cid != current:
            if entries:
                finish()
            current, entries = cid, []
        entries.append((rid, ease, factor, kind))
    if entries:
        finish()
    return out


def states(w: list[float], ratings: list[int], days: list[int]) -> list[tuple[float, float]]:
    """Stability and difficulty after each answer."""
    out: list[tuple[float, float]] = []
    walk(w, ratings, days, None, out)
    return out


def walk(
    w: list[float], ratings: list[int], days: list[int], recall: list[float | None] | None, after: list[tuple[float, float]] | None = None, upto: int | None = None
) -> None:
    """Runs FSRS-6 over one card's answers.

    `recall` gets, for each answer, the recall predicted just before it from
    the answers before it (None for the first answer and for an answer on the
    day of the one before). `after` gets the memory state after each answer.
    """
    decay = w[20] if w[20] > 0.0 else DEFAULT_PARAMETERS[20]
    factor = math.exp(math.log(0.9) / -decay) - 1.0
    exp, hard, easy = math.exp, w[15], w[16]
    easy_start = w[4] - exp(w[5] * 3.0) + 1.0  # the difficulty an Easy first answer gives, not clamped
    s = d = 0.0
    for index in range(len(ratings) if upto is None else upto):
        rating, t = ratings[index], days[index]
        if not (1 <= rating <= 4):
            continue
        if index == 0:
            s = w[rating - 1]
            d = min(max(w[4] - exp(w[5] * (rating - 1)) + 1.0, 1.0), 10.0)
            if recall is not None:
                recall.append(None)
        else:
            if t > 0:
                r = (1.0 + factor * t / s) ** -decay
                if recall is not None:
                    recall.append(r)
                if rating == 1:
                    s = min(w[11] * d ** -w[12] * ((s + 1.0) ** w[13] - 1.0) * exp((1.0 - r) * w[14]), s / exp(w[17] * w[18]))
                else:
                    s *= 1.0 + exp(w[8]) * (11.0 - d) * s ** -w[9] * (exp((1.0 - r) * w[10]) - 1.0) * (hard if rating == 2 else easy if rating == 4 else 1.0)
            else:
                if recall is not None:
                    recall.append(None)
                grown = exp(w[17] * (rating - 3 + w[18])) * s ** -w[19]
                s *= max(grown, 1.0) if rating >= 2 else grown
            d += -w[6] * (rating - 3) * (10.0 - d) / 9.0
            d = min(max(w[7] * (easy_start - d) + d, 1.0), 10.0)
        s = min(max(s, S_MIN), S_MAX)
        if after is not None:
            after.append((s, d))


def recall_after(w: list[float], stability: float, days: float) -> float:
    """The forgetting curve: recall `days` after an answer that left `stability`."""
    decay = w[20] if w[20] > 0.0 else DEFAULT_PARAMETERS[20]
    s = max(float(stability), S_MIN)
    return (1.0 + (math.exp(math.log(0.9) / -decay) - 1.0) * days / s) ** -decay


def predictions(cards: list[CardHistory], parameters: Callable[[int], list[float]]) -> dict[int, float]:
    """FSRS's recall for every review it predicts, by review log id, with the
    parameters `parameters(preset id)` gives."""
    out: dict[int, float] = {}
    for card in cards:
        recall: list[float | None] = []
        walk(parameters(card.preset), card.ratings, card.days, recall)
        for rid, r in zip(card.ids, recall):
            if r is not None:
                out[rid] = r
    return out


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def training_request(
    cards: list[CardHistory],
    targets: list[tuple[int, int, int]],
    prefix: dict[int, tuple[bytes, list[int]]] | None = None,
) -> bytes:
    """`ComputeFsrsParamsFromItemsRequest` for the reviews in `targets`
    ((review id, index into `cards`, position in the card's history), in time
    order): one item per review, holding the card's answers up to it.

    Written as bytes directly. An item is the item before it of the same card
    plus one answer, so half a million of them built as message objects take
    most of a minute, and as bytes a second. test_library.py reads the bytes
    back with Anki's own message class."""
    if prefix is None:
        prefix = {}
    parts: list[bytes] = []
    for _rid, index, position in targets:
        known = prefix.get(index)
        if known is None:
            card = cards[index]
            body = bytearray()
            ends: list[int] = []
            for rating, days in zip(card.ratings, card.days):
                review = b"\x08" + _varint(rating) + (b"\x10" + _varint(days) if days else b"")
                body += b"\x0a" + _varint(len(review)) + review
                ends.append(len(body))
            known = prefix[index] = (bytes(body), ends)
        body_bytes, ends = known
        end = ends[position]
        parts.append(b"\x0a" + _varint(end) + body_bytes[:end])
    return b"".join(parts)


def fold_ranges(total: int, folds: int = FOLDS) -> list[tuple[int, int]]:
    """The parts predicted, as (start, end) in the time-ordered reviews: each
    with parameters fitted on everything before its start."""
    size = total // (folds + 1)
    if size == 0:
        return []
    return [((fold + 1) * size, total if fold == folds - 1 else (fold + 2) * size) for fold in range(folds)]


class HeldOut(NamedTuple):
    recall: dict[int, float]  # by review log id
    folds: dict[int, int]  # preset id -> parts predicted
    failed: dict[int, str]  # preset id -> why a part could not be fitted
    fold_of: dict[int, int] = {}  # review log id -> the part it was predicted in (0 to FOLDS - 1, the fork's fold_index)


def held_out(
    col: Any,
    cards: list[CardHistory],
    progress: Callable[[str], None] = lambda _text: None,
    cancelled: Callable[[], bool] = lambda: False,
    names: dict[int, str] | None = None,
) -> HeldOut:
    """FSRS's recall for each review from parameters that were not fitted on
    it: per preset, Anki's optimiser on the reviews before each part."""
    by_preset: dict[int, list[tuple[int, int, int]]] = {}
    for index, card in enumerate(cards):
        targets = by_preset.setdefault(card.preset, [])
        for position in range(1, len(card.ids)):
            if card.days[position] > 0:
                targets.append((card.ids[position], index, position))
    out = HeldOut({}, {}, {}, {})
    for number, (preset, targets) in enumerate(sorted(by_preset.items()), 1):
        targets.sort()
        name = (names or {}).get(preset, str(preset))
        ranges = fold_ranges(len(targets))
        if not ranges:
            out.failed[preset] = "too few reviews"
            continue
        out.folds[preset] = 0
        prefix: dict[int, tuple[bytes, list[int]]] = {}
        for fold, (start, end) in enumerate(ranges, 1):
            if cancelled():
                raise InterruptedError("stopped")
            progress(f"FSRS: fitting preset {number} of {len(by_preset)} ({name}), part {fold} of {len(ranges)}")
            try:
                reply = col._backend.compute_fsrs_params_from_items_raw(training_request(cards, targets[:start], prefix=prefix))
                w = filled(_floats(reply))
            except InterruptedError:
                raise
            except Exception as err:
                if type(err).__name__ == "Interrupted" or cancelled():
                    raise InterruptedError("stopped") from err
                out.failed[preset] = str(err) or type(err).__name__
                continue
            if w is None:
                out.failed[preset] = "the optimiser returned no parameters"
                continue
            wanted: dict[int, int] = {}  # card -> how far its history has to be run
            for _rid, index, position in targets[start:end]:
                wanted[index] = max(wanted.get(index, 0), position + 1)
            first, last = targets[start][0], targets[end - 1][0]
            for index, upto in wanted.items():
                card = cards[index]
                recall: list[float | None] = []
                walk(w, card.ratings, card.days, recall, upto=upto)
                for rid, r in zip(card.ids, recall):
                    if r is not None and first <= rid <= last:
                        out.recall[rid] = r
                        out.fold_of[rid] = fold - 1
            out.folds[preset] += 1
    return out


def _floats(reply: bytes) -> list[float]:
    """The parameters in a ComputeFsrsParamsResponse."""
    from anki import scheduler_pb2

    return list(scheduler_pb2.ComputeFsrsParamsResponse.FromString(reply).params)
