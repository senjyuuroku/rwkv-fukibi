"""The driver's steps for statistics and the calls for other add-ons (WP9):
the stored predictions beside the collection after the answers given in the
reviewer, `aqt.rwkv_scheduler`, and Statistics → Card Retrievability with the
fork's two series, read from the page."""

import time

from aqt import mw

LOOK = r"""(() => {
    const api = window.rwkvFukibiStats;
    const copy = document.querySelector(".rwkv-fukibi-retrievability");
    const texts = api && api.state.texts;
    const headings = Array.from(document.querySelectorAll("h1")).filter((h) => texts && h.textContent.trim() === texts.title);
    const original = api && api.state.original;
    const legend = copy ? Array.from(copy.querySelectorAll(".rwkv-fukibi-legend > span")).map((s) => ({ text: s.textContent, colour: getComputedStyle(s.querySelector(".swatch")).backgroundColor })) : [];
    const bars = copy ? Array.from(copy.querySelectorAll("g.bars rect")).map((r) => ({ series: r.dataset.series, from: +r.dataset.from, count: +r.dataset.count, fill: r.getAttribute("fill"), opacity: r.getAttribute("fill-opacity"), width: +r.getAttribute("width") })) : [];
    const rows = copy ? Array.from(copy.querySelectorAll("table tr")).map((tr) => Array.from(tr.querySelectorAll("td")).map((td) => td.textContent)) : [];
    const radios = copy ? copy.querySelectorAll("input[type=radio]").length : 0;
    const xTicks = copy ? Array.from(copy.querySelectorAll(".x-ticks .tick text")).map((t) => t.textContent) : [];
    const zones = copy ? copy.querySelectorAll("g.hover-columns rect.graph-element-clickable").length : 0;
    return {
        script: !!api, copy: !!copy, headings: headings.length, originalHidden: !!original && original.style.display === "none",
        copyVisible: !!copy && copy.offsetHeight > 0, legend, bars, rows, radios, xTicks, zones,
        rwkv: api && api.state.rwkv, fsrs: api && api.state.fsrs, search: api && api.state.search, drawn: api ? api.state.drawn : 0,
        copyAfterOriginal: !!copy && !!original && original.nextSibling === copy,
    };
})()"""


def _store_rows(d):
    from rwkv_review import retrievability_cache as cache

    store = d.addon()._store
    today_start = (mw.col.sched.day_cutoff - 86_400) * 1000
    answered = set(mw.col.db.list("select id from revlog where id >= ? and ease between 1 and 4", today_start))
    rwkv = {rid: (source, role) for rid, source, role in store.all(f"select revlog_id, source, sample_role from {cache.RWKV_TABLE}")}
    fsrs = {rid: (source, role) for rid, source, role in store.all(f"select revlog_id, source, sample_role from {cache.FSRS_TABLE}")}
    with_state = set(mw.col.db.list("select id from cards where json_extract(data, '$.s') is not null"))
    return {
        "path": store.path,
        "answered_today": len(answered),
        "rwkv_review": sum(1 for rid in answered if rwkv.get(rid) == (cache.RWKV_REVIEW, cache.POST_OPTIMIZATION)),
        "fsrs_review": sum(1 for rid in answered if fsrs.get(rid) == (cache.FSRS_REVIEW, cache.POST_OPTIMIZATION)),
        "with_state_cards": len(with_state),
        "recorded": dict(d.addon()._recorder.recorded),
        "errors": list(store.write_errors),
        # (a select through Anki's connection: the file is attached there)
        "seen_by_anki": mw.col.db.scalar(f"select count() from {cache.SCHEMA}.{cache.RWKV_TABLE}"),
        "rows": len(rwkv),
        "size": store.size(),
    }


def step(d, phase):
    """One step; False if `phase` is not one of these."""
    s = d.state
    if phase == "stats_start":
        import aqt

        from rwkv_review import scheduler_api

        session = d.addon()._session
        module = getattr(aqt, "rwkv_scheduler", None)
        d.event(
            "stats_api",
            registered=module is scheduler_api,
            names=sorted(name for name in ("rwkv_calibration_data_available", "ensure_rwkv_calibration_data", "recompute_rwkv_calibration_data", "rwkv_memorised_history_identity", "start_rwkv_memorised_history", "project_rwkv_recall") if callable(getattr(module, name, None))),
            collection_methods=sorted(name for name in ("card_memory_metrics", "card_details", "fsrs_preset_for_card", "fsrs_current_retrievability", "fsrs_next_interval", "fsrs_interval_at_retrievability_batch") if hasattr(mw.col, name)),
            backend_call=callable(getattr(mw.col._backend, "compute_fsrs_review_retrievability_calibration", None)),
            recorder=session is not None and session.recorder is not None,
            **_store_rows(d),
        )
        mw.col.decks.select(mw.col.decks.id_for_name(d.DECK))
        s["stats"] = aqt.dialogs.open("NewDeckStats", mw)
        s["stats_opened"] = time.time()
        d.go("stats_page")
    elif phase == "stats_page":
        dialog = s["stats"]
        if time.time() - d.state["since"] > 2.0:
            dialog.form.web.evalWithCallback(LOOK, lambda value: (s.__setitem__("stats_seen", value), d.go("stats_seen") if value and value.get("copy") and value.get("bars") else None))
    elif phase == "stats_seen":
        seen = s["stats_seen"]
        dialog = s["stats"]
        # a range: the 50% button
        dialog.form.web.eval('(() => { const r = document.querySelectorAll(".rwkv-fukibi-retrievability input[type=radio]"); if (r.length) { r[0].checked = true; r[0].dispatchEvent(new Event("change")); } })()')
        s["stats_first"] = seen
        d.go("stats_range")
    elif phase == "stats_range":
        if time.time() - d.state["since"] > 0.6:
            dialog = s["stats"]

            def got(value):
                d.event("stats_graph", first=s["stats_first"], ranged=value, seconds=round(time.time() - s["stats_opened"], 2))
                dialog.reject()
                mw.activateWindow()
                d.go("no_state")

            dialog.form.web.evalWithCallback(LOOK, got)
            d.go("stats_wait")
    elif phase == "stats_wait":
        pass
    else:
        return False
    return True
