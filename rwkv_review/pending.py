"""Review counts that are not known yet are shown as "…", as in the fork.

The fork's deck list shows an ellipsis for every deck that RWKV-Instant
counts (a deck whose preset has it on, and the decks below it) while the
model's state loads or its scores are made again, and its overview does while
the state loads (qt/aqt/deckbrowser.py, `_rwkv_pending_deck_ids`,
`_render_rwkv_deck_counts`; qt/aqt/overview.py, `_rwkv_counts_pending`).
Stock Anki lets add-ons change what the deck list and the overview are about
to draw (`deck_browser_will_render_content`, `overview_will_render_content`):
the number is replaced there. Nothing here needs Anki's windows.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from . import limits, settings

ELLIPSIS = "…"
_CELL = '<span class="review-count">' + ELLIPSIS + "</span>"


def scopes(col: Any, enabled_by_default: bool) -> set[int]:
    """The decks whose review count is the model's: those with RWKV-Instant
    on in their preset, and every deck below one (the selected deck's preset
    decides for its subdecks)."""
    presets = {int(conf["id"]): settings.preset_settings(conf, enabled_by_default).enabled for conf in col.decks.all_config()}
    decks = col.decks.all()
    on = {deck["name"] for deck in decks if not deck.get("dyn") and presets.get(int(deck.get("conf", 1)), False)}
    out: set[int] = set()
    for deck in decks:
        name = deck["name"]
        # the deck itself, or one above it: a name before a "::" in it
        found = name in on
        at = name.find("::")
        while not found and at >= 0:
            found = name[:at] in on
            at = name.find("::", at + 1)
        if found:
            out.add(int(deck["id"]))
    return out


# What stands before a row's review count, and the count's cell up to its end.
_IN_ROW = r"(?:(?!</tr\b).)*?"
_REVIEW_CELL = re.compile(rf"(<tr class='[^']*' id='\d+'{_IN_ROW}(?:<td align=end>{_IN_ROW}</td>){{2}}<td align=end>){_IN_ROW}(</td>)", re.S)


def in_deck_list(tree: str, deck_ids: Iterable[int]) -> str:
    """The deck list's rows with an ellipsis for the review count of these
    decks. A row built in another way than Anki 26.09 builds it is left as
    it is. (One pass over the page, as in limits.py.)"""
    wanted = {int(did) for did in deck_ids}
    found = limits.rows_with_counts(tree, _REVIEW_CELL, wanted)
    if found is None:
        return _in_deck_list_one_by_one(tree, wanted)
    return limits.replaced(tree, found, lambda _did, match: match.group(1) + _CELL + match.group(2))


def _in_deck_list_one_by_one(tree: str, deck_ids: Iterable[int]) -> str:
    for did in deck_ids:
        row = re.compile(r"(<tr class='[^']*' id='%d'.*?(?:<td align=end>.*?</td>){2}<td align=end>).*?(</td>)" % int(did), re.S)
        tree = row.sub(lambda found: found.group(1) + _CELL + found.group(2), tree, count=1)
    return tree


def in_overview(table: str) -> str:
    """The overview's table with an ellipsis for the review count."""
    return re.sub(r"(<span class=\"?review-count\"?>)[^<]*(</span>)", lambda found: found.group(1) + ELLIPSIS + found.group(2), table, count=1)
