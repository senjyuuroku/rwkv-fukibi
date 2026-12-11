"""A made-up collection for the add-on's tests: no one's data.

Decks, notes and cards are made with the anki library; the review history is
written straight into the review log, the same on every machine (a fixed
seed, fixed times). A few cards are built by hand to exercise the rules that
decide which reviews the model sees; `EXPECTED` says what must come out.
"""

from __future__ import annotations

import os
import random
import time

from anki.collection import Collection

DAY = 86_400
# The collection is always 355 days old, whenever the tests run: "created" on 2025-12-01
# 00:00 UTC, moved on by whole days. What the model predicts depends on how long ago the
# reviews were, and the checks count cards at or below a target; with a fixed date they
# held on the day they were written and failed a few days later.
SHIFT_DAYS = max(0, (int(time.time()) - 1_764_547_200) // DAY - 355)
SHIFT_MS = SHIFT_DAYS * DAY * 1000  # what card ids and review times are moved on by
CREATED = 1_764_547_200 + SHIFT_DAYS * DAY
DAY0 = CREATED - 4 * 3600  # what tests give the engine as the start of day 0
T0 = (CREATED + 10 * DAY) * 1000  # the first cards are made
QUERY_AT = (CREATED + 222 * DAY) * 1000  # a fixed time to compare predictions at
CARDS = 2_400


def build(path: str) -> dict:
    """Writes the collection and returns what the tests need to know."""
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    col = Collection(path)
    col.db.execute("update col set crt = ?", CREATED)
    col.close()
    col = Collection(path)
    col.set_config("fsrs", True)
    # The tests were written with the learning queues kept ("Skip learning/relearning
    # queues" off); the add-on's default (on, where nothing is set) is tried on its own.
    col.set_config("fsrsLearningQueuesDisabled", False)

    # Three presets. "no steps": RWKV-Instant on, saved the way the fork saves
    # it, no learning steps (a failed card stays a review card), no wait in
    # seconds so that tests need not sleep. "with steps": a preset the fork
    # never saw, with Anki's usual relearning step. "off": RWKV-Instant off.
    plain = col.decks.add_config("no steps")
    plain["new"]["delays"] = []
    plain["lapse"]["delays"] = []
    plain["rev"]["perDay"] = 9999
    plain["desiredRetention"] = 0.9
    plain["reviewOrder"] = 7  # ascending retrievability
    plain["jschoreels.rwkv"] = {"rwkv_review_instant_order_enabled": True, "rwkv_review_min_intervening_reviews": 5, "rwkv_review_min_elapsed_secs": 0}
    col.decks.update_config(plain)
    steps = col.decks.add_config("with steps")
    steps["lapse"]["delays"] = [10]
    steps["rev"]["perDay"] = 9999
    steps["desiredRetention"] = 0.85
    steps["reviewOrder"] = 7
    col.decks.update_config(steps)
    off = col.decks.add_config("off")
    off["rev"]["perDay"] = 9999
    off["jschoreels.rwkv"] = {"rwkv_review_instant_order_enabled": False}
    col.decks.update_config(off)
    decks = {}
    for name, conf in (("Alpha", plain), ("Alpha::one", plain), ("Alpha::two", plain), ("Beta", steps), ("Gamma", off)):
        did = col.decks.id(name)
        deck = col.decks.get(did)
        deck["conf"] = conf["id"]
        col.decks.save(deck)
        decks[name] = did
    presets = {"plain": plain["id"], "steps": steps["id"], "off": off["id"]}

    rng = random.Random(20261121)
    model = col.models.by_name("Basic")
    made = []
    homes = ["Alpha::one"] * 5 + ["Alpha::two"] * 3 + ["Beta"] * 2 + ["Alpha"] + ["Gamma"]
    for index in range(CARDS + 8):
        note = col.new_note(model)
        note["Front"] = f"front {index}"
        note["Back"] = f"back {index}"
        home = homes[index % len(homes)]
        col.add_note(note, decks[home])
        made.append((note.cards()[0].id, home))

    # Card ids are creation times in Anki; give the cards a past of their own.
    card_rows, log_rows, used = [], [], set()
    special = {}

    def stamp(ms: int) -> int:
        while ms in used:
            ms += 1
        used.add(ms)
        return ms

    def log(cid: int, at: int, ease: int, kind: int, ivl: int, factor: int = 2500, taken: int | None = None) -> int:
        rid = stamp(at)
        log_rows.append((rid, cid, -1, ease, ivl, max(ivl // 2, 1), factor, taken or rng.randint(1800, 12000), kind))
        return rid

    for index, (old_id, home) in enumerate(made[:CARDS]):
        cid = stamp(T0 + index * 37_000 + rng.randint(0, 20_000))
        at = cid + rng.randint(1, 3) * DAY * 1000 + rng.randint(0, 3_600_000)
        ivl, reps, lapses = 1, 0, 0
        log(cid, at, 3, 0, 1)  # first seen
        reps += 1
        while True:
            at += int(ivl * DAY * 1000 * rng.uniform(0.8, 1.6)) + rng.randint(0, 3_600_000)
            if at > (CREATED + 200 * DAY) * 1000:
                break
            recalled = rng.random() < 0.86
            if recalled:
                ease = rng.choice((2, 3, 3, 3, 4))
                ivl = max(1, int(ivl * rng.uniform(1.6, 2.6)))
            else:
                ease, ivl, lapses = 1, 1, lapses + 1
            log(cid, at, ease, 1, ivl)
            reps += 1
        due_day = (at // 1000 - CREATED) // DAY
        card_rows.append((cid, 2, 2, ivl, due_day, 2500, reps, lapses, old_id))

    # Hand-built cards for the history rules. Times are well apart.
    base = (CREATED + 100 * DAY) * 1000
    def special_card(name: str, slot: int) -> tuple[int, int]:
        old_id, _home = made[CARDS + slot]
        cid = stamp(T0 + 900_000_000 + slot * 1000)
        special[name] = cid
        return cid, old_id
    expected: dict[str, list[tuple[int, str]]] = {}

    # forgotten: only what follows the Forget entry counts
    cid, old = special_card("forgotten", 0)
    log(cid, base, 3, 0, 1); log(cid, base + 5 * DAY * 1000, 3, 1, 4)
    log_rows.append((stamp(base + 9 * DAY * 1000), cid, -1, 0, 0, 4, 0, 0, 4))  # Forget
    a = log(cid, base + 10 * DAY * 1000, 3, 0, 1); b = log(cid, base + 12 * DAY * 1000, 3, 1, 3)
    expected["forgotten"] = [(a, "new"), (b, "review")]
    card_rows.append((cid, 2, 2, 3, 115, 2500, 4, 0, old))
    # new again: a card that is new now has no history
    cid, old = special_card("new_again", 1)
    log(cid, base + 1000, 3, 0, 1); log(cid, base + 3 * DAY * 1000, 3, 1, 3)
    expected["new_again"] = []
    card_rows.append((cid, 0, 0, 0, 5, 0, 0, 0, old))
    # cram without rescheduling, and entries without a rating, do not count
    cid, old = special_card("cram", 2)
    a = log(cid, base + 2000, 3, 0, 1)
    log(cid, base + 2 * DAY * 1000, 3, 3, 1, factor=0)
    log_rows.append((stamp(base + 3 * DAY * 1000), cid, -1, 0, 5, 1, 2500, 0, 5))  # rescheduled
    b = log(cid, base + 4 * DAY * 1000, 4, 1, 6)
    expected["cram"] = [(a, "new"), (b, "review")]
    card_rows.append((cid, 2, 2, 6, 110, 2500, 2, 0, old))
    # learned afresh: a learning answer after a review starts the history again
    cid, old = special_card("relearned", 3)
    log(cid, base + 3000, 3, 0, 1); log(cid, base + 2 * DAY * 1000, 3, 1, 3); log(cid, base + 6 * DAY * 1000, 1, 1, 1)
    a = log(cid, base + 20 * DAY * 1000, 3, 0, 1); b = log(cid, base + 22 * DAY * 1000, 3, 1, 3)
    expected["relearned"] = [(a, "new"), (b, "review")]
    card_rows.append((cid, 2, 2, 3, 125, 2500, 5, 1, old))
    # learning steps: learning answers in a row are one sequence
    cid, old = special_card("steps", 4)
    a = log(cid, base + 4000, 1, 0, -60); b = log(cid, base + 70_000, 3, 0, -600); c = log(cid, base + 700_000, 3, 0, 1)
    d = log(cid, base + 2 * DAY * 1000, 1, 1, 1); e = log(cid, base + 2 * DAY * 1000 + 600_000, 3, 2, 1)
    expected["steps"] = [(a, "new"), (b, "learning"), (c, "learning"), (d, "review"), (e, "relearning")]
    card_rows.append((cid, 2, 2, 1, 103, 2500, 5, 1, old))
    # a history that starts with a review (an imported card)
    cid, old = special_card("imported", 5)
    a = log(cid, base + 5000, 3, 1, 10); b = log(cid, base + 12 * DAY * 1000, 3, 1, 25)
    expected["imported"] = [(a, "review"), (b, "review")]
    card_rows.append((cid, 2, 2, 25, 137, 2500, 2, 0, old))
    # suspended: history counts, but the card is not a candidate
    cid, old = special_card("suspended", 6)
    a = log(cid, base + 6000, 3, 0, 1); b = log(cid, base + 3 * DAY * 1000, 3, 1, 4)
    expected["suspended"] = [(a, "new"), (b, "review")]
    card_rows.append((cid, 2, -1, 4, 107, 2500, 2, 0, old))
    # deleted: reviews of a card that no longer exists
    gone = stamp(T0 + 900_000_000 + 7000)
    log(gone, base + 7000, 3, 0, 1)
    col.remove_notes([col.get_card(made[CARDS + 7][0]).nid])

    for cid, ctype, queue, ivl, due, factor, reps, lapses, old_id in card_rows:
        col.db.execute(
            "update cards set id = ?, type = ?, queue = ?, ivl = ?, due = ?, factor = ?, reps = ?, lapses = ? where id = ?",
            cid, ctype, queue, ivl, due, factor, reps, lapses, old_id,
        )
    col.db.executemany("insert into revlog (id, cid, usn, ease, ivl, lastIvl, factor, time, type) values (?,?,?,?,?,?,?,?,?)", log_rows)
    counted = sum(1 for row in log_rows if 1 <= row[3] <= 4)
    col.close()
    return {"decks": decks, "presets": presets, "special": special, "expected": expected, "cards": CARDS, "log_rows": len(log_rows), "answers": counted}
