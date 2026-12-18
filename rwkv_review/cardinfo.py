"""The fork's rows in Card Info.

The fork (`qt/aqt/mediasrv.py` `card_stats`, `qt/aqt/rwkv_scheduler.py`
`rwkv_card_info_rows`, `qt/aqt/rwkv_answer_time.py`) adds rows to the card
statistics Anki's Card Info page shows, and its page
(`ts/routes/card-info/lib.ts`) renames Anki's "Retrievability" to "FSRS
computed R" and puts the RWKV rows right after it:

    RWKV computed R                    recall now, by the model
    RWKV : Answer Button Probability   the chance of each answer
    RWKV Curve Next S90                days to 90% recall after each answer, by the curve
    FSRS Next S90                      the same by FSRS (the stability of each answer's state)
    RWKV : R After Review              recall right after each answer
    RWKV : R After 10min               and ten minutes later
    Retrievability source              where the recall shown comes from

and after "Preset" the rest (the answer times of Small's two-head model:
"RWKV : Answer Time by Button", "RWKV : Expected Answer Time").

Stock Anki's card statistics have no room for rows of others, and its page is
compiled. So the rows are worked out here when the page asks Anki for a
card's statistics (`cardStats`, wrapped), travel to the page in a header of
that reply, and a script in the page (cardinfo.js) shows them where the fork
has them. One engine round trip per card shown; nothing is worked out while
no Card Info is open. Nothing is written.

This file works on the `anki` library alone, so that the tests can call it;
`install` is the part that needs Anki's window.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
import weakref
from collections import OrderedDict
from typing import Any, Callable, Mapping, Sequence

from . import history, settings
from .engine import AnswerTimes, EngineError, Prediction, _review

# The fork's labels (rwkv_scheduler.py, rwkv_answer_time.py; lib.ts).
RECALL = "RWKV computed R"
BUTTONS = "RWKV : Answer Button Probability"
CURVE_S90 = "RWKV Curve Next S90"
FSRS_S90 = "FSRS Next S90"
AFTER_REVIEW = "RWKV : R After Review"
AFTER_TEN_MINUTES = "RWKV : R After 10min"
SOURCE = "Retrievability source"
TIME_BY_BUTTON = "RWKV : Answer Time by Button"
EXPECTED_TIME = "RWKV : Expected Answer Time"
FSRS_RECALL = "FSRS computed R"  # Anki's "Retrievability", as the fork's page calls it
# The rows the fork's page moves to after "FSRS computed R", in this order (lib.ts, rwkvRowLabels)
MOVED = (RECALL, BUTTONS, CURVE_S90, FSRS_S90, AFTER_REVIEW, AFTER_TEN_MINUTES, SOURCE)

GRADES = ("Again", "Hard", "Good", "Easy")
RATING_FIELDS = ("again", "hard", "good", "easy")
AFTER_HORIZONS = ((AFTER_REVIEW, 0), (AFTER_TEN_MINUTES, 600))  # _RWKV_AFTER_REVIEW_HORIZONS
UNAVAILABLE = "Unavailable"
AFTER_UNAVAILABLE = " ".join(f"{grade}:{UNAVAILABLE}" for grade in GRADES)
FAST_ANSWER_SECONDS = 3.9  # the head's seventh time bin ends at 3,891 ms
CAPPED_ANSWER_SECONDS = 60.0  # its last bin holds every answer of 60 s or more

HEADER = "X-Rwkv-Fukibi-Card-Info"  # the rows, beside Anki's own reply to `cardStats`
HANDLER = "rwkvFukibiCardInfo"  # the page asks again here (a retry, a refresh)


# ---- the fork's formats ------------------------------------------------------------


def valid_probability(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0.0 <= value <= 1.0


def format_recall(value: float | None) -> str:
    """`_format_retrievability`."""
    if value is None:
        return UNAVAILABLE
    return f"{value * 100:.0f}%"


def buttons_with_recall(buttons: Sequence[float] | None, recall: float | None) -> tuple[float, ...] | None:
    """`_rwkv_button_probabilities_with_retrievability`: Again is what the
    recall leaves, the other three share the recall as the model shares it."""
    if buttons is None or not valid_probability(recall):
        return tuple(buttons) if buttons is not None else None
    assert recall is not None
    successful = buttons[1] + buttons[2] + buttons[3]
    if successful <= 0:
        return tuple(buttons)
    scale = recall / successful
    return (1.0 - recall, buttons[1] * scale, buttons[2] * scale, buttons[3] * scale)


def format_buttons(buttons: Sequence[float | None]) -> str:
    """`_format_button_probabilities`."""
    return " ".join(f"{grade}:{format_recall(p)}" for grade, p in zip(GRADES, buttons, strict=True))


def format_s90(value: float | None) -> str:
    """`_format_s90_days`."""
    if value is None or not math.isfinite(value) or value <= 0:
        return UNAVAILABLE
    amount = f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{amount}d"


def format_s90s(values: Sequence[float | None]) -> str:
    """`_format_next_s90_values`."""
    return " ".join(f"{grade}:{format_s90(value)}" for grade, value in zip(GRADES, values, strict=True))


def format_answer_seconds(seconds: float) -> str:
    """`format_answer_seconds` of rwkv_answer_time.py."""
    if seconds >= CAPPED_ANSWER_SECONDS - 1e-3:
        return f"{CAPPED_ANSWER_SECONDS:.0f}s+"
    if seconds < 10:
        return f"{seconds:.1f}s"
    return f"{seconds:.0f}s"


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def answer_time_rows(times: AnswerTimes | None) -> list[tuple[str, str]]:
    """`answer_time_prediction_from_native` and `answer_time_card_info_rows`:
    nothing for a prediction that is missing or out of bounds."""
    if times is None:
        return []
    seconds, fast, expected = tuple(times.seconds), tuple(times.fast), times.expected
    if len(seconds) != 4 or len(fast) != 4 or not all(_finite(v) for v in (*seconds, *fast)) or not _finite(expected):
        return []
    if not all(v > 0 for v in seconds) or float(expected) <= 0 or not all(0.0 <= v <= 1.0 + 1e-6 for v in fast):
        return []
    by_button = " ".join(f"{grade}:{format_answer_seconds(float(s))}" for grade, s in zip(GRADES, seconds, strict=True))
    fast_good = round(float(fast[2]) * 100)
    return [
        (TIME_BY_BUTTON, by_button),
        (EXPECTED_TIME, f"{format_answer_seconds(float(expected))} (Good under {FAST_ANSWER_SECONDS:g}s: {fast_good}%)"),
    ]


def after_rows(rows: Sequence[Sequence[float | None]] | None) -> list[tuple[str, str]]:
    """The two rows of recall after an answer (`rwkv_card_info_after_review_rows`):
    `rows`, for Again, Hard, Good, Easy, the recall at each horizon."""
    out = []
    for index, (label, _seconds) in enumerate(AFTER_HORIZONS):
        values = [row[index] if row is not None and index < len(row) else None for row in rows] if rows is not None else [None] * 4
        if len(values) != 4 or all(value is None for value in values):
            out.append((label, AFTER_UNAVAILABLE))
        else:
            out.append((label, " ".join(f"{grade}:{format_recall(value)}" for grade, value in zip(GRADES, values, strict=True))))
    return out


def _s90_of_memory(memory: Any) -> float | None:
    value = getattr(memory, "stability", None)
    if _finite(value) and value > 0:
        return float(value)
    return None


def fsrs_s90(state: Any) -> float | None:
    """The stability of the memory state an answer leads to, from Anki's
    scheduling states (`_s90_for_scheduling_state`)."""
    kind = state.WhichOneof("kind")
    if kind == "filtered":
        if state.filtered.WhichOneof("kind") != "rescheduling":
            return None
        normal = state.filtered.rescheduling.original_state
    elif kind == "normal":
        normal = state.normal
    else:
        return None
    which = normal.WhichOneof("kind")
    if which == "learning":
        return _s90_of_memory(normal.learning.memory_state) if normal.learning.HasField("memory_state") else None
    if which == "review":
        return _s90_of_memory(normal.review.memory_state) if normal.review.HasField("memory_state") else None
    if which == "relearning":
        first = _s90_of_memory(normal.relearning.learning.memory_state) if normal.relearning.learning.HasField("memory_state") else None
        return first or (_s90_of_memory(normal.relearning.review.memory_state) if normal.relearning.review.HasField("memory_state") else None)
    return None


# ---- which cards, and what the engine is told about them ------------------------------


def curve_enabled(conf: Mapping[str, Any] | None) -> bool:
    """RWKV-Curve for the preset, as the fork reads it (`_rwkv_review_config_enabled`)."""
    return conf is not None and settings.curve_enabled(dict(conf))


def rwkv_active(conf: Mapping[str, Any] | None, enabled_by_default: bool) -> bool:
    """Whether the fork's Card Info asks the model about a card of this
    preset (`_rwkv_review_config_active`): RWKV-Curve or RWKV-Instant, the
    latter read as the add-on reads it (settings.instant_enabled)."""
    if conf is None:
        return False
    stored = conf.get(settings.PRESET_KEY) or {}
    return curve_enabled(conf) or settings.instant_enabled(stored if isinstance(stored, dict) else {}, enabled_by_default)


def enforce_grade_order(conf: Mapping[str, Any] | None) -> bool:
    """"Enforce Again ≤ Hard ≤ Good ≤ Easy intervals": on unless set off."""
    return conf is None or settings.enforce_grade_order(dict(conf))


def state_kind(states: Any, card_type: int) -> str:
    """The state a card would be answered in, as the fork's query input has
    it (`_rwkv_review_state_for_scheduling_state`), by the engine's names."""
    try:
        current = states.current
        kind = current.WhichOneof("kind")
        if kind == "filtered":
            return "filtered"
        if kind == "normal":
            normal = current.normal.WhichOneof("kind")
            if normal in ("new", "learning", "review", "relearning"):
                return normal
    except Exception:
        pass
    return history.KINDS[card_type] if 0 <= card_type < 4 else "review"


def card_input(card: Any, conf: Mapping[str, Any] | None, kind: str) -> dict[str, Any]:
    """The card as the fork's Card Info asks about it (`rwkv_review_identity`,
    `rwkv_review_input`): its note, its home deck and that deck's preset, the
    state it would be answered in, the preset's grade order. Time since the
    last answer (or since the card was made, for a new card) is the engine's
    from its record of the card."""
    home = int(card.odid or card.did)
    out: dict[str, Any] = {"card": int(card.id), "note": int(card.nid), "deck": home, "state": kind, "enforce_grade_order": enforce_grade_order(conf)}
    if conf is not None and "id" in conf:
        out["preset"] = int(conf["id"])
    return out


# ---- the rows --------------------------------------------------------------------------


def _hello(engine: Any) -> dict[str, Any]:
    """What the engine is (curve, answer-time head), asked once per engine."""
    known = getattr(engine, "_card_info_hello", None)
    if known is None:
        known = engine.hello() or {}
        engine._card_info_hello = known
    return known


MAX_TEMPORARY = 100  # answers the engine is given for a moment, at most (it keeps 128 for undo)


def _not_taken_in(col: Any, session: Any) -> list[Any] | None:
    """Answers in the review log that the engine has not been given yet (the
    session gives them at the next pick), as the session will give them
    (session.py, `sync`); None if the engine holds an answer that was undone
    since (the next pick goes back to the saved state)."""
    last = int(session.last_id or 0)
    if last and not col.db.scalar("select 1 from revlog where id = ?", last):
        return None
    if not last:
        return []
    out = []
    seen: dict[int, Any] = {}
    for r in history.reviews(col, after=last):
        previous = seen.get(r.card, session.previous.get(r.card))
        fed, made_up = history.fed_type(r.log, r.id, previous, session.day0)
        if fed == 0:
            r = r._replace(kind=0 if previous is None or previous[2] != 0 else 1)
        else:
            r = r._replace(kind=fed + 1)
        seen[r.card] = (r.id, r.rating, fed, made_up and fed == 3)
        out.append(r)
    return out


def _asked(col: Any, session: Any, engine: Any, requests: list[dict[str, Any]], missing: list[Any]) -> list[Any] | None:
    """The requests, in one round trip. Answers the engine has not been
    given yet are given first and taken back after, in the same round trip
    (`answer`, `undo`): the replies are those of the review log as it is,
    and the engine is left as the session knows it. None if they could not
    be given."""
    if not missing:
        return engine.ask_together(requests)
    presets = session.presets
    if any(r.deck not in presets for r in missing):
        presets = history.deck_presets(col)
    given = {"op": "answer", "reviews": [_review(r, presets) for r in missing], "undo": True}
    taken_back = {"op": "undo", "ids": [r.id for r in missing]}
    replies = engine.ask_together([given, *requests, taken_back])
    if isinstance(replies[0], EngineError):
        return None  # nothing was added (and the undo was refused)
    if isinstance(replies[-1], EngineError):
        # the engine holds answers the session will give it again: it cannot go on
        session.fail(replies[-1])
        raise replies[-1]
    return replies[1:-1]


def _give_answer_history(col: Any, session: Any) -> bool:
    """Card, rating and time of every review the engine holds, for a state
    read from a file that had no answer times (engine/README.md,
    `answer_history`). False if they cannot be told."""
    known = {rid: (cid, ease, ms) for rid, cid, ease, ms in col.db.all("select id, cid, ease, time from revlog where id <= ?", int(session.last_id or 0))}
    with session._busy:
        ids = list(session.ids)
        missing = [rid for rid in ids if rid not in known]
        if missing:
            for rid, cid, ease, ms in col.db.all("select id, cid, ease, time from revlog where id >= ?", min(missing)):
                known[rid] = (cid, ease, ms)
        try:
            rows = [known[rid] for rid in ids]
        except KeyError:
            return False
        session.engine.set_answer_history(rows)
    return True


def rows(
    col: Any,
    session: Any,
    card_id: int,
    *,
    fallback: str,
    enabled_by_default: bool = False,
    reviewer_card_id: int | None = None,
    starting: bool = False,
    now_ms: int | None = None,
) -> tuple[list[tuple[str, str]], bool]:
    """The fork's rows for a card (`rwkv_card_info_rows`), and whether the
    page should ask again shortly (the fork's `rwkv_retry_pending`: the
    model is starting, or has not yet taken in the card's latest answer).

    `fallback`: "FSRS" or "SM2", as Anki's own statistics show the card.
    `reviewer_card_id`: the card the reviewer shows, which the fork's
    reviewer has predicted even where its preset uses neither RWKV-Instant
    nor RWKV-Curve. `starting`: the model is being started."""
    card = col.get_card(card_id)
    conf = col.decks.config_dict_for_deck_id(card.odid or card.did)
    active = rwkv_active(conf, enabled_by_default)
    ready = session is not None and session.ready and session.engine is not None
    now = int(time.time() * 1000) if now_ms is None else now_ms

    if not active:
        # Only the reviewer's own card, which the fork's reviewer predicted
        # when it was shown (recall only: `predict_review_retrievability`).
        if not ready or reviewer_card_id != card_id:
            return [], False
        try:
            states = col._backend.get_scheduling_states(card_id)
            with session._busy:
                engine = session.engine
                if engine is None or not session.ready:
                    return [], False
                recall = engine.query([card_input(card, conf, state_kind(states, card.type))], now).get(card_id)
        except EngineError:
            return [], False
        if not valid_probability(recall):
            return [], False
        return [(RECALL, format_recall(recall)), (SOURCE, f"{fallback} (RWKV disabled)")], False

    def unavailable(source: str, retry: bool) -> tuple[list[tuple[str, str]], bool]:
        return [(RECALL, UNAVAILABLE), (SOURCE, source), *after_rows(None)], retry

    if not ready:
        if session is None and not starting:
            return unavailable(f"{fallback} (RWKV backend unavailable)", False)
        return unavailable(f"{fallback} (RWKV unavailable)", True)
    try:
        # Nothing is taken in by the session meanwhile (and the engine is
        # not replaced): what the engine holds is the session's.
        with session._busy:
            engine = session.engine
            if engine is None or not session.ready:
                return unavailable(f"{fallback} (RWKV unavailable)", True)
            missing = _not_taken_in(col, session)
            if missing is None or len(missing) > MAX_TEMPORARY:
                return unavailable(f"{fallback} (RWKV unavailable)", True)
            hello = _hello(engine)
            states = col._backend.get_scheduling_states(card_id)
            asked = card_input(card, conf, state_kind(states, card.type))
            with_times = bool(hello.get("answer_times"))
            requests: list[dict[str, Any]] = [
                {"op": "predict", "cards": [asked], "t": now, "enforce_grade_order": asked["enforce_grade_order"]},
                {"op": "after", "cards": [asked], "t": now, "offsets": [seconds for _label, seconds in AFTER_HORIZONS]},
            ]
            if with_times:
                requests.append({"op": "answer_times", "cards": [asked], "t": now})
            replies = _asked(col, session, engine, requests, missing)
            if replies is None:
                return unavailable(f"{fallback} (RWKV unavailable)", True)
            if with_times and isinstance(replies[2], EngineError) and "answer_history" in str(replies[2]):
                # a state read from a file without answer times: they are given, and asked for again
                if _give_answer_history(col, session):
                    again = _asked(col, session, engine, requests[2:], missing)
                    if again is not None:
                        replies[2] = again[0]
    except EngineError:
        return unavailable(f"{fallback} (RWKV unavailable)", False)

    predicted = _prediction(replies[0])
    recall = predicted.p_recall if predicted is not None and valid_probability(predicted.p_recall) else None
    out: list[tuple[str, str]] = [(RECALL, format_recall(recall))]
    if predicted is not None and recall is not None:
        buttons = buttons_with_recall(predicted.buttons, recall)
        if buttons is not None and len(buttons) == 4:
            out.append((BUTTONS, format_buttons(buttons)))
    out.append((SOURCE, "RWKV" if recall is not None else f"{fallback} (RWKV unavailable)"))
    if recall is not None and with_times:
        out += answer_time_rows(_times(replies[2]))
    if curve_enabled(conf) and hello.get("curve"):
        curve = tuple(predicted.s90s) if predicted is not None and len(predicted.s90s) == 4 else (None,) * 4
        fsrs = tuple(fsrs_s90(getattr(states, field)) for field in RATING_FIELDS)
        out += [(CURVE_S90, format_s90s(curve)), (FSRS_S90, format_s90s(fsrs))]
    after = replies[1]
    out += after_rows(None if isinstance(after, EngineError) or not after.get("p_recall") else after["p_recall"][0])
    return out, False


def _prediction(reply: Any) -> Prediction | None:
    if isinstance(reply, EngineError) or not reply.get("cards") or reply["buttons"][0] is None:
        return None
    return Prediction(reply["p_recall"][0], reply["curve_recall"][0], tuple(reply["buttons"][0]), reply["interval"][0], reply["s90"][0], tuple(reply["intervals"][0] or ()), tuple(reply["s90s"][0] or ()))


def _times(reply: Any) -> AnswerTimes | None:
    if isinstance(reply, EngineError) or not reply.get("cards") or reply["seconds"][0] is None:
        return None
    return AnswerTimes(tuple(reply["seconds"][0]), tuple(reply["fast"][0]), reply["expected"][0], tuple(reply["buttons"][0]))


def fallback_source(stats: Any) -> str:
    """`_card_stats_fallback_retrievability_source`."""
    return "FSRS" if stats.HasField("memory_state") else "SM2"


# ---- in Anki ---------------------------------------------------------------------------


class _Kept:
    """What was last worked out for each card, for the page's script (a card
    it has no rows for yet, as on its first look) and for the fallback when
    the page asks again."""

    def __init__(self, size: int = 64):
        self.size = size
        self._lock = threading.Lock()
        self._items: OrderedDict[int, tuple[float, str, dict[str, Any]]] = OrderedDict()

    def put(self, card_id: int, fallback: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._items[card_id] = (time.time(), fallback, payload)
            self._items.move_to_end(card_id)
            while len(self._items) > self.size:
                self._items.popitem(last=False)

    def get(self, card_id: int) -> tuple[float, str, dict[str, Any]] | None:
        with self._lock:
            return self._items.get(card_id)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


kept = _Kept()
timings: list[float] = []  # seconds each set of rows took, the last few (for the status window and the tests)


def payload(col: Any, session: Any, card_id: int, fallback: str, **context: Any) -> dict[str, Any]:
    started = time.time()
    now_ms = context.pop("now_ms", None)
    now = int(started * 1000) if now_ms is None else int(now_ms)
    found, retry = rows(col, session, card_id, fallback=fallback, now_ms=now, **context)
    out = {"card": str(card_id), "rows": [list(row) for row in found], "retry": retry, "t": now}
    kept.put(card_id, fallback, out)
    timings.append(time.time() - started)
    del timings[:-50]
    return out


def install(get_session: Callable[[], Any], starting: Callable[[], bool], enabled_by_default: Callable[[], bool]) -> None:
    """Wraps the page's `cardStats` call, adds the page's own call, and puts
    the script into every Card Info page (the Browser's, the reviewer's
    current and previous card)."""
    from urllib.parse import quote

    import aqt.mediasrv as mediasrv
    import flask
    from anki import stats_pb2
    from aqt import gui_hooks, mw
    from aqt.utils import tr
    from aqt.webview import AnkiWebViewKind

    if HANDLER in mediasrv.post_handlers or "cardStats" not in mediasrv.post_handlers:
        return
    original = mediasrv.post_handlers["cardStats"]

    def context(for_card_id: int | None = None) -> dict[str, Any]:
        reviewer_card = None
        now_ms = None
        try:
            if mw.state == "review" and mw.reviewer.card is not None:
                reviewer_card = int(mw.reviewer.card.id)
                if for_card_id is None or for_card_id == reviewer_card:
                    ts = getattr(mw.reviewer.card, "timer_started", None)
                    if isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts) and ts > 0:
                        now_ms = int(ts * 1000)
        except Exception:
            pass
        out: dict[str, Any] = {"enabled_by_default": enabled_by_default(), "reviewer_card_id": reviewer_card, "starting": starting()}
        if now_ms is not None and for_card_id is not None and for_card_id == reviewer_card:
            out["now_ms"] = now_ms
        return out

    def card_stats() -> Any:
        raw = original()
        try:
            stats = stats_pb2.CardStatsResponse.FromString(raw)
            cid = int(stats.card_id)
            found = payload(mw.col, get_session(), cid, fallback_source(stats), **context(cid))
        except Exception:
            return raw  # Anki's own page, as it is
        reply = flask.make_response(raw)
        reply.headers[HEADER] = quote(json.dumps(found))
        return reply

    def asked_again() -> bytes:
        wanted = json.loads(flask.request.data or b"{}")
        default_fallback: str | None = None
        out = []
        for card in wanted.get("cards", []):
            card_id = int(card)
            known = kept.get(card_id)
            if known is not None and wanted.get("fresh") and time.time() - known[0] < 5:
                out.append(known[2])  # (the page's first look: the rows of the reply it just had)
                continue
            if known is not None:
                fallback = known[1]
            else:
                if default_fallback is None:
                    default_fallback = "FSRS" if mw.col.all_config().get("fsrs", False) else "SM2"
                fallback = default_fallback
            try:
                out.append(payload(mw.col, get_session(), card_id, fallback, **context(card_id)))
            except Exception:
                out.append({"card": str(card_id), "rows": [], "retry": False})
        return json.dumps(out).encode("utf8")

    mediasrv.post_handlers["cardStats"] = card_stats
    mediasrv.post_handlers[HANDLER] = asked_again

    with open(os.path.join(os.path.dirname(__file__), "cardinfo.js"), encoding="utf-8") as file:
        script = file.read()

    def did_inject(webview: Any) -> None:
        try:
            if getattr(webview, "kind", None) != AnkiWebViewKind.BROWSER_CARD_INFO and not webview.url().path().startswith("/card-info"):
                return
            texts = {
                "retrievability": tr.card_stats_fsrs_retrievability(),
                "preset": tr.card_stats_preset(),
                "cardId": tr.card_stats_card_id(),
                "fsrsRecall": FSRS_RECALL,
                "moved": list(MOVED),
                "header": HEADER,
                "handler": HANDLER,
            }
            webview.eval(script + f"\nrwkvFukibiCardInfo.start({json.dumps(texts)});")
            if not any(ref() is webview for ref in _pages):
                _pages.append(weakref.ref(webview))
        except Exception:
            pass

    gui_hooks.webview_did_inject_style_into_page.append(did_inject)
    gui_hooks.profile_will_close.append(lambda *_: kept.clear())


_pages: list[Any] = []  # the Card Info pages the script was put into (weak references)


def refresh_open_pages() -> None:
    """The model became ready, or decks, presets or settings changed: open
    Card Info pages ask for their rows again (the fork: `CardInfoManager`
    after `rwkv_state_did_prepare` and such changes)."""
    alive = []
    for ref in _pages:
        webview = ref()
        try:
            if webview is None or getattr(webview, "page", lambda: None)() is None:
                continue
            webview.eval("window.rwkvFukibiCardInfo && window.rwkvFukibiCardInfo.refresh();")
            alive.append(ref)
        except Exception:
            pass  # closed with its window
    _pages[:] = alive
