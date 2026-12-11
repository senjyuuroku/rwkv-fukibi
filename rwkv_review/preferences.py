"""Preferences → Review → "Show fuzz delta next to answer button intervals",
and the add-on's own "Show RWKV recall on the question" / "… on the answer".

The fork has the box in its Preferences window, after "Show next review time
above answer buttons", and keeps the value in the collection
(qt/aqt/forms/preferences.ui, `showFuzzDelta`; qt/aqt/preferences.py;
`BoolKey::ShowFuzzDeltaAboveAnswerButtons`, stored as
"showFuzzDeltaAboveAnswerButtons"). Stock Anki has no hook for that window,
so the two methods that fill it and save it are wrapped: the box is added
where the fork has it, under the fork's name, and its value is written, when
the window saves, to the same key and into the same undo step.

The window's own save also writes "Allow same day review for (re)learning
steps" (`fsrsShortTermWithStepsEnabled`), which it does not show, whenever
anything else in it was changed: stock Anki reads a missing key as off and
writes that, the fork reads it as on and writes that. The fork's reading is
put in its place, so that a save of the preferences does not turn the switch
off.
"""

from __future__ import annotations

from typing import Any, Callable

from aqt import mw
from aqt.operations import CollectionOp
from aqt.preferences import Preferences
from aqt.qt import QCheckBox, QSizePolicy

from . import settings

LABEL = "Show fuzz delta next to answer button intervals"  # ftl/core/preferences.ftl
# the add-on's own checkboxes, after it
RECALL_QUESTION = "Show RWKV recall on the question"
RECALL_ANSWER = "Show RWKV recall on the answer"
REVIEW_LIMIT_SPLIT = "Show capped review limit beside total due count (e.g. 20 (/100))"


def _add_box(dialog: Any) -> Any:
    form = dialog.form
    box = getattr(form, "showFuzzDelta", None)
    if box is None:
        box = QCheckBox(parent=form.reviewerGroup)
        box.setSizePolicy(QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed))
        box.setObjectName("showFuzzDelta")
        box.setText(LABEL)
        layout = form.showEstimates.parentWidget().layout()
        layout.insertWidget(layout.indexOf(form.showEstimates) + 1, box)
        dialog.setTabOrder(form.showEstimates, box)
        dialog.setTabOrder(box, form.spacebar_rates_card)
        form.showFuzzDelta = box
    return box


def _add_extra_boxes(dialog: Any) -> tuple[Any, Any, Any]:
    """The add-on's own Preferences → Review boxes, after the fuzz's."""
    form = dialog.form
    if getattr(form, "rwkvRecallQuestion", None) is None:
        after = _add_box(dialog)
        layout = after.parentWidget().layout()
        for name, label in (
            ("rwkvRecallQuestion", RECALL_QUESTION),
            ("rwkvRecallAnswer", RECALL_ANSWER),
            ("rwkvShowReviewLimitSplit", REVIEW_LIMIT_SPLIT),
        ):
            box = QCheckBox(parent=form.reviewerGroup)
            box.setSizePolicy(QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed))
            box.setObjectName(name)
            box.setText(label)
            layout.insertWidget(layout.indexOf(after) + 1, box)
            dialog.setTabOrder(after, box)
            setattr(form, name, box)
            after = box
        dialog.setTabOrder(after, form.spacebar_rates_card)
    return form.rwkvRecallQuestion, form.rwkvRecallAnswer, form.rwkvShowReviewLimitSplit


def install() -> None:
    if getattr(Preferences, "_rwkv_review_wrapped", False):
        return
    Preferences._rwkv_review_wrapped = True  # type: ignore[attr-defined]
    original_setup = Preferences.setup_collection
    original_update = Preferences.update_collection

    def setup_collection(self: Any) -> None:
        original_setup(self)
        try:
            if mw.col.all_config().get(settings.SAME_DAY) is None:
                # (the fork's default, for what the window saves without showing it)
                for prefs in (self.prefs, self.old_prefs):
                    prefs.reviewing.fsrs_short_term_with_steps_enabled = True
        except Exception:
            pass
        try:
            self._rwkv_review_step = mw.col.undo_status().last_step
            _add_box(self).setChecked(settings.show_fuzz_delta(mw.col))
        except Exception as err:
            print("RWKV review order: the preference for the fuzz could not be shown:", err)
        try:
            question, answer, limit_split = _add_extra_boxes(self)
            shown = settings.show_recall(mw.col)
            question.setChecked(shown[0])
            answer.setChecked(shown[1])
            limit_split.setChecked(settings.show_review_limit_split(mw.col))
        except Exception as err:
            print("RWKV review order: the preferences for RWKV display could not be shown:", err)

    def update_collection(self: Any, on_done: Callable[[], None]) -> None:
        box = getattr(self.form, "showFuzzDelta", None)
        if box is None or mw.col is None:
            original_update(self, on_done)
            return
        show = box.isChecked()
        question_box = getattr(self.form, "rwkvRecallQuestion", None)
        answer_box = getattr(self.form, "rwkvRecallAnswer", None)
        limit_box = getattr(self.form, "rwkvShowReviewLimitSplit", None)
        recall = (question_box.isChecked(), answer_box.isChecked()) if question_box is not None and answer_box is not None else None
        limit_split = limit_box.isChecked() if limit_box is not None else None
        step = getattr(self, "_rwkv_review_step", None)

        def write(col: Any) -> Any:
            out = settings.write_show_fuzz_delta(col, show, step)
            if recall is not None:
                out = settings.write_show_recall(col, recall[0], recall[1], step) or out
            if limit_split is not None:
                out = settings.write_show_review_limit_split(col, limit_split, step) or out
            return out

        def done(_changes: Any = None) -> None:
            if mw.state == "deckBrowser":
                mw.deckBrowser.refresh()
            elif mw.state == "overview":
                mw.overview.refresh()
            on_done()

        def then() -> None:
            if mw.col is None:
                on_done()
                return
            # after the window's own save, so that this joins its undo step
            if (
                show == settings.show_fuzz_delta(mw.col)
                and (recall is None or recall == settings.show_recall(mw.col))
                and (limit_split is None or limit_split == settings.show_review_limit_split(mw.col))
            ):
                on_done()
                return
            CollectionOp(mw, write).success(done).failure(lambda _err: on_done()).run_in_background()

        original_update(self, then)

    Preferences.setup_collection = setup_collection  # type: ignore[method-assign]
    Preferences.update_collection = update_collection  # type: ignore[method-assign]
