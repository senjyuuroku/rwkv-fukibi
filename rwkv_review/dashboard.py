"""RWKV top-bar indicator and dashboard window (`qt/aqt/rwkv_dashboard.py`).

Adds the `RWKV` button next to `Sync` in Anki's top toolbar with a live status
dot (green ready / gold loading / red error / subtle gray disabled), resilient
against toolbar redraws and other add-ons via a `MutationObserver`. Clicking
`RWKV` opens a non-modal singleton dialog (matching Anki's Statistics window)
showing 30-day Daily Recall, Calibration, UM+, State files, Rebuild / Prepare
Calibration actions, and privacy-safe Export Diagnostics.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

import aqt
from aqt import gui_hooks
from aqt.operations import QueryOp
from aqt.qt import QDialog, Qt, QVBoxLayout, qconnect
from aqt.utils import disable_help_button, restoreGeom, saveGeom
from aqt.webview import AnkiWebView

from . import diagnostics, metrics, models, retrievability_cache, status

HERE = os.path.dirname(os.path.abspath(__file__))

TOOLBAR_CSS = """
#rwkv::after {
    display: inline-block;
    content: "";
    width: 0.6em;
    height: 0.6em;
    margin-inline-start: 0.4em;
    vertical-align: 0.05em;
    border-radius: 50%;
    background: var(--rwkv-status, var(--fg-subtle));
}
#rwkv[data-state="ready"]   { --rwkv-status: #32c475; }
#rwkv[data-state="loading"] { --rwkv-status: #efc226; }
#rwkv[data-state="error"]   { --rwkv-status: #ef554e; }
"""

TOOLBAR_JS = """
(function () {
    let rwkvStatus = null;
    let applying = false;
    function applyRwkvStatus() {
        if (!rwkvStatus) return;
        const item = document.getElementById("rwkv");
        if (!item) return;
        const [st, msg] = rwkvStatus;
        const aria = "RWKV \u00b7 " + msg;
        if (item.dataset.state === st && item.title === msg && item.getAttribute("aria-label") === aria) {
            return;
        }
        applying = true;
        try {
            item.dataset.state = st;
            item.title = msg;
            item.setAttribute("aria-label", aria);
        } finally {
            applying = false;
        }
    }
    window.updateRwkvStatus = function (state, message) {
        rwkvStatus = [String(state || ""), String(message || "")];
        applyRwkvStatus();
    };
    if (!window._rwkvToolbarObserved && typeof MutationObserver !== "undefined") {
        window._rwkvToolbarObserved = true;
        const obs = new MutationObserver(() => {
            if (!applying) applyRwkvStatus();
        });
        obs.observe(document.documentElement || document, {
            subtree: true,
            childList: true,
            attributes: true,
            attributeFilter: ["id", "data-state", "title", "aria-label"],
        });
    }
})();
"""

DASHBOARD_CSS = """
:root {
    --rwkv-blue: #176ac4;
    --rwkv-gold: #a96300;
    --rwkv-positive: #07805b;
    --rwkv-negative: #bf3744;
    --pad: clamp(12px, 3.5vw, 26px);
}
body.nightMode, body.night-mode, .nightMode, .night-mode {
    --rwkv-blue: #73b5ff;
    --rwkv-gold: #ffbe63;
    --rwkv-positive: #57d8ad;
    --rwkv-negative: #ff8782;
}
* { box-sizing: border-box; }
html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    color: var(--fg, #1f2328);
    background: var(--canvas, #ffffff);
}
#app {
    display: flex;
    flex-direction: column;
    min-height: 100vh;
}
.dash-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 0.9rem var(--pad);
    border-bottom: 1px solid var(--border-subtle, #e2e5e9);
}
.status-pill {
    font-size: 0.95rem;
    font-weight: 600;
}
.status-pill.ready { color: var(--rwkv-positive); }
.status-pill.error { color: var(--rwkv-negative); }
.status-pill.loading { color: var(--rwkv-gold); }
.status-pill.disabled { color: var(--fg-subtle, #666); }
.model-badge {
    color: var(--fg-subtle, #666);
    font-size: 0.85rem;
    white-space: nowrap;
}
.dash-tabs {
    display: flex;
    gap: 4px;
    padding: 0 var(--pad);
    border-bottom: 1px solid var(--border-subtle, #e2e5e9);
}
.tab-btn {
    background: none;
    border: 0;
    border-bottom: 2px solid transparent;
    padding: 0.65rem 0.75rem;
    color: var(--fg-subtle, #666);
    font: inherit;
    font-size: 0.9rem;
    font-weight: 500;
    cursor: pointer;
}
.tab-btn:hover { color: var(--fg, #1f2328); }
.tab-btn.active {
    color: var(--rwkv-blue);
    border-bottom-color: currentColor;
}
.dash-main {
    flex: 1 1 auto;
    padding: 1.1rem var(--pad);
    overflow-y: auto;
}
.dash-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 0.75rem var(--pad);
    border-top: 1px solid var(--border-subtle, #e2e5e9);
    background: var(--canvas-inset, rgba(127,127,127,0.06));
    font-size: 0.82rem;
}
.subtle { color: var(--fg-subtle, #666); }
.blue { color: var(--rwkv-blue); }
.gold { color: var(--rwkv-gold); }
.pos { color: var(--rwkv-positive); }
.neg { color: var(--rwkv-negative); }
.err-text { color: var(--rwkv-negative); }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.84rem; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.btn {
    background: var(--canvas-elevated, var(--canvas, #fff));
    color: var(--fg, #1f2328);
    border: 1px solid var(--border, #c8cdd4);
    border-radius: 6px;
    padding: 0.4rem 0.85rem;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
}
.btn:hover { filter: brightness(0.96); }
.btn.primary {
    background: var(--rwkv-blue);
    border-color: var(--rwkv-blue);
    color: #fff;
}
.action-banner {
    display: flex;
    justify-content: center;
    padding: 0.75rem 0;
}
.progress-banner {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin-bottom: 1rem;
    font-size: 0.85rem;
    color: var(--fg-subtle, #666);
}
.prog-bar { width: 100%; height: 8px; accent-color: var(--rwkv-blue); }
.notice {
    text-align: center;
    color: var(--fg-subtle, #666);
    padding: 2.2rem 1rem;
    margin: 0;
}
.inline-note {
    font-size: 0.82rem;
    color: var(--fg-subtle, #666);
    margin: 0.35rem 0 0.5rem;
}
.controls-bar, .metric-head, .filter-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 0.65rem;
    font-size: 0.85rem;
}
.filter-bar { margin-top: 0.65rem; margin-bottom: 0; padding-top: 0.65rem; border-top: 1px solid var(--border-subtle, #e2e5e9); }
.radio-group { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.opt { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; }
.opt input { accent-color: var(--rwkv-blue); }
.win-input {
    width: 5.2rem;
    padding: 0.15rem 0.35rem;
    background: var(--canvas-inset, rgba(127,127,127,0.08));
    color: var(--fg, #1f2328);
    border: 1px solid var(--border, #c8cdd4);
    border-radius: 4px;
    font: inherit;
    font-variant-numeric: tabular-nums;
}
.stepper-bar {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 0.4rem 0;
    border-top: 1px solid var(--border-subtle, #e2e5e9);
    border-bottom: 1px solid var(--border-subtle, #e2e5e9);
    font-size: 0.85rem;
    margin-bottom: 0.65rem;
}
.step-btn {
    background: transparent;
    border: 1px solid var(--border, #c8cdd4);
    border-radius: 4px;
    color: var(--fg, #1f2328);
    width: 24px;
    height: 24px;
    line-height: 1;
    cursor: pointer;
}
.step-btn:disabled { opacity: 0.35; cursor: default; }
.step-label { margin-inline-start: 4px; font-variant-numeric: tabular-nums; }
.kpi-strip {
    display: flex;
    gap: 24px;
    flex-wrap: wrap;
    margin-bottom: 0.5rem;
}
.kpi { display: flex; flex-direction: column; gap: 2px; }
.kpi-lbl { font-size: 0.78rem; color: var(--fg-subtle, #666); display: inline-flex; align-items: center; gap: 6px; }
.kpi-val { font-size: 1.35rem; font-variant-numeric: tabular-nums; }
.legend {
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    font-size: 0.83rem;
    margin-bottom: 0.55rem;
    font-variant-numeric: tabular-nums;
}
.legend > span { display: inline-flex; align-items: center; gap: 6px; }
.swatch {
    display: inline-block;
    width: 14px;
    height: 3px;
    border-radius: 2px;
    background: currentColor;
}
.swatch.blue { background: var(--rwkv-blue); }
.swatch.gold { background: var(--rwkv-gold); }
.swatch.dashed { background: repeating-linear-gradient(90deg, var(--rwkv-gold) 0 5px, transparent 5px 8px); }
.swatch.diag { background: repeating-linear-gradient(90deg, var(--fg-subtle, #666) 0 4px, transparent 4px 7px); }
.swatch.vol { height: 10px; width: 8px; background: var(--fg-subtle, #666); opacity: 0.4; }
.rwkv-chart { display: block; user-select: none; touch-action: none; color: var(--fg-subtle, #666); }
.rwkv-chart .grid { stroke: var(--border-subtle, #e2e5e9); stroke-width: 1; }
.rwkv-chart .zero { stroke: currentColor; stroke-width: 1; opacity: 0.55; }
.rwkv-chart .diag { stroke: currentColor; stroke-width: 1.2; stroke-dasharray: 5 5; opacity: 0.65; }
.rwkv-chart .cursor { stroke: currentColor; stroke-width: 1; stroke-dasharray: 3 3; opacity: 0.55; }
.rwkv-chart .tick { fill: currentColor; font-size: 10.5px; font-variant-numeric: tabular-nums; }
.rwkv-chart .series { stroke-width: 2.3; stroke-linejoin: round; stroke-linecap: round; }
.rwkv-chart .series.blue { stroke: var(--rwkv-blue); }
.rwkv-chart .series.gold { stroke: var(--rwkv-gold); }
.rwkv-chart .series.dashed { stroke-dasharray: 6 5; }
.rwkv-chart .dot-blue { fill: var(--rwkv-blue); }
.rwkv-chart .dot-gold { fill: var(--rwkv-gold); }
.rwkv-chart .bar-pos { fill: var(--rwkv-positive); }
.rwkv-chart .bar-neg { fill: var(--rwkv-negative); }
.rwkv-chart .bar-vol { fill: currentColor; }
.files-table { width: 100%; border-collapse: collapse; font-size: 0.87rem; }
.files-table th, .files-table td {
    padding: 0.5rem 0.6rem;
    border-bottom: 1px solid var(--border-subtle, #e2e5e9);
    text-align: left;
}
.files-table th.num, .files-table td.num { text-align: right; }
.report-view { display: flex; flex-direction: column; }
.report-box {
    flex: 1 1 auto;
    width: 100%;
    min-height: 360px;
    resize: none;
    padding: 0.75rem;
    border: 1px solid var(--border, #c8cdd4);
    border-radius: 6px;
    background: var(--canvas-inset, rgba(127,127,127,0.06));
    color: var(--fg, #1f2328);
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 0.8rem;
}
"""

_SCRIPT_CACHE: str | None = None


def _script() -> str:
    global _SCRIPT_CACHE
    if _SCRIPT_CACHE is None:
        with open(os.path.join(HERE, "dashboard.js"), encoding="utf8") as fh:
            _SCRIPT_CACHE = fh.read()
    return _SCRIPT_CACHE


def _model_label(model: str, instant_model: str | None) -> tuple[str, str]:
    """Formats `(model_id_string, friendly_label)` matching upstream dashboard."""
    parts = [m for m in (model, instant_model) if m]
    combined = " + ".join(parts)
    names = {models.BIG: "Big", models.SMALL: "Small", models.TINY: "Tiny"}
    label = combined
    for key, pair in models.SIZE_MODELS.items():
        if model in pair:
            label = names[key]
            if model == pair.instant and instant_model is None:
                label += " Instant"
            break
    return combined, label


class RwkvDashboard:
    """Owns the top-toolbar `RWKV` button/dot and opens the singleton dialog."""

    def __init__(
        self,
        mw: Any,
        monitor: Any,
        *,
        addon: str,
        get_session: Callable[[], Any],
        get_store: Callable[[], Any],
        get_config: Callable[[], dict[str, Any]],
        get_model_now: Callable[[Any], tuple[str, str]],
        build_cache: Callable[[], None],
        get_runtime: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.mw = mw
        self.monitor = monitor
        self.addon = addon
        self.get_session = get_session
        self.get_store = get_store
        self.get_config = get_config
        self.get_model_now = get_model_now
        self.build_cache = build_cache
        self.get_runtime = get_runtime

        aqt.dialogs._dialogs.setdefault(
            RwkvDashboardDialog.DIALOG_KEY, [RwkvDashboardDialog, None]
        )
        self.monitor.subscribe(self._state_changed)
        gui_hooks.top_toolbar_did_init_links.append(self._init_toolbar_links)
        gui_hooks.webview_will_set_content.append(self._inject_toolbar_assets)
        if hasattr(gui_hooks, "top_toolbar_did_redraw"):
            gui_hooks.top_toolbar_did_redraw.append(self._toolbar_redrawn)
        toolbar_web = getattr(mw, "toolbarWeb", None)
        if toolbar_web is not None:
            qconnect(toolbar_web.loadFinished, self._toolbar_loaded)

    @property
    def dialog(self) -> RwkvDashboardDialog | None:
        return aqt.dialogs.getInstance(RwkvDashboardDialog.DIALOG_KEY)

    def _init_toolbar_links(self, links: list[str], toolbar: Any) -> None:
        links.append(toolbar.create_link("rwkv", "RWKV", self.open, id="rwkv"))

    def _inject_toolbar_assets(self, web_content: Any, context: Any) -> None:
        from aqt.toolbar import TopToolbar

        if isinstance(context, TopToolbar):
            web_content.head += f"<style>{TOOLBAR_CSS}</style><script>{TOOLBAR_JS}</script>"

    def _toolbar_redrawn(self, *_args: Any) -> None:
        self.update_toolbar()

    def _toolbar_loaded(self, ok: bool) -> None:
        if ok:
            self.update_toolbar()

    def progress(self, label: str, value: int | None = None, maximum: int | None = None) -> None:
        if dlg := self.dialog:
            dlg.send("progress", {"label": label, "value": value, "maximum": maximum})

    def _state_changed(self, _state: str, _message: str) -> None:
        self.update_toolbar()
        if dlg := self.dialog:
            dlg.refresh()

    def update_toolbar(self) -> None:
        if not self.monitor.current:
            return
        toolbar_web = getattr(self.mw, "toolbarWeb", None)
        if toolbar_web is None:
            return
        st, msg = self.monitor.current
        toolbar_web.eval(f"if (window.updateRwkvStatus) updateRwkvStatus({json.dumps(st)}, {json.dumps(msg)});")

    def open(self) -> None:
        if not self.mw.col:
            return
        self.monitor.refresh_config()
        if not self.monitor.folder:
            return
        aqt.dialogs.open(RwkvDashboardDialog.DIALOG_KEY, self, self.monitor.folder)


class RwkvDashboardDialog(QDialog):
    DIALOG_KEY = "RwkvDashboard"
    silentlyClose = True

    def __init__(self, owner: RwkvDashboard, folder: Path) -> None:
        super().__init__(owner.mw, Qt.WindowType.Window)
        self.owner = owner
        self.monitor = owner.monitor
        self.mw = owner.mw
        if hasattr(self.mw, "garbage_collect_on_dialog_finish"):
            self.mw.garbage_collect_on_dialog_finish(self)
        self.col = self.mw.col
        self.folder = Path(folder)
        self.metrics: metrics.ReviewMetrics | None = None
        self.review_window = 0
        self.request = 0
        self.ready = False
        self.preparing = False
        self.failure: str | None = None
        self.report = ""
        self.setWindowTitle("RWKV")
        disable_help_button(self)
        restoreGeom(self, self.DIALOG_KEY, default_size=(740, 670))
        self.web = AnkiWebView(self)
        self.web.set_bridge_command(self._command, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.web)
        qconnect(self.finished, self._finished)
        self.web.stdHtml(
            '<div id="app"></div>',
            head=f"<style>{DASHBOARD_CSS}</style>",
            js=[],
            context=self,
        )
        self.web.eval(_script())
        self.show()
        self.activateWindow()

    def _finished(self, _result: int) -> None:
        self.ready = False
        saveGeom(self, self.DIALOG_KEY)
        aqt.dialogs.markClosed(self.DIALOG_KEY)
        self.web.cleanup()
        self.metrics = None

    def send(self, key: str, value: Any) -> None:
        if self.ready and self.mw.col is self.col:
            detail = json.dumps({key: value}, allow_nan=False)
            self.web.eval(
                f'window.dispatchEvent(new CustomEvent("rwkv-dashboard", {{detail:{detail}}}))'
            )

    def _snapshot(self) -> dict[str, Any]:
        st, msg = self.monitor.current or ("loading", status.MSG_LOADING)
        session = self.owner.get_session()
        profile = self.mw.pm.profile if getattr(self.mw, "pm", None) is not None else None
        config = self.owner.get_config()
        if session is not None:
            m_id, label = _model_label(session.model, session.instant_model)
            precision = str(session.config.get("precision") or models.precision_for_profile(profile, config))
        else:
            kind, precision, beside = models.for_session(self.col, profile, config)
            m_id, label = _model_label(kind, beside)
        cache_file = retrievability_cache.cache_path(self.col.path) if self.col is not None else None
        return {
            "state": st,
            "message": msg,
            "model": m_id,
            "modelLabel": label,
            "precision": precision,
            "files": status.state_files(self.folder, cache_path=cache_file),
        }

    def _report(self) -> str:
        profile = self.mw.pm.profile if getattr(self.mw, "pm", None) is not None else None
        text = diagnostics.collect(
            col=self.col,
            profile=profile,
            session=self.owner.get_session(),
            config=self.owner.get_config(),
            state_dir=str(self.folder),
            runtime=self.owner.get_runtime() if self.owner.get_runtime is not None else None,
        )
        if self.failure:
            text += f"\ndashboard_metrics_error={self.failure}\n"
        return text

    def _command(self, command: str) -> None:
        if self.owner.dialog is not self or self.mw.col is not self.col:
            return
        if command == "rwkv:ready":
            self.ready = True
            self.refresh()
        elif command == "rwkv:diagnostics":
            self.report = self._report()
            self.send("report", self.report)
        elif command == "rwkv:copy" and self.report:
            cb = self.mw.app.clipboard()
            if cb is not None:
                cb.setText(self.report)
                self.send("copied", True)
        elif command.startswith("rwkv:window:"):
            raw = command.removeprefix("rwkv:window:")
            if raw.isdecimal() and len(raw) <= 10:
                self.review_window = int(raw)
                self._send_days()
        elif command in ("rwkv:build", "rwkv:prepare"):
            self.monitor.refresh()
            if self.preparing or not self.monitor.current:
                return
            st = self.monitor.current[0]
            if command == "rwkv:build" and st == "error":
                self.owner.build_cache()
                self.monitor.refresh()
            elif command == "rwkv:prepare" and st == "ready":
                self.refresh(prepare=True)

    def _send_days(self) -> None:
        if self.metrics is not None:
            self.send("daily", self.metrics.daily(self.review_window))

    def refresh(self, *, prepare: bool = False) -> None:
        if not self.ready:
            return
        self.monitor.refresh()
        snapshot = self._snapshot()
        self.send("status", snapshot)
        if self.preparing:
            return
        self.request += 1
        request = self.request
        self.metrics = None
        self.failure = None
        if snapshot["state"] != "ready":
            self.send("phase", "unavailable")
            return
        self.preparing = prepare
        self.send("phase", "preparing" if prepare else "reading")
        state_dir = str(self.folder)
        store = self.owner.get_store()
        model, precision = self.owner.get_model_now(self.col)

        def report_progress(text: str) -> None:
            import re

            m = re.search(r"(\d[\d,]*)\s+of\s+(\d[\d,]*)", text)
            val = tot = None
            if m:
                try:
                    c, t = int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
                    if t > 0:
                        val, tot = min(c, t), t
                except ValueError:
                    pass
            self.mw.taskman.run_on_main(lambda: self.send("progress", {"label": text, "value": val, "maximum": tot}))

        def load(col: Any) -> metrics.ReviewMetrics | None:
            if col is not self.col or not self.ready:
                return None
            if prepare:
                if store is None:
                    raise RuntimeError("calibration cache store unavailable")
                retrievability_cache.prepare(
                    col,
                    store,
                    state_dir,
                    model,
                    precision,
                    state_dir,
                    with_fsrs=True,
                    progress=report_progress,
                    cancelled=lambda: not self.ready or request != self.request,
                )
                report_progress("Reading cached predictions\u2026")
            from . import history

            day0 = history.day0(col)
            if not retrievability_cache.epoch_current(state_dir, model, precision, day0):
                return None
            return metrics.read_metrics(
                col, cancelled=lambda: not self.ready or request != self.request
            )

        def done(loaded: metrics.ReviewMetrics | None) -> None:
            if not self.ready or self.mw.col is not self.col or request != self.request:
                return
            self.monitor.refresh()
            if request != self.request:
                return
            self.preparing = False
            if not self.monitor.current or self.monitor.current[0] != "ready":
                self.send("phase", "unavailable")
                return
            self.metrics = loaded
            self.send("status", self._snapshot())
            if loaded is not None:
                self._send_days()
                self.send("comparison", loaded.comparison())
                self.send("phase", "loaded")
            else:
                self.send("phase", "empty")

        def failed(err: Exception) -> None:
            if not self.ready or self.mw.col is not self.col or request != self.request:
                return
            self.preparing = False
            self.failure = type(err).__name__
            self.send("phase", "failed")

        QueryOp(parent=self, op=load, success=done).failure(failed).run_in_background()
