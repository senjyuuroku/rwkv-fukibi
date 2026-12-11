"""RWKV-Curve's rescheduling (C7, O5's button, D1): the review cards of
RWKV-Curve's presets get the interval, due date and S90 of the model's curve
now, as the fork's "Reschedule Cards with RWKV-Curve Intervals" (deck
options) and its deck list's "RWKV" → "Reschedule With RWKV-Curve",
"Reschedule All Decks" give them (qt/aqt/rwkv_scheduler.py
`reschedule_rwkv_review_cards`, rslib/src/scheduler/rwkv.rs
`apply_rwkv_review_reschedule`).

Which cards, as in the fork: review cards in the review queue (type and queue
review: not suspended, not buried, not in learning or relearning steps), of
the deck and its subdecks (the cards whose deck is one of them; a card in a
filtered deck belongs to the filtered deck) or of every deck, whose own deck's
preset uses RWKV-Curve (as its scheduler, or as RWKV-Instant's fallback: the
fork's `rwkv_review_enabled`), and that have been answered (a time of last
review, from the card or else from the review log).

What each gets, as in the fork: the curve's interval for the desired
retention of its own deck (the deck's, else the preset's), in whole days and
at least one, without fuzz, the load balancer or the preset's minimum and
maximum; the due date that interval after its last review (today less the
days since then, plus the interval; for a card in a filtered deck its
original due date); the S90 as its FSRS stability, with FSRS's difficulty as
it was (5 where there is none; a card without an FSRS memory state gets the
memory state FSRS-6 makes of that S90 with the preset's parameters, as the
fork's `fsrs_memory_state_for_s90`); and that desired retention as the
card's own, where it lies strictly between 0 and 1. Nothing else of the
card, no note, no review-log row.

All the cards' curves come from one engine request (`predict` for the
curve's interval and S90 alone: `Engine.current`), and they are
written in one call (`Collection.update_cards`) inside one undo step of the
fork's name ("RWKV reschedule"). If the engine fails, nothing is written.
"""

from __future__ import annotations

import math
import struct
import time
from typing import Any, NamedTuple, Sequence

from . import fsrs, searches, settings

UNDO_NAME = "RWKV reschedule"  # the fork's Op::Custom("RWKV reschedule")
# the fork's words (qt/aqt/rwkv_scheduler.py, reschedule_rwkv_review_cards_with_progress)
TITLE = "RWKV Reschedule"
PREPARING = "Preparing RWKV reschedule..."
PREPARING_STATE = "Preparing RWKV state..."
FINDING = "Finding RWKV review cards..."
PREDICTING = "Predicting RWKV reschedule intervals..."
SAVING = "Saving RWKV reschedule..."
FAILED = "RWKV reschedule failed."
NOT_STARTED = "RWKV reschedule could not be started."
# ftl/core/decks.ftl
MENU = "RWKV"
THIS_DECK = "Reschedule With RWKV-Curve"
ALL_DECKS = "Reschedule All Decks"
_F32 = struct.Struct("f")


class State:
    told: list[str] = []  # what the user was told, in order (for the tests)
    last: Any = None  # the last Result
    timings: dict[str, float] = {}  # of the last rescheduling: seconds finding the cards, in the engine, writing


state = State()


def done_text(updated: int) -> str:
    return f"RWKV rescheduled {updated} cards."


def _f32(value: float) -> float:
    return _F32.unpack(_F32.pack(value))[0]


def _now_ms() -> int:
    """When the curve is asked about (the tests hold it still)."""
    return int(time.time() * 1000)


class Item(NamedTuple):
    """What a card gets (the fork's `RwkvReviewRescheduleItem`)."""

    card: int
    interval: int  # whole days
    elapsed: int  # whole days from its last answer to the end of today
    s90: float
    target: float  # the desired retention the interval is for


class Result(NamedTuple):
    """`built`: the curve was there to ask (the fork's `built`); `changes`:
    Anki's changes of the write, None if nothing was written."""

    built: bool
    changes: Any
    candidates: int  # cards of RWKV-Curve's presets the rescheduling is for
    predicted: int  # of them, cards the curve placed
    updated: int  # cards written


def target_of(deck: dict[str, Any], conf: dict[str, Any]) -> float:
    """The desired retention of a deck: its own, else its preset's (the
    fork's `effective_desired_retention`, `valid_rwkv_target_retention`)."""
    own = deck.get("desiredRetention")
    if own:
        target = float(own) / 100 if float(own) > 1 else float(own)
    else:
        target = float(conf.get("desiredRetention", 0.9))
    return target if math.isfinite(target) and 0.0 <= target <= 1.0 else 0.9


def candidates(col: Any, deck_id: int | None = None) -> list[tuple[int, int, int, dict[str, Any], float]]:
    """The cards the fork reschedules: (card, note, own deck, preset, target).
    `deck_id`: the cards whose deck is it or one of its subdecks; None: every deck."""
    configs = {int(conf["id"]): conf for conf in col.decks.all_config()}
    decks = {int(deck["id"]): deck for deck in col.decks.all()}
    homes: dict[int, tuple[dict[str, Any], float]] = {}
    for did, deck in decks.items():
        if deck.get("dyn"):
            continue
        conf = configs.get(int(deck.get("conf", 1))) or configs.get(1)
        if conf is not None and settings.curve_enabled(conf):
            homes[did] = (conf, target_of(deck, conf))
    if not homes:
        return []
    where = "type = 2 and queue = 2"
    if deck_id is not None:
        tree = ",".join(str(int(d)) for d in col.decks.deck_and_child_ids(deck_id))
        where += f" and did in ({tree})"
    out = []
    for cid, nid, home in col.db.all(f"select id, nid, case when odid != 0 then odid else did end from cards where {where} order by id"):
        found = homes.get(home)
        if found is not None:
            out.append((cid, nid, home, found[0], found[1]))
    return out


def items(col: Any, session: Any, cards: Sequence[tuple[int, int, int, dict[str, Any], float]], now_ms: int | None = None) -> list[Item] | None:
    """The curve now for every card, in one engine request, with the inputs
    the fork gives (the card's note, own deck, preset, state review; its
    deck's desired retention and the preset's grade order). None if the
    model is not there to ask."""
    if not cards:
        return []
    if session is None:
        return None
    with session._busy:
        if not session.ready or session.engine is None or not searches.same_collection(session.col, col):
            return None
        session.sync_for_search()  # every answer is in the engine before it is asked
        engine = session.engine
    now_ms = _now_ms() if now_ms is None else now_ms
    data: dict[int, str] = {}
    card_ids = [c[0] for c in cards]
    for index in range(0, len(card_ids), 20_000):
        part = ",".join(str(int(c)) for c in card_ids[index : index + 20_000])
        for cid, blob in col.db.all(f"select id, data from cards where id in ({part})"):
            data[cid] = blob
    last = searches._last_review_secs(col, [(cid, data.get(cid)) for cid, *_rest in cards], known_ms=session.last_answer)
    day_cutoff = int(col.sched.day_cutoff)
    specs = []
    of_home: dict[int, tuple[int, bool]] = {}  # (each deck's preset id and grade-order rule read once)
    for cid, nid, home, conf, target in cards:
        if cid in last:
            known = of_home.get(home)
            if known is None:
                known = of_home[home] = (int(conf.get("id", 1)), settings.enforce_grade_order(conf))
            specs.append({"card": cid, "note": nid, "deck": home, "preset": known[0], "state": "review", "target": target, "enforce_grade_order": known[1]})
    session._foreground.set()  # a background update of the predictions waits meanwhile
    try:
        predicted = engine.current(specs, now_ms)
    finally:
        session._foreground.clear()
    targets = {cid: target for cid, _nid, _home, _conf, target in cards}
    out = []
    for spec in specs:
        cid = spec["card"]
        p = predicted.get(cid)
        if p is None or p.interval is None or p.s90 is None:
            continue
        if not (int(p.interval) >= 1 and math.isfinite(p.s90) and _f32(p.s90) > 0.0):
            continue
        out.append(Item(cid, int(p.interval), max(0, day_cutoff - last[cid]) // 86_400, float(p.s90), targets[cid]))
    return out


def _memory_state_for_s90_w(w: Sequence[float], s90: float) -> tuple[float, float]:
    f = _f32
    retention = f(0.9)
    decay = -w[20] if w[20] > 0.0 else -fsrs.DEFAULT_PARAMETERS[20]
    factor = f(f(retention ** f(1.0 / decay)) - 1.0)  # (fsrs-rs model_v6 `memory_state_from_sm2_scalar`)
    stability = f(f(f(max(f(s90), 0.001)) * factor) / factor) if factor else max(f(s90), 0.001)
    divisor = f(f(math.exp(w[8])) * f(stability ** -w[9]))
    divisor = f(divisor * f(math.expm1(f(f(1.0 - retention) * w[10]))))
    if not divisor or not math.isfinite(divisor):
        return f(s90), 5.0
    difficulty = f(11.0 - f(f(2.5 - 1.0) / divisor))
    if not math.isfinite(difficulty):
        difficulty = 5.0
    return f(s90), min(max(difficulty, 1.0), 10.0)


def memory_state_for_s90(parameters: Sequence[float], s90: float) -> tuple[float, float]:
    """(stability, difficulty) FSRS-6 makes of an S90 for a card that has no
    memory state (fsrs-rs `memory_state_from_sm2` with ease 2.5, the S90 as
    the interval and 90% retention, as the fork's `fsrs_memory_state_for_s90`
    asks it): the stability is the S90 itself."""
    w = [_f32(x) for x in (fsrs.filled(parameters) or fsrs.DEFAULT_PARAMETERS)]
    return _memory_state_for_s90_w(w, s90)


def apply(col: Any, planned: Sequence[Item]) -> tuple[Any, int]:
    """Writes the items (the fork's `apply_rwkv_review_reschedule`): one
    `update_cards` inside one undo step named as the fork names it. Returns
    Anki's changes (None if nothing was written) and the number of cards."""
    from anki.cards import FSRSMemoryState

    if not planned:
        return None, 0
    today = int(col.sched.today)
    default_w = [_f32(x) for x in fsrs.DEFAULT_PARAMETERS]
    params_w: dict[int, list[float]] = {}
    for conf in col.decks.all_config():
        own = next((conf[key] for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights") if conf.get(key)), None)
        params_w[int(conf["id"])] = [_f32(x) for x in (fsrs.filled(list(own)) or fsrs.DEFAULT_PARAMETERS)] if own else default_w
    deck_conf: dict[int, int] = {int(d["id"]): int(d.get("conf", 1)) for d in col.decks.all() if not d.get("dyn")}
    cards = []
    for item in planned:
        try:
            card = col.get_card(item.card)
        except Exception:
            continue  # (removed meanwhile)
        if not (int(card.type) == 2 and int(card.queue) == 2):
            continue
        card.ivl = item.interval
        state = card.memory_state
        if state is not None:
            difficulty = state.difficulty if math.isfinite(state.difficulty) and state.difficulty > 0 else 5.0
            card.memory_state = FSRSMemoryState(stability=item.s90, difficulty=difficulty)
        else:
            home = int(card.odid) or int(card.did)
            conf_id = deck_conf.get(home)
            if conf_id is None:
                conf_id = int(col.decks.config_dict_for_deck_id(home).get("id", 1))
                deck_conf[home] = conf_id
            stability, difficulty = _memory_state_for_s90_w(params_w.get(conf_id, default_w), item.s90)
            card.memory_state = FSRSMemoryState(stability=stability, difficulty=difficulty)
        if 0.0 < item.target < 1.0:
            card.desired_retention = item.target
        due = min(max(today - item.elapsed + item.interval, 0), 2**31 - 1)
        if card.odid:
            card.odue = due
        else:
            card.due = due
        cards.append(card)
    if not cards:
        return None, 0
    step = col.add_custom_undo_entry(UNDO_NAME)
    try:
        col.update_cards(cards)
    finally:
        changes = col.merge_undo_entries(step)
    return changes, len(cards)


def reschedule(col: Any, session: Any, deck_id: int | None = None, now_ms: int | None = None, progress: Any = None) -> Result:
    """The fork's `reschedule_rwkv_review_cards`: the cards of `deck_id` and
    its subdecks (None: every deck). `progress(label, value, maximum)`: told
    how far it is, in the fork's words."""
    tell = progress or (lambda *_args: None)
    tell(PREPARING_STATE, None, None)
    tell(FINDING, None, None)
    started = time.time()
    state.timings = {}
    found = candidates(col, deck_id)
    state.timings["find"] = time.time() - started
    if not found:
        return Result(True, None, 0, 0, 0)
    tell(PREDICTING, 0, len(found))
    asked = time.time()
    planned = items(col, session, found, now_ms)
    state.timings["engine"] = time.time() - asked
    if planned is None:
        return Result(False, None, len(found), 0, 0)
    tell(SAVING, len(planned), len(planned))
    written = time.time()
    changes, updated = apply(col, planned)
    state.timings["write"] = time.time() - written
    return Result(True, changes, len(found), len(planned), updated)
