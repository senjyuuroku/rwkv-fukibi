"""The fork's additions to the reviewer and the deck list, on stock Anki's own.

    the timebox bar and its summary       timebox.py
    the fuzz beside an interval           fuzz.py
    the review count drawn again when every card has been predicted again
    the card's recall on the question and the answer (Preferences → Review)

This file is the part that needs Anki's windows. Stock Anki's reviewer has
no hook where the answer buttons are written, so one of its methods is
wrapped (`_buttonTime`): it calls the original and adds to what it returns,
and returns that unchanged if anything fails.
"""

from __future__ import annotations

import html
import json
import time
from typing import Any

from aqt import gui_hooks, mw
from aqt.deckbrowser import DeckBrowser
from aqt.overview import Overview
from aqt.reviewer import Reviewer, ReviewerBottomBar

from . import fuzz, limits, patch, settings, timebox

_values: tuple[int, int, float, dict[str, Any]] | None = None  # the collection's settings read here, kept for a moment


def _collection_values() -> dict[str, Any]:
    """Whether FSRS is on, whether the fuzz is to be shown, and whether recall
    is shown on the question/answer. Read in one call for the whole
    configuration and kept: asking Anki for a single setting that is not there
    is slow (docs/TECHNICAL.md), and a stock collection has none of these keys."""
    global _values
    col = mw.col
    epoch = settings._config_epoch
    if _values is None or _values[0] != id(col) or _values[1] != epoch or time.time() - _values[2] > 60:
        config = col.all_config()
        _values = (
            id(col),
            epoch,
            time.time(),
            {
                "fsrs": config.get("fsrs") is True,
                "fuzz": config.get(settings.SHOW_FUZZ_DELTA) is True,
                "recall_question": config.get(settings.SHOW_RECALL_QUESTION) is True,
                "recall_answer": config.get(settings.SHOW_RECALL_ANSWER) is True,
                "split_limit": config.get(settings.SHOW_REVIEW_LIMIT_SPLIT) is True,
            },
        )
    return _values[3]


def forget_values(*_args: Any) -> None:
    global _values
    _values = None


def fuzz_deltas(reviewer: Any) -> list[int | None]:
    """For the card on screen: how far fuzz moved each answer's interval."""
    card = reviewer._v3.top_card().card
    target, conf = patch._target_and_preset(mw.col, None, card)
    return fuzz.deltas(reviewer._v3.states, conf, target, _collection_values()["fsrs"], patch.state.fuzz.get(int(card.id)))


def _will_set_content(web_content: Any, context: Any) -> None:
    try:
        if isinstance(context, ReviewerBottomBar):
            limit = int(mw.col.conf.get("timeLim", 0) or 0) if mw.col is not None else 0
            web_content.body = timebox.bottom_bar(web_content.body, limit)
            web_content.head += f"<style>{timebox.STYLE}\n{limits.STYLE}</style>"
        elif isinstance(context, (DeckBrowser, Overview)):
            web_content.head += f"<style>{limits.STYLE}</style>"
    except Exception:
        pass  # Anki's own page


def _did_show_question(card: Any) -> None:
    try:
        mw.reviewer.bottom.web.eval(timebox.call(mw.col))
    except Exception:
        pass


# Puts a review count (and optional " (/N)" limit label) into the counts the
# bottom bar shows with the question (matching qt/aqt/data/web/js/reviewer-bottom.ts).
_COUNT_SCRIPT = (
    "(function (n, cttl, lbl, lttl) {"
    " document.querySelectorAll('.review-count').forEach(function (s) { (s.querySelector('u') || s).textContent = n; s.title = cttl; });"
    " document.querySelectorAll('.review-limit').forEach(function (s) { s.textContent = lbl; s.title = lttl; });"
    "})(%d, %s, %s, %s);"
)


def show_review_count(reviewer: Any, count: int, total: int | None = None) -> None:
    """The reviewer's review count (and optional `(/N)` limit label), drawn
    again without the card changing: keeps Anki's capped queue `review_count`
    intact while updating the displayed count according to
    `settings.show_review_limit_split`."""
    v3 = getattr(reviewer, "_v3", None)
    if v3 is not None:
        v3.queued_cards.review_count = int(count)
    split = _collection_values()["split_limit"] if mw.col is not None else False
    shown_num, label, title = limits.display_counts(int(count), total, split_limit=split)
    count_title = "" if split else title
    limit_title = title if split else ""
    reviewer.bottom.web.eval(
        _COUNT_SCRIPT % (shown_num, json.dumps(count_title), json.dumps(label), json.dumps(limit_title))
    )


# The model's recall of the card on screen, where Preferences → Review asks for it
# (`settings.show_recall`): in a corner of the card, out of the card's own layout.
RECALL_STYLE = (
    "#rwkv-recall { position: fixed; top: 6px; right: 10px; z-index: 100; font-size: 12px; "
    "opacity: 0.65; pointer-events: none; font-variant-numeric: tabular-nums; }"
)


def recall_label(session: Any, card_id: int) -> str | None:
    """"R 87.3%" for a card the model has a prediction for, of a deck with
    RWKV-Instant on; None otherwise (no model, a new or learning card, a
    deck without it)."""
    if session is None or not getattr(session, "ready", False):
        return None
    card = session.cards.get(int(card_id))
    p = session.scores.get(int(card_id))
    if card is None or not card.on or p is None or p != p:  # (not a number: no prediction)
        return None
    return f"R {p * 100:.1f}%"


def recall_html(label: str) -> str:
    return f"<style>{RECALL_STYLE}</style><div id=rwkv-recall>{label}</div>"


_get_session: Any = lambda: None  # noqa: E731


def _card_will_show(text: str, card: Any, kind: str) -> str:
    try:
        if kind not in ("reviewQuestion", "reviewAnswer") or mw.col is None:
            return text
        vals = _collection_values()
        if not (vals["recall_question"] if kind == "reviewQuestion" else vals["recall_answer"]):
            return text
        label = recall_label(_get_session(), card.id)
        return text + recall_html(label) if label else text
    except Exception:
        return text  # the card as Anki has it


def install(get_session: Any = None) -> None:
    global _get_session
    if get_session is not None:
        _get_session = get_session
    if getattr(Reviewer, "_rwkv_review_wrapped", False):
        return
    Reviewer._rwkv_review_wrapped = True  # type: ignore[attr-defined]
    original_button_time = Reviewer._buttonTime

    def _buttonTime(self: Any, i: int, v3_labels: Any) -> str:
        out = original_button_time(self, i, v3_labels)
        try:
            if out and out.endswith("</span>") and _collection_values()["fuzz"]:
                key = (int(self.card.id), self._v3.states.SerializeToString())
                kept = getattr(self, "_rwkv_review_fuzz", None)
                if kept is None or kept[0] != key:
                    kept = self._rwkv_review_fuzz = (key, fuzz_deltas(self))
                text = fuzz.label(kept[1][i - 1])
                if text:
                    # (the fork: the delta in a span of its own inside the interval's)
                    out = f'{out[: -len("</span>")]} <span class="fuzz-delta">{text.strip()}</span></span>'
        except Exception:
            pass
        return out

    Reviewer._buttonTime = _buttonTime  # type: ignore[method-assign]
    original_remaining = Reviewer._remaining

    def _remaining(self: Any) -> str:
        out = original_remaining(self)
        if not out:
            return out
        try:
            review_count = int(self._v3.queued_cards.review_count)
            total: int | None = None
            if patch.state.shown is not None:
                total = patch.state.shown[1]
            elif mw.col is not None:
                current = int(mw.col.decks.get_current_id())
                if current not in patch.state.uncapped_by_deck:
                    mw.col.sched.deck_due_tree(current)
                total = patch.state.uncapped_by_deck.get(current)
            split = _collection_values()["split_limit"] if mw.col is not None else False
            shown_num, label, title = limits.display_counts(review_count, total, split_limit=split)
            limit_title = title if split else ""
            span = f'<span class=review-limit title="{html.escape(limit_title, quote=True)}">{html.escape(label)}</span>'
            marker = "<span class=review-count>"
            at = out.find(marker)
            if at != -1:
                end = out.find("</span>", at)
                if end != -1:
                    end += len("</span>")
                    count_span = out[at:end]
                    if not split and title:
                        count_span = f'<span class=review-count title="{html.escape(title, quote=True)}">{count_span[len(marker):]}'
                        if shown_num != review_count:
                            count_span = count_span.replace(f">{review_count}<", f">{shown_num}<", 1)
                    out = out[:at] + count_span + span + out[end:]
        except Exception:
            pass
        return out

    Reviewer._remaining = _remaining  # type: ignore[method-assign]
    gui_hooks.webview_will_set_content.append(_will_set_content)
    gui_hooks.reviewer_did_show_question.append(_did_show_question)
    gui_hooks.card_will_show.append(_card_will_show)
    gui_hooks.operation_did_execute.append(lambda changes, handler: forget_values() if changes.config else None)
    gui_hooks.profile_did_open.append(forget_values)
    gui_hooks.collection_did_load.append(forget_values)
