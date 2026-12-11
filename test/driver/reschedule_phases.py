"""The driver's steps for RWKV-Curve's rescheduling (WP6): the deck list's gear
menu ("RWKV" → "Reschedule With RWKV-Curve", "Reschedule All Decks") and the
deck options' "Reschedule Cards with RWKV-Curve Intervals", each undone with
Anki's own Undo."""

import time

from aqt import gui_hooks, mw

BUTTON = r"""
const button = $("rwkv-reschedule");
const enforce = $("rwkv-enforce-grade-order");
const seen = { text: text(button), shown: shown(button), after_enforce: !!button && !!enforce && enforce.closest(".item").nextElementSibling === button.parentElement, heading: text($("rwkv-curve-heading")) };
// the page's own Save, pressed by the button, a moment later: the driver reads what the button shows first
const save = document.querySelector(".button-bar button.primary");
const press = save.click.bind(save);
save.click = () => { seen.pressed = text(button); window.rwkvDriver = seen; setTimeout(press, 1200); };
button.click();
"""


def _session(d):
    return d.addon()._session


def _cards():
    return {row[0]: tuple(row[1:]) for row in mw.col.db.all("select id, did, odid, type, queue, ivl, due, odue, data, mod from cards")}


def _expected(d, deck_id):
    """The engine's curve for the cards the fork reschedules, at the moment the add-on asks."""
    from rwkv_review import reschedule

    found = reschedule.candidates(mw.col, deck_id)
    return {item.card: item for item in reschedule.items(mw.col, _session(d), found, d.state["r_frozen"]) or []}


def _report(d, name, before, expected):
    from rwkv_review import reschedule

    after = _cards()
    changed = {cid for cid in before if before[cid] != after[cid]}
    today = mw.col.sched.today
    same = 0
    for cid, item in expected.items():
        card = mw.col.get_card(cid)
        due = card.odue or card.due
        same += card.ivl == item.interval and due == max(0, today - item.elapsed + item.interval) and abs(card.memory_state.stability - item.s90) <= 1e-4 * max(1.0, item.s90)
    return {
        "told": list(reschedule.state.told),
        "changed": len(changed),
        "unchanged": len(before) - len(changed),
        "as_expected": changed == set(expected),
        "expected": len(expected),
        "same_as_curve": same,
        "only_reviews": all(after[cid][2] == 2 and after[cid][3] == 2 for cid in changed),
        "undo": mw.col.undo_status().undo,
        "undo_action": mw.form.actionUndo.text(),
        "progress": list(d.state["r_progress"]),
    }


def _watch_progress(d):
    """What Anki's progress window was asked to show (its title and words)."""
    progress = mw.progress
    if getattr(progress, "_rwkv_driver", False):
        return
    start, update = progress.start, progress.update

    def started(*args, **kwargs):
        d.state["r_progress"].append(["start", kwargs.get("title"), kwargs.get("label")])
        return start(*args, **kwargs)

    def updated(*args, **kwargs):
        if kwargs.get("label"):
            entry = ["update", kwargs.get("label")]
            if d.state["r_progress"][-1:] != [entry]:
                d.state["r_progress"].append(entry)
        return update(*args, **kwargs)

    progress.start, progress.update = started, updated
    progress._rwkv_driver = True


def _menu(d, deck_id):
    """Opens the deck list's gear menu for a deck, as a click on the gear does, and keeps it."""
    d.state["r_menu"] = None

    def keep(menu, did):
        d.state["r_menu"] = menu

    gui_hooks.deck_browser_will_show_options_menu.append(keep)
    try:
        mw.deckBrowser._showOptions(str(deck_id))
    finally:
        gui_hooks.deck_browser_will_show_options_menu.remove(keep)
    menu = d.state["r_menu"]
    entries = []
    for action in menu.actions():
        sub = action.menu()
        entries.append([action.text(), [a.text() for a in sub.actions()] if sub is not None else None])
    return menu, entries


def _press(menu, label):
    for action in menu.actions():
        sub = action.menu()
        if sub is not None:
            for inner in sub.actions():
                if inner.text() == label:
                    menu.close()
                    inner.trigger()
                    return
    raise RuntimeError(f"no {label!r} in the menu")


def step(d, phase):
    """One step; False if `phase` is not one of these."""
    from rwkv_review import reschedule

    s = d.state
    if phase == "reschedule_start":
        # RWKV-Curve as the fallback of the deck's preset (RWKV-Instant), as the fork stores it
        did = mw.col.decks.id_for_name(d.DECK)
        conf = mw.col.decks.config_dict_for_deck_id(did)
        s["r_before"] = dict(conf.get("jschoreels.rwkv") or {})
        conf["jschoreels.rwkv"] = {**s["r_before"], "rwkv_review_enabled": True}
        mw.col.decks.update_config(conf)
        # and another deck's preset with RWKV-Curve as its scheduler
        other = mw.col.decks.config_dict_for_deck_id(mw.col.decks.id_for_name(d.OTHER))
        s["r_other"] = other.get("jschoreels.rwkv")
        other["jschoreels.rwkv"] = {**(s["r_other"] or {}), "rwkv_review_enabled": True}
        mw.col.decks.update_config(other)
        s["r_models"] = (_session(d).model, _session(d).instant_model)
        d.addon()._follow_presets()
        s["r_progress"] = []
        _watch_progress(d)
        mw.moveToState("deckBrowser")
        d.go("reschedule_wait")
    elif phase == "reschedule_wait":
        session = _session(d)
        if session is not None and session.ready and session.instant_model and mw.state == "deckBrowser" and time.time() - s["since"] > 1.0:
            did = mw.col.decks.id_for_name(d.DECK)
            menu, entries = _menu(d, did)
            s["r_menu_entries"] = entries
            s["r_frozen"] = int(time.time() * 1000)
            reschedule._now_ms = lambda: s["r_frozen"]
            s["r_expected"] = _expected(d, did)
            s["r_cards"] = _cards()
            reschedule.state.told.clear()
            s["r_progress"].clear()
            _press(menu, reschedule.THIS_DECK)
            d.go("reschedule_deck")
    elif phase == "reschedule_deck":
        if reschedule.state.told and time.time() - s["since"] > 0.5:
            s["r_deck"] = _report(d, "deck", s["r_cards"], s["r_expected"])
            mw.undo()
            d.go("reschedule_deck_undone")
    elif phase == "reschedule_deck_undone":
        if time.time() - s["since"] > 1.0:
            s["r_deck"]["restored"] = _cards() == s["r_cards"]
            menu, _entries = _menu(d, mw.col.decks.id_for_name(d.DECK))
            s["r_expected"] = _expected(d, None)
            s["r_cards"] = _cards()
            reschedule.state.told.clear()
            s["r_progress"].clear()
            _press(menu, reschedule.ALL_DECKS)
            d.go("reschedule_all")
    elif phase == "reschedule_all":
        if reschedule.state.told and time.time() - s["since"] > 0.5:
            s["r_all"] = _report(d, "all", s["r_cards"], s["r_expected"])
            mw.undo()
            d.go("reschedule_all_undone")
    elif phase == "reschedule_all_undone":
        if time.time() - s["since"] > 1.0:
            s["r_all"]["restored"] = _cards() == s["r_cards"]
            d.open_options(d.DECK)
            d.go("reschedule_options")
    elif phase == "reschedule_options":
        if d.options_ready():
            s["r_expected"] = _expected(d, mw.col.decks.id_for_name(d.DECK))
            s["r_cards"] = _cards()
            reschedule.state.told.clear()
            s["r_progress"].clear()
            d.in_page(BUTTON, lambda seen: (s.update(r_button=seen), d.go("reschedule_pressed")))
            d.go("reschedule_in_page")
    elif phase == "reschedule_in_page":
        pass
    elif phase == "reschedule_pressed":
        if reschedule.state.told and d.options_closed() and time.time() - s["since"] > 0.5:
            s["r_options"] = _report(d, "options", s["r_cards"], s["r_expected"])
            mw.undo()
            d.go("reschedule_options_undone")
    elif phase == "reschedule_options_undone":
        if time.time() - s["since"] > 1.0:
            s["r_options"]["restored"] = _cards() == s["r_cards"]
            d.event("reschedule", menu=s["r_menu_entries"], deck=s["r_deck"], all=s["r_all"], button=s["r_button"], options=s["r_options"], labels={"options": mw.col.tr.actions_options(), "export": mw.col.tr.actions_export(), "undo": mw.col.tr.undo_undo_action(val=reschedule.UNDO_NAME)})
            reschedule._now_ms = lambda: int(time.time() * 1000)
            d.go("workload_open")  # (WP10) the comparison with FSRS while RWKV-Curve is on: workload_phases.py
    elif phase == "reschedule_restore":
        # the preset as it was, and the model with it
        did = mw.col.decks.id_for_name(d.DECK)
        conf = mw.col.decks.config_dict_for_deck_id(did)
        conf["jschoreels.rwkv"] = s["r_before"]
        mw.col.decks.update_config(conf)
        other = mw.col.decks.config_dict_for_deck_id(mw.col.decks.id_for_name(d.OTHER))
        if s["r_other"] is None:
            other.pop("jschoreels.rwkv", None)
        else:
            other["jschoreels.rwkv"] = s["r_other"]
        mw.col.decks.update_config(other)
        d.addon()._follow_presets()
        d.go("reschedule_back")
    elif phase == "reschedule_back":
        session = _session(d)
        if session is not None and session.ready and (session.model, session.instant_model) == s["r_models"] and time.time() - s["since"] > 1.0:
            d.go("first_run_start")
    else:
        return False
    return True
