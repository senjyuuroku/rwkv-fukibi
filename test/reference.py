"""Reference copies of code the add-on had before it was made faster, for the
checks that the faster code gives the same results (test_library.py,
`faster_paths_same`). Taken unchanged from the commit named with each, then
dedented to stand as functions: `self` is the session.
"""

from __future__ import annotations

import html
import re
from typing import Any, Iterable

from rwkv_review import settings
from rwkv_review.pending import _CELL
from rwkv_review.session import _SMALLEST_TARGET, Deck, _f32


# rwkv_review/session.py at 4c90fb0: Session.decks
def decks(self) -> dict[int, Deck]:
    """Every deck with its preset's RWKV settings and what its review
    limit leaves for today. Read again after each answer and each change."""
    key = (self.last_id, self.col.sched.today)
    if self._decks is not None and self._decks[0] == key:
        return self._decks[1]
    today = self.col.sched.today
    default_on = bool(self.config["presets_without_a_choice_use_rwkv"])
    presets = {int(conf["id"]): conf for conf in self.col.decks.all_config()}
    parsed: dict[int, settings.PresetSettings] = {}
    off = settings.PresetSettings(False, 0, 0, 0, settings.ORDER_DUE, False)
    new_today: dict[int, int] = {}
    rows = self.col.decks.all()
    ids = {deck["name"]: int(deck["id"]) for deck in rows}
    out: dict[int, Deck] = {}
    limits: dict[int, int] = {}  # a deck's limit less the new cards that count against it
    count_new = not self.collection_settings().new_ignore_review_limit
    for deck in rows:
        did = int(deck["id"])
        name = deck["name"]
        parent = ids.get(name.rsplit("::", 1)[0]) if "::" in name else None
        day, done = deck.get("revToday", [today, 0])
        raw_done = int(done) if day == today else 0
        done_for_min = max(0, raw_done + (settings.review_limit_extension(deck, today) if day == today else 0))
        new_day, new_done = deck.get("newToday", [today, 0])
        new_today[did] = int(new_done) if new_day == today else 0
        new_done = new_today[did] if count_new else 0
        if deck.get("dyn"):
            out[did] = Deck(name, parent, off, 0.9, 1 << 30, done_for_min, False, False, False, 9999, True, 0)
            limits[did] = 1 << 30
            continue
        conf = presets.get(int(deck.get("conf", 1))) or presets.get(1) or {}
        conf_id = int(conf.get("id", 1))
        if conf_id not in parsed:
            parsed[conf_id] = settings.preset_settings(conf, default_on)
        own = deck.get("desiredRetention")
        if own:
            # a deck's own value is kept as a percentage, a preset's as a fraction
            target = float(own) / 100 if float(own) > 1 else float(own)
        else:
            target = float(conf.get("desiredRetention", 0.9))
        limit = None
        for_today = deck.get("reviewLimitToday")
        if for_today and for_today.get("today") == today:
            limit = for_today.get("limit")
        if limit is None:
            limit = deck.get("reviewLimit")
        if limit is None:
            limit = conf.get("rev", {}).get("perDay", 200)
        limits[did] = int(limit) - new_done
        new_limit = None
        new_for_today = deck.get("newLimitToday")
        if new_for_today and new_for_today.get("today") == today:
            new_limit = new_for_today.get("limit")
        if new_limit is None:
            new_limit = deck.get("newLimit")
        if new_limit is None:
            new_limit = conf.get("new", {}).get("perDay", 20)
        new_rem = int(new_limit) - new_today[did]
        if count_new:
            new_rem = min(new_rem, limits[did] - raw_done)
        new_rem = max(0, new_rem)
        respect = bool(deck.get(settings.DECK_SUBDECK_MINIMUMS_KEY, False))
        bury_reviews = bool(conf.get("rev", {}).get("bury", False))
        bury_interday = bool(conf.get("buryInterdayLearning", False))
        minimum = settings.effective_review_minimum(deck, parsed[conf_id], today)
        out[did] = Deck(name, parent, parsed[conf_id], target, max(0, limits[did] - raw_done), done_for_min, respect, bury_reviews, bury_interday, new_rem, False, minimum)
    # (A review card's second and later answers of a day do not count
    # against the limit where the preset says so: they are not in the
    # decks' counts, patch.py sees to that when they are answered.)
    self.new_today = new_today
    self._decks = (key, out)
    self._filtered_waiting = None
    return out


# rwkv_review/session.py at 4c90fb0: Session.due_by_deck
def due_by_deck(self) -> dict[int, int]:
    """How many cards of each deck are at or below their target, or have
    no prediction and are due by date (decks with RWKV-Instant on)."""
    with self._lock:
        if self._due_by_deck[0] != self._version:
            counts: dict[int, int] = {}
            scores = self.scores
            today = self.col.sched.today
            popped = self._popped
            for cid, card in self.cards.items():
                if not card.on or cid in popped:
                    continue
                p = scores.get(cid)
                if p is None or p != p:
                    # no prediction: due by Anki's date, as in the fork
                    if card.due <= today:
                        counts[card.deck] = counts.get(card.deck, 0) + 1
                elif p <= card.target:
                    counts[card.deck] = counts.get(card.deck, 0) + 1
            self._due_by_deck = (self._version, counts)
        return self._due_by_deck[1]


# rwkv_review/session.py at 4c90fb0: Session._queue
def _queue(self, deck_id: int, deck_ids: list[int], decks: dict[int, Deck], rules: settings.PresetSettings, started: float) -> int | None:
    """The fork's queue for the selected deck from the predictions at
    hand (`QueueBuilder`: `gather_cards`, `build`): its first card."""
    root = decks[deck_id]
    scope = self.scope
    col_settings = self.collection_settings()
    now_ms = int(started * 1000)
    today = self.col.sched.today
    day_start_ms = (self.col.sched.day_cutoff - 86_400) * 1000
    # the cards among the last answers made in these decks wait for others
    waiting = set(self._last_answers(deck_ids, rules.min_other_answers))
    # A deck and those above it whose limits count: up to the selected
    # deck, or to the top if Anki is set to start limits from the top.
    above: list[int] = []
    if col_settings.limits_from_top:
        node = root.parent
        while node is not None and node in decks:
            above.append(node)
            node = decks[node].parent
    chain: dict[int, tuple[int, ...]] = {}
    below: dict[int, list[int]] = {}
    for did in deck_ids:
        path, node = [], did
        while node is not None and node in decks:
            path.append(node)
            if node == deck_id:
                path.extend(above)
                break
            node = decks[node].parent
        chain[did] = tuple(path)
        if did != deck_id and did in decks and decks[did].parent is not None:
            below.setdefault(decks[did].parent, []).append(did)
    names = sorted(deck_ids, key=lambda did: decks[did].name if did in decks else "")
    deck_rank = {did: rank for rank, did in enumerate(names)}

    # The daily minimum: of the selected deck, and of subdecks where the
    # deck above them says "Also honor subdeck minimums". `floor`: how
    # many reviews each such deck still misses today.
    floor: dict[int, int] = {}
    depth = {deck_id: 0}
    stack = [deck_id]
    while stack:
        did = stack.pop()
        deck = decks[did]
        floor[did] = max(0, deck.minimum - deck.done) if deck.preset.enabled else 0
        if deck.preset.enabled and deck.respect:
            for child in below.get(did, ()):
                depth[child] = depth[did] + 1
                stack.append(child)
    if any(floor.values()):
        # A deck's cards that wait in a filtered deck (its review or
        # interday-learning queue) count toward the deck's minimum and
        # those above it, as in the fork (`filtered_review_counts_by_original_deck_in`).
        for home, count in self.waiting_in_filtered_decks().items():
            node = home if home in chain else None
            while node is not None and node in decks:
                if node in floor:
                    floor[node] = max(0, floor[node] - count)
                node = decks[node].parent
    wants_more = any(floor.values())

    order = rules.review_order
    by_model = order in (settings.ORDER_RECALL_UP, settings.ORDER_RECALL_DOWN, settings.ORDER_OVERDUENESS)
    other = self._order_key(order, col_settings.fsrs, deck_rank)

    def rank(cid: int, card: Card, p: float | None) -> tuple:
        """A card's place among the reviews."""
        if not by_model:
            return other(cid, card)
        if p is None:
            return (1, card.due, card.tie)  # after the cards the model ranks, by due date
        if order == settings.ORDER_RECALL_DOWN:
            return (0, -p, cid)
        if order == settings.ORDER_OVERDUENESS:
            return (0, _f32(_f32(p) / max(_f32(card.target), _SMALLEST_TARGET)), cid)
        return (0, p, cid)

    eligible: list[tuple[tuple, int, bool]] = []
    spares: list[tuple[float, int]] = []  # cards above their target that may be shown, for the minimum
    with self._lock:
        scores, last_answer, cards, popped = self.scores, self.last_answer, self.cards, self._popped
        for cid, card in cards.items():
            if card.deck not in scope or cid in popped:
                continue
            p = scores.get(cid) if card.on else None
            last = last_answer.get(cid)
            answered_today = last is not None and last >= day_start_ms
            unlimited = answered_today and card.free_same_day
            if p is None or p != p:
                # no prediction, or a preset without RWKV-Instant: Anki's due date decides
                if card.due <= today:
                    eligible.append((rank(cid, card, None), cid, unlimited))
                continue
            if answered_today and not col_settings.same_day:
                continue
            spaced = cid not in waiting and (last is None or now_ms - last >= rules.min_seconds * 1000)
            if not spaced:
                continue  # it has to wait
            if p > card.target:
                if wants_more and not unlimited:
                    spares.append((p, cid))
                continue
            eligible.append((rank(cid, card, p), cid, unlimited))
    eligible.sort()

    # Gathered as the fork gathers: cards in learning steps today first
    # (they are never held back), then those in steps of a day or more,
    # then the reviews in their order; each within the review limits of
    # its deck and the decks above, and one card of a note where the
    # preset buries siblings.
    left = {did: decks[did].left for path in chain.values() for did in path}
    counted = dict.fromkeys(left, 0)  # reviews taken that count for a deck's minimum
    burying = any(decks[did].bury_reviews or decks[did].bury_interday for did in deck_ids if did in decks)
    seen: dict[int, tuple[bool, bool]] = {}
    ids = ",".join(str(int(d)) for d in deck_ids)
    if burying:
        for nid, home in self.col.db.all(
            f"select nid, case when odid != 0 then odid else did end from cards where did in ({ids}) and queue in (1, 4) and due < ?",
            self.col.sched.day_cutoff,
        ):
            deck = decks.get(home)
            mode = (deck.bury_reviews, deck.bury_interday) if deck else (False, False)
            before = seen.get(nid, (False, False))
            seen[nid] = (before[0] or mode[0], before[1] or mode[1])

    def admit(note: int, home: int, review: bool) -> bool:
        """Whether no card of the note gathered before buries this one
        (`get_and_update_bury_mode_for_note`)."""
        if not burying:
            return True
        deck = decks.get(home)
        mode = (deck.bury_reviews, deck.bury_interday) if deck else (False, False)
        before = seen.get(note)
        if before is None:
            seen[note] = mode
            return True
        seen[note] = (before[0] or mode[0], before[1] or mode[1])
        return not (before[0] if review else before[1])

    def take(path: tuple[int, ...], own_deck: bool) -> None:
        for did in path:
            left[did] -= 1
            if own_deck:
                counted[did] += 1

    interday: list[int] = []
    latest = now_ms - rules.min_seconds * 1000
    for cid, did, home, nid in self._interday(ids, today, order, by_model, other):
        last = last_answer.get(cid)
        if cid in waiting or (last is not None and last > latest):
            continue
        path = chain.get(did, ())
        home_deck = decks.get(home)
        unlimited = bool(
            last is not None
            and last >= day_start_ms
            and home_deck is not None
            and home_deck.preset.ignore_limit_same_day
        )
        if (not unlimited and any(left[node] <= 0 for node in path)) or not admit(nid, home, False):
            continue
        if not unlimited:
            take(path, home == did)
        interday.append(cid)
    reviews: list[tuple[tuple, int]] = []
    cut = 0  # due and free to show, but for a daily limit
    cut_seen: set[int] = set()
    for key, cid, unlimited in eligible:
        card = cards[cid]
        path = chain.get(card.deck, ())
        if not unlimited and any(left[node] <= 0 for node in path):
            if burying:
                held = seen.get(card.note)
                if not (held and held[0]) and card.note not in cut_seen:
                    home_deck = decks.get(card.home or card.deck)
                    if home_deck and home_deck.bury_reviews:
                        cut_seen.add(card.note)
                    cut += 1
            else:
                cut += 1
            continue
        if not admit(card.note, card.home or card.deck, True):
            continue
        if not unlimited:
            take(path, card.home in (0, card.deck))
        reviews.append((key, cid))
    self.timings["due_now"] = len(reviews)
    if wants_more:
        for did in floor:
            floor[did] = max(0, floor[did] - counted.get(did, 0))
        if any(floor.values()):
            # the lowest cards fill what is missing, the deepest decks' minimums first
            spares.sort()
            attempted: set[int] = set()
            for level in sorted({depth[did] for did, n in floor.items() if n > 0}, reverse=True):
                here = [did for did in floor if depth[did] == level]
                for p, cid in spares:
                    if not any(floor[did] > 0 for did in here):
                        break
                    if cid in attempted:
                        continue
                    card = cards[cid]
                    path = chain.get(card.deck, ())
                    if not any(did in floor and depth[did] == level and floor[did] > 0 for did in path):
                        continue
                    attempted.add(cid)
                    if any(left.get(did, 0) <= 0 for did in path) or not admit(card.note, card.home or card.deck, True):
                        continue
                    for did in path:
                        left[did] -= 1
                        if card.home in (0, card.deck) and floor.get(did, 0) > 0:
                            floor[did] -= 1
                    reviews.append((rank(cid, card, p), cid))
            reviews.sort()
    self.due_count = len(reviews)
    self.due_uncapped = len(reviews) + cut
    self.queue_ids = [cid for _, cid in reviews]  # the reviews in their order (for the status window and the tests)
    self.main_left = len(reviews) + len(interday)
    # After an undo the card whose answer was taken back comes first, as in
    # Anki and in the fork, until it is answered: whatever the predictions
    # at hand say (most are one answer off just then).
    again = self.cards.get(self.undone) if self.undone is not None else None
    self.head_undone = again is not None and again.on and again.deck in scope
    if self.head_undone:
        self.due_count = max(self.due_count, 1)
        self.due_uncapped = max(self.due_uncapped, self.due_count)
        self.main_left = max(self.main_left, 1)
        self.head_kind = "review"
        self.head_score = (self.undone, self.scores.get(self.undone))
        return self.undone
    # Reviews and the cards in steps of a day or more become one row
    # ("Interday learning/review order"): one kind after the other, or
    # mixed evenly, which starts with the kind there is more of.
    mix = rules.interday_mix
    if interday and (not reviews or mix == settings.BEFORE_REVIEWS or (mix == settings.MIX_WITH_REVIEWS and len(reviews) < len(interday))):
        self.head_kind = "interday"
        return interday[0]
    self.head_kind = "review"
    head = reviews[0][1] if reviews else None
    self.head_score = (head or 0, self.scores.get(head) if head else None)
    return head


# rwkv_review/limits.py at 4c90fb0: in_deck_list
def in_deck_list(tree: str, of: dict[int, tuple[str, str]]) -> str:
    """The deck list's rows as the fork draws them: each count with a name
    of its own, and after the review count what the limits cut (empty where
    they cut nothing). A row built in another way than Anki 26.09 builds it
    is left as it is."""
    in_row = r"(?:(?!</tr\b).)*?"
    for did, (text, title) in of.items():
        row = re.compile(rf"(<tr class='[^']*' id='{int(did)}'{in_row})<td align=end>({in_row})</td><td align=end>({in_row})</td><td align=end>({in_row})</td>", re.S)

        def named(found: Any, did: int = did, text: str = text, title: str = title) -> str:
            cells = []
            for kind, cell in zip(("new", "learn", "review"), found.groups()[1:]):
                cells.append(re.sub(r"<span(?![^>]*\bid=)", f'<span id="deck-{did}-{kind}-count"', cell, count=1))
            cells[2] += f'<span id="deck-{did}-review-limit" class="review-limit" title="{html.escape(title, quote=True)}">{html.escape(text)}</span>'
            return found.group(1) + "".join(f"<td align=end>{cell}</td>" for cell in cells)

        tree = row.sub(named, tree, count=1)
    return tree



# rwkv_review/pending.py at 4c90fb0: scopes, in_deck_list
def scopes(col: Any, enabled_by_default: bool) -> set[int]:
    """The decks whose review count is the model's: those with RWKV-Instant
    on in their preset, and every deck below one (the selected deck's preset
    decides for its subdecks)."""
    presets = {int(conf["id"]): settings.preset_settings(conf, enabled_by_default).enabled for conf in col.decks.all_config()}
    on: list[str] = []
    decks = [deck for deck in col.decks.all() if not deck.get("dyn")]
    for deck in decks:
        if presets.get(int(deck.get("conf", 1)), False):
            on.append(deck["name"])
    out: set[int] = set()
    for deck in col.decks.all():
        name = deck["name"]
        if any(name == top or name.startswith(top + "::") for top in on):
            out.add(int(deck["id"]))
    return out


def pending_in_deck_list(tree: str, deck_ids: Iterable[int]) -> str:
    """The deck list's rows with an ellipsis for the review count of these
    decks. A row built in another way than Anki 26.09 builds it is left as
    it is."""
    in_row = r"(?:(?!</tr\b).)*?"
    for did in deck_ids:
        row = re.compile(rf"(<tr class='[^']*' id='{int(did)}'{in_row}(?:<td align=end>{in_row}</td>){{2}}<td align=end>){in_row}(</td>)", re.S)
        tree = row.sub(lambda found: found.group(1) + _CELL + found.group(2), tree, count=1)
    return tree
