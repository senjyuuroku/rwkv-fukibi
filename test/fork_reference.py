"""The workload simulations (I14) against the fork's own Python, run by hand:

    FORK_SOURCE=/path/to/JSchoreels/anki python test/fork_reference.py [--write]

Needs the fork's source at the commit in engine/CORE_COMMIT (its qt/aqt is
imported beside stock aqt 26.09.4; nothing of it is copied here) and the
engines (see common.py). Not part of the suites: they cannot count on the
fork's source.

On the tests' collection (synthetic.py), with RWKV-Curve on, the fork's
`simulate_rwkv_workload`, `compare_rwkv_and_fsrs_workload` and
`forecast_rwkv_workload` (its Curve forecast) are run with a stand-in for
its Rust bridge that records what the fork's Python hands it, and the
add-on's workload.py with a stand-in engine that records the request. The
cards the fork's backend would give its Python (`rwkv_review_input_rows_for_
search`, rslib/src/scheduler/rwkv.rs) are worked out here a second way,
from Anki's Card objects. Checked: the same cards with the same inputs, the
same settings, the same answer model from the same stored predictions, the
same year of background answers (the fork's own history walk), and the same
response from the same output. `--write` stores the fork's results of its
pure functions on fixed inputs in expected_workload.json, which
test_library.py checks on every run.
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
import tempfile
from contextlib import contextmanager
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402
import synthetic  # noqa: E402

FORK = os.environ.get("FORK_SOURCE")
if not FORK or not os.path.isdir(os.path.join(FORK, "qt", "aqt")):
    sys.exit("set FORK_SOURCE to the fork's source (JSchoreels/anki at engine/CORE_COMMIT)")
WORK = tempfile.mkdtemp(prefix="rwkv-fork-reference-")
TIDY = common.keep_logs_on_exit(WORK)
sys.path.insert(0, os.path.dirname(common.assemble(WORK)))

import aqt  # noqa: E402

aqt.__path__.append(os.path.join(FORK, "qt", "aqt"))  # the fork's modules that stock aqt has not
import aqt.rwkv_scheduler as fork  # noqa: E402
from anki.collection import Collection  # noqa: E402

from rwkv_review import history, models, settings, workload, workload_messages  # noqa: E402
from rwkv_review.session import Session  # noqa: E402

EXPECTED = os.path.join(HERE, "expected_workload.json")
checks = 0


def check(condition: bool, what: str) -> None:
    global checks
    checks += 1
    if not condition:
        print(f"FAILED: {what}")
        sys.exit(1)


def f32(value: float) -> float:
    import struct

    return struct.unpack("f", struct.pack("f", value))[0]


# ---- the fork's messages: its scheduler_pb2 has them, stock's has not --------------------------

M = workload_messages.messages()
fork.scheduler_pb2 = SimpleNamespace(
    SimulateFsrsReviewRequest=M["SimulateFsrsReviewRequest"],
    SimulateFsrsWorkloadResponse=M["SimulateFsrsWorkloadResponse"],
    RwkvComparisonResponse=M["RwkvComparisonResponse"],
    RwkvComparisonOptions=SimpleNamespace(FSRS=0, RWKV=1),
)


# ---- the fork's backend rows, worked out from Anki's Card objects ----------------------------


def fork_rows(col, search, *, include_new, comparison, include_disabled=False, now_s):
    """`rwkv_review_input_rows_for_search` with `_rwkv_review_input_from_backend_proto_row`:
    the fork's RwkvReviewInput of each card, grouped by batch size."""
    timing = col.sched._timing_today()
    found = col.find_cards(search) if search else col.db.list("select id from cards")
    include_new = include_new or "is:new" in search.lower()
    groups: dict[int, list] = {}
    for cid in sorted(found):
        card = col.get_card(cid)
        kinds = {(2, 2): "review", (1, 1): "learning", (1, 3): "learning", (3, 1): "relearning", (3, 3): "relearning"}
        if include_new:
            kinds[(0, 0)] = "new"
        kind = kinds.get((int(card.type), int(card.queue)))
        if kind is None:
            continue
        home = int(card.odid or card.did)
        deck = col.decks.get(home)
        conf = col.decks.config_dict_for_deck_id(home)
        stored = conf.get("jschoreels.rwkv") or {}
        active = stored.get("rwkv_review_enabled") is True or stored.get("rwkv_review_instant_order_enabled") is True
        if not active and not include_disabled:
            continue
        if kind == "new":
            since = cid // 1000
            seconds = max(0, now_s - since)
            elapsed_days, elapsed_seconds, normal = seconds // 86_400, seconds, "new"
        elif kind == "review":
            lrt = card.last_review_time
            if not lrt:
                lrt = col.db.scalar("select max(id) / 1000 from revlog where cid = ? and ease between 1 and 4 and type in (0, 1, 2, 3, 4, 5) and not (type = 3 and factor = 0)", cid)
            elapsed_days = max(0, timing.next_day_at - lrt) // 86_400 if lrt else None
            elapsed_seconds = max(0, now_s - lrt) if lrt else None
            normal = "review" if lrt else None
        else:
            continue  # (learning cards are not simulated: `_rwkv_simulation_inputs`)
        own = deck.get("desiredRetention")
        target = f32((float(own) / 100 if float(own) > 1 else float(own)) if own else float(conf.get("desiredRetention", 0.9)))
        params = next((conf[key] for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights") if conf.get(key)), [])
        memory = card.memory_state
        batch = stored.get("rwkv_review_batch_size")
        batch = batch if isinstance(batch, int) and 64 <= batch <= 8192 else 512
        state = {"new": 0, "review": 2}[normal] if normal else int(card.type)
        groups.setdefault(batch, []).append(
            (
                cid,
                fork.RwkvReviewInput(
                    identity=fork.RwkvReviewIdentity(card_id=cid, note_id=card.nid, deck_id=home, preset_id=int(conf["id"])),
                    is_query=True,
                    ease=None,
                    duration_millis=None,
                    card_type=state,
                    card_queue=int(card.queue),
                    card_due=int(card.due),
                    interval_days=card.ivl,
                    ease_factor=card.factor,
                    reps=card.reps,
                    lapses=card.lapses,
                    day_offset=timing.days_elapsed,
                    current_state_kind="normal" if normal else None,
                    current_normal_state_kind=normal,
                    current_elapsed_days=elapsed_days,
                    current_elapsed_seconds=elapsed_seconds,
                    target_retentions=(target,) * 4,
                    enforce_grade_order=stored.get("rwkv_review_enforce_grade_order", True) is not False,
                    fsrs_memory_state=(f32(memory.stability), f32(memory.difficulty), f32(memory.stability)) if comparison and memory is not None else None,
                    fsrs_parameters=tuple(f32(x) for x in params) if comparison else (),
                    fsrs_historical_retention=f32(float(conf.get("historicalRetention", 0.9))) if comparison else None,
                    in_filtered_deck=bool(card.odid),
                ),
            )
        )
    count = sum(len(v) for v in groups.values())
    return fork.RwkvReviewInputBatchBuild(groups, count, count, count, 0, count, 0, 0.0, 0.0, 0.0)


def card_of(review_input):
    """A fork RwkvReviewInput as the engine's workload card (what its bridge reads)."""
    i = review_input
    return {
        "card": i.identity.card_id,
        "note": i.identity.note_id,
        "deck": i.identity.deck_id,
        "preset": i.identity.preset_id,
        "state": i.card_type,
        "day": i.day_offset,
        "elapsed_days": i.current_elapsed_days,
        "elapsed_seconds": i.current_elapsed_seconds,
        "targets": [None if t is None else f32(t) for t in i.target_retentions],
        "enforce_grade_order": i.enforce_grade_order,
        "ivl": i.interval_days,
        "factor": i.ease_factor,
        "reps": i.reps,
        "lapses": i.lapses,
    }


STATES = {"new": 0, "learning": 1, "review": 2, "relearning": 3, "filtered": 4, "manual": 5, "rescheduled": 6}


def mine_card(spec):
    """The add-on's card in the same form."""
    out = {key: spec[key] for key in ("card", "note", "deck", "preset", "day", "elapsed_days", "elapsed_seconds", "enforce_grade_order", "ivl", "factor", "reps", "lapses")}
    out["state"] = STATES[spec["state"]]
    out["targets"] = [f32(spec["target"])] * 4
    return out


# ---- stand-ins for the fork's bridge and the add-on's engine -----------------------------------

OUTPUT = (812.25, 410.5, [(dr, 900.0 + dr, 450.0 + dr / 2, 3600.0 + 10 * dr, 100 + dr) for dr in workload.target_drs(30, 99, 10)])


def engine_output(points=OUTPUT):
    return {"reviewless_end_memorized": points[0], "reviewless_end_weighted_memorized": points[1], "points": [list(p) for p in points[2]]}


class ForkBridge:
    model_name = "sm118"
    instant_model_name = "sm113"

    def __init__(self):
        self.calls = []

    def supports_resident_workload_simulation(self):
        return True

    def cache_snapshot(self):
        return None

    def restore_cache_snapshot(self, _snapshot):
        return None

    def simulate_workload(self, **kwargs):
        self.calls.append(("simulate", kwargs))
        if kwargs.get("progress"):
            kwargs["progress"](1, 2)
        return OUTPUT

    def compare_workloads(self, **kwargs):
        self.calls.append(("compare", kwargs))
        return OUTPUT, OUTPUT, OUTPUT, OUTPUT, 7

    def forecast_workload(self, **kwargs):
        self.calls.append(("forecast", kwargs))
        days = kwargs["days"]
        band = (1.0, 0.5, 0.6, 1.0, 1.5, 2.0)
        return (kwargs["paths"], [(d, band, band, band, band, band) for d in range(days)], [(g[0], [1.0] * days, [0.5] * days, [0.25] * days) for g in kwargs["groups"]], 3)


class MyEngine:
    def __init__(self):
        self.calls = []

    def simulate_workload(self, cards, now_ms, progress=None, timeout=0, **settings_):
        self.calls.append(("simulate", cards, settings_))
        return engine_output()

    def compare_workloads(self, cards, now_ms, progress=None, timeout=0, **settings_):
        self.calls.append(("compare", cards, settings_))
        return {name: engine_output() for name in workload.SCORES} | {"estimated_fsrs_states": 7}

    def forecast_workload(self, cards, now_ms, progress=None, timeout=0, **settings_):
        self.calls.append(("forecast", cards, settings_))
        days = settings_["days"]
        band = [1.0, 0.5, 0.6, 1.0, 1.5, 2.0]
        return {"paths": settings_["paths"], "days": [{"day": d, **{m: band for m in workload.METRICS}} for d in range(days)], "groups": [{"group": g["group"], "due_mean": [1.0] * days, "done_mean": [0.5] * days, "new_mean": [0.25] * days} for g in settings_["groups"]], "estimated_fsrs_states": 3}


def install_bridge(col, bridge, rows):
    fork._reviewer_backend = bridge
    fork.configure_reviewer_backend_from_environment = lambda: True
    fork._reviewer_backend_warmed_up = lambda reviewer: True
    fork._reviewer_backend_accepts_review_inputs = lambda backend=None: True
    fork._rwkv_review_input_batches_for_search = rows

    @contextmanager
    def operation(reviewer, backend, **_kwargs):
        yield (SimpleNamespace(require_current=lambda: None), None)

    fork._temporary_reviewer_backend_operation = operation
    original = fork._rwkv_collection_config_state

    def without_instant(reviewer):
        import dataclasses

        found = original(reviewer)
        return dataclasses.replace(found, instant_enabled=False) if dataclasses.is_dataclass(found) else found._replace(instant_enabled=False)

    fork._rwkv_collection_config_state = without_instant  # (the Instant forecast is not compared: it is not in the add-on)


def response_dict(message):
    """A fork SimulateFsrsWorkloadResponse as numbers to compare."""
    out = {name: {int(k): v for k, v in getattr(message, name).items()} for name in ("cost", "memorized", "weighted_memorized", "review_count")}
    out["reviewless_end_memorized"] = message.reviewless_end_memorized
    out["reviewless_end_weighted_memorized"] = message.reviewless_end_weighted_memorized
    for field in message.DESCRIPTOR.fields:
        if field.name.startswith("review_time_"):
            value = getattr(message, field.name)
            if value:  # (the comparison's responses have none)
                out[field.name] = value if isinstance(value, (int, float)) else list(value)
    return out


def close(a, b, what):
    """The same numbers, the messages' single precision allowed for."""
    if isinstance(a, dict) and isinstance(b, dict):
        check(set(a) == set(b), f"{what}: the same keys ({sorted(set(a) ^ set(b))[:5]})")
        for key in a:
            close(a[key], b[key], f"{what}.{key}")
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        check(len(a) == len(b), f"{what}: as many ({len(a)}, {len(b)})")
        for i, (x, y) in enumerate(zip(a, b)):
            close(x, y, f"{what}[{i}]")
    elif isinstance(a, float) or isinstance(b, float):
        check(a is not None and b is not None and math.isclose(f32(float(a)), f32(float(b)), rel_tol=1e-6, abs_tol=1e-6), f"{what}: {a} and {b}")
    else:
        check(a == b, f"{what}: {a!r} and {b!r}")


def main() -> None:
    path = os.path.join(WORK, "collection.anki2")
    info = synthetic.build(path)
    # (day 0 as Anki has it, as the fork has it: not the tests' fixed one)
    col = Collection(path)
    plain = info["presets"]["plain"]
    conf = col.decks.get_config(plain)
    conf["jschoreels.rwkv"] = {**conf.get("jschoreels.rwkv", {}), "rwkv_review_enabled": True}
    col.decks.update_config(conf)
    # a deck with a desired retention of its own, as the fork's deck options write it
    deck = col.decks.get(info["decks"]["Alpha::one"])
    deck["desiredRetention"] = 85  # (Anki keeps it as a percentage)
    col.decks.save(deck)
    # the stored predictions (I11) the answer model is made from: the engine's own, before each answer
    chosen = models.for_session(col, {}, {})
    session = Session(col, os.path.join(WORK, "state"), {"model": chosen[0], "instant_model": chosen[2]})
    session.start()
    reviews = history.reviews(col)
    predicted = session.engine.history_predictions(reviews[-6000:], history.deck_presets(col))
    session.close()
    col.db.execute(f"create temp table {workload.TABLE} (revlog_id integer primary key, prediction real)")
    col.db.executemany(f"insert into temp.{workload.TABLE} values (?, ?)", list(predicted.items()))
    # FSRS memory states for some review cards (the comparison takes them; a copy, written as Anki keeps them)
    col.db.execute("update cards set data = json_set(case when json_valid(data) and data != '' then data else '{}' end, '$.s', 1.0 + (id % 97) * 0.731, '$.d', 1.0 + (id % 9) * 1.013) where type = 2 and id % 3 = 0")
    now_s = int(synthetic.QUERY_AT / 1000) + 3 * 86_400
    reviewer = SimpleNamespace(mw=SimpleNamespace(col=col))

    # --- the answer model -----------------------------------------------------------------
    theirs = fork._rwkv_simulator_review_model(reviewer)
    mine = workload.review_model(workload.review_model_rows(col))
    close(list(mine.grade_seconds), list(theirs.grade_seconds), "grade seconds")
    close({k: list(v) for k, v in mine.bucket_probabilities.items()}, {k: list(v) for k, v in theirs.bucket_probabilities.items()}, "answers by bucket of recall")
    for name, value in mine.fields.items():
        close(value if not isinstance(value, list) else list(value), list(getattr(theirs, name)) if isinstance(getattr(theirs, name), tuple) else getattr(theirs, name), name)
    print(f"answer model: {len(predicted)} stored predictions, {len(theirs.bucket_probabilities)} buckets, the fork's numbers")

    rows_asked = []

    def rows(**kwargs):
        rows_asked.append(kwargs)
        return fork_rows(col, kwargs["search"], include_new=kwargs.get("include_new_cards", False), comparison=kwargs.get("include_comparison_data", False), include_disabled=kwargs.get("include_disabled_decks", False), now_s=now_s)

    bridge = ForkBridge()
    install_bridge(col, bridge, rows)
    deck_name = col.decks.get(info["decks"]["Alpha"])["name"]

    # --- the simulation -------------------------------------------------------------------
    for sample, step, review_limit, new_limit, ignore, lapses in ((0, 10, 9999, 0, False, None), (40, 10, 200, 5, True, 8), (1, 10, 50, 10, False, None)):
        request = M["SimulateFsrsReviewRequest"](search=f'deck:"{deck_name}" -is:suspended', days_to_simulate=30, review_limit=review_limit, new_limit=new_limit, max_interval=36500, new_cards_ignore_review_limit=ignore, review_order=7, rwkv_workload_sample_limit=sample, rwkv_workload_target_step=step, rwkv_workload_state_update_interval=2)
        if lapses is not None:
            request.suspend_after_lapse_count = lapses
        bridge.calls.clear()
        theirs = fork.simulate_rwkv_workload(request, mw=reviewer.mw)
        engine = MyEngine()
        ours = workload.simulate(col, engine, workload.request_from(request), now_ms=now_s * 1000)
        (_kind, given), = bridge.calls
        (_kind, cards, line), = engine.calls
        close([mine_card(c) for c in cards], [card_of(i) for _cid, i, _b in given["inputs"]], f"simulation cards (sample {sample})")
        scheduling = given["scheduling"]
        expected = {
            "min_dr": given["min_dr"], "max_dr": given["max_dr"], "step": given["target_dr_step"], "days": given["days_to_simulate"],
            "review_limit": scheduling.review_limit, "new_limit": scheduling.new_limit, "new_cards_ignore_review_limit": scheduling.new_cards_ignore_review_limit,
            "max_interval": scheduling.max_interval, "review_order": scheduling.review_order, "suspend_after_lapses": scheduling.suspend_after_lapses,
            "state_update_interval": given["state_update_interval"], "grade_seconds": list(given["review_model"].grade_seconds),
            "bucket_probabilities": [[b, *p] for b, p in sorted(given["review_model"].bucket_probabilities.items())],
        }
        close(line, expected, f"simulation settings (sample {sample})")
        close({k: v for k, v in ours.items() if k != "inputs"}, response_dict(theirs), f"simulation response (sample {sample})")
        print(f"simulation, sample {sample}: {len(cards)} cards, the fork's inputs, settings and response")

    # --- the comparison ---------------------------------------------------------------------
    for learner, scenario, both, sample in ((1, 1, False, 30), (0, 0, True, 0)):
        request = M["SimulateFsrsReviewRequest"](search=f'deck:"{deck_name}" preset:"{workload.escape_search_text(conf["name"])}" -is:suspended', days_to_simulate=20, review_limit=9999, new_limit=3, max_interval=36500, review_order=0, rwkv_workload_sample_limit=sample, rwkv_workload_target_step=10, params=[0.5] * 21, historical_retention=0.85)
        request.rwkv_comparison.learner = learner
        request.rwkv_comparison.scenario = scenario
        request.rwkv_comparison.repetitions = 2
        request.rwkv_comparison.compare_both_learners = both
        bridge.calls.clear()
        theirs = fork.compare_rwkv_and_fsrs_workload(request, mw=reviewer.mw)
        engine = MyEngine()
        ours = workload.compare(col, engine, workload.request_from(request), now_ms=now_s * 1000)
        check(len(bridge.calls) == len(engine.calls) == (2 if both else 1), f"one call for each answer model ({len(bridge.calls)}, {len(engine.calls)}; {theirs.total_cards} cards)")
        for (_k, given), (_k2, cards, line) in zip(bridge.calls, engine.calls):
            req = given["request"]
            fork_cards = []
            for _cid, i, _b in given["inputs"]:
                card = card_of(i)
                card.update(due_day=(i.card_due or 0) - (i.day_offset or 0), fsrs_memory=None if i.fsrs_memory_state is None else list(i.fsrs_memory_state), fsrs_parameters=list(i.fsrs_parameters or tuple(req.params)), historical_retention=i.fsrs_historical_retention or req.historical_retention or 0.9)
                fork_cards.append(card)
            close([mine_card(c) | {"due_day": c["due_day"], "fsrs_memory": None if c["fsrs_memory"] is None else [f32(x) for x in c["fsrs_memory"]], "fsrs_parameters": [f32(x) for x in c["fsrs_parameters"]], "historical_retention": f32(c["historical_retention"])} for c in cards], fork_cards, "comparison cards")
            scale = given["input_scale"]
            expected = {
                "min_dr": 30, "max_dr": 99, "step": max(1, req.rwkv_workload_target_step), "days": req.days_to_simulate,
                "review_limit": float(req.review_limit) / scale, "new_limit": float(req.new_limit) / scale,
                "new_cards_ignore_review_limit": req.new_cards_ignore_review_limit, "max_interval": max(1, req.max_interval), "review_order": req.review_order,
                "suspend_after_lapses": req.suspend_after_lapse_count if req.HasField("suspend_after_lapse_count") else None,
                "learner": ("fsrs", "rwkv")[req.rwkv_comparison.learner], "scenario": workload.SCENARIOS[req.rwkv_comparison.scenario], "repetitions": max(1, req.rwkv_comparison.repetitions),
                "output_scale": scale, "grade_seconds": list(given["review_model"].grade_seconds), "bucket_probabilities": [[b, *p] for b, p in sorted(given["review_model"].bucket_probabilities.items())],
            }
            close({k: v for k, v in line.items() if k != "background"}, expected, "comparison settings")
            fork_background = [
                {"card": r.identity.card_id, "note": r.identity.note_id, "deck": r.identity.deck_id, "preset": r.identity.preset_id, "rating": r.ease, "ms": r.duration_millis, "kind": r.card_type, "day_offset": r.day_offset, "elapsed_days": r.current_elapsed_days, "elapsed_seconds": r.current_elapsed_seconds, "pattern_day": day, "second_of_day": second, "last_review_day": last_day, "last_review_second": last_second}
                for r, day, second, last_day, last_second in given["background"]
            ]
            # A review card's later answers of a day: the add-on gives them to the model as the
            # fork's reviewer writes them to its log (Relearning or Filtered, history.fed_type);
            # stock Anki wrote Review, which the fork's walk of this log reads (S21).
            made_up = {(r.card, r.id // 1000) for r in history.reviews(col) if r.kind != 0 and r.kind - 1 != r.log}
            day_start = col.sched._timing_today().next_day_at - 86_400
            mine_background = [dict(b, kind=STATES[b["kind"]] if (b["card"], b["second_of_day"]) not in {(c, (t - day_start) % 86_400) for c, t in made_up} else 2) for b in line["background"]]
            check(sum(1 for b, m in zip(line["background"], mine_background) if STATES[b["kind"]] != m["kind"]) < len(mine_background) // 10, "(few answers are such repeats)")
            check(len(fork_background) > 1000, f"(a year of background answers: {len(fork_background)})")
            close(mine_background, fork_background, "comparison background (the fork's own history walk)")
        theirs_out = {name: response_dict(getattr(theirs, name)) for name in ("fsrs", "rwkv", *workload.SCORES)}
        close({name: {k: v for k, v in ours[name].items()} for name in theirs_out}, theirs_out, "comparison response")
        close({k: ours[k] for k in ("total_cards", "sampled_cards", "estimated_fsrs_states", "background_reviews")}, {k: getattr(theirs, k) for k in ("total_cards", "sampled_cards", "estimated_fsrs_states", "background_reviews")}, "comparison counts")
        if both:
            close({k: ours["other_learner"][k] for k in ("total_cards", "sampled_cards", "estimated_fsrs_states", "background_reviews")}, {k: getattr(theirs.other_learner, k) for k in ("total_cards", "sampled_cards", "estimated_fsrs_states", "background_reviews")}, "the other learner's counts")
        with_memory = sum(1 for c in engine.calls[0][1] if c["fsrs_memory"] is not None)
        check(with_memory > 0, "(cards with an FSRS memory state among them)")
        print(f"comparison, learner {learner}, both {both}: {len(engine.calls[0][1])} cards ({with_memory} with FSRS memory states), {len(engine.calls[0][2]['background'])} background answers, the fork's inputs and response")

    # --- the forecast (Curve) -------------------------------------------------------------------
    bridge.calls.clear()
    theirs = fork.forecast_rwkv_workload(mw=reviewer.mw, search="", days=5, paths=7, seed=11, state_update_interval=3, fast=True, max_interval=3650)
    engine = MyEngine()
    ours = workload.forecast(col, engine, search="", days=5, paths=7, seed=11, state_update_interval=3, fast=True, max_interval=3650, now_ms=now_s * 1000)
    (_k, given), = bridge.calls
    (_k, cards, line), = engine.calls
    fork_cards = [card_of(c.review_input) | {"due_day": c.due_day, "group": c.group, "desired_retention": f32(c.desired_retention), "scheduler": workload.FORECAST_SCHEDULERS[c.scheduler]} for c in given["cards"]]
    close([mine_card(c) | {"due_day": c["due_day"], "group": c["group"], "desired_retention": f32(c["desired_retention"]), "scheduler": c["scheduler"]} for c in cards], fork_cards, "forecast cards")
    close([list(g.values()) for g in line["groups"]], [list(g) for g in given["groups"]], "forecast groups and limits")
    for key in ("days", "paths", "seed", "default_review_limit", "default_new_limit", "new_cards_ignore_review_limit", "max_interval", "review_order", "suspend_after_lapses", "state_update_interval", "single_step_answers"):
        close(line[key], given[key], f"forecast {key}")
    close({k: v for k, v in ours.items() if k != "elapsed_ms"}, {k: v for k, v in theirs.items() if k != "elapsed_ms"}, "forecast result")
    print(f"forecast: {len(cards)} cards ({ours['cards_by_scheduler']}), the fork's inputs and result")

    # --- the fork's pure functions on fixed inputs, for test_library.py ---------------------------
    rng = random.Random(7)
    fixed_rows = [(rng.random(), rng.choice((1, 2, 3, 4)), rng.choice((0, 400, 2500, 9000, 15000, 700_000))) for _ in range(500)] + [(1.5, 3, 1000), ("x", 2, 1000), (0.5, 5, 1000), (0.5, True, 1000)]
    model = fork._rwkv_simulator_review_model.__wrapped__ if hasattr(fork._rwkv_simulator_review_model, "__wrapped__") else None
    fork._rwkv_simulator_review_model_rows = lambda reviewer: fixed_rows
    reference_model = fork._rwkv_simulator_review_model(reviewer)
    ids = sorted(rng.sample(range(10_000, 99_999), 97))
    reference = {
        "rows": [list(row) for row in fixed_rows],
        "model": {"grade_seconds": list(reference_model.grade_seconds), "bucket_probabilities": {str(k): list(v) for k, v in reference_model.bucket_probabilities.items()}, **{name: list(getattr(reference_model, name)) if isinstance(getattr(reference_model, name), tuple) else getattr(reference_model, name) for name in mine.fields}},
        "fallback": {str(r): list(fork._fallback_rwkv_grade_probabilities(r)) for r in (0.0, 0.1, 0.33, 0.5, 0.7, 0.8, 0.9, 0.97, 1.0, float("nan"))},
        "sample": {str(limit): [card for card, _i, _b in fork._sample_rwkv_simulation_inputs([(card, None, 512) for card in reversed(ids)], limit)] for limit in (0, 1, 2, 10, 33, 96, 97, 200)},
        "ids": ids,
        "target_drs": {f"{lo},{hi},{step}": fork._rwkv_workload_target_drs(lo, hi, step) for lo, hi, step in ((30, 99, 1), (30, 99, 10), (30, 99, 7), (30, 99, 70), (50, 40, 1))},
        "sampled_limit": {f"{limit},{scale}": fork._rwkv_sampled_review_limit(limit, scale) for limit in (0, 1, 7, 200, 9999) for scale in (0.5, 1.0, 1.7, 7.224, 30.0)},
        "cap": {f"{r},{n},{d}": fork._rwkv_workload_review_count_cap(r, n, d) for r, n, d in ((9999, 0, 365), (200, 20, 30), (0, 0, 5), (2**31, 2**31, 9))},
    }
    response = M["SimulateFsrsWorkloadResponse"]()
    fork._apply_rwkv_workload_output(response, OUTPUT)
    fork._scale_rwkv_workload_response(response, 7.224, review_count_cap=4000)
    reference["scaled"] = {"output": engine_output(), "scale": 7.224, "cap": 4000, "response": {k: ({str(a): b for a, b in v.items()} if isinstance(v, dict) else v) for k, v in response_dict(response).items() if not k.startswith("review_time_")}}
    del model
    if "--write" in sys.argv:
        with open(EXPECTED, "w") as file:
            json.dump(reference, file, indent=0)
        print("wrote", EXPECTED)
    col.close()
    TIDY()
    print(f"ok: {checks} checks")


if __name__ == "__main__":
    main()
