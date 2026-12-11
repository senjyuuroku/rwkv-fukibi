"""The driver's steps for the fork's search terms (WP8): the Browser's search
box, its warning for a term the fork refuses, and a filtered deck made in
Anki's window with such a search, first while the model is not running (the
fork's question), then rebuilt from the overview."""

import time

from aqt import mw

NAME = "RWKV searched"


def _session(d):
    return d.addon()._session


def _box(title):
    from aqt.qt import QApplication, QMessageBox

    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QMessageBox) and widget.isVisible() and widget.windowTitle() == title:
            return widget
    return None


def _visible(widget):
    try:
        return widget.isVisible()
    except RuntimeError:  # closed, and gone
        return False


def _table_ids(browser):
    return [int(i) for i in browser.table._model._items]


def _type_search(browser, text):
    browser.form.searchEdit.lineEdit().setText(text)
    browser.onSearchActivated()


def _near(d, ids, threshold):
    """Cards whose recall now (asked of the engine by id) is within 0.001 of
    the threshold: they may fall either side between two moments."""
    session = _session(d)
    recall = session.engine.query(sorted(ids), int(time.time() * 1000)) if ids else {}
    return {cid for cid, p in recall.items() if abs(p - threshold) < 1e-3}


def step(d, phase):
    """One step; False if `phase` is not one of these."""
    s = d.state
    if phase == "searches_start":
        import aqt
        from anki.collection import Config

        from rwkv_review import searches

        session = _session(d)
        scores = sorted(session.scores.values())
        s["s_mid"] = f"{scores[len(scores) // 2]:.3f}"
        s["s_written"] = searches.rust_display(searches.f32(float(s["s_mid"])))  # as the fork writes the number
        mw.col.set_config_bool(Config.Bool.BROWSER_TABLE_SHOW_NOTES_MODE, False)
        browser = s["s_browser"] = aqt.dialogs.open("Browser", mw)
        browser.search_for("cid:0")
        # the Browser's own warning, as it shows a search error
        import aqt.browser.browser as names_module

        names = vars(names_module)
        s["s_warnings"] = []
        s["s_show_warning"] = names["showWarning"]
        names["showWarning"] = lambda text, *a, **k: s["s_warnings"].append(text)
        s["s_translations"] = searches.state.translations
        s["s_background"] = searches.state.background
        _type_search(browser, f"prop:rwkv:r<{s['s_mid']}0")  # written back without the 0
        d.go("searches_browser")
    elif phase == "searches_browser":
        from rwkv_review import searches

        browser = s["s_browser"]
        if searches.state.translations > s["s_translations"] and _table_ids(browser) and time.time() - s["since"] > 0.5:
            shown = set(_table_ids(browser))
            threshold = float(s["s_mid"])
            session = _session(d)
            scored = {cid for cid, card in session.cards.items() if card.on}
            recall = session.engine.query(sorted(scored), int(time.time() * 1000))
            mine = {cid for cid, p in recall.items() if p < threshold}
            s["s_report"] = {
                "text": browser.form.searchEdit.lineEdit().text(),
                "shown": len(shown),
                "expected": len(mine),
                "only_review_queue_differ": sorted(shown ^ mine) == sorted((shown ^ mine) & (_near(d, shown ^ mine, threshold) | (shown - scored))),
                "outside_review_queue": len(shown - scored),
                "background": searches.state.background - s["s_background"],
                "title": browser.windowTitle(),
            }
            # (the Browser searches once the editor has saved, reading the box then: one at a time)
            _type_search(browser, "prop:rwkv:r<abc")
            d.go("searches_refused")
    elif phase == "searches_refused":
        from rwkv_review import searches

        if s["s_warnings"] or time.time() - s["since"] > 5:
            s["s_report"]["warnings"] = list(s["s_warnings"])
            s["s_translations"] = searches.state.translations
            _type_search(s["s_browser"], "-is:rwkv:due")
            d.go("searches_due")
    elif phase == "searches_due":
        from rwkv_review import searches

        browser = s["s_browser"]
        if searches.state.translations > s["s_translations"] and time.time() - s["since"] > 0.5:
            shown = set(_table_ids(browser))
            s["s_report"]["not_due"] = {"shown": len(shown), "found": len(set(mw.col.find_cards("-is:rwkv:due"))), "all": mw.col.card_count(), "due": len(set(mw.col.find_cards("is:rwkv:due")))}
            import aqt.browser.browser as names_module

            names_module.showWarning = s["s_show_warning"]
            browser.close()
            # (S23) the model not running: a filtered deck with such a search asks first
            d.addon()._stop()
            s["s_prompts"] = []
            import aqt

            s["s_dialog"] = aqt.dialogs.open("FilteredDeckConfigDialog", mw, search=f"deck:{d.DECK}  prop:rwkv:r<{s['s_mid']}")
            d.go("searches_dialog")
    elif phase == "searches_dialog":
        dialog = s["s_dialog"]
        if getattr(dialog, "deck", None) is not None and time.time() - s["since"] > 0.5:  # (Anki loads the deck in the background)
            dialog.form.name.setText(NAME)
            dialog.form.limit.setValue(9999)
            dialog.accept()
            d.go("searches_prompt")
    elif phase == "searches_prompt":
        box = _box("RWKV State")
        if box is not None:
            s["s_prompts"].append(d.describe(box))
            if len(s["s_prompts"]) == 1:
                d.press(box, "Cancel")
                s["s_after_cancel"] = {"deck": bool(mw.col.decks.by_name(NAME)), "session": _session(d) is not None, "pending": d.addon()._pending is not None}
                s["s_dialog"].accept()  # asked again
            else:
                d.press(box, "Build RWKV State")
                d.go("searches_built")
    elif phase == "searches_built":
        deck = mw.col.decks.by_name(NAME)
        session = _session(d)
        if deck is not None and session is not None and session.ready and not _visible(s["s_dialog"]) and time.time() - s["since"] > 0.5:
            did = int(deck["id"])
            inside = set(mw.col.db.list("select id from cards where did = ?", did))
            term = deck["terms"][0][0]
            found = set(mw.col.find_cards(f"{term} -is:suspended -is:buried"))
            s["s_built"] = {"terms": [t[0] for t in deck["terms"]], "inside": len(inside), "found": len(found), "same": inside == found or not (inside ^ found) - _near(d, inside ^ found, float(s["s_mid"])), "undo": mw.col.undo_status().undo, "progress": d.take_progress()}
            # rebuilt from the overview, as a person would
            kept = mw.col.decks.get(did)
            kept["terms"][0][0] = f"deck:{d.DECK} prop:rwkv:r<1"
            mw.col.decks.save(kept)
            mw.col.decks.select(did)
            mw.moveToState("overview")
            s["s_did"] = did
            d.go("searches_rebuild")
    elif phase == "searches_rebuild":
        if mw.state == "overview" and time.time() - s["since"] > 0.8:
            s["s_rebuild_step"] = mw.col.undo_status().last_step
            mw.overview.rebuild_current_filtered_deck()
            d.go("searches_rebuilt")
    elif phase == "searches_rebuilt":
        if mw.col.undo_status().last_step != s["s_rebuild_step"] and time.time() - s["since"] > 0.5:
            did = s["s_did"]
            deck = mw.col.decks.get(did)
            inside = set(mw.col.db.list("select id from cards where did = ?", did))
            found = set(mw.col.find_cards(f"deck:{d.DECK} prop:rwkv:r<1 -is:suspended -is:buried"))
            s["s_rebuilt"] = {"terms": [t[0] for t in deck["terms"]], "inside": len(inside), "found": len(found), "same": inside == found or not (inside ^ found) - _near(d, inside ^ found, 1.0), "undo": mw.col.undo_status().undo, "rebuild": mw.col.tr.actions_rebuild()}
            d.event("searches", **s["s_report"], prompts=s["s_prompts"], after_cancel=s["s_after_cancel"], built=s["s_built"], rebuilt=s["s_rebuilt"], mid=s["s_mid"], written=s["s_written"])
            mw.col.decks.remove([did])
            _session(d).settings_changed()
            mw.moveToState("deckBrowser")
            d.go("reschedule_start")
    else:
        return False
    return True

