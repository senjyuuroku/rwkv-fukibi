"""Run by test_library.py in a process of its own, with ANKI_TEST_MODE set:
there Anki applies no fuzz, so every interval in its scheduling states is the
one "without fuzz", and `fuzz.deltas` must find 0 for each of them.

    python unfuzzed.py <add-on's parent folder> <collection>

Goes through review cards of every preset, new cards, and cards put into
learning and relearning steps, with FSRS and without. Writes what it found
as JSON. The collection is changed: give it a copy.
"""

from __future__ import annotations

import json
import sys

sys.path.insert(0, sys.argv[1])

from anki.collection import Collection  # noqa: E402
from anki.scheduler.v3 import CardAnswer  # noqa: E402

from rwkv_review import fuzz, patch  # noqa: E402


def main() -> None:
    col = Collection(sys.argv[2])
    col.set_config("loadBalancerEnabled", False)
    out: dict = {"wrong": [], "seen": {}, "unknown": {}, "days": 0}

    def look(cid: int, kind: str, fsrs_on: bool) -> None:
        card = col._backend.get_card(cid)
        states = col._backend.get_scheduling_states(cid)
        target, conf = patch._target_and_preset(col, None, card)
        found = fuzz.deltas(states, conf, target, fsrs_on)
        for name, delta in zip(fuzz.BUTTONS, found):
            review = fuzz.review_of(getattr(states, name))
            if review is None:
                continue
            key = f"{'fsrs' if fsrs_on else 'sm2'} {kind} {name}"
            out["seen"][key] = out["seen"].get(key, 0) + 1
            out["days"] = max(out["days"], int(review.scheduled_days))
            if delta is None:
                out["unknown"][key] = out["unknown"].get(key, 0) + 1
            elif delta != 0:
                out["wrong"].append([key, cid, int(review.scheduled_days), delta])

    def answer(cid: int, rating: int) -> None:
        card = col.get_card(cid)
        card.start_timer()
        col.sched.answer_card(col.sched.build_answer(card=card, states=col._backend.get_scheduling_states(cid), rating=rating))

    model = col.models.by_name("Basic")
    decks = {deck.name: deck.id for deck in col.decks.all_names_and_ids()}
    for fsrs_on in (True, False):
        col.set_config("fsrs", fsrs_on)
        for name in ("Alpha::one", "Beta", "Gamma"):
            did = decks[name]
            cards = col.db.list("select id from cards where did = ? and type = 2 and queue = 2 order by id limit 150", did)
            for cid in cards:
                look(cid, "review", fsrs_on)
            # in steps: failed review cards (where the preset has a relearning step), and new cards
            for cid in cards[:6]:
                answer(cid, CardAnswer.AGAIN)
                if col.db.scalar("select type from cards where id = ?", cid) == 3:
                    look(cid, "relearning", fsrs_on)
            for index in range(4):
                note = col.new_note(model)
                note["Front"], note["Back"] = f"unfuzzed {fsrs_on} {name} {index}", "a"
                col.add_note(note, did)
                cid = note.cards()[0].id
                look(cid, "new", fsrs_on)
                if index >= 2:
                    answer(cid, CardAnswer.AGAIN)
                    if col.db.scalar("select type from cards where id = ?", cid) == 1:
                        look(cid, "learning", fsrs_on)
    col.close()
    print(json.dumps(out))


if __name__ == "__main__":
    main()
