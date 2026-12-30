"""Tests for build 126/127 parity features:
- Per-deck and Today-only RWKV-Instant daily review minimums
- Custom Study review-limit extension tracking & congrats_info adjustment
- Calibration cache window-function fold queries & measured progress parsing
- RWKV metrics (`metrics.py`) and state health monitor (`status.py`)
- Top-bar `#rwkv` indicator and dashboard dialog in offscreen Qt
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import common  # noqa: E402
import synthetic  # noqa: E402

WORK = tempfile.mkdtemp(prefix="rwkv-b127-test-")
TIDY = common.keep_logs_on_exit(WORK)
sys.path.insert(0, os.path.dirname(common.assemble(WORK)))

from anki.collection import Collection  # noqa: E402
from anki.scheduler_pb2 import CongratsInfoResponse, CustomStudyRequest  # noqa: E402

from rwkv_review import diagnostics, engine, metrics, patch, retrievability_cache, scheduler_api, searches, settings, status, workload  # noqa: E402
from rwkv_review.session import Session  # noqa: E402

checks = 0


def check(cond: bool, what: str) -> None:
    global checks
    checks += 1
    if not cond:
        print(f"FAILED: {what}")
        sys.exit(1)


def test_deck_and_today_minimums(col_path: str) -> None:
    work = os.path.join(WORK, "mins.anki2")
    shutil.copy(col_path, work)
    col = Collection(work)
    try:
        today = int(col.sched.today)
        alpha = col.decks.id("Alpha")
        conf = col.decks.config_dict_for_deck_id(alpha)
        settings.write_preset(col, conf["id"], enabled=True, min_other_answers=5, min_seconds=30, minimum_per_day=30)
        ps = settings.preset_settings(col.decks.get_config(conf["id"]), False)
        deck = col.decks.get(alpha)
        check(settings.effective_review_minimum(deck, ps, today) == 30, "inherits preset minimum")

        # This deck override (including 0 to disable)
        check(settings.write_deck_review_minimum(col, alpha, deck_override=12, today_override=None, today_active=False), "write deck override 12")
        deck = col.decks.get(alpha)
        check(settings.deck_review_minimum(deck) == 12 and settings.effective_review_minimum(deck, ps, today) == 12, "deck override wins over preset")

        check(settings.write_deck_review_minimum(col, alpha, deck_override=0, today_override=None, today_active=False), "write deck override 0")
        deck = col.decks.get(alpha)
        check(settings.effective_review_minimum(deck, ps, today) == 0, "deck override 0 disables preset minimum")

        # Today only override (including 0)
        check(settings.write_deck_review_minimum(col, alpha, deck_override=12, today_override=5, today_active=True), "write today override 5")
        deck = col.decks.get(alpha)
        check(settings.deck_review_minimum_today(deck) == (5, today), "today override stored for today")
        check(settings.effective_review_minimum(deck, ps, today) == 5, "today override wins over deck & preset")
        check(settings.effective_review_minimum(deck, ps, today + 1) == 12, "next day falls back to deck override")

        check(settings.write_deck_review_minimum(col, alpha, deck_override=12, today_override=0, today_active=True), "write today override 0")
        deck = col.decks.get(alpha)
        check(settings.effective_review_minimum(deck, ps, today) == 0, "today override 0 disables minimum for today")

        # Deactivating Today only preserves last value with yesterday's day (update_day_limit)
        check(settings.write_deck_review_minimum(col, alpha, deck_override=12, today_override=0, today_active=False), "deactivate today override")
        deck = col.decks.get(alpha)
        stored_today = settings.deck_review_minimum_today(deck)
        check(stored_today is not None and stored_today[0] == 0 and stored_today[1] == today - 1, f"deactivated today override keeps startValue on prior day ({stored_today})")
        check(settings.effective_review_minimum(deck, ps, today) == 12, "after deactivation deck override applies")

        # Clear deck override -> falls back to preset
        check(settings.write_deck_review_minimum(col, alpha, deck_override=None, today_override=None, today_active=False), "clear deck override")
        deck = col.decks.get(alpha)
        check(settings.deck_review_minimum(deck) is None and settings.effective_review_minimum(deck, ps, today) == 30, "clearing deck override restores preset")

        # deck_options_differ detects changes accurately
        check(
            settings.deck_options_differ(
                col, alpha, same_day=True, skip_learning_queues=False, respect_subdeck_minimums=False,
                review_minimum_deck=7, review_minimum_today=None, review_minimum_today_active=False,
            ),
            "deck_options_differ detects deck minimum change",
        )
    finally:
        col.close()


def test_custom_study_and_congrats(col_path: str) -> None:
    work = os.path.join(WORK, "custom.anki2")
    shutil.copy(col_path, work)
    col = Collection(work)
    state_dir = os.path.join(WORK, "custom-state")
    session = Session(col, state_dir, {})
    session.start()
    patch.install(lambda: session)
    try:
        today = int(col.sched.today)
        alpha = col.decks.id("Alpha")
        alpha_one = col.decks.id("Alpha::one")
        col.decks.select(alpha_one)
        conf = col.decks.config_dict_for_deck_id(alpha_one)
        settings.write_preset(col, conf["id"], enabled=True, min_other_answers=5, min_seconds=30, minimum_per_day=50)
        # Simulate 20 reviews done today and daily review limit of 20 (exhausted)
        d = col.decks.get(alpha_one)
        d["revToday"] = [today, 20]
        d["reviewLimit"] = 20
        col.decks.save(d)
        session.settings_changed()

        # Congrats info should see uncapped > capped (review_remaining=True)
        info = CongratsInfoResponse(review_remaining=False)
        check(patch.adjust_congrats_info(col, session, info) and info.review_remaining, "congrats_info reports review_remaining when capped")

        # Now increase today's review limit by +100 via CustomStudyRequest
        req = CustomStudyRequest(deck_id=alpha_one, review_limit_delta=100)
        col.sched.custom_study(req)
        d_after = col.decks.get(alpha_one)
        check(settings.review_limit_extension(d_after, today) == 100, "custom_study recorded review_limit_extension")
        decks = session.decks()
        # raw_done is 20 - 100 = -80, so left increases by +100 (100 left), while done_for_min stays 20 (NOT -80!)
        check(decks[alpha_one].left == 100, f"review limit left increased to 100 ({decks[alpha_one].left})")
        check(decks[alpha_one].done == 20, f"done_for_min preserved progress at 20 instead of -80 ({decks[alpha_one].done})")

        # Unrecorded negative revToday from another client floors at 0
        d_after.pop(settings.DECK_REVIEW_LIMIT_EXTENSION_KEY, None)
        d_after["revToday"] = [today, -500]
        col.decks.save(d_after)
        session.settings_changed()
        check(session.decks()[alpha_one].done == 0, "unrecorded negative revToday floors done_for_min at 0")

        # extend_limits with applyAllParentLimits propagates to parent too
        col.set_config("applyAllParentLimits", True)
        col.sched.extend_limits(0, 25)
        check(settings.review_limit_extension(col.decks.get(alpha_one), today) == 25, "extend_limits recorded on deck")
        check(settings.review_limit_extension(col.decks.get(alpha), today) == 25, "extend_limits propagated to parent when applyAllParentLimits is on")
    finally:
        patch.uninstall()
        session.close()
        col.close()


def test_calibration_window_sql_and_metrics(col_path: str) -> None:
    work = os.path.join(WORK, "metrics.anki2")
    shutil.copy(col_path, work)
    col = Collection(work)
    cache_file = retrievability_cache.cache_path(work)
    store = retrievability_cache.Store(cache_file)
    try:
        retrievability_cache.attach(col, store)
        # Window-function fold lookup: later final_fit suppresses earlier validation_fold/test_fold
        store.set_fsrs([(1001, 0.80, "validation_fold", 2), (1002, 0.70, "validation_fold", 3)], "fsrs_calibration_recompute")
        time.sleep(0.01)
        store.set_fsrs([(1001, 0.82, "final_fit", -1)], "fsrs_calibration_recompute")
        folds = store.fsrs_validation_folds(2000)
        check(folds == {1002: 3}, f"window-function _FSRS_FOLDS suppresses superseded fold ({folds})")

        store.set_rwkv([(1001, 0.85, "test_fold", 2), (1002, 0.75, "test_fold", 3)], "rwkv_calibration_recompute")
        time.sleep(0.01)
        store.set_rwkv([(1001, 0.86, "final_fit", -1)], "rwkv_calibration_recompute")
        check(store.rwkv_test_folds_match_fsrs(2000), "window-function _RWKV_FOLDS matches active FSRS folds")

        # Progress parser in scheduler_api._report
        seen = []
        cb = scheduler_api._report(lambda label, val, mx: seen.append((label, val, mx)))
        cb("Recomputing RWKV calibration data: 16,384 of 35,086 reviews")
        cb("Aligning RWKV calibration folds...")
        check(seen[0][1:] == (16384, 35086) and seen[1][1:] == (None, None), f"measured progress parsed ({seen})")

        # Pure ReviewMetrics math
        today_d = date(2026, 12, 18)
        rm = metrics.ReviewMetrics(today_d)
        rm.add(today_d - timedelta(days=2), True, 0.9, 0.8)
        rm.add(today_d - timedelta(days=2), False, 0.4, 0.6)
        rm.add(today_d, True, 0.85, 0.85)
        rm.add(today_d, True, None, None)
        d0 = rm.daily(0)
        check(len(d0) == 2 and d0[-1]["count"] == 2 and d0[-1]["predictions"] == 1 and abs(d0[-1]["forecast"] - 0.85) < 1e-9, f"daily(0) prefix sums ({d0})")
        dw = rm.daily(3)
        check(dw[-1]["count"] == 3 and dw[-1]["start"] == (today_d - timedelta(days=2)).isoformat(), f"daily(3) rolling window ({dw})")
        comp = rm.comparison()
        check(sum(b["count"] for b in comp["um"]) == 3, f"UM+ matched count ({comp['um']})")

        # read_metrics against real SQLite collection with attached retrievability_cache
        sample_rows = col.db.all("select id, cid from revlog where ease between 1 and 4 order by id limit 20")
        store.set_fsrs([(rid, 0.8, "validation_fold", 1) for rid, _ in sample_rows], "fsrs_calibration_recompute")
        store.set_rwkv([(rid, 0.85, "test_fold", 1) for rid, _ in sample_rows], "rwkv_calibration_recompute")
        loaded = metrics.read_metrics(col)
        check(isinstance(loaded, metrics.ReviewMetrics), "read_metrics executed cleanly against attached cache")
    finally:
        store.close()
        col.close()


def test_status_helpers() -> None:
    folder = os.path.join(WORK, "status-dir")
    os.makedirs(folder, exist_ok=True)
    fake_alive = type("S", (), {"ready": True, "engine": type("E", (), {"alive": staticmethod(lambda: True)})()})()
    check(status.state_status(folder, enabled=False, loading=False, failed=False, declined=False, session=None)[0] == "disabled", "disabled state")
    check(status.state_status(folder, enabled=True, loading=True, failed=False, declined=False, session=None)[0] == "loading", "loading state")
    check(status.state_status(folder, enabled=True, loading=False, failed=True, declined=False, session=None)[0] == "error", "failed -> error")
    check(status.state_status(folder, enabled=True, loading=False, failed=False, declined=True, session=None)[0] == "error", "declined -> error")
    check(status.state_status(folder, enabled=True, loading=False, failed=False, declined=False, session=fake_alive)[0] == "error", "missing state files -> error")
    for name in status.required_files(folder):
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(b"ok")
    check(status.state_status(folder, enabled=True, loading=False, failed=False, declined=False, session=None)[0] == "error", "cold session -> error")
    check(status.state_status(folder, enabled=True, loading=False, failed=False, declined=False, session=fake_alive, write_error="disk full")[0] == "error", "write_error -> error")
    check(status.state_status(folder, enabled=True, loading=False, failed=False, declined=False, session=fake_alive) == ("ready", status.MSG_READY), "healthy -> ready")
    files = status.state_files(folder)
    check(len(files) >= 2 and all(f["size"] == 2 for f in files[:2]), f"state_files lists sizes ({files})")


def test_review_queue_learning_and_relearning_steps(col_path: str) -> None:
    """Issue #1: learning/relearning cards the fork keeps in queue = 2 (type 1/3),
    both without preset steps (recall-governed) and with preset steps (`review_step_secs`)."""
    import json

    work = os.path.join(WORK, "rev-steps.anki2")
    shutil.copy(col_path, work)
    col = Collection(work)
    session = None
    try:
        alpha = col.decks.id("Alpha")
        conf = col.decks.config_dict_for_deck_id(alpha)
        conf["reviewOrder"] = settings.ORDER_RECALL_UP
        col.decks.save(conf)
        settings.write_preset(
            col,
            conf["id"],
            enabled=True,
            curve=True,
            min_other_answers=0,
            min_seconds=0,
            minimum_per_day=0,
        )
        col.set_config("fsrs", True)
        col.set_config("fsrsLearningQueuesDisabled", True)
        col.decks.select(alpha)

        # Pick 5 existing reviewed cards in Alpha so the real engine has history for each.
        cids = col.db.list(
            "select id from cards where did = ? and type = 2 and queue = 2 order by id limit 5",
            alpha,
        )
        check(len(cids) == 5, f"expected 5 reviewed cards in Alpha, got {len(cids)}")
        # Suspend the rest of Alpha (and any subdecks) so counts are exact and deterministic.
        alpha_tree = ",".join(str(int(d)) for d in col.decks.deck_and_child_ids(alpha))
        keep_sql = ",".join(str(c) for c in cids)
        col.db.execute(f"update cards set queue = -1 where did in ({alpha_tree}) and id not in ({keep_sql})")

        today = int(col.sched.today)
        now_s = int(time.time())
        c_normal, c_learn0, c_relearn0, c_step_future, c_step_past = cids

        # c_normal: regular review card (type=2, queue=2)
        col.db.execute("update cards set type = 2, queue = 2, left = 0, due = ? where id = ?", today, c_normal)
        # c_learn0: fork learning step in review queue, no preset steps left (recall-governed)
        col.db.execute(
            "update cards set type = 1, queue = 2, left = 0, due = ?, ivl = 1 where id = ?",
            today,
            c_learn0,
        )
        # c_relearn0: fork relearning step in review queue, no preset steps left (recall-governed)
        col.db.execute(
            "update cards set type = 3, queue = 2, left = 0, due = ?, ivl = 1 where id = ?",
            today,
            c_relearn0,
        )
        # c_step_future: preset step timer NOT yet due (must stay blocked even if recall <= target)
        col.db.execute(
            "update cards set type = 3, queue = 2, left = 1001, due = ?, ivl = 1, data = ? where id = ?",
            today,
            json.dumps({"s": 0.01, "d": 7.0, "dr": 0.9, "decay": 0.157, "lrt": now_s - 60, "review_step_secs": 3600}),
            c_step_future,
        )
        # c_step_past: preset step timer ALREADY due (must be due even if recall > target and due > today)
        col.db.execute(
            "update cards set type = 1, queue = 2, left = 1001, due = ?, ivl = 1, data = ? where id = ?",
            today + 5,
            json.dumps({"s": 20.0, "d": 5.0, "dr": 0.9, "decay": 0.157, "lrt": now_s - 7200, "review_step_secs": 600}),
            c_step_past,
        )

        state_dir = os.path.join(WORK, "rev-steps-state")
        session = Session(col, state_dir, config={"model": "sm118", "instant_model": "sm113", "presets_without_a_choice_use_rwkv": False})
        session.start()
        check(session.ready, f"session failed to start: {session.last_error}")

        # 1. All 5 cards are loaded as review-queue candidates with correct ctype/step metadata & real engine scores.
        for cid in cids:
            check(cid in session.cards, f"card {cid} missing from session.cards")
            check(cid in session.scores, f"card {cid} missing real engine score")
        check(session._query_item(c_normal) == c_normal, "type=2 uses bare int fast path")
        check(session._query_item(c_learn0) == {"card": c_learn0, "state": "learning"}, "type=1 queries with learning state")
        check(session._query_item(c_relearn0) == {"card": c_relearn0, "state": "relearning"}, "type=3 queries with relearning state")
        check(session.cards[c_step_future].step_secs == 3600, "future step_secs parsed")
        check(session.cards[c_step_past].step_secs == 600, "past step_secs parsed")
        check(session.cards[c_relearn0].step_secs is None, "left=0 has no preset step timer")

        # 2. Controlled scores to verify exact eligibility across tree_counts, pick, due_uncapped_count, and search:
        #    c_normal=0.95 (above target -> NOT due)
        #    c_learn0=0.40 (below target -> DUE)
        #    c_relearn0=0.30 (below target -> DUE)
        #    c_step_future=0.20 (below target, BUT preset step timer in future -> BLOCKED)
        #    c_step_past=0.99 (above target, BUT preset step timer expired -> DUE)
        with session._lock:
            session.scores.update({
                c_normal: 0.95,
                c_learn0: 0.40,
                c_relearn0: 0.30,
                c_step_future: 0.20,
                c_step_past: 0.99,
            })
            session.scores_at = time.time()
            session._version += 1
        session._pick_cache = None

        patch.install(lambda: session)
        try:
            tree = col.sched.deck_due_tree(alpha)
            queued = col.sched.get_queued_cards(fetch_limit=1)
            uncapped = session.due_uncapped_count(alpha, [alpha])
            # Expected due: c_relearn0 (0.30), c_learn0 (0.40), c_step_past (0.99 via timer) -> 3 total.
            check(tree.review_count == 3, f"tree.review_count expected 3, got {tree.review_count}")
            check(queued.review_count == 3, f"queued.review_count expected 3, got {queued.review_count}")
            check(uncapped == 3, f"due_uncapped_count expected 3, got {uncapped}")
            check(len(queued.cards) == 1 and queued.cards[0].card.id == c_relearn0, f"expected c_relearn0 first, got {queued.cards[0].card.id if queued.cards else None}")
            check(session.queue_ids == [c_relearn0, c_learn0, c_step_past], f"unexpected queue order: {session.queue_ids}")

            # Daily minimum must NOT pull c_step_future (blocked by future preset step timer),
            # only c_normal (above target, no preset step timer).
            settings.write_deck_review_minimum(col, alpha, deck_override=5, today_override=None, today_active=False)
            session.settings_changed(decks=False)
            tree_min = col.sched.deck_due_tree(alpha)
            queued_min = col.sched.get_queued_cards(fetch_limit=1)
            check(tree_min.review_count == 4, f"tree with minimum=5 expected 4 (not pulling blocked step), got {tree_min.review_count}")
            check(queued_min.review_count == 4, f"queued with minimum=5 expected 4, got {queued_min.review_count}")
            check(c_step_future not in session.queue_ids, "future preset step must not be pulled for daily minimum")
            settings.write_deck_review_minimum(col, alpha, deck_override=0, today_override=None, today_active=False)
            session.settings_changed(decks=False)

            # 3. Searches (`is:rwkv:due`, `is:due`, `prop:rwkv:r>=0`, `is:rwkv-curve:due`)
            all_r = searches.translate(col, session, "deck:Alpha prop:rwkv:r>=0", col.find_cards, col.build_search_string)
            found_r = set(col.find_cards(all_r)) if all_r else set()
            check(set(cids) <= found_r, f"prop:rwkv:r>=0 missing queue=2 type 1/3 cards: {set(cids) - found_r}")

            due_q = searches.translate(col, session, "deck:Alpha is:rwkv:due", col.find_cards, col.build_search_string)
            found_due = set(col.find_cards(due_q)) if due_q else set()
            check(c_step_future not in found_due, "is:rwkv:due must exclude future review_step_secs card")
            check(c_step_past in found_due, "is:rwkv:due must include expired review_step_secs card")

            plain_due_q = searches.translate(col, session, "deck:Alpha is:due", col.find_cards, col.build_search_string)
            found_plain_due = set(col.find_cards(plain_due_q)) if plain_due_q else set()
            check(c_step_future not in found_plain_due, "is:due must exclude future review_step_secs card")
            check(c_step_past in found_plain_due, "is:due must include expired review_step_secs card")

            curve_due_q = searches.translate(col, session, "deck:Alpha is:rwkv-curve:due", col.find_cards, col.build_search_string)
            found_curve_due = set(col.find_cards(curve_due_q)) if curve_due_q else set()
            check(not ({c_learn0, c_relearn0, c_step_future, c_step_past} & found_curve_due), "is:rwkv-curve:due only matches type=2 cards")

            # 4. scheduler_api.project & workload.inputs include queue=2 type 1/3 cards
            proj = scheduler_api.project(session, "deck:Alpha", [0])
            check(proj["status"] == "ready", f"project status={proj['status']}")
            proj_ids = {item["card_id"] for item in proj["cards"]}
            check(set(cids) <= proj_ids, f"project missing queue=2 type 1/3 cards: {set(cids) - proj_ids}")

            wl = workload.inputs(col, "deck:Alpha", include_new=False)
            wl_states = {item.card: item.spec["state"] for item in wl}
            check(wl_states.get(c_learn0) == "learning", f"workload state for type=1: {wl_states.get(c_learn0)}")
            check(wl_states.get(c_relearn0) == "relearning", f"workload state for type=3: {wl_states.get(c_relearn0)}")

            # 5. Answering c_relearn0 (Good) and c_learn0 (Again) transitions both cleanly to type=2, queue=2
            with session._lock:
                session.scores.update({c_normal: 0.95, c_learn0: 0.40, c_relearn0: 0.30, c_step_future: 0.20, c_step_past: 0.99})
                session._version += 1
            session._pick_cache = None
            q1 = col.sched.get_queued_cards(fetch_limit=1)
            check(q1.cards[0].card.id == c_relearn0, "picked c_relearn0 to answer")
            card_r = col.get_card(c_relearn0)
            card_r.start_timer()
            col.sched.answer_card(col.sched.build_answer(card=card_r, states=q1.cards[0].states, rating=3))
            after_r = col.get_card(c_relearn0)
            check(after_r.type == 2 and after_r.queue == 2, f"after Good on c_relearn0: type={after_r.type} queue={after_r.queue}")

            with session._lock:
                session.scores.update({c_normal: 0.95, c_learn0: 0.40, c_relearn0: 0.99, c_step_future: 0.20, c_step_past: 0.99})
                session._version += 1
            session._pick_cache = None
            q2 = col.sched.get_queued_cards(fetch_limit=1)
            check(q2.cards[0].card.id == c_learn0, f"picked c_learn0 to answer, got {q2.cards[0].card.id}")
            card_l = col.get_card(c_learn0)
            card_l.start_timer()
            col.sched.answer_card(col.sched.build_answer(card=card_l, states=q2.cards[0].states, rating=1))
            after_l = col.get_card(c_learn0)
            check(after_l.type == 2 and after_l.queue == 2, f"after Again on c_learn0: type={after_l.type} queue={after_l.queue}")
        finally:
            patch.uninstall()
    finally:
        if session is not None:
            session.close()
        col.close()


def test_diagnostics_runtime_and_start_failure(base_path: str) -> None:
    """Verify diagnostics includes runtime/state_files when session=None, and
    Session.start() fails instead of marking ready=True if refresh_all loses the engine."""
    state_dir = os.path.join(WORK, "diag-state")
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "model.state"), "wb") as fh:
        fh.write(b"12345")
    with open(os.path.join(state_dir, "model.json"), "w", encoding="utf8") as fh:
        fh.write("{}")
    err_msg = f"the engine stopped at {os.path.expanduser('~')}/secret: the web view stopped"
    report = diagnostics.collect(
        col=None,
        profile=None,
        session=None,
        config={"presets_without_a_choice_use_rwkv": True},
        state_dir=state_dir,
        runtime={"pending": False, "failed": True, "declined": False, "last_start_error": err_msg},
    )
    check("runtime:" in report and '"failed": true' in report, f"diagnostics reports runtime flags when session=None ({report})")
    check("<home>/secret" in report and os.path.expanduser("~") not in report, "diagnostics sanitizes home path in runtime errors")
    check("state_files: model.json=2B, model.state=5B" in report, f"diagnostics lists state_files sizes ({report})")

    # Session.start() must not mark ready=True if refresh_all(block=True) kills/loses the engine.
    work = os.path.join(WORK, "start_fail.anki2")
    shutil.copy(base_path, work)
    col = Collection(work)
    sess = Session(col, os.path.join(WORK, "start-fail-state"), {"model": "sm113", "precision": "compact_lowrank", "presets_without_a_choice_use_rwkv": True})
    try:
        orig_query = engine.Engine.query

        def failing_query(self, cards, now_ms, timeout=60.0):
            self.close(0)
            raise engine.EngineError("the engine did not answer")

        engine.Engine.query = failing_query  # type: ignore[method-assign]
        try:
            raised = ""
            try:
                sess.start()
            except engine.EngineError as err:
                raised = str(err)
            check("did not answer" in raised and not sess.ready, f"Session.start raises instead of marking ready=True when initial refresh kills engine ({raised!r}, ready={sess.ready})")
        finally:
            engine.Engine.query = orig_query  # type: ignore[method-assign]
    finally:
        sess.close(save=False)
        col.close()


def main() -> None:
    col_path = os.path.join(WORK, "base.anki2")
    synthetic.build(col_path)
    test_deck_and_today_minimums(col_path)
    test_custom_study_and_congrats(col_path)
    test_calibration_window_sql_and_metrics(col_path)
    test_status_helpers()
    test_review_queue_learning_and_relearning_steps(col_path)
    test_diagnostics_runtime_and_start_failure(col_path)
    print(f"ok: {checks} checks")


if __name__ == "__main__":
    main()
