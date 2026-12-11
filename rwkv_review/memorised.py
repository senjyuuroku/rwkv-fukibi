"""The Memorised history for add-ons (I12): the recall of every card on every
past day, as the fork computes it for Search Stats Extended
(qt/aqt/rwkv_scheduler.py: `start_rwkv_memorised_history`,
`_compute_rwkv_memorised_history` and the functions and classes around them).

The fork replays the history a day at a time in a runtime of its own; here the
engine does that in a process of its own (`memorised_begin`, `memorised_end`:
engine/README.md), which leaves the running model alone. A run can be stopped
and continued: the days done are kept (a checkpoint) and the next run replays
them without asking about them (`skip_through`). A complete result whose
history has only grown since is continued from its last day that the new
reviews do not touch, as the fork reuses it.

What differs: the engine hands over the values when the run ends, so while it
runs the progress says how many days and values are done but the series by day
(`retrievabilityByDay` and the two beside it) hold only the days of a
checkpoint it continues; the fork fills them in day by day.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import traceback
from array import array
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Sequence

from . import history
from .engine import EngineError, memorised_history


@dataclass(frozen=True)
class RwkvMemorisedCardSeries:
    card_id: int
    note_id: int | None
    start_day: int
    values: bytes  # a little-endian 16-bit value a day: recall × 65,535


@dataclass(frozen=True)
class RwkvMemorisedHistoryResult:
    identity: str
    first_day: int
    last_day: int
    cards: tuple[RwkvMemorisedCardSeries, ...]
    completed_through_day: int | None = None
    total: int = 0
    complete: bool = True


@dataclass
class RwkvMemorisedHistoryJob:
    cancel_event: threading.Event
    display_card_ids: frozenset[int]
    request_identity: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    phase: str = "loading"
    current: int = 0
    total: int = 0
    first_day: int | None = None
    completed_through_day: int | None = None
    retrievability_by_day: list[float] = field(default_factory=list)
    note_retrievability_by_day: list[float] = field(default_factory=list)
    card_count_by_day: list[int] = field(default_factory=list)
    result: RwkvMemorisedHistoryResult | None = None
    checkpoint: RwkvMemorisedHistoryResult | None = None
    done: bool = False
    error: str | None = None


class Context:
    """What a run needs: the collection, the model the add-on predicts recall
    with, its state precision, and a folder for the engine's files."""

    def __init__(self, col: Any, model: str, precision: str, work_dir: str):
        self.col, self.model, self.precision, self.work_dir = col, model, precision, work_dir


# ---- who made a result ------------------------------------------------------------------


def _packed(reviews: Sequence[history.Review]) -> array:
    out = array("q")
    for r in reviews:
        out.extend((r.id, r.card, r.note, r.deck, r.rating, r.kind))
    if sys.byteorder == "big":
        out.byteswap()
    return out


def history_hash(packed: array, count: int) -> str:
    """A hash of the first `count` reviews as the model is given them."""
    return hashlib.blake2b(packed[: 6 * count].tobytes(), digest_size=16).hexdigest()


def _collection_key(col: Any) -> str:
    return hashlib.blake2b(os.path.abspath(col.path).encode("utf8"), digest_size=8).hexdigest()


def day_of(review_id: int, day0: int) -> int:
    return (review_id // 1000 - day0) // 86_400


class _IdentityCache:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.key: Any = None
        self.value: tuple[str, list[history.Review]] | None = None


_identity_cache = _IdentityCache()


def _log_key(col: Any) -> tuple:
    """A quick look at what the history is made of: the review log, the cards'
    changes, the decks (a card moved, a preset changed)."""
    return (
        tuple(col.db.first("select count(), max(id), total(id % 1000003) from revlog")),
        tuple(col.db.first("select count(), max(mod) from cards")),
        tuple(col.db.first("select count(), max(mtime_secs) from decks")),
        history.day0(col),
        int(col.sched.today),
    )


def identity_and_reviews(context: Context) -> tuple[str, list[history.Review]]:
    """The producer identity of the result the current history gives
    (`rwkv_memorised_history_identity`): the collection, the model, the
    history (its last review, count and hash) and today's day. Worked out
    again only when the review log, the cards or the decks changed."""
    col = context.col
    key = (_collection_key(col), context.model, context.precision, _log_key(col))
    with _identity_cache.lock:
        if _identity_cache.key == key and _identity_cache.value is not None:
            return _identity_cache.value
    reviews = history.reviews(col)
    value = {
        "version": 1,
        "collection": key[0],
        "model": [context.model, context.precision],
        "dayStart": history.day0(col),
        "lastReviewId": reviews[-1].id if reviews else 0,
        "reviewCount": len(reviews),
        "historyHash": history_hash(_packed(reviews), len(reviews)),
        "dayOffset": int(col.sched.today),
    }
    out = (json.dumps(value, sort_keys=True, separators=(",", ":")), reviews)
    with _identity_cache.lock:
        _identity_cache.key, _identity_cache.value = key, out
    return out


def identity(context: Context) -> str:
    return identity_and_reviews(context)[0]


# ---- the series of a result -------------------------------------------------------------


def _u16(raw: bytes) -> array:
    if len(raw) % 2:
        raise ValueError("invalid RWKV Memorised UInt16 series")
    values = array("H")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def _u16_bytes(values: array) -> bytes:
    if sys.byteorder == "little":
        return values.tobytes()
    copied = array("H", values)
    copied.byteswap()
    return copied.tobytes()


def aggregate(result: RwkvMemorisedHistoryResult, display: frozenset[int]) -> tuple[list[float], list[float], list[int]]:
    """`_rwkv_memorised_aggregate_series`: for each day the sum of the shown
    cards' recall, the same with each note counted once, and how many cards."""
    completed = result.completed_through_day
    if completed is None:
        return [], [], []
    length = max(0, completed - result.first_day + 1)
    recall, by_note, count = [0.0] * length, [0.0] * length, [0] * length
    notes: dict[int, int] = {}
    for card in result.cards:
        if card.card_id in display and card.note_id is not None:
            notes[card.note_id] = notes.get(card.note_id, 0) + 1
    for card in result.cards:
        if card.card_id not in display:
            continue
        offset = card.start_day - result.first_day
        share = notes.get(card.note_id, 0) if card.note_id is not None else 0
        for index, encoded in enumerate(_u16(card.values)):
            day = offset + index
            if not 0 <= day < length:
                continue
            p = encoded / 65_535
            recall[day] += p
            count[day] += 1
            if share:
                by_note[day] += p / share
    return recall, by_note, count


def _reusable_prefix(completed: RwkvMemorisedHistoryResult, ident: str, first_day: int, last_day: int, total: int, reviews: Sequence[history.Review], day0: int) -> RwkvMemorisedHistoryResult | None:
    """`_rwkv_memorised_completed_prefix_checkpoint`: the days of a complete
    result that the reviews since do not touch, as a checkpoint to go on from."""
    if not completed.complete or completed.completed_through_day != completed.last_day or completed.first_day != first_day or completed.last_day > last_day:
        return None
    try:
        cached, current = json.loads(completed.identity), json.loads(ident)
    except (TypeError, ValueError):
        return None
    if not isinstance(cached, dict) or not isinstance(current, dict):
        return None
    moving = ("lastReviewId", "reviewCount", "historyHash", "dayOffset")
    cached_values = [cached.pop(name, None) for name in moving]
    current_values = [current.pop(name, None) for name in moving]
    last_id, count, hashed, day = cached_values
    if cached != current or not all(isinstance(v, int) for v in (last_id, count, day)) or day != completed.last_day or day > current_values[3] or last_id > current_values[0] or count > current_values[1]:
        return None
    packed = _packed(reviews)
    if count > len(reviews) or (count and reviews[count - 1].id != last_id) or history_hash(packed, count) != hashed:
        return None
    new_days = [day_of(r.id, day0) for r in reviews[count:]]
    if current_values[0] > last_id and not new_days:
        return None
    affected = min(new_days) if new_days else completed.last_day + 1
    through = min(completed.last_day, affected - 1)
    if through < first_day or through >= last_day:
        return None
    cards = []
    for card in completed.cards:
        if card.start_day > through:
            continue
        size = (through - card.start_day + 1) * 2
        if len(card.values) < size or len(card.values) % 2:
            return None
        cards.append(replace(card, values=card.values[:size]))
    return RwkvMemorisedHistoryResult(ident, first_day, last_day, tuple(cards), through, total, False)


# ---- a run ---------------------------------------------------------------------------------


def compute(job: RwkvMemorisedHistoryJob, context: Context, timings: dict[str, float] | None = None) -> None:
    """`_compute_rwkv_memorised_history`, with the engine."""
    import time

    started = time.time()
    col = context.col
    last_day = int(col.sched.today)
    ident, reviews = identity_and_reviews(context)
    day0 = history.day0(col)
    if not reviews:
        with job.lock:
            job.phase, job.current, job.total, job.completed_through_day = "complete", 0, 0, last_day
            job.result = RwkvMemorisedHistoryResult(ident, last_day, last_day, (), last_day)
        return
    first_by_card: dict[int, int] = {}
    note_by_card: dict[int, int | None] = {}
    for r in reviews:
        day = min(day_of(r.id, day0), last_day)
        first_by_card.setdefault(r.card, day)
        note_by_card[r.card] = r.note
    first_day = min(first_by_card.values())
    total = sum(max(0, last_day - day + 1) for day in first_by_card.values())
    # values done by the end of each day: the cards that have begun by then
    begun = [0] * max(2, last_day - first_day + 2)
    for day in first_by_card.values():
        idx = min(max(0, day - first_day), len(begun) - 1)
        begun[idx] += 1
    for index in range(1, len(begun)):
        begun[index] += begun[index - 1]
    done_through = lambda day: sum(begun[: day - first_day + 1]) if day >= first_day else 0  # noqa: E731

    resume = job.checkpoint
    if resume is not None and resume.complete:
        resume = _reusable_prefix(resume, ident, first_day, last_day, total, reviews, day0)
    kept: dict[int, RwkvMemorisedCardSeries] = {}
    skip = None
    if resume is not None and not resume.complete and resume.identity == ident and resume.first_day == first_day and resume.last_day == last_day and resume.completed_through_day is not None and first_day <= resume.completed_through_day < last_day:
        skip = resume.completed_through_day
        expected = {card for card, day in first_by_card.items() if day <= skip}
        kept = {card.card_id: card for card in resume.cards}
        if set(kept) != expected or any(card.start_day != first_by_card[cid] or len(card.values) != 2 * (skip - card.start_day + 1) for cid, card in kept.items()):
            kept, skip = {}, None
    if resume is not None and skip is None:
        with job.lock:
            job.checkpoint = None  # stale or invalid: the fork drops it too
    with job.lock:
        job.phase, job.total, job.first_day = "computing", total, first_day
        job.completed_through_day = skip
        job.current = done_through(skip) if skip is not None else 0
        if skip is not None:
            partial = RwkvMemorisedHistoryResult(ident, first_day, last_day, tuple(kept.values()), skip, total, False)
            job.retrievability_by_day, job.note_retrievability_by_day, job.card_count_by_day = aggregate(partial, job.display_card_ids)

    start_from = skip + 1 if skip is not None else first_day
    if timings is not None:
        timings["continued_after"] = skip if skip is not None else -1  # (the last day kept from before)

    def told(line: dict[str, Any]) -> None:
        day = start_from + int(line.get("current", 0)) - 1
        with job.lock:
            job.completed_through_day = day
            job.current = done_through(day)

    os.makedirs(context.work_dir, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="memorised-", dir=context.work_dir)
    try:
        out = memorised_history(reviews, history.deck_presets(col), context.model, context.precision, day0, folder, last_day, skip_through=skip, cancelled=job.cancel_event.is_set, told=told)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if timings is not None:
        timings["seconds"] = time.time() - started
    completed = out.completed_through_day
    cards: dict[int, RwkvMemorisedCardSeries] = dict(kept)
    for card_id, (note, start, values) in out.cards.items():
        if card_id in kept:
            old = kept[card_id]
            if start != skip + 1:  # type: ignore[operator]
                raise EngineError(f"the continued run begins card {card_id} on day {start}, not {skip + 1}")  # type: ignore[operator]
            cards[card_id] = replace(old, values=old.values + _u16_bytes(values))
        else:
            cards[card_id] = RwkvMemorisedCardSeries(card_id, note_by_card.get(card_id, note), start, _u16_bytes(values))
    if completed is None:
        completed = skip
    result = RwkvMemorisedHistoryResult(ident, first_day, last_day, tuple(cards[c] for c in sorted(cards)), completed, total, bool(out.complete and completed == last_day))
    with job.lock:
        if result.complete:
            job.phase, job.current, job.completed_through_day = "complete", total, last_day
            job.result, job.checkpoint = result, None
        else:
            job.phase = "cancelled"
            job.checkpoint = job.result = result if completed is not None else None
            job.current = done_through(completed) if completed is not None else 0
            job.completed_through_day = completed
        job.retrievability_by_day, job.note_retrievability_by_day, job.card_count_by_day = aggregate(result, job.display_card_ids)


class Jobs:
    """The one run at a time the fork keeps (`_rwkv_memorised_history_job`)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.job: RwkvMemorisedHistoryJob | None = None
        self.timings: dict[str, float] = {}

    def start(self, context: Callable[[], Context], display_card_ids: Sequence[int], resume: RwkvMemorisedHistoryResult | None = None) -> None:
        """`start_rwkv_memorised_history`: an active run for the same cards and
        history goes on; another one is stopped."""
        selected = frozenset(c for c in display_card_ids if isinstance(c, int) and not isinstance(c, bool) and c > 0)
        ctx = context()
        request = identity(ctx)
        job = RwkvMemorisedHistoryJob(cancel_event=threading.Event(), display_card_ids=selected, request_identity=request)
        if resume is not None:
            job.phase = "resuming"
            job.checkpoint = resume
            if not resume.complete:
                job.retrievability_by_day, job.note_retrievability_by_day, job.card_count_by_day = aggregate(resume, selected)
                job.current = sum(len(card.values) // 2 for card in resume.cards)
                job.total = resume.total
                job.first_day = resume.first_day
                job.completed_through_day = resume.completed_through_day
        with self.lock:
            current = self.job
            if current is not None:
                with current.lock:
                    active = not current.done
                if active and current.display_card_ids == selected and current.request_identity == request:
                    return
                if active:
                    current.cancel_event.set()
            self.job = job

        def run() -> None:
            try:
                compute(job, ctx, self.timings)
            except InterruptedError:
                with job.lock:
                    job.phase = "cancelled"
            except Exception as err:
                traceback.clear_frames(err.__traceback__)
                with job.lock:
                    job.phase = "failed"
                    job.error = str(err) or type(err).__name__
            finally:
                with job.lock:
                    job.done = True

        threading.Thread(target=run, name="rwkv-memorised-history", daemon=True).start()

    def progress(self) -> dict[str, object]:
        with self.lock:
            job = self.job
        if job is None:
            return {"phase": "idle", "current": 0, "total": 0, "done": False}
        with job.lock:
            return {
                "phase": job.phase,
                "current": job.current,
                "total": job.total,
                "firstDay": job.first_day,
                "completedThroughDay": job.completed_through_day,
                "retrievabilityByDay": list(job.retrievability_by_day),
                "noteRetrievabilityByDay": list(job.note_retrievability_by_day),
                "cardCountByDay": list(job.card_count_by_day),
                "done": job.done,
                "error": job.error,
            }

    def result(self) -> RwkvMemorisedHistoryResult | None:
        with self.lock:
            job = self.job
        if job is None:
            return None
        with job.lock:
            if not job.done:
                return None
            if job.error is not None:
                raise ValueError(job.error)
            return job.result

    def checkpoint(self) -> RwkvMemorisedHistoryResult | None:
        with self.lock:
            job = self.job
        if job is None:
            return None
        with job.lock:
            return job.checkpoint

    def cancel(self) -> None:
        with self.lock:
            job = self.job
        if job is not None and not job.done:
            job.cancel_event.set()

    def wait(self, timeout: float = 600.0) -> bool:
        """(for the tests) Whether the run ended within `timeout` seconds."""
        import time

        until = time.time() + timeout
        while time.time() < until:
            with self.lock:
                job = self.job
            if job is None:
                return True
            with job.lock:
                if job.done:
                    return True
            time.sleep(0.05)
        return False
