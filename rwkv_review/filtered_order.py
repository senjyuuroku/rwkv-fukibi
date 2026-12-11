"""The order of a filtered deck by RWKV recall (S23's order).

In the fork, a filtered deck's search ordered by retrievability (ascending or
descending) is sorted, with FSRS on, by a key of its own
(rslib/src/scheduler/filtered/mod.rs `move_cards_matching_term_with_exact_fsrs_order`):
the card's RWKV recall now where the model has scored it (the scores made
for the deck's searches just before: qt/aqt/rwkv_scheduler.py
`prepare_filtered_deck_retrievability_scores`), else FSRS's retrievability
with the preset's decay, else an SM-2 overdueness; equal keys by Anki's hash
of id and modification time, then by id. The first `limit` cards in that
order are moved into the deck, at positions in that order.

Stock Anki sorts by FSRS's retrievability alone. So the add-on chooses the
cards itself, by the fork's key, hands Anki's build the search as the ids of
those cards (`cid:`), and then gives the cards the positions in the deck the
fork gives them (their `due` inside the deck, which is the order Anki shows
them in): the one write this needs, to the cards just moved into the deck,
inside the build's undo step. A search of the deck that is not ordered so
is Anki's to fill, as it is in the fork; where one such comes before an
ordered one, Anki fills it first in a build of its own (the second search
then takes from the cards left), and keeps its own order.

This applies where the fork's does: FSRS on, a search with a limit ordered by
retrievability, and the model in use (a preset with RWKV-Instant or
RWKV-Curve). Without a model in use Anki's own order applies (the fork's
differs from it only for cards of equal retrievability and for FSRS-7).
"""

from __future__ import annotations

import json
import struct
import time
from typing import Any, Callable, Sequence

from . import fuzz, settings

_F32 = struct.Struct("f")
ASCENDING, DESCENDING = 8, 9  # FilteredDeckConfig.SearchTerm: RETRIEVABILITY_ASCENDING, _DESCENDING
START = -100_000  # where Anki numbers the cards of a filtered deck from


def f32(value: float) -> float:
    try:
        return _F32.unpack(_F32.pack(value))[0]
    except OverflowError:
        return float("inf") if value > 0 else float("-inf")


class State:
    fsrs_order_once = False  # "Build Deck Now in FSRS Order" was chosen: the next build is Anki's own
    last: dict[str, Any] = {}  # what the last ordered build did (for the tests)


state = State()


def ordered_terms(terms: Sequence[Any]) -> list[int]:
    """The searches (of the first two, as Anki builds them) with a limit
    and an order by retrievability."""
    return [index for index, term in enumerate(list(terms)[:2]) if int(term.limit) > 0 and int(term.order) in (ASCENDING, DESCENDING)]


def wanted(col: Any, terms: Sequence[Any], default_on: bool) -> bool:
    """Whether the fork's order applies to a deck with these searches: FSRS
    on, one of them ordered by retrievability, and a preset with RWKV."""
    if not ordered_terms(terms):
        return False
    if not bool(col.all_config().get("fsrs", False)):
        return False
    return settings.in_use(col.decks.all_config(), default_on)


def _sm2_key(due: int, ivl: int, today: int, next_day_at: int) -> float:
    """The fork's `sm2_relative_overdueness_key`."""
    review_day = due - ivl
    if due > 365_000:
        days = max(0, (next_day_at & 0xFFFFFFFF) - (due & 0xFFFFFFFF)) // 86_400
    else:
        days = max(0, today - review_day) if review_day >= 0 else 0  # (a negative day, as u32, is far in the future there)
    return f32(-f32(f32(float(days)) + f32(0.001)) / f32(max(float(ivl), 1.0)))


def _elapsed_secs(lrt: int | None, due: int, ivl: int, today: int, now: int) -> int:
    """The fork's `elapsed_seconds_since_last_review`."""
    if lrt is not None:
        return max(0, now - lrt)
    if due > 365_000:
        return max(0, now - max(0, due - ivl))
    review_day = due - ivl
    return (max(0, today - review_day) if review_day >= 0 else 0) * 86_400


def fsrs_key(stability: float, elapsed_secs: int, decay: float) -> float:
    """FSRS's retrievability as the fork computes it for the order
    (`fsrs_current_retrievability_for_state` with the preset's parameters;
    fsrs-rs `power_forgetting_curve` in single precision)."""
    d = f32(decay) if decay > 0.0 else f32(fuzz.decay_of({}))
    s = max(f32(stability), f32(0.0001))
    factor = f32(f32(f32(0.9) ** f32(1.0 / -d)) - 1.0)
    days = f32(f32(float(elapsed_secs)) / f32(86_400.0))
    return f32(f32(f32(f32(days / s) * factor) + 1.0) ** -d)


def keys(col: Any, ids: Sequence[int], scores: dict[int, float]) -> dict[int, tuple[float, int]]:
    """Each card's key and Anki's hash of its id and modification time."""
    if not ids:
        return {}
    out: dict[int, tuple[float, int]] = {}
    scored_ids = [cid for cid in ids if cid in scores]
    unscored_ids = [cid for cid in ids if cid not in scores]
    for index in range(0, len(scored_ids), 20_000):
        part = ",".join(str(int(c)) for c in scored_ids[index : index + 20_000])
        for cid, tie in col.db.all(f"select id, fnvhash(id, mod) from cards where id in ({part})"):
            out[cid] = (f32(scores[cid]), tie)
    if not unscored_ids:
        return out
    decays: dict[int, float] = {}
    for conf in col.decks.all_config():
        decays[int(conf["id"])] = fuzz.decay_of(conf)
    conf_of = {int(deck["id"]): int(deck.get("conf", 1)) for deck in col.decks.all() if not deck.get("dyn")}
    today = int(col.sched.today)
    next_day_at = int(col.sched.day_cutoff)
    now = int(time.time())
    for index in range(0, len(unscored_ids), 20_000):
        part = ",".join(str(int(c)) for c in unscored_ids[index : index + 20_000])
        for cid, tie, due, odue, odid, ivl, home, data in col.db.all(
            f"select id, fnvhash(id, mod), due, odue, odid, ivl, case when odid != 0 then odid else did end, data from cards where id in ({part})"
        ):
            own_due = odue if odid else due
            memory = None
            lrt = None
            if data and data.startswith("{"):
                try:
                    parsed = json.loads(data)
                except ValueError:
                    parsed = {}
                if isinstance(parsed.get("s"), (int, float)) and isinstance(parsed.get("d"), (int, float)):
                    memory = float(parsed["s"])
                if isinstance(parsed.get("lrt"), int):
                    lrt = parsed["lrt"]
            if memory is not None and memory > 0:
                decay = decays.get(conf_of.get(home, 1), fuzz.decay_of({}))
                out[cid] = (fsrs_key(memory, _elapsed_secs(lrt, own_due, ivl, today, now), decay), tie)
            else:
                out[cid] = (_sm2_key(own_due, ivl, today, next_day_at), tie)
    return out


def chosen(found: Sequence[int], card_keys: dict[int, tuple[float, int]], descending: bool, limit: int) -> list[int]:
    """The fork's sort: by the key (reversed for descending), then by Anki's
    hash, then by id; the first `limit`."""

    def key(cid: int) -> tuple[float, int, int]:
        value, tie = card_keys[cid]
        if value != value:
            value = 0.0  # (NaN: equal to everything in the fork's partial_cmp; not met in practice)
        return (-value if descending else value, tie, cid)

    return sorted(found, key=key)[: max(0, int(limit))]


def build(
    col: Any,
    sched: Any,
    deck: Any,
    texts: list[str | None],
    scores: dict[int, float],
    add_or_update: Callable[[Any, Any], Any],
    find: Callable[[str], Sequence[int]],
    stored: dict[int, str],
    undo_name: str,
    rebuild: bool,
) -> Any:
    """Builds the deck (`deck`: Anki's FilteredDeckForUpdate) with the fork's
    order for its searches ordered by retrievability. `texts`: each search
    for the backend (the RWKV terms rewritten; None: the search as it is);
    `scores`: the RWKV recall of the cards that could be taken; `stored`: the
    text to keep in the deck's options for each search. One undo step, named
    `undo_name`. Returns what Anki's call would: OpChangesWithId, or
    OpChangesWithCount for a rebuild."""
    from anki.collection import OpChangesWithCount, OpChangesWithId

    terms = list(deck.config.search_terms)[:2]
    ordered = set(ordered_terms(terms))
    backend = [texts[i] if i < len(texts) and texts[i] is not None else terms[i].search for i in range(len(terms))]
    step = col.add_custom_undo_entry(undo_name)
    deck_id = int(deck.id)
    try:
        if deck_id:
            sched.empty_filtered_deck(deck_id)  # its cards home first, as Anki's build does
        taken: list[list[int]] = []  # each search's cards, in the order of their places
        anki_positions: dict[int, int] = {}  # the places Anki gave cards of a search it filled itself
        final = list(backend)
        before: set[int] = set()
        for index, term in enumerate(terms):
            later = any(i in ordered for i in range(index + 1, len(terms)))
            if index in ordered:
                text = backend[index]
                found = [cid for cid in find(f"({text}) -is:suspended -is:buried -deck:filtered" if text.strip() else "-is:suspended -is:buried -deck:filtered") if cid not in before]
                cards = chosen(found, keys(col, found, scores), int(term.order) == DESCENDING, int(term.limit))
            elif later:
                # Anki fills this one first, by its own order; the ordered one takes from what is left
                copy = type(deck)()
                copy.CopyFrom(deck)
                copy.id = deck_id
                copy.allow_empty = True
                for i in range(len(terms)):
                    copy.config.search_terms[i].search = final[i] if i < index else (backend[i] if i == index else "cid:0")
                deck_id = int(add_or_update(sched, copy).id)
                rows = col.db.all("select id, due from cards where did = ? order by due, id", deck_id)
                cards = [cid for cid, _due in rows if cid not in before]
                for cid, due in rows:
                    if cid not in before:
                        anki_positions[cid] = due
            else:
                taken.append([])
                continue
            final[index] = "cid:" + (",".join(str(c) for c in sorted(cards)) if cards else "0")
            taken.append(cards)
            before.update(cards)
        copy = type(deck)()
        copy.CopyFrom(deck)
        copy.id = deck_id
        copy.allow_empty = copy.allow_empty or rebuild  # (a rebuild that finds nothing leaves the deck empty, as Anki's)
        for i in range(len(terms)):
            copy.config.search_terms[i].search = final[i]
        out = add_or_update(sched, copy)
        deck_id = int(out.id)
        # the places: each search's cards in the order chosen, numbered on from the search before
        position = START
        moved: dict[int, Any] = {}
        for index, cards in enumerate(taken):
            if not cards and index not in ordered:
                continue
            for offset, cid in enumerate(cards):
                card = col.get_card(cid)
                if int(card.did) != deck_id:
                    continue
                if index in ordered:
                    want = position + offset if card.odue > 0 else card.due  # (Anki numbers a card only if its due date is above 0)
                else:
                    want = anki_positions.get(cid, card.due)
                if card.due != want:
                    card.due = want
                    moved[cid] = card
            position += len(cards)
        if moved:
            col.update_cards(list(moved.values()))
        # the searches as they are to be kept (the fork's text, Anki's normalisation)
        kept = col.decks.get(deck_id)
        if kept and kept.get("dyn"):
            for i, text in stored.items():
                if i < len(kept["terms"]):
                    kept["terms"][i][0] = text
            col.decks.save(kept)
        state.last = {"deck": deck_id, "taken": taken, "moved": len(moved)}
    except BaseException:
        col.merge_undo_entries(step)
        status = col.undo_status()
        if status.last_step == step and status.undo == undo_name:
            col.undo()  # (what was done before the failure: the deck emptied, a first build)
        raise
    changes = col.merge_undo_entries(step)
    if rebuild:
        return OpChangesWithCount(count=col.db.scalar("select count() from cards where did = ?", deck_id), changes=changes)
    return OpChangesWithId(id=deck_id, changes=changes)
