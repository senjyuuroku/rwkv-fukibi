"""Statistics → Card Retrievability with the fork's two series (I6).

The fork's graph (ts/routes/graphs/RetrievabilityGraph.svelte, retrievability.ts;
rslib/src/stats/graphs/retrievability.rs) draws, for the cards of the search,
FSRS's recall now and RWKV's recall now as two histograms over each other, with
a legend ("FSRS", "RWKV"), the average and the estimated total knowledge of
each, and bars that open a Browser search by `prop:rwkv:r` (Shift: `prop:r`).

Stock Anki's page has one series and is compiled. Here:

- FSRS's series is Anki's own (the reply to the page's `graphs` request, which
  searches.py already handles): the same numbers the fork's backend makes.
- RWKV's is worked out by the add-on, for the cards of the search as the fork
  scores them for its statistics (searches.py `score`: review cards, suspended
  ones too, and cards in learning steps, of presets with RWKV-Instant or
  RWKV-Curve), and recorded as the fork's backend records it (`percent_to_bin`,
  averages, a note's cards counted together).
- A script in the page (stats_graph.js) puts, in place of Anki's graph, a copy
  of it (its title, subtitle, range buttons, axes and table, so that it looks
  as Anki draws it) with the two series drawn as the fork draws them. Where
  RWKV has no value for any card, Anki's own graph stays as it is: the fork's
  then looks the same.
"""

from __future__ import annotations

import json
import math
import os
import time
from typing import Any, Callable
from urllib.parse import quote

HEADER = "X-Rwkv-Fukibi-Retrievability"
HANDLER = "rwkvFukibiRetrievability"
SENTINEL = 31_415_926


def percent_to_bin(x: float, size: int = 1) -> int:
    """rslib/src/stats/graphs/eases.rs, in single precision as there."""
    from .fsrs_tools import f32

    x = f32(x)
    if x == 100.0:
        return 100 - size
    return int(math.floor(x / size) * size)


def series(recall_by_card: dict[int, float | None], note_of: dict[int, int]) -> dict[str, Any] | None:
    """`RetrievabilitySeries`: a histogram by whole percent, the average (in
    percent), the sum over cards and the sum over notes (each note's mean).
    None if no card has a value."""
    from .fsrs_tools import f32

    bins: dict[int, int] = {}
    total = 0.0
    scored = 0
    notes: dict[int, list[float]] = {}
    for card, r in recall_by_card.items():
        entry = notes.setdefault(note_of.get(card, card), [0.0, 0])
        entry[1] += 1
        if r is None:
            continue
        key = percent_to_bin(f32(r) * 100.0)
        bins[key] = bins.get(key, 0) + 1
        total = f32(total + r)
        scored += 1
        entry[0] = f32(entry[0] + r)
    if not scored:
        return None
    by_note = 0.0
    for summed, count in notes.values():
        by_note = f32(by_note + f32(summed / count))
    return {"retrievability": {str(k): v for k, v in sorted(bins.items())}, "average": f32(total * 100.0 / scored), "sumByCard": total, "sumByNote": by_note}


def anki_series(reply: bytes) -> dict[str, Any] | None:
    """FSRS's series from Anki's own reply (`GraphsResponse.retrievability`)."""
    from anki import stats_pb2

    found = stats_pb2.GraphsResponse.FromString(reply).retrievability
    if not found.retrievability:
        return None
    return {"retrievability": {str(k): v for k, v in sorted(found.retrievability.items())}, "average": found.average, "sumByCard": found.sum_by_card, "sumByNote": found.sum_by_note}


def rwkv_recall(col: Any, session: Any, search: str) -> tuple[dict[int, float | None], dict[int, int]] | None:
    """The cards of the search and RWKV's recall of each (None where it has
    none), and each card's note. None when the model does not run."""
    from . import searches

    if session is None or not session.ready:
        return None
    found = list(col.find_cards(search))
    wanted = set(found)
    need = searches._Need(frozenset({searches.INSTANT}), searches.includes_new(search))
    scores = searches.score(col, session, lambda: wanted, need).scores[searches.INSTANT]
    notes: dict[int, int] = {}
    for index in range(0, len(found), 20_000):
        part = ",".join(str(int(c)) for c in found[index : index + 20_000])
        notes.update(dict(col.db.all(f"select id, nid from cards where id in ({part})")))
    return {cid: scores.get(cid) for cid in found}, notes


def texts(col: Any) -> dict[str, Any]:
    """The page's own words for the graph (Anki's translations)."""
    tr = col.tr

    def two(make: Callable[[int], str]) -> list[str]:
        out = []
        for count in (1, SENTINEL):
            text = make(count)
            for written in (f"{SENTINEL:,}", str(SENTINEL), f"{SENTINEL:,}".replace(",", " "), f"{SENTINEL:,}".replace(",", ".")):
                text = text.replace(written, "§N")
            out.append(text.replace("1", "§N", 1) if count == 1 and "§N" not in text else text)
        return out

    return {
        "title": tr.statistics_card_retrievability_title(),
        "average": tr.statistics_average_retrievability(),
        "knowledge": tr.statistics_estimated_total_knowledge(),
        "cards": two(lambda n: tr.statistics_cards(cards=n)),
        "notes": two(lambda n: tr.statistics_notes(notes=n)),
        "tooltip": [text.replace("§P§", "§P") for text in two(lambda n: tr.statistics_retrievability_tooltip(cards=n, percent="§P§"))],
        "header": HEADER,
        "handler": HANDLER,
    }


class _State:
    timings: list[float] = []  # seconds RWKV's series took, the last few
    last: dict[str, Any] | None = None  # the last reply, for the tests
    graphs: dict[str, Any] | None = None  # the search and FSRS's series of the page's last `graphs` request


state = _State()


def payload(col: Any, session: Any, search: str, starting: bool = False) -> dict[str, Any]:
    started = time.time()
    found = rwkv_recall(col, session, search)
    if found is None:
        out = {"rwkv": None, "retry": bool(starting)}
    else:
        recall, notes = found
        out = {"rwkv": series(recall, notes), "retry": False}
    state.timings.append(time.time() - started)
    del state.timings[:-50]
    state.last = out
    return out


def _preserve_ndjson_post_response(mediasrv: Any) -> None:
    """Keep explicit `application/x-ndjson` Content-Type on `post_handlers` replies.

    Stock Anki's `_extract_collection_post_request` unconditionally overwrites
    `Content-Type` to `application/binary`, which breaks standalone Search Stats
    Extended's streamed `prediction-pages-v1` responses (`application/x-ndjson`).
    """
    if getattr(mediasrv, "_rwkv_fukibi_ndjson_wrapped", False):
        return
    original = getattr(mediasrv, "_extract_collection_post_request", None)
    if not callable(original):
        return
    import asyncio
    import inspect
    import traceback
    from http import HTTPStatus

    import aqt
    import flask

    def extract(path: str) -> Any:
        if not getattr(aqt.mw, "col", None):
            return original(path)
        handler = mediasrv.post_handlers.get(path)
        if handler is None:
            return original(path)

        def wrapped() -> Any:
            try:
                data = asyncio.run(handler()) if inspect.iscoroutinefunction(handler) else handler()
                if data:
                    explicit_ct = (
                        data.headers.get("Content-Type")
                        if isinstance(data, flask.Response) and data.mimetype == "application/x-ndjson"
                        else None
                    )
                    response = flask.make_response(data)
                    response.headers["Content-Type"] = explicit_ct or "application/binary"
                else:
                    response = mediasrv._text_response(HTTPStatus.NO_CONTENT, "")
            except Exception as exc:
                print(traceback.format_exc())
                response = mediasrv._text_response(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
            return response

        return wrapped

    mediasrv._extract_collection_post_request = extract
    mediasrv._rwkv_fukibi_ndjson_wrapped = True


def install(mw: Any, get_session: Callable[[], Any], starting: Callable[[], bool]) -> None:
    """The header on the reply to the page's `graphs` request (through
    searches.py's handler of it), the page's own request for RWKV's series,
    and the script in the statistics page."""
    import aqt.mediasrv as mediasrv
    import flask
    from aqt import gui_hooks
    from aqt.webview import AnkiWebViewKind

    from . import searches

    _preserve_ndjson_post_response(mediasrv)
    if HANDLER in mediasrv.post_handlers:
        return

    def graphs_reply(request: bytes, reply: bytes) -> Any:
        from anki import stats_pb2

        try:
            asked = stats_pb2.GraphsRequest.FromString(request)
            told = {"search": asked.search, "fsrs": anki_series(reply)}
        except Exception:
            return reply
        state.graphs = told
        out = flask.make_response(reply)
        out.headers[HEADER] = quote(json.dumps(told))
        return out

    searches.state.graphs_reply = graphs_reply

    def asked() -> bytes:
        wanted = json.loads(flask.request.data or b"{}")
        try:
            if wanted.get("last"):
                # the page asked before the script was in it: its last request's search
                if state.graphs is None:
                    return json.dumps({"rwkv": None, "retry": True}).encode("utf8")
                wanted = state.graphs
            out = payload(mw.col, get_session(), str(wanted.get("search", "")), starting())
            out["search"], out["fsrs"] = wanted.get("search", ""), wanted.get("fsrs") if "fsrs" in wanted else None
            return json.dumps(out).encode("utf8")
        except Exception as err:
            return json.dumps({"rwkv": None, "retry": False, "error": str(err)}).encode("utf8")

    mediasrv.post_handlers[HANDLER] = asked

    with open(os.path.join(os.path.dirname(__file__), "stats_graph.js"), encoding="utf-8") as file:
        script = file.read()

    def did_inject(webview: Any) -> None:
        try:
            if getattr(webview, "kind", None) != AnkiWebViewKind.DECK_STATS and not webview.url().path().startswith("/graphs"):
                return
            webview.eval(script + f"\nrwkvFukibiStats.start({json.dumps(texts(mw.col))});")
        except Exception:
            pass

    gui_hooks.webview_did_inject_style_into_page.append(did_inject)
