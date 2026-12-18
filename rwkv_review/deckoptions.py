"""The fork's RWKV settings in Anki's deck options screen.

Anki tells add-ons when the deck options page has loaded
(`deck_options_did_load`), and the page hands them the extra values of the
preset being edited (`$deckOptions`, `auxData`): see deckoptions.js, which
this runs in the page. What that script changes in a preset is saved by the
page's own Save, like any other option.

Some of the fork's values are not in a preset: the two collection-wide
switches, Anki's load balancer (the fork's "Enable load balancer" under Easy
Days), the deck's "Also honor subdeck minimums", and the model, which the
fork keeps in the profile (models.py). The page cannot save those, so the
script tells them here as they change (a message over the page's bridge), and
they are written when the page has saved: Anki reports every operation it has
carried out (`operation_did_execute`), and the save is the only one there can
be while the deck options window is open or in the moment it closes. Closed
without saving, nothing is written.

"Build Cache" is the fork's button: it saves the page, with the page's own
Save, and then the state is built from the whole history. So does
"Reschedule Cards with RWKV-Curve Intervals", and then the cards of the deck
and its subdecks are rescheduled (reschedule.py).

The fork's FSRS-6 tools (deckoptions_fsrs.js) need the page's own calls to
Anki's backend, and its save:

- "Optimize" asks for `computeFsrsParams`. When the page says so (a header
  the script adds to the request), the parameters are scored before and
  after on the evaluation search and the page is told the result (a header
  of the reply) instead of taking the new parameters at once: the fork's
  "Optimization Result" with "Keep Current" and "Use Optimized".
  `evaluateParamsLegacy` ("Evaluate") uses the evaluation search likewise.
- "Apply Schedule to All Presets" is applied to the presets the page saves
  (`update_deck_configs_op`), so that it is part of the page's own save and
  of its undo step.
- "Save to All Subdecks" leaves the window open and shows the page again, as
  in the fork; Save closes it, as in stock Anki and in the fork.
- "New card intervals at graduation", "Check Health" and "Load Custom Decay
  Table" are worked out here when the page asks (fsrs_tools.py).
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, NamedTuple
from urllib.parse import quote, unquote

from aqt import gui_hooks, mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import QTimer
from aqt.utils import tr

from . import fsrs_tools, models, settings

PREFIX = "rwkv_review:deck_options:"
PLACEMENTS = ("fork", "addons")


class State:
    deck_id = 0  # the deck whose options are open
    step: int | None = None  # Anki's undo position when they were opened
    pending: dict[str, Any] | None = None  # what the page holds that is not in a preset
    closed = True
    placement = ""  # where the page put the settings: "fork" or "addons"
    errors: list[str] = []  # what went wrong in the page
    written = 0  # how often something was written after a save
    build = False  # "Build Cache" was pressed: the page saves, then the state is built
    reschedule = False  # "Reschedule Cards with RWKV-Curve Intervals" was pressed: the page saves, then the deck's cards are rescheduled
    saves = 0  # how often the page has saved
    dialog: Any = None  # the deck options window
    apply: tuple[str, fsrs_tools.CopyOptions] | None = None  # "Apply Schedule to All Presets", until the page saves
    applied = 0  # presets changed by it at the last save
    stayed = False  # the last save left the window open ("Save to All Subdecks")
    compared = 0  # optimisations scored before and after
    workload_runs = 0  # simulations the comparison window started
    workload_seconds: list[float] = []  # how long each took


class Saved(NamedTuple):
    """What a save of the page means for the model."""

    models_changed: bool  # another model, or another pairing, was stored in the profile
    before: tuple[str, str, str | None]  # the model, precision and model beside it that ran by the profile before the save
    build: bool  # "Build Cache" was pressed
    reschedule: bool = False  # "Reschedule Cards with RWKV-Curve Intervals" was pressed
    deck: int = 0  # the deck whose options were saved


state = State()
_addon = ""
_get_session: Callable[[], Any] = lambda: None
_build_cache: Callable[[], None] | None = None
_reschedule: Callable[[int], None] | None = None


_SCRIPT_CACHE: str | None = None


def _script() -> str:
    global _SCRIPT_CACHE
    if _SCRIPT_CACHE is None:
        parts = []
        for name in ("deckoptions.js", "deckoptions_fsrs.js", "deckoptions_workload.js"):
            with open(os.path.join(os.path.dirname(__file__), name), encoding="utf-8") as file:
                parts.append(file.read())
        _SCRIPT_CACHE = "\n".join(parts)
    return _SCRIPT_CACHE


def _texts() -> dict[str, str]:
    """Anki's own words the page shows, in the language in use."""
    return {
        "again": tr.studying_again(),
        "hard": tr.studying_hard(),
        "good": tr.studying_good(),
        "easy": tr.studying_easy(),
        "cancel": tr.actions_cancel(),
        "processing": tr.actions_processing(),
        "help": tr.actions_help(),
        "ok": tr.help_ok(),
        "goodFit": tr.deck_config_fsrs_good_fit(),
        "optimal": tr.deck_config_fsrs_params_optimal(),
        "smallerIsBetter": tr.deck_config_smaller_is_better(),
        "discard": tr.card_templates_discard_changes(),
        "maximumInterval": tr.scheduling_maximum_interval(),
        "learningSteps": tr.deck_config_learning_steps(),
        "relearningSteps": tr.deck_config_relearning_steps(),
        "optimize": tr.deck_config_optimize_button(),
        "moreInfo": tr.help_for_more_info(link="LINK"),
        "openManual": tr.help_open_manual_chapter(name="NAME"),
        "global": tr.deck_config_affects_entire_collection(),
        "desiredRetention": tr.deck_config_desired_retention(),
    }


def _did_load(dialog: Any) -> None:
    col = mw.col
    deck = getattr(dialog, "_deck", None) or col.decks.current()
    deck = col.decks.get(deck["id"], default=False) or deck
    options = settings.collection_settings(col)
    config = mw.addonManager.getConfig(_addon) or {}
    placement = str(config.get("deck_options_placement", "fork")).lower()
    deck_min = settings.deck_review_minimum(deck)
    today_min = settings.deck_review_minimum_today(deck)
    today_num = int(col.sched.today)
    init = {
        "prefix": PREFIX,
        "deck": int(deck["id"]),
        "sameDay": options.same_day,
        "skipQueues": options.skip_learning_queues,
        "respectSubdecks": bool(deck.get(settings.DECK_SUBDECK_MINIMUMS_KEY, False)),
        "minimumDeckOverride": deck_min,
        "minimumTodayOverride": today_min[0] if today_min is not None else None,
        "minimumTodayActive": bool(today_min is not None and today_min[1] == today_num),
        "loadBalancer": options.load_balancer,
        # the page shows the leech action in words: the row's title and the text for suspending
        "leechAction": tr.scheduling_leech_action(),
        "leechSuspend": tr.actions_suspend_card(),
        "leechYoungFromFork": _forks_young_presets(col),
        "enabledByDefault": bool(config.get("presets_without_a_choice_use_rwkv", False)),
        "placement": placement if placement in PLACEMENTS else "fork",
        # the model: the profile's choice, and what each size costs for this collection
        "models": models.page_data(col, mw.pm.profile, config),
        "anki": _texts(),
        "fsrs": options.fsrs,
        "workload": _workload_texts(options.fsrs),
    }
    state.deck_id = init["deck"]
    state.step = col.undo_status().last_step
    state.pending = None
    state.closed = False
    state.placement = ""
    state.build = False
    state.reschedule = False
    state.stayed = False
    state.apply = None
    dialog.web.eval(f"{_script()}\nrwkvReviewDeckOptions({json.dumps(init)});")
    if state.dialog is not dialog:
        # (the page is loaded again after "Save to All Subdecks": one connection)
        state.dialog = dialog
        dialog.finished.connect(_closed)


def _workload_texts(fsrs: bool) -> dict[str, Any]:
    """Anki's own words of the comparison window (the fork's SimulatorModal),
    in the language in use; `[text for 1, text for 2]` where Anki counts.
    Not the two the fork changed: "Net efficiency" and "… net memorized
    cards per hour" are the fork's English (deckoptions_workload.js)."""
    two = lambda make: [make(1).replace("1", "{}", 1), make(2).replace("2", "{}", 1)]  # noqa: E731
    orders = [
        (0, tr.deck_config_sort_order_due_date_then_random()),
        (1, tr.deck_config_sort_order_due_date_then_deck()),
        (2, tr.deck_config_sort_order_deck_then_due_date()),
        (3, tr.deck_config_sort_order_ascending_intervals()),
        (4, tr.deck_config_sort_order_descending_intervals()),
    ]
    # choices.ts: difficultyOrders, retrievabilityOrders
    ease = [(5, tr.deck_config_sort_order_descending_difficulty() if fsrs else tr.deck_config_sort_order_ascending_ease()), (6, tr.deck_config_sort_order_ascending_difficulty() if fsrs else tr.deck_config_sort_order_descending_ease())]
    orders += list(reversed(ease)) if fsrs else ease
    if fsrs:
        orders += [(7, tr.deck_config_sort_order_retrievability_ascending()), (11, tr.deck_config_sort_order_retrievability_descending())]
    orders += [(12, tr.decks_relative_overdueness()), (8, tr.deck_config_sort_order_random()), (9, tr.decks_order_added()), (10, tr.decks_latest_added_first())]
    return {
        "daysToSimulate": tr.deck_config_days_to_simulate(),
        "newLimit": tr.scheduling_new_cardsday(),
        "reviewLimit": tr.scheduling_maximum_reviewsday(),
        "advancedSettings": tr.deck_config_advanced_settings(),
        "maximumInterval": tr.scheduling_maximum_interval(),
        "reviewSortOrder": tr.deck_config_review_sort_order(),
        "newCardsIgnoreReviewLimit": tr.deck_config_new_cards_ignore_review_limit(),
        "smooth": tr.deck_config_smooth_graph(),
        "suspendLeeches": tr.deck_config_suspend_leeches(),
        "leechThreshold": tr.scheduling_leech_threshold(),
        "leechTagOnly": tr.scheduling_tag_only(),
        "simulate": tr.deck_config_simulate(),
        "clear": tr.deck_config_clear_last_simulate(),
        "save": tr.deck_config_save_options_to_preset(),
        "saveConfirm": tr.deck_config_save_options_to_preset_confirm(),
        "radioCount": tr.deck_config_fsrs_simulator_radio_count(),
        "radioTime": tr.statistics_reviews_time_checkbox(),
        "radioMemorized": tr.deck_config_fsrs_simulator_radio_memorized(),
        "memorizedTooltip": tr.statistics_memorized(memorized="{}"),
        "minutesPerDay": two(lambda n: tr.statistics_minutes_per_day(count=n)),
        "reviewsPerDay": two(lambda n: tr.statistics_reviews_per_day(count=n)),
        "noData": tr.statistics_no_data(),
        "reviewOrders": orders,
    }


def _forks_young_presets(col: Any) -> list[str]:
    """The names of the presets that have "Only mark if young again" on by
    the fork's own field alone (settings.py): the page shows them by name.
    A name the page could not tell from another preset's is left out."""
    try:
        found = settings.presets_with_the_forks_field(col)
        if not found:
            return []
        names = [str(conf.get("name", "")) for conf in col.decks.all_config()]
        return [name for name in found.values() if names.count(name) == 1 and not any(other != name and other.startswith(name + " (") for other in names)]
    except Exception as err:
        state.errors.append(str(err))
        return []


def _closed(*_args: Any) -> None:
    # (a comparison still running is of no use now)
    try:
        from . import scheduler_api

        scheduler_api.cancel_rwkv_workload()
    except Exception:
        pass
    # After a save Anki closes the window and then, in the same breath,
    # reports the operation: what is pending is still wanted there. Closed
    # without a save, nothing follows, and it is dropped.
    state.closed = True
    QTimer.singleShot(0, _forget)


def _forget() -> None:
    if state.closed:
        state.pending = None
        state.build = False
        state.reschedule = False
        state.apply = None
        state.dialog = None


def _message(handled: tuple[bool, Any], message: str, context: Any) -> tuple[bool, Any]:
    if not isinstance(message, str) or not message.startswith(PREFIX):
        return handled
    body = message[len(PREFIX) :]
    if body.startswith("error:"):
        state.errors.append(body[6:])
        print("RWKV review order: the deck options section failed:", body[6:])
    elif body.startswith("placed:"):
        state.placement = body[7:]
    elif body == "build":
        state.build = True  # the page saves now: see `operation_did_execute`
    elif body == "build-cancelled":
        state.build = False  # the page did not save
    elif body == "reschedule":
        state.reschedule = True  # the page saves now: see `operation_did_execute`
    elif body == "reschedule-cancelled":
        state.reschedule = False  # the page did not save
    elif body == "reschedule-now":
        # the page has no Save button the script could press: rescheduled without saving
        if _reschedule is not None:
            _reschedule(int(state.deck_id))
    elif body == "build-now":
        # the page has no Save button the script could press: built without saving
        if _build_cache is not None:
            _build_cache()
    elif body.startswith("fsrs:"):
        return (True, _fsrs_message(body[5:]))
    elif body.startswith("workload:"):
        return (True, _workload_message(body[9:]))
    else:
        try:
            values = json.loads(body)
        except ValueError:
            values = None
        if isinstance(values, dict):
            state.pending = values
    return (True, None)


def _fsrs_message(body: str) -> Any:
    """What the FSRS tools of the page ask for (deckoptions_fsrs.js)."""
    kind, _, rest = body.partition(":")
    try:
        values = json.loads(rest) if rest else {}
    except ValueError:
        values = {}
    if kind == "apply":
        source = values.get("source")
        options = fsrs_tools.CopyOptions(**{name: bool(values.get(name, True)) for name in fsrs_tools.CopyOptions._fields})
        state.apply = (str(source), options) if isinstance(source, str) and source and any(options) else None
        return True
    if kind == "close":
        # closed with "Apply Schedule to All Presets" waiting, and the change given up
        state.apply = None
        if state.dialog is not None:
            state.dialog.require_close()
        return True
    if kind == "intervals":
        return _new_card_intervals(values)
    if kind in ("health", "decay"):
        _in_background(kind, values)
        return True
    if kind == "abort":
        if mw.col is not None:
            mw.col.set_wants_abort()
        return True
    return None


def _workload_message(body: str) -> Any:
    """What the comparison window asks for (deckoptions_workload.js): the
    simulations run in the background (workload.py), the page asks how far
    they are."""
    from . import scheduler_api, workload

    kind, _, rest = body.partition(":")
    try:
        values = json.loads(rest) if rest else {}
    except ValueError:
        values = {}
    col = mw.col
    try:
        if kind == "available":
            available = scheduler_api.rwkv_workload_simulation_available()
            return {"available": available, "message": "" if available else workload.NEEDS_CURVE}
        if kind == "defaults":
            conf = _preset_named(col, values.get("preset")) or col.decks.config_dict_for_deck_id(state.deck_id)
            lapse = conf.get("lapse") or {}
            return {
                "newLimit": int((conf.get("new") or {}).get("perDay", 20)),
                "reviewLimit": int((conf.get("rev") or {}).get("perDay", 200)),
                "maxInterval": int((conf.get("rev") or {}).get("maxIvl", 36500)),
                "reviewOrder": int(conf.get("reviewOrder", 0)),
                "newCardsIgnoreReviewLimit": bool(col.all_config().get("newCardsIgnoreReviewLimit", False)),
                "suspendLeeches": int(lapse.get("leechAction", 1)) == 0,
                "leechThreshold": int(lapse.get("leechFails", 8)),
            }
        if kind == "presets":
            return [{"name": f"{conf.get('name', '')} (RWKV)"} for conf in workload.subtree_presets(col, state.deck_id)]
        if kind == "start":
            base = workload.request_from(values.get("request") or {})
            requests = workload.preset_requests(col, state.deck_id, base)
            index = int(values.get("index", 0))
            if not 0 <= index < len(requests):
                return {"error": "no such preset"}
            state.workload_runs += 1
            scheduler_api.start_workload(requests[index][1])
            return {"ok": True}
        if kind == "poll":
            job = scheduler_api.workload_jobs.job
            if job is None:
                return {"done": True, "error": workload.NOT_STARTED}
            reply: dict[str, Any] = {"done": job.done, "current": job.current, "total": job.total, "error": job.error}
            if job.done and job.error is None:
                reply["result"] = job.result
                state.workload_seconds.append(job.seconds)
            return reply
        if kind == "cancel":
            scheduler_api.cancel_rwkv_workload()
            return True
    except Exception as err:
        state.errors.append(f"workload: {err}")
        return {"error": str(err) or type(err).__name__}
    return None


def _preset_named(col: Any, name: Any) -> dict[str, Any] | None:
    for conf in col.decks.all_config():
        if conf.get("name") == name:
            return conf
    return None


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _new_card_intervals(values: dict[str, Any]) -> dict[str, Any]:
    """The fork's "New card intervals at graduation" for what the page shows."""
    col = mw.col
    try:
        conf = _preset_named(col, values.get("preset")) or col.decks.config_dict_for_deck_id(state.deck_id)
        params = values.get("params")
        if isinstance(params, list):
            params = [float(x) for x in params]
            if params and not fsrs_tools.usable(params):
                return {"error": "invalid"}
        texts = {name: values.get(name) for name in ("learnSteps", "relearnSteps")}
        steps = {name: fsrs_tools.parse_steps(text) if isinstance(text, str) else None for name, text in texts.items()}
        maximum = _number(values.get("maximumInterval"))
        review_fuzz = fsrs_tools.review_fuzz_config(col.all_config().get("reviewFuzz", None))
        rows = []
        for retention in (values.get("currentRetention"), values.get("selectedRetention")):
            retention = _number(retention)
            if retention is None:
                retention = float(conf.get("desiredRetention", 0.9))
            ctx = fsrs_tools.context(
                conf,
                params=params or None,
                desired_retention=retention,
                short_term_with_steps=values.get("sameDay") is not False,
                learning_queues_disabled=values.get("skipQueues") is True,
                fuzz=review_fuzz,
                learn_steps=steps["learnSteps"],
                relearn_steps=steps["relearnSteps"],
                maximum_interval=int(maximum) if maximum else None,
            )
            rows.append(fsrs_tools.labels(col, ctx))
        return {"current": rows[0], "selected": rows[1]}
    except Exception as err:  # shown in the page as the fork shows a failed preview
        state.errors.append(f"new card intervals: {err}")
        return {"error": str(err) or type(err).__name__}


def _ignore_before_ms(text: Any) -> int:
    from datetime import datetime, timezone

    if not isinstance(text, str) or not text:
        return 0
    try:
        return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError:
        return 0


def _steps_in_a_day(minutes: list[float]) -> int:
    """The page's count of relearning steps within a day, for the optimiser."""
    count, total = 0, 0.0
    for step in minutes:
        total += step
        if total >= 1440:
            break
        count += 1
    return count


def _in_background(kind: str, values: dict[str, Any]) -> None:
    """"Check Health" and "Load Custom Decay Table": Anki's own evaluations,
    the reply to the page when they are done."""
    reply_to = values.get("id")
    dialog = state.dialog
    from anki import scheduler_pb2

    def op(col: Any) -> Any:
        search = str(values.get("search") or "")
        before = int(values.get("ignoreBeforeMs") or 0) if isinstance(values.get("ignoreBeforeMs"), int) else _ignore_before_ms(values.get("ignoreBefore"))
        if kind == "health":
            steps = fsrs_tools.parse_steps(values["relearnSteps"]) if isinstance(values.get("relearnSteps"), str) else None
            if steps is None:
                conf = _preset_named(col, values.get("preset")) or col.decks.config_dict_for_deck_id(state.deck_id)
                steps = list(conf["lapse"]["delays"])
            result = col._backend.evaluate_params(search=search, ignore_revlogs_before_ms=before, num_of_relearning_steps=_steps_in_a_day(steps))
            return {"logLoss": result.log_loss, "rmseBins": result.rmse_bins}
        rows = []
        params = [float(x) for x in values.get("params") or []]
        for decay in values.get("decays") or []:
            changed = params[:-1] + [float(decay)] if params else []
            reply = scheduler_pb2.EvaluateParamsResponse.FromString(
                col._backend.evaluate_params_legacy_raw(scheduler_pb2.EvaluateParamsLegacyRequest(params=changed, search=search, ignore_revlogs_before_ms=before).SerializeToString())
            )
            rows.append({"decay": float(decay), "logLoss": reply.log_loss, "rmseBins": reply.rmse_bins})
        return {"rows": rows}

    def answer(result: Any) -> None:
        if dialog is not None and dialog is state.dialog and getattr(dialog, "web", None) is not None:
            dialog.web.eval(f"window.rwkvReviewFsrsReply && rwkvReviewFsrsReply({json.dumps(reply_to)}, {json.dumps(result)});")

    def failed(err: Exception) -> None:
        text = str(err) or type(err).__name__
        answer({"error": text, "interrupted": "nterrupt" in text})

    QueryOp(parent=dialog or mw, op=op, success=answer).failure(failed).run_in_background()


# ---- the page's own calls to the backend, and its save ---------------------------------

HEADER = "Rwkv-Fukibi-Fsrs"
_originals: dict[str, Any] = {}


def _fixed4(value: float) -> str:
    return f"{value:.4f}"


def _compute_fsrs_params() -> Any:
    """`computeFsrsParams` for the page's "Optimize". Asked by the add-on's
    script, the new parameters are scored, with the current ones, on the
    evaluation search (`evaluate_params_legacy`), and the reply hands the
    page the parameters it already has, so that it changes nothing, with the
    comparison in a header for the script: the fork's "Optimization Result".
    Asked by anything else, it is Anki's own call."""
    import flask
    from anki import scheduler_pb2

    header = flask.request.headers.get(HEADER)
    if not header:
        return _originals["computeFsrsParams"]()
    wanted = json.loads(unquote(header))
    col = mw.col
    data = flask.request.data
    request = scheduler_pb2.ComputeFsrsParamsRequest.FromString(data)
    response = scheduler_pb2.ComputeFsrsParamsResponse.FromString(col._backend.compute_fsrs_params_raw(data))
    current = list(request.current_params)
    optimised = list(response.params)
    # as the page decides it (FsrsOptions.svelte)
    already = (bool(current) and len(optimised) >= len(current) and all(_fixed4(a) == _fixed4(b) for a, b in zip(current, optimised))) or not optimised
    passed = response.health_check_passed if response.HasField("health_check_passed") else None
    if already:
        if passed is False:
            response.ClearField("health_check_passed")  # the fork says only that the fit is good
        return response.SerializeToString()
    search = str(wanted.get("evaluationSearch") or "").strip() or request.search
    scores = []
    for params in (current, optimised):
        reply = scheduler_pb2.EvaluateParamsResponse.FromString(
            col._backend.evaluate_params_legacy_raw(
                scheduler_pb2.EvaluateParamsLegacyRequest(params=params, search=search, ignore_revlogs_before_ms=request.ignore_revlogs_before_ms).SerializeToString()
            )
        )
        scores.append({"logLoss": reply.log_loss, "rmseBins": reply.rmse_bins})
    state.compared += 1
    comparison = {
        "optimizedParams": optimised,
        "current": scores[0],
        "optimized": scores[1],
        "search": search,
        "ignoreRevlogsBeforeMs": int(request.ignore_revlogs_before_ms),
        "healthCheckPassed": passed,
    }
    unchanged = scheduler_pb2.ComputeFsrsParamsResponse(params=current, fsrs_items=response.fsrs_items)
    reply_out = flask.make_response(unchanged.SerializeToString())
    reply_out.headers[HEADER] = quote(json.dumps(comparison))
    return reply_out


def _evaluate_params_legacy() -> Any:
    """`evaluateParamsLegacy` for the page's "Evaluate": on the evaluation
    search, where one is set, as in the fork."""
    import flask
    from anki import scheduler_pb2

    header = flask.request.headers.get(HEADER)
    search = str(json.loads(unquote(header)).get("evaluationSearch") or "").strip() if header else ""
    if not search:
        return _originals["evaluateParamsLegacy"]()
    request = scheduler_pb2.EvaluateParamsLegacyRequest.FromString(flask.request.data)
    request.search = search
    return mw.col._backend.evaluate_params_legacy_raw(request.SerializeToString())


def _update_deck_configs_op(*, parent: Any, input: Any) -> Any:
    """The page's save: "Apply Schedule to All Presets" joins it, so that the
    presets it changes are saved with the others, in the save's undo step."""
    waiting, state.apply = state.apply, None
    state.applied = 0
    if waiting is not None and mw.col is not None:
        try:
            config = mw.addonManager.getConfig(_addon) or {}
            everything = mw.col._backend.get_deck_configs_for_update(input.target_deck_id)
            state.applied = fsrs_tools.apply_to_request(input, everything, waiting[0], waiting[1], bool(config.get("presets_without_a_choice_use_rwkv", False)))
        except Exception as err:
            state.errors.append(f"apply schedule: {err}")
    return _originals["update_deck_configs_op"](parent=parent, input=input)


def _on_update_deck_configs_success(input: Any, *args: Any, **kwargs: Any) -> None:
    """As the fork's page: "Save to All Subdecks" shows the page again,
    saved, and leaves the window open; the other saves as Anki has them."""
    from anki.decks import UpdateDeckConfigsMode
    from aqt.deckoptions import DeckOptionsDialog

    window = mw.app.activeModalWidget()
    if input.mode == UpdateDeckConfigsMode.UPDATE_DECK_CONFIGS_MODE_APPLY_TO_CHILDREN and isinstance(window, DeckOptionsDialog):
        state.stayed = True
        window.web.eval("location.reload();")
        return
    _originals["_on_update_deck_configs_success"](input, *args, **kwargs)


def _install_backend_calls() -> None:
    import aqt.mediasrv as mediasrv

    for name, replacement in (("computeFsrsParams", _compute_fsrs_params), ("evaluateParamsLegacy", _evaluate_params_legacy)):
        if name in mediasrv.post_handlers and name not in _originals:
            _originals[name] = mediasrv.post_handlers[name]
            mediasrv.post_handlers[name] = replacement
    for name, replacement in (("update_deck_configs_op", _update_deck_configs_op), ("_on_update_deck_configs_success", _on_update_deck_configs_success)):
        if callable(getattr(mediasrv, name, None)) and name not in _originals:
            _originals[name] = getattr(mediasrv, name)
            setattr(mediasrv, name, replacement)
        elif name not in _originals:
            state.errors.append(f"this Anki has no aqt.mediasrv.{name}")


def _write_profile(pending: dict[str, Any]) -> tuple[bool, tuple[str, str, str | None]]:
    """The model as the page holds it, into the profile, as the fork's page
    does after every save. Returns whether another model or pairing was
    chosen, and what ran by the profile before."""
    profile = mw.pm.profile
    config = mw.addonManager.getConfig(_addon) or {}
    before = models.for_session(mw.col, profile, config)
    if profile is None:
        return False, before
    model = pending.get("model")
    try:
        changed = models.write_profile(
            profile,
            model=model if isinstance(model, str) else models.model_for_profile(profile, config),
            single_model=pending.get("singleModel") is True,
            precision=models.precision_for_profile(profile, config),
        )
    except ValueError as err:
        state.errors.append(str(err))
        return False, before
    mw.pm.save()
    return changed, before


def operation_did_execute(changes: Any, handler: Any) -> Saved | None:
    """Called for every operation Anki has carried out (by __init__.py,
    before anything else there). While the deck options are open, or in the
    moment they close, it is the page's save: what the page holds that is not
    in a preset is written. Returns what the save means for the model, or
    None if this was not a save that closed the window."""
    pending = state.pending
    col = mw.col
    stayed, state.stayed = state.stayed, False
    if pending is None or col is None:
        return None
    # "Optimize All Presets" saves too and leaves the window open: the
    # collection's values are written then as well, the profile's (as in the
    # fork) only by a save that closes it, after which nothing is pending.
    closing = state.closed or stayed
    saved = None
    if closing:
        state.pending = None
        state.saves += 1
        build, state.build = state.build, False
        reschedule, state.reschedule = state.reschedule, False
        changed, before = _write_profile(pending)
        saved = Saved(changed, before, build, reschedule, int(pending.get("deck") or state.deck_id))
    deck_id = int(pending.get("deck") or state.deck_id)
    values = dict(
        same_day=bool(pending.get("sameDay", True)),
        skip_learning_queues=bool(pending.get("skipQueues", True)),
        respect_subdeck_minimums=bool(pending.get("respectSubdecks", False)),
        apply_to_subdecks=bool(pending.get("applyToSubdecks", False)),
        load_balancer=pending["loadBalancer"] if isinstance(pending.get("loadBalancer"), bool) else None,
        review_minimum_deck=pending["minimumDeckOverride"] if isinstance(pending.get("minimumDeckOverride"), int) and not isinstance(pending.get("minimumDeckOverride"), bool) else None,
        review_minimum_today=pending["minimumTodayOverride"] if isinstance(pending.get("minimumTodayOverride"), int) and not isinstance(pending.get("minimumTodayOverride"), bool) else None,
        review_minimum_today_active=bool(pending["minimumTodayActive"]) if "minimumTodayActive" in pending else None,
    )
    if not settings.deck_options_differ(col, deck_id, **values):
        return saved
    step = state.step

    def done(_changes: Any) -> None:
        state.written += 1
        state.step = mw.col.undo_status().last_step if mw.col else None
        session = _get_session()
        if session is not None:
            session.settings_changed()

    CollectionOp(mw, lambda col: settings.write_deck_options(col, deck_id, step_before=step, **values)).success(done).run_in_background()
    return saved


def install(addon: str, get_session: Callable[[], Any], build_cache: Callable[[], None] | None = None, reschedule: Callable[[int], None] | None = None) -> None:
    global _addon, _get_session, _build_cache, _reschedule
    _addon, _get_session, _build_cache, _reschedule = addon, get_session, build_cache, reschedule
    gui_hooks.deck_options_did_load.append(_did_load)
    gui_hooks.webview_did_receive_js_message.append(_message)
    _install_backend_calls()
