"""Deck list, overview, and reviewer review-count formatting when daily review
limits cap the due count.

By default (`split_limit=False`), capped decks show the actual uncapped due
count `N` directly (with a tooltip explaining the daily limit) whenever at
least one review is allowed today (`shown > 0`), and `0` once the daily limit
is reached. When `split_limit=True` (Preferences → Review → "Show capped review
limit beside total due count"), displays the desktop fork's `M (/N)` format
(`qt/aqt/deckbrowser.py`, `ts/lib/sass/card-counts.scss`,
`ftl/core/decks.ftl`). Nothing here needs Anki's windows.
"""

from __future__ import annotations

import html
import re
from typing import Any, Iterable, Mapping

STYLE = ".review-limit { color: var(--fg-subtle); }"

# A row of Anki 26.09's deck list from its start to its three count cells (new, learning, review).
_ROW_START = re.compile(r"<tr class='[^']*' id='(\d+)'")
_IN_ROW = r"(?:(?!</tr\b).)*?"
_ROW = re.compile(rf"(<tr class='[^']*' id='\d+'{_IN_ROW})<td align=end>({_IN_ROW})</td><td align=end>({_IN_ROW})</td><td align=end>({_IN_ROW})</td>", re.S)
_SPAN_WITH_NUM = re.compile(r"(<span\b[^>]*>)(\s*(?:<u>)?\s*)\d+(\s*(?:</u>)?\s*</span>)", re.S)
_OVERVIEW_REVIEW = re.compile(r"<span class=(?:\"|')?review-count(?:\"|')?>(\d+)</span>")


def tooltip(total: int, count: int) -> str:
    """The fork's `decks-review-limit-tooltip` (ftl/core/decks.ftl)."""
    return f"{int(total)} review cards are due. Daily review limits allow {int(count)} to be shown."


def label_and_tooltip(count: int, total: int | None) -> tuple[str, str]:
    """`(" (/N)", tooltip)` when `total > count`, else `("", "")`."""
    if total is None or int(total) <= int(count):
        return "", ""
    return f" (/{int(total)})", tooltip(int(total), int(count))


def display_counts(count: int, total: int | None, *, split_limit: bool = False) -> tuple[int, str, str]:
    """Returns `(displayed_count, limit_label, tooltip_title)`.

    - Uncapped (`total is None or total <= count`): `(count, "", "")`.
    - `split_limit=True` (fork mode): `(count, " (/total)", tooltip)`.
    - `split_limit=False` (default): `(total, "", tooltip)` when `count > 0`,
      else `(0, "", tooltip)` when the daily limit is exhausted.
    """
    c = int(count)
    if total is None or int(total) <= c:
        return c, "", ""
    t = int(total)
    tip = tooltip(t, c)
    if split_limit:
        return c, f" (/{t})", tip
    return (t if c > 0 else 0), "", tip


def rows_with_counts(tree: str, pattern: Any, wanted: Any) -> list[tuple[int, Any]] | None:
    """The deck list's rows of the decks in `wanted`, each matched by
    `pattern` from its start (the first row of a deck, as a search for it
    finds it), in their order; rows not built as Anki 26.09 builds them are
    skipped without bleeding into following rows."""
    # (a deck's id as Anki writes it; another way of writing a number is no deck's)
    starts = [(found.start(), int(found.group(1)) if found.group(1) == str(int(found.group(1))) else None) for found in _ROW_START.finditer(tree)]
    out: list[tuple[int, Any]] = []
    done: set[int] = set()
    for index, (start, did) in enumerate(starts):
        if did is None or did in done or did not in wanted:
            continue
        found = pattern.match(tree, start)
        if found is None:
            continue
        if index + 1 < len(starts) and found.end() > starts[index + 1][0]:
            continue
        done.add(did)
        out.append((did, found))
    return out


def replaced(tree: str, found: list[tuple[int, Any]], change: Any) -> str:
    """`tree` with each match of `rows_with_counts` replaced by `change(did, match)`."""
    parts, at = [], 0
    for did, match in found:
        parts.append(tree[at : match.start()])
        parts.append(change(did, match))
        at = match.end()
    parts.append(tree[at:])
    return "".join(parts)


def in_deck_list(
    tree: str,
    decks: Iterable[int],
    shown: Mapping[int, int] | None = None,
    uncapped: Mapping[int, int] | None = None,
    pending: set[int] | frozenset[int] = frozenset(),
    *,
    split_limit: bool = False,
) -> str:
    """The deck list's rows of these decks: each count with its fork id, and
    when daily limits cap the review count (`uncapped[did] > shown[did]` and
    `did not in pending`), either shows the uncapped total directly
    (`split_limit=False`) or appends `<span id="deck-<id>-review-limit"
    class="review-limit"> (/N)</span>` (`split_limit=True`)."""
    ordered = list(dict.fromkeys(int(did) for did in decks))
    shown_map = shown or {}
    uncapped_map = uncapped or {}

    def change(did: int, found: Any) -> str:
        return _named(did, found, shown_map, uncapped_map, pending, split_limit)

    found = rows_with_counts(tree, _ROW, set(ordered))
    if found is None:
        return _in_deck_list_one_by_one(tree, ordered, shown_map, uncapped_map, pending, split_limit)
    return replaced(tree, found, change)


def _add_title(span_html: str, title: str) -> str:
    escaped = html.escape(title, quote=True)
    return re.sub(r"<span\b(?![^>]*\btitle=)", f'<span title="{escaped}"', span_html, count=1)


def _named(
    did: int,
    found: Any,
    shown: Mapping[int, int],
    uncapped: Mapping[int, int],
    pending: set[int] | frozenset[int],
    split_limit: bool,
) -> str:
    cells = []
    for kind, cell in zip(("new", "learn", "review"), found.groups()[1:]):
        named = re.sub(r"<span(?![^>]*\bid=)", f'<span id="deck-{did}-{kind}-count"', cell, count=1)
        if kind == "review" and did not in pending and did in shown and did in uncapped:
            shown_num, text, title = display_counts(shown[did], uncapped[did], split_limit=split_limit)
            if split_limit and text:
                named += f'<span id="deck-{did}-review-limit" class="review-limit" title="{html.escape(title, quote=True)}">{html.escape(text)}</span>'
            elif not split_limit and title:
                named = _add_title(named, title)
                if shown_num != shown[did]:
                    named = _SPAN_WITH_NUM.sub(lambda m: f"{m.group(1)}{m.group(2)}{shown_num}{m.group(3)}", named, count=1)
        cells.append(named)
    return found.group(1) + "".join(f"<td align=end>{cell}</td>" for cell in cells)


def _in_deck_list_one_by_one(
    tree: str,
    decks: Iterable[int],
    shown: Mapping[int, int],
    uncapped: Mapping[int, int],
    pending: set[int] | frozenset[int],
    split_limit: bool,
) -> str:
    """`in_deck_list` as a search of the page for each deck (a page whose rows are not Anki's)."""
    for did in decks:
        row = re.compile(r"(<tr class='[^']*' id='%d'.*?)<td align=end>(.*?)</td><td align=end>(.*?)</td><td align=end>(.*?)</td>" % int(did), re.S)
        tree = row.sub(lambda found, did=did: _named(did, found, shown, uncapped, pending, split_limit), tree, count=1)
    return tree


def in_overview(table: str, shown: int, total: int | None, *, split_limit: bool = False) -> str:
    """Updates the Overview table's `<span class=review-count>M</span>` when
    daily limits cap the review count."""
    shown_num, text, title = display_counts(shown, total, split_limit=split_limit)
    if not title:
        return table
    escaped_title = html.escape(title, quote=True)
    if split_limit and text:
        return _OVERVIEW_REVIEW.sub(
            lambda m: f'{m.group(0)}<span class=review-limit title="{escaped_title}">{html.escape(text)}</span>',
            table,
            count=1,
        )
    return _OVERVIEW_REVIEW.sub(
        lambda m: f'<span class=review-count title="{escaped_title}">{shown_num}</span>',
        table,
        count=1,
    )
