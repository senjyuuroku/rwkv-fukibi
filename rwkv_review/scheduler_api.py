"""`aqt.rwkv_scheduler` for other add-ons (A5): the fork's public functions for
calibration data (I11), the Memorised history (I12) and the recall projection
(I13), with the fork's names, arguments and results
(qt/aqt/rwkv_scheduler.py; docs/rwkv.MD, "Recall Projection").

The add-on registers this module as `aqt.rwkv_scheduler` when the Anki in use
has none (the fork has its own), so that add-ons written for the fork, Search
Stats Extended among them, find it. What it works with (the collection, the
running session, the stored predictions, folders) is handed to it by the
add-on (`configure`).

The workload simulations and the forecast (I14) are here too, with the
fork's names: `simulate_rwkv_workload`, `compare_rwkv_and_fsrs_workload`,
their `*_bytes` forms and the background job of the deck options
(`start_rwkv_workload_bytes`, `rwkv_workload_result_bytes`,
`rwkv_workload_progress_bytes`, `cancel_rwkv_workload`),
`rwkv_workload_simulation_available`, and `forecast_rwkv_workload` with its
job (`start_rwkv_workload_forecast`, `rwkv_workload_forecast_progress`,
`cancel_rwkv_workload_forecast`, `rwkv_workload_forecast_available`): see
workload.py. The fork's request and response messages are made at run time
(workload_messages.py) and offered here under their names.

The score snapshot for statistics, as Search Stats Extended's "FSRS vs RWKV
current" graphs ask for it (its current_disagreement.py): `prepare_stats_retrievability_scores`,
`_capture_reviewer_backend_prediction_state_token`, `_rwkv_stats_graph_scores_for_search`
and `_reviewer_backend_prediction_state_token_is_current`, answered with the recall
the searches' terms use (searches.py `score`).

Not here, of the fork's module: everything else (its reviewer backend, the
forecast for RWKV-Instant, its in-process model, which Search Stats Extended's
"RWKV review gain" needs). Search Stats Extended goes without what is missing,
as it does on older builds of the fork.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Sequence

from . import history, memorised, retrievability_cache, workload, workload_messages
from .memorised import RwkvMemorisedCardSeries, RwkvMemorisedHistoryJob, RwkvMemorisedHistoryResult  # noqa: F401 (the fork's names)

MODULE = "aqt.rwkv_scheduler"
_RECALL_PROJECTION_DEFAULT_SEARCH = "is:review -is:learn -is:suspended -is:buried"
_RECALL_PROJECTION_MAX_OFFSETS = 16
_RECALL_PROJECTION_MAX_OFFSET_SECONDS = 0xFFFF_FFFF
_CHUNK = 2_048  # cards a request: the engine's own batch for recall


class _Provider:
    """What the add-on hands over (`configure`)."""

    get_session: Callable[[], Any] = staticmethod(lambda: None)
    get_pending: Callable[[], Any] = staticmethod(lambda: None)
    get_col: Callable[[Any], Any] = staticmethod(lambda mw: getattr(mw, "col", None))
    get_store: Callable[[Any], Any] = staticmethod(lambda col: None)
    # (collection) -> the model RWKV-Instant predicts with and its precision, the add-on's folder of the profile
    get_model: Callable[[Any], tuple[str, str]] = staticmethod(lambda col: ("sm113", "compact_lowrank"))
    get_state_dir: Callable[[], str] = staticmethod(lambda: tempfile.gettempdir())
    get_default_on: Callable[[], bool] = staticmethod(lambda: False)


provider = _Provider()
jobs = memorised.Jobs()


def configure(**values: Any) -> None:
    for name, value in values.items():
        setattr(provider, name, staticmethod(value))


def register() -> Any:
    """This module as `aqt.rwkv_scheduler`, unless the Anki in use has one."""
    import aqt

    try:
        import importlib.util

        if MODULE not in sys.modules and importlib.util.find_spec(MODULE) is not None:
            return None  # the fork's own
    except (ImportError, ValueError):
        pass
    module = sys.modules[__name__]
    sys.modules[MODULE] = module
    aqt.rwkv_scheduler = module  # type: ignore[attr-defined]
    return module


def _report(progress: Callable[..., None] | None) -> Callable[[str], None]:
    """The fork's progress callback takes (label, value, maximum). Parses
    `X of Y` counts when present so callers get measured progress bars."""
    if progress is None:
        return lambda _text: None
    import re

    counts = re.compile(r"(\d[\d,]*)\s+of\s+(\d[\d,]*)")

    def forward(text: str) -> None:
        m = counts.search(text)
        if m:
            try:
                cur = int(m.group(1).replace(",", ""))
                tot = int(m.group(2).replace(",", ""))
                if tot > 0:
                    progress(text, min(cur, tot), tot)
                    return
            except ValueError:
                pass
        progress(text, None, None)

    return forward


def _context(mw: Any) -> tuple[Any, Any, str, str, str] | None:
    col = provider.get_col(mw)
    if col is None:
        return None
    store = provider.get_store(col)
    if store is None:
        return None
    model, precision = provider.get_model(col)
    return col, store, provider.get_state_dir(), model, precision


# ---- calibration data (I11) ----------------------------------------------------------------


def rwkv_calibration_data_available(mw: Any) -> bool:
    """Whether current, role-aware historical RWKV predictions exist."""
    context = _context(mw)
    if context is None:
        return False
    col, store, state_dir, model, precision = context
    return retrievability_cache.available(col, store, state_dir, model, precision)


def ensure_rwkv_calibration_data(mw: Any, *, progress: Callable[..., None] | None = None) -> bool:
    """Makes the historical RWKV predictions where they are missing; a fast
    no-op when they are complete, new roles only when FSRS's folds changed.
    Blocking: for a thread in the background."""
    context = _context(mw)
    if context is None:
        return False
    col, store, state_dir, model, precision = context
    os.makedirs(state_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="calibration-", dir=state_dir) as work:
        return retrievability_cache.ensure(col, store, state_dir, model, precision, work, _report(progress))


def recompute_rwkv_calibration_data(mw: Any, *, progress: Callable[..., None] | None = None) -> bool:
    """Writes the historical RWKV predictions anew, the running model left alone."""
    context = _context(mw)
    if context is None:
        return False
    col, store, state_dir, model, precision = context
    try:
        os.makedirs(state_dir, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="calibration-", dir=state_dir) as work:
            retrievability_cache.recompute(col, store, state_dir, model, precision, work, _report(progress))
        return True
    except Exception:
        return False


def prepare_rwkv_calibration_data(mw: Any, *, progress: Callable[..., None] | None = None) -> bool:
    """Both kinds of historical predictions: FSRS's (with the deck options'
    parameters and held out), then RWKV's aligned with FSRS's folds."""
    context = _context(mw)
    if context is None:
        return False
    col, store, state_dir, model, precision = context
    try:
        os.makedirs(state_dir, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="calibration-", dir=state_dir) as work:
            retrievability_cache.prepare(col, store, state_dir, model, precision, work, progress=_report(progress))
        return True
    except Exception:
        return False


# ---- the Memorised history (I12) -------------------------------------------------------------


def _memorised_context(mw: Any) -> memorised.Context:
    col = provider.get_col(mw)
    if col is None:
        raise ValueError("no collection is open")
    model, precision = provider.get_model(col)
    return memorised.Context(col, model, precision, provider.get_state_dir())


def rwkv_memorised_history_identity(mw: Any) -> str:
    """The identity of the result the current history gives (a JSON text)."""
    return memorised.identity(_memorised_context(mw))


def start_rwkv_memorised_history(mw: Any, display_card_ids: Sequence[int], resume: RwkvMemorisedHistoryResult | None = None) -> None:
    """Starts a run in the background that can be read as it goes."""
    jobs.start(lambda: _memorised_context(mw), display_card_ids, resume)


def rwkv_memorised_history_progress() -> dict[str, object]:
    return jobs.progress()


def rwkv_memorised_history_result() -> RwkvMemorisedHistoryResult | None:
    return jobs.result()


def rwkv_memorised_history_checkpoint() -> RwkvMemorisedHistoryResult | None:
    return jobs.checkpoint()


def cancel_rwkv_memorised_history() -> None:
    jobs.cancel()


# ---- the recall projection (I13) -------------------------------------------------------------


def rwkv_recall_projection_available(mw: Any | None = None) -> bool:
    """True when the model runs and `project_rwkv_recall` can answer."""
    del mw
    session = provider.get_session()
    return session is not None and session.ready


def _offsets(offsets_seconds: Sequence[int | None]) -> tuple[int | None, ...]:
    offsets = tuple(offsets_seconds)
    if not 1 <= len(offsets) <= _RECALL_PROJECTION_MAX_OFFSETS:
        raise ValueError(f"recall projection needs 1..{_RECALL_PROJECTION_MAX_OFFSETS} offsets")
    for offset in offsets:
        if offset is not None and (not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= _RECALL_PROJECTION_MAX_OFFSET_SECONDS):
            raise ValueError(f"recall projection offsets must be None or integer seconds in 0..{_RECALL_PROJECTION_MAX_OFFSET_SECONDS}")
    return offsets


def project_rwkv_recall(
    mw: Any | None = None,
    *,
    search: str = _RECALL_PROJECTION_DEFAULT_SEARCH,
    offsets_seconds: Sequence[int | None] = (0,),
    cancel_event: threading.Event | None = None,
) -> dict[str, object]:
    """Each matched card's RWKV recall at later times, if no more answers
    were given: the model asked now and at each offset (seconds after now;
    None: the next day rollover). Blocking: call it off the main thread.
    Nothing is written. `status` is "ready", "pending", "unavailable",
    "stale" or "cancelled", as in the fork."""
    if threading.current_thread() is threading.main_thread():
        raise RuntimeError("project_rwkv_recall blocks; call it off the main thread")
    offsets = _offsets(offsets_seconds)
    started = time.monotonic()
    session = provider.get_session()
    if session is None:
        if provider.get_pending() is not None:
            return {"status": "pending", "reason": "warmup_pending"}
        return {"status": "unavailable", "reason": "backend_unavailable"}
    if not session.ready:
        return {"status": "pending", "reason": "warmup_pending"}
    return project(session, search, offsets, cancel_event, started)


_STATES = {0: "new", 1: "learning", 2: "review", 3: "relearning"}


def project(session: Any, search: str, offsets: Sequence[int | None], cancel_event: threading.Event | None = None, started: float | None = None) -> dict[str, object]:
    """`_project_rwkv_recall_with_state` for the session's engine. The cards:
    those the search finds, not suspended, in a review or learning queue (new
    ones where the search asks for `is:new`), of a deck whose preset uses
    RWKV-Instant or RWKV-Curve; each card's deck is its home deck and its
    target the deck's desired retention. The engine is given the time of each
    offset, and so the elapsed seconds, days and day of the fork's shifted
    question."""
    started = time.monotonic() if started is None else started
    cancelled = lambda: cancel_event is not None and cancel_event.is_set()  # noqa: E731
    col = session.col
    with session._busy:
        if not session.ready or session.engine is None:
            return {"status": "pending", "reason": "warmup_pending"}
        session.sync_for_search()  # every answer is in the engine before it is asked
        engine, decks, token = session.engine, session.decks(), (session.count, session.last_id)
    try:
        found = set(col.find_cards(search))
    except Exception:
        return {"status": "unavailable", "reason": "inputs_unavailable"}
    from . import searches, settings

    configs = {int(conf["id"]): conf for conf in col.decks.all_config()}
    conf_of = {int(deck["id"]): configs.get(int(deck.get("conf", 1))) or configs.get(1) or {} for deck in col.decks.all() if not deck.get("dyn")}
    active = {did for did, deck in decks.items() if did in conf_of and (deck.preset.enabled or settings.curve_enabled(conf_of[did]))}
    include_new = searches.includes_new(search)
    queues = "(type = 2 and queue = 2) or (type in (1, 3) and queue in (1, 2, 3))" + (" or (type = 0 and queue = 0)" if include_new else "")
    if len(found) <= 5000:
        if not found:
            rows = []
        else:
            id_list = ",".join(str(int(c)) for c in found)
            rows = [
                row
                for row in col.db.all(f"select id, nid, type, case when odid != 0 then odid else did end from cards where id in ({id_list}) and ({queues})")
                if row[3] in active
            ]
    else:
        rows = [row for row in col.db.all(f"select id, nid, type, case when odid != 0 then odid else did end from cards where {queues}") if row[0] in found and row[3] in active]
    taken = time.time()
    day_cutoff = int(col.sched.day_cutoff)
    resolved = [max(1, math.ceil(day_cutoff - taken)) if offset is None else int(offset) for offset in offsets]
    cards = [{"card": cid, "note": nid, "deck": home, "preset": int(conf_of[home].get("id", 1)), "state": _STATES.get(ctype, "review")} for cid, nid, ctype, home in rows]
    recall: dict[int, list[float | None]] = {cid: [None] * len(resolved) for cid, *_ in rows}
    session._foreground.set()  # a background update of the predictions waits meanwhile
    try:
        for index, seconds in enumerate(resolved):
            at = int((taken + seconds) * 1000)
            for start in range(0, len(cards), _CHUNK):
                if cancelled():
                    return {"status": "cancelled"}
                for cid, p in engine.query(cards[start : start + _CHUNK], at).items():  # type: ignore[arg-type]
                    if p is not None and 0.0 <= p <= 1.0:
                        recall[cid][index] = float(p)
    except Exception:
        return {"status": "unavailable", "reason": "scores_unavailable"}
    finally:
        session._foreground.clear()
    if session.engine is not engine or (session.count, session.last_id) != token or not session.ready:
        return {"status": "stale", "reason": "state_changed"}
    return {
        "status": "ready",
        "taken": taken,
        "offsets_seconds": resolved,
        "cards": [{"card_id": cid, "deck_id": home, "target_retention": decks[home].target, "recall": recall[cid]} for cid, _nid, _ctype, home in rows if recall[cid][0] is not None],
        "elapsed_ms": (time.monotonic() - started) * 1000,
    }


# ---- workload simulations and the forecast (I14) ----------------------------------------------


def __getattr__(name: str) -> Any:
    """The fork's messages (`SimulateFsrsReviewRequest` with its fields,
    `RwkvComparisonOptions`, `SimulateFsrsWorkloadResponse`,
    `RwkvComparisonResponse`, `SimulateFsrsPresetWorkload`)."""
    found = workload_messages.messages().get(name)
    if found is None:
        raise AttributeError(name)
    return found


workload_jobs = workload.Jobs()


def rwkv_workload_simulation_available() -> bool:
    """Whether Deck Options can run an RWKV workload simulation: the model
    running has RWKV-Curve's curve."""
    return workload.curve_available(provider.get_session())


def _require_curve() -> Any:
    session = provider.get_session()
    if session is None:
        raise ValueError(workload.NOT_AVAILABLE if provider.get_pending() is None else workload.NOT_READY)
    if not workload.curve_available(session):
        raise workload.Unavailable(workload.NEEDS_CURVE)
    return session


def _with_engine(work: Callable[[Any, Callable[[int, int], None]], Any], cancel_event: threading.Event | None, tell: Callable[[int, int], None] | None = None) -> Any:
    """`work(engine, progress)` on a copy of the running engine, on this
    thread; `cancel_event` stops it."""
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError(workload.INTERRUPTED)
    session = _require_curve()
    engine = workload.copy_engine(session)
    if cancel_event is not None and cancel_event.is_set():
        engine.close(wait=0)
        raise InterruptedError(workload.INTERRUPTED)
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(0.1):
            if cancel_event is not None and cancel_event.is_set():
                engine.close(wait=0)  # (a copy: stopped outright, as the deck options' Cancel does)
                return

    if cancel_event is not None:
        threading.Thread(target=watch, daemon=True).start()

    def progress(current: int, total: int) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError(workload.INTERRUPTED)
        if tell is not None:
            tell(current, total)

    try:
        return work(engine, progress)
    except Exception as err:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError(workload.INTERRUPTED) from err
        raise
    finally:
        stop.set()
        engine.close(wait=0)


def simulate_rwkv_workload(request: Any, mw: Any | None = None, cancel_event: threading.Event | None = None) -> Any:
    """A fixed-DR workload from the current RWKV state, for retentions 30%
    to 99% (the fork's `SimulateFsrsWorkloadResponse`). Blocking."""
    col = provider.get_col(mw if mw is not None else _mw())
    wanted = workload.request_from(request)
    wanted.comparison = None
    found = _with_engine(lambda engine, tell: workload.simulate(col, engine, wanted, progress=tell, enabled_by_default=provider.get_default_on()), cancel_event)
    return workload_messages.workload_response(found)


def compare_rwkv_and_fsrs_workload(request: Any, mw: Any | None = None, cancel_event: threading.Event | None = None) -> Any:
    """Both schedulers against the same simulated learner and cards (the
    fork's `RwkvComparisonResponse`). Blocking."""
    col = provider.get_col(mw if mw is not None else _mw())
    wanted = workload.request_from(request)
    if wanted.comparison is None:
        wanted.comparison = (0, 0, 1, False)
    found = _with_engine(lambda engine, tell: workload.compare(col, engine, wanted, progress=tell, enabled_by_default=provider.get_default_on()), cancel_event)
    return workload_messages.comparison_response(found)


def _mw() -> Any:
    import aqt

    return aqt.mw


def _request_bytes(data: bytes) -> Any:
    request = workload_messages.messages()["SimulateFsrsReviewRequest"]()
    request.ParseFromString(bytes(data))
    return request


def simulate_rwkv_workload_bytes(data: bytes, *, cancel_event: threading.Event | None = None) -> bytes:
    request = _request_bytes(data)
    if request.HasField("rwkv_comparison"):
        return compare_rwkv_and_fsrs_workload(request, cancel_event=cancel_event).SerializeToString()
    return simulate_rwkv_workload(request, cancel_event=cancel_event).SerializeToString()


def start_workload(request: Any, mw: Any | None = None) -> workload.Job:
    """The deck options' job: one at a time, in the background, a new one
    cancelling the one before (the fork's `start_rwkv_workload_bytes`)."""
    session = _require_curve()
    col = provider.get_col(mw if mw is not None else _mw())
    wanted = workload.request_from(request)
    default_on = provider.get_default_on()
    return workload_jobs.start(lambda job: workload.run(job, workload_jobs, col, session, wanted, enabled_by_default=default_on))


def start_rwkv_workload_bytes(data: bytes) -> bytes:
    start_workload(_request_bytes(data))
    return b""


def rwkv_workload_result() -> Any:
    """None while running; the response as workload.py makes it."""
    return workload_jobs.result()


def rwkv_workload_result_bytes() -> bytes | None:
    found = workload_jobs.result()
    if found is None:
        return None
    if "total_cards" in found:
        return workload_messages.comparison_response(found).SerializeToString()
    return workload_messages.workload_response(found).SerializeToString()


def cancel_rwkv_workload() -> None:
    workload_jobs.cancel()


def rwkv_workload_progress_bytes() -> bytes:
    from anki import collection_pb2

    current, total = workload_jobs.state()
    return collection_pb2.ComputeRetentionProgress(current=current, total=total).SerializeToString()


def rwkv_workload_forecast_available(mw: Any | None = None) -> bool:
    """True when `forecast_rwkv_workload` can run: a model with a curve, and
    no preset with RWKV-Instant (whose forecast is not here)."""
    session = provider.get_session()
    col = provider.get_col(mw if mw is not None else _mw()) if session is not None else None
    return workload.curve_available(session) and col is not None and not workload.instant_in_use(col, provider.get_default_on())


def forecast_rwkv_workload(
    *,
    mw: Any | None = None,
    search: str = "",
    days: int = 30,
    paths: int = 200,
    seed: int = 0,
    state_update_interval: int = 1,
    fast: bool = False,
    max_interval: int = 36500,
    progress: Callable[[int, int], None] | None = None,
    partial_progress: Callable[..., None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, object]:
    """The daily workload of the cards `search` finds: `paths` seeded answer
    paths of `days` days from the current RWKV state, each card by its
    preset's scheduler at its deck's desired retention, with each deck's
    limits; per day mean/p1/p5/p50/p95/p99 of reviews due, reviews done, new
    cards, lapses and answer seconds. Blocking. The fork's Curve forecast; a
    collection with RWKV-Instant gets the fork's Instant forecast there,
    which is not here (ValueError)."""
    del partial_progress  # (the Instant forecast's days)
    days, paths = int(days), int(paths)
    if not 1 <= days <= 365:
        raise ValueError("forecast days must be 1..365")
    if not 1 <= paths <= 2000:
        raise ValueError("forecast paths must be 1..2000")
    col = provider.get_col(mw if mw is not None else _mw())
    session = provider.get_session()
    if session is None:
        raise ValueError(workload.NOT_AVAILABLE)
    if col is not None and workload.instant_in_use(col, provider.get_default_on()):
        raise ValueError(workload.INSTANT_FORECAST)
    return _with_engine(
        lambda engine, tell: workload.forecast(col, engine, search=search, days=days, paths=paths, seed=seed, state_update_interval=state_update_interval, fast=fast, max_interval=max_interval, progress=tell, enabled_by_default=provider.get_default_on()),
        cancel_event,
        progress,
    )


class _ForecastJob:
    def __init__(self, job_id: int) -> None:
        self.job_id = job_id
        self.cancel = threading.Event()
        self.current = self.total = 0
        self.done = False
        self.error: str | None = None
        self.result: dict[str, object] | None = None


_forecast_lock = threading.Lock()
_forecast_jobs: dict[int, _ForecastJob] = {}
_forecast_next = [1]


def start_rwkv_workload_forecast(mw: Any | None = None, **kwargs: Any) -> dict[str, object]:
    """`forecast_rwkv_workload(**kwargs)` in the background; poll
    `rwkv_workload_forecast_progress`. A new one cancels the one running."""
    with _forecast_lock:
        for previous in _forecast_jobs.values():
            previous.cancel.set()
        _forecast_jobs.clear()
        job = _ForecastJob(_forecast_next[0])
        _forecast_next[0] += 1
        _forecast_jobs[job.job_id] = job

    def report(current: int, total: int) -> None:
        with _forecast_lock:
            job.current, job.total = current, total

    def run() -> None:
        try:
            found = forecast_rwkv_workload(mw=mw, progress=report, cancel_event=job.cancel, **kwargs)
            with _forecast_lock:
                job.result = found
        except Exception as err:
            with _forecast_lock:
                job.error = "cancelled" if job.cancel.is_set() else str(err) or type(err).__name__
        finally:
            with _forecast_lock:
                job.done = True

    threading.Thread(target=run, name="rwkv-workload-forecast", daemon=True).start()
    return rwkv_workload_forecast_progress(job.job_id)


def rwkv_workload_forecast_progress(job_id: int) -> dict[str, object]:
    with _forecast_lock:
        job = _forecast_jobs.get(int(job_id))
        if job is None:
            return {"job_id": job_id, "phase": "missing", "done": True, "error": None}
        phase = "running" if not job.done else "failed" if job.error is not None else "complete"
        return {
            "job_id": job.job_id,
            "phase": phase,
            "current": job.current,
            "total": job.total,
            "unit": "paths",
            "done": job.done,
            "error": job.error,
            "result": job.result if phase == "complete" else None,
            "partial_result": None,
        }


def cancel_rwkv_workload_forecast(job_id: int) -> None:
    with _forecast_lock:
        job = _forecast_jobs.get(int(job_id))
    if job is not None:
        job.cancel.set()


# ---- the score snapshot for statistics (Search Stats Extended's current disagreement) ----


class _StatsStatus:
    """The fork's status of a snapshot: its `.value` is "ready", "pending" or "unavailable"."""

    def __init__(self, value: str) -> None:
        self.value = value


def prepare_stats_retrievability_scores(reviewer: Any = None, search: str = "") -> _StatsStatus:
    """Whether the model can score cards for the statistics now. Its predictions are
    made again after every answer, so nothing has to be prepared here."""
    session = provider.get_session()
    if session is not None and session.ready:
        return _StatsStatus("ready")
    return _StatsStatus("pending" if provider.get_pending() is not None else "unavailable")


def _capture_reviewer_backend_prediction_state_token(reviewer: Any = None) -> tuple[int, int, int] | None:
    """What the scores are of: the session and the answers it has taken in."""
    session = provider.get_session()
    if session is None or not session.ready:
        return None
    return (id(session), int(session.count), int(session.last_id or 0))


def _reviewer_backend_prediction_state_token_is_current(token: Any) -> bool:
    return token is not None and token == _capture_reviewer_backend_prediction_state_token()


def _rwkv_stats_graph_scores_for_search(reviewer: Any = None, search: str = "", state_token: Any = None) -> Any:
    """The model's recall now of the cards of `search` ("cid:1,2,…", as the
    statistics ask): `.scores`, (card id, recall) of the cards it scores (review
    cards and cards in steps of presets with RWKV-Instant or RWKV-Curve, as the
    `prop:rwkv:r` term). None where the snapshot is not that of `state_token`."""
    from types import SimpleNamespace

    from . import searches

    if state_token is not None and not _reviewer_backend_prediction_state_token_is_current(state_token):
        return None
    session = provider.get_session()
    col = getattr(session, "col", None)
    if session is None or col is None:
        return None
    text = (search or "").strip()
    if not text.startswith("cid:"):
        return None
    try:
        wanted = {int(part) for part in text[4:].split(",") if part.strip()}
    except ValueError:
        return None
    found = searches.score(col, session, lambda: wanted, searches._Need(frozenset({searches.INSTANT}), False))
    return SimpleNamespace(scores=sorted(found.scores[searches.INSTANT].items()))
