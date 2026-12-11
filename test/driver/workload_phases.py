"""The driver's steps for the fork's comparison of RWKV with FSRS (WP10: O9,
I14), while RWKV-Curve is on (reschedule_phases.py turns it on): RWKV →
Advanced → "Compare" → "Compare RWKV with FSRS", the window as the fork's,
a comparison run as a person runs one, both answer models with the
agreement table, "Clear Last Simulation", a long one cancelled while the
main window goes on, and "Save Changes to Preset" into the page's own
fields. Nothing is saved; the window is closed without saving."""

import time

from aqt import mw

OPEN = r"""
const advanced = $("rwkv-advanced");
advanced.open = true;
await wait(200);
const button = $("rwkv-compare");
const seen = {
    button: text(button), heading: text($("rwkv-compare-heading")),
    inAdvanced: advanced.contains(button), last: advanced.lastElementChild === button.parentElement,
    afterInstant: !!$("rwkv-refresh-interval") && ($("rwkv-refresh-interval").compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
    buttonClass: button.className,
};
button.click();
await wait(1200);
const modal = $("rwkv-workload-modal");
const box = modal.querySelector(".comparison-controls");
seen.shown = shown(modal);
seen.title = text(modal.querySelector(".modal-title"));
seen.dialogClass = modal.querySelector(".modal-dialog").className;
// (the page's rows are laid out with `display: contents`, which has no box of its own)
seen.rows = Array.from(box.children).filter((node) => getComputedStyle(node).display !== "none").map((node) => node.tagName === "DETAILS" ? text(node.querySelector("summary")) : node.querySelector(".setting-title") ? text(node.querySelector(".setting-title")) : node.tagName === "LABEL" ? text(node.querySelector("span")) : node.classList.contains("rwkv-workload-buttons") ? "buttons" : node.tagName === "P" ? "p" : node.className || node.tagName);
seen.values = ["rwkv-workload-days", "rwkv-workload-new-limit", "rwkv-workload-review-limit", "rwkv-workload-sample", "rwkv-workload-step", "rwkv-workload-runs"].map((id) => $(id).value);
seen.selects = ["rwkv-workload-learner", "rwkv-workload-scorer", "rwkv-workload-scenario"].map((id) => Array.from($(id).options).map((o) => o.textContent));
seen.advanced = Array.from(modal.querySelectorAll(".comparison-controls details .setting-title")).map((t) => t.textContent.replace(/\s+/g, " ").trim());  // (closed: no innerText)
seen.buttons = Array.from(modal.querySelectorAll(".rwkv-workload-buttons > button")).filter(shown).map(text);
seen.radios = Array.from(modal.querySelectorAll(".radio-group label")).map(text);
seen.checked = Array.from(modal.querySelectorAll(".radio-group input")).findIndex((i) => i.checked);
seen.warning = shown($("rwkv-workload-unavailable"));
seen.simulateEnabled = !$("rwkv-workload-simulate").disabled;
seen.noData = (modal.querySelector("svg .no-data") || {}).textContent || null;
seen.assumptions = text($("rwkv-workload-assumptions"));
window.rwkvDriver = seen;
"""

RUN = r"""
const modal = $("rwkv-workload-modal");
const alerts = [];
window.alert = (message) => alerts.push(String(message));
type("rwkv-workload-days", 10);
type("rwkv-workload-sample", 20);
type("rwkv-workload-step", 70);
const runs = window.rwkvReviewWorkload.runs;
$("rwkv-workload-simulate").click();
const progress = new Set();
let processing = false;
const started = Date.now();
while (window.rwkvReviewWorkload.runs === runs && Date.now() - started < 120000 && !alerts.length) {
    if (shown($("rwkv-workload-progress"))) progress.add(text($("rwkv-workload-progress").querySelector("div")));
    processing = processing || shown($("rwkv-workload-processing"));
    await wait(100);
}
await wait(300);
const svg = modal.querySelector("svg.rwkv-workload-chart");
const seen = {
    seconds: (Date.now() - started) / 1000, alerts, runs: window.rwkvReviewWorkload.runs, progress: [...progress], processing,
    processingAfter: shown($("rwkv-workload-processing")),
    notes: Array.from(modal.querySelectorAll(".comparison-controls > div > .text-muted")).map(text),
    savings: Array.from(modal.querySelectorAll("#rwkv-workload-savings td")).map(text),
    noMatch: text(modal.querySelector("#rwkv-workload-savings p")),
    lines: Array.from(svg.querySelectorAll("g.lines path")).map((p) => p.getAttribute("stroke")),
    legend: Array.from(svg.querySelectorAll("g.legend text")).map((t) => t.textContent),
    xTicks: Array.from(svg.querySelectorAll(".x-ticks .tick text")).map((t) => t.textContent),
    yTicks: svg.querySelectorAll(".y-ticks .tick").length,
    hover: svg.querySelectorAll("g.hover-columns rect").length,
    matched: shown(modal.querySelector(".rwkv-workload-graph > p.text-muted.rwkv-workload-note")),
    shown: window.rwkvReviewWorkload.shown,
};
// the memorized view: the dashed line of no reviews
modal.querySelectorAll(".radio-group input")[3].click();
await wait(200);
seen.baseline = !!svg.querySelector("line.baseline");
// a column's tooltip, as the mouse shows it
const rect = svg.querySelector("g.hover-columns rect");
rect.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
await wait(100);
seen.tooltip = text(document.querySelector(".rwkv-workload-tooltip"));
modal.querySelectorAll(".radio-group input")[0].click();
await wait(200);
window.rwkvDriver = seen;
"""

BOTH = r"""
const modal = $("rwkv-workload-modal");
const alerts = [];
window.alert = (message) => alerts.push(String(message));
$("rwkv-workload-both").click();
await wait(100);
const graphLabel = text($("rwkv-workload-learner").parentElement.querySelector("span"));
const runs = window.rwkvReviewWorkload.runs;
$("rwkv-workload-simulate").click();
const started = Date.now();
while (window.rwkvReviewWorkload.runs === runs && Date.now() - started < 120000 && !alerts.length) {
    await wait(100);
}
await wait(300);
const agreement = modal.querySelector("#rwkv-workload-agreement section.agreement");
const seen = {
    seconds: (Date.now() - started) / 1000, alerts, graphLabel, runs: window.rwkvReviewWorkload.runs,
    agreementTitle: agreement ? text(agreement.querySelector("h5")) : null,
    agreementHead: agreement ? Array.from(agreement.querySelectorAll("thead th")).map(text) : [],
    agreementRows: agreement ? Array.from(agreement.querySelectorAll("tbody th")).map(text) : [],
    agreementCell: agreement ? text(agreement.querySelector("tbody td")) : null,
    minimumShown: shown($("rwkv-workload-agreement-minimum")),
    answerNote: shown(modal.querySelector(".rwkv-workload-graph > p.text-muted")),
    notes: Array.from(modal.querySelectorAll(".comparison-controls > div > .text-muted")).map(text),
    legend: Array.from(modal.querySelectorAll("svg g.legend text")).map((t) => t.textContent),
};
$("rwkv-workload-clear").click();
await wait(300);
seen.cleared = {
    runs: window.rwkvReviewWorkload.runs, agreement: !!modal.querySelector("#rwkv-workload-agreement section.agreement"),
    notes: Array.from(modal.querySelectorAll(".comparison-controls > div > .text-muted")).length,
    legend: Array.from(modal.querySelectorAll("svg g.legend text")).map((t) => t.textContent),
};
$("rwkv-workload-both").click();
await wait(100);
window.rwkvDriver = seen;
"""

LONG = r"""
const alerts = [];
window.alert = (message) => alerts.push(String(message));
type("rwkv-workload-days", 365);
type("rwkv-workload-sample", 0);
type("rwkv-workload-step", 1);
const runs = window.rwkvReviewWorkload.runs;
$("rwkv-workload-simulate").click();
const started = Date.now();
while (!shown($("rwkv-workload-progress")) && Date.now() - started < 60000) {
    await wait(100);
}
const progressShown = shown($("rwkv-workload-progress"));
const progressText = text($("rwkv-workload-progress").querySelector("div"));
const cancel = text($("rwkv-workload-cancel"));
await wait(1500);  // the main window, meanwhile: see the driver's ticks
const pressed = Date.now();
$("rwkv-workload-cancel").click();
while (shown($("rwkv-workload-processing")) && Date.now() - pressed < 30000) {
    await wait(100);
}
window.rwkvDriver = { progressShown, progressText, cancel, stoppedIn: (Date.now() - pressed) / 1000, alerts, runs: window.rwkvReviewWorkload.runs, before: runs, processing: shown($("rwkv-workload-processing")) };
"""

SAVE = r"""
const words = window.rwkvReviewWorkloadWords;
const pageField = (title) => { const t = Array.from(document.querySelectorAll(".deck-options-page .setting-title")).find((n) => !n.closest(".modal") && !n.closest("#rwkv-section") && n.textContent.trim() === title); return t ? t.closest(".item").querySelector(".spin-box input") : null; };
const pageSelect = (title) => { const t = Array.from(document.querySelectorAll(".deck-options-page .setting-title")).find((n) => !n.closest(".modal") && !n.closest("#rwkv-section") && n.textContent.trim() === title); return t ? text(t.closest(".item").querySelector(".select-container .label")) : null; };
const view = window.rwkvReviewWorkload.view;
const before = { newPerDay: pageField(words.newLimit).value, reviewsPerDay: pageField(words.reviewLimit).value };
const orderBefore = pageSelect(words.reviewSortOrder);
const leechBefore = pageSelect(window.rwkvReviewLeech);
const orderShown = view.reviewOrder;
const suspendShown = view.suspendLeeches;
// another order and leech action in the simulator
view.reviewOrder = words.reviewOrders.map((o) => o[0]).find((v) => v !== orderShown);
view.suspendLeeches = !suspendShown;
window.rwkvReviewWorkload.draw();
window.confirm = () => true;
type("rwkv-workload-days", 365);
type("rwkv-workload-new-limit", 7);
const reviews = view.reviewLimit;
$("rwkv-workload-save").click();
await wait(1500);
const after = { newPerDay: pageField(words.newLimit).value, reviewsPerDay: pageField(words.reviewLimit).value };
const orderAfter = pageSelect(words.reviewSortOrder);
const leechAfter = pageSelect(window.rwkvReviewLeech);
const saved = window.rwkvReviewWorkload.saved;
view.reviewOrder = orderShown;
view.suspendLeeches = suspendShown;
// back as they were
type("rwkv-workload-new-limit", Number(before.newPerDay));
view.reviewLimit = Number(before.reviewsPerDay);
window.rwkvReviewWorkload.draw();
$("rwkv-workload-save").click();
await wait(1500);
const restored = { newPerDay: pageField(words.newLimit).value, reviewsPerDay: pageField(words.reviewLimit).value };
$("rwkv-workload-modal").querySelector(".btn-close").click();
await wait(400);
window.rwkvDriver = { before, after, restored, saved, reviews, closed: !shown($("rwkv-workload-modal")), order: [orderBefore, orderAfter, pageSelect(words.reviewSortOrder)], leech: [leechBefore, leechAfter, pageSelect(window.rwkvReviewLeech)] };
"""


def step(d, phase):
    """One step; False if `phase` is not one of these."""
    s = d.state
    if phase == "workload_open":
        s["w_untouched"] = d.untouched()
        s["w_session"] = (d.addon()._session.model, d.addon()._session.instant_model)
        d.open_options(d.DECK)
        d.go("workload_options")
    elif phase == "workload_options":
        if d.options_ready():
            d.in_page(OPEN, lambda seen: (s.update(w_open=seen), d.go("workload_run")), tries=100)
            d.go("workload_wait")
    elif phase == "workload_wait":
        pass
    elif phase == "workload_run":
        d.in_page(RUN, lambda seen: (s.update(w_run=seen), d.go("workload_both")), tries=900)
        d.go("workload_wait")
    elif phase == "workload_both":
        d.in_page(BOTH, lambda seen: (s.update(w_both=seen), d.go("workload_long")), tries=900)
        d.go("workload_wait")
    elif phase == "workload_long":
        s["w_ticks"] = []
        d.in_page(LONG, lambda seen: (s.update(w_long=seen), d.go("workload_save")), tries=600)
        d.go("workload_long_wait")
    elif phase == "workload_long_wait":
        s["w_ticks"].append(time.time())  # the main window's timer goes on while it runs
    elif phase == "workload_save":
        import json

        from aqt.utils import tr

        from rwkv_review import deckoptions

        d.state["options"].web.eval("window.rwkvReviewWorkloadWords = %s; window.rwkvReviewLeech = %s;" % (json.dumps(deckoptions._workload_texts(bool(mw.col.get_config("fsrs", False)))), json.dumps(tr.scheduling_leech_action())))
        d.in_page(SAVE, lambda seen: (s.update(w_save=seen), d.go("workload_close")), tries=100)
        d.go("workload_wait")
    elif phase == "workload_close":
        from rwkv_review import deckoptions, scheduler_api

        ticks = s["w_ticks"]
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        job = scheduler_api.workload_jobs.job
        s["w_state_files"] = [name for name in __import__("os").listdir(d.addon()._session.state_dir) if name.startswith("workload-") and name.endswith(".state")]
        d.event(
            "workload",
            opened=s["w_open"],
            ran=s["w_run"],
            both=s["w_both"],
            long=s["w_long"],
            save=s["w_save"],
            ticks=len(ticks),
            longest_gap=round(max(gaps), 2) if gaps else None,
            runs=deckoptions.state.workload_runs,
            seconds=[round(x, 2) for x in deckoptions.state.workload_seconds],
            last_error=job.error if job else None,
            engine_left=job.engine is not None if job else None,
            state_files=s["w_state_files"],
            errors=list(deckoptions.state.errors),
        )
        d.state["options"].require_close()
        d.go("workload_closed")
    elif phase == "workload_closed":
        if d.options_closed() and time.time() - s["since"] > 1.0:
            session = d.addon()._session
            d.log["events"]["workload"].update(untouched=d.untouched() == s["w_untouched"], session=session is not None and session.ready and (session.model, session.instant_model) == s["w_session"])
            d.go("reschedule_restore")
    else:
        return False
    return True
