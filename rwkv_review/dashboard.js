/* RWKV toolbar dashboard UI (vanilla JS port of JSchoreels/anki ts/routes/rwkv-dashboard). */
(function () {
    "use strict";

    const SVG_NS = "http://www.w3.org/2000/svg";
    const UM_MIN_REVIEWS = 200;

    const state = {
        status: null,
        phase: "reading",
        progress: null,
        daily: [],
        comparison: { rwkv: [], fsrs: [], um: [] },
        tab: "daily",
        mode: "day", // "day" | "window"
        windowSize: 1000,
        gapOnly: false,
        hideSmallUm: true,
        selected: { daily: -1, calibration: -1, um: -1 },
        report: "",
        copied: false,
        chartWidth: 680,
    };

    const pctFmt = new Intl.NumberFormat(undefined, {
        style: "percent",
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
    });
    const intFmt = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
    const ppFmt = new Intl.NumberFormat(undefined, {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
    });
    const signedPpFmt = new Intl.NumberFormat(undefined, {
        signDisplay: "exceptZero",
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
    });
    const dateFmt = new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
    });
    const timeFmt = new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
    });

    function fmtDate(iso) {
        if (!iso) return "";
        const parts = iso.split("-").map(Number);
        if (parts.length !== 3) return iso;
        return dateFmt.format(new Date(parts[0], parts[1] - 1, parts[2]));
    }

    function fmtBytes(n) {
        if (n == null) return "Unavailable";
        const units = ["B", "KiB", "MiB", "GiB"];
        let v = n;
        let i = 0;
        while (v >= 1024 && i < units.length - 1) {
            v /= 1024;
            i++;
        }
        return i === 0 ? `${intFmt.format(v)} B` : `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
    }

    function send(cmd) {
        if (typeof globalThis.pycmd === "function") {
            globalThis.pycmd(cmd);
        }
    }

    function h(tag, attrs, ...children) {
        const node = document.createElement(tag);
        if (attrs) {
            for (const [k, v] of Object.entries(attrs)) {
                if (v == null || v === false) continue;
                if (k === "class") node.className = v;
                else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
                else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
                else if (k in node && k !== "list" && k !== "role" && !k.startsWith("aria-") && !k.startsWith("data-")) node[k] = v;
                else node.setAttribute(k, v === true ? "" : String(v));
            }
        }
        for (const ch of children.flat()) {
            if (ch == null || ch === false) continue;
            node.append(typeof ch === "string" || typeof ch === "number" ? String(ch) : ch);
        }
        return node;
    }

    function svgEl(tag, attrs, ...children) {
        const node = document.createElementNS(SVG_NS, tag);
        if (attrs) {
            for (const [k, v] of Object.entries(attrs)) {
                if (v == null) continue;
                node.setAttribute(k, String(v));
            }
        }
        for (const ch of children.flat()) {
            if (ch == null) continue;
            node.append(typeof ch === "string" || typeof ch === "number" ? String(ch) : ch);
        }
        return node;
    }

    // ---- Metric transforms (matching ts/routes/rwkv-dashboard/metrics.ts) ----

    function binRmse(bins, pick) {
        let num = 0;
        let den = 0;
        for (const b of bins) {
            if (!b || !b.count) continue;
            const err = pick(b);
            num += err * err * b.count;
            den += b.count;
        }
        return den > 0 ? Math.sqrt(num / den) : null;
    }

    function totalCount(bins) {
        let n = 0;
        for (const b of bins) if (b && b.count) n += b.count;
        return n;
    }

    function signedDomain(vals) {
        let maxAbs = 1;
        for (const v of vals) {
            if (v != null && Number.isFinite(v)) {
                maxAbs = Math.max(maxAbs, Math.abs(v));
            }
        }
        const power = Math.pow(10, Math.floor(Math.log10(maxAbs)));
        const extent = Math.ceil(maxAbs / power) * power;
        return [-extent, extent];
    }

    function dailyYDomain(points) {
        let lo = Infinity;
        let hi = -Infinity;
        for (const p of points) {
            if (p.actual != null) {
                lo = Math.min(lo, p.actual);
                hi = Math.max(hi, p.actual);
            }
            if (p.predicted != null) {
                lo = Math.min(lo, p.predicted);
                hi = Math.max(hi, p.predicted);
            }
        }
        if (!Number.isFinite(lo)) return [0, 100];
        const min = Math.max(0, Math.floor((lo - 2) / 5) * 5);
        const max = Math.min(100, Math.ceil((hi + 2) / 5) * 5);
        return max > min ? [min, max] : [Math.max(0, min - 5), Math.min(100, max + 5)];
    }

    function buildDailyPoints() {
        return (state.daily || []).map((d) => {
            const actual = d.count > 0 ? (d.remembered / d.count) * 100 : null;
            const predicted = d.forecast != null ? d.forecast * 100 : null;
            const gap = actual != null && predicted != null ? actual - predicted : null;
            return { ...d, actual, predicted, gap };
        });
    }

    function buildCalibrationPoints() {
        const rwkv = state.comparison.rwkv || [];
        const fsrs = state.comparison.fsrs || [];
        const len = Math.max(rwkv.length, fsrs.length);
        const pts = [];
        for (let i = 0; i < len; i++) {
            const r = rwkv[i] || null;
            const f = fsrs[i] || null;
            if (!r && !f) continue;
            pts.push({
                index: i,
                rx: r ? r.first * 100 : null,
                ry: r ? r.second * 100 : null,
                rc: r ? r.count : 0,
                fx: f ? f.first * 100 : null,
                fy: f ? f.second * 100 : null,
                fc: f ? f.count : 0,
                sortX: r ? r.first * 100 : f.first * 100,
            });
        }
        pts.sort((a, b) => a.sortX - b.sortX);
        return pts;
    }

    function buildUmPoints() {
        const all = (state.comparison.um || []).map((b) => ({
            x: (b.first - b.second) * 100,
            rwkvErr: b.first * 100,
            fsrsErr: b.second * 100,
            count: b.count,
        }));
        all.sort((a, b) => a.x - b.x);
        let hidden = 0;
        const shown = [];
        for (const p of all) {
            if (state.hideSmallUm && p.count < UM_MIN_REVIEWS) {
                hidden += p.count;
            } else {
                shown.push(p);
            }
        }
        return { shown, hidden, total: all.length };
    }

    function makeScale(d0, d1, r0, r1) {
        const span = d1 - d0 || 1;
        return (v) => r0 + ((v - d0) / span) * (r1 - r0);
    }

    function pathSegments(points, xOf, yOf, breakOnGap) {
        const segs = [];
        let cur = [];
        let prevX = null;
        for (const p of points) {
            const xv = xOf(p);
            const yv = yOf(p);
            if (xv == null || yv == null) {
                if (cur.length) {
                    segs.push(cur);
                    cur = [];
                }
                prevX = null;
                continue;
            }
            if (breakOnGap && prevX != null && xv - prevX > 1) {
                if (cur.length) segs.push(cur);
                cur = [];
            }
            cur.push([xv, yv]);
            prevX = xv;
        }
        if (cur.length) segs.push(cur);
        return segs;
    }

    function drawSeries(svg, segs, sx, sy, cls, dotCls) {
        for (const seg of segs) {
            if (seg.length === 1) {
                svg.append(svgEl("circle", { cx: sx(seg[0][0]), cy: sy(seg[0][1]), r: 3.2, class: dotCls }));
            } else {
                const d = seg.map(([x, y], i) => `${i === 0 ? "M" : "L"}${sx(x).toFixed(1)},${sy(y).toFixed(1)}`).join(" ");
                svg.append(svgEl("path", { d, fill: "none", class: `series ${cls}` }));
            }
        }
    }

    // ---- SVG Charts ----

    function renderDailyChart(points, selIdx, onSelect) {
        const W = Math.max(360, state.chartWidth);
        const H = 274;
        const padL = 44;
        const padR = 14;
        const plotW = W - padL - padR;

        const xs = points.map((p) => p.day);
        const minX = Math.min(...xs) - 0.5;
        const maxX = Math.max(...xs) + 0.5;
        const sx = makeScale(minX, maxX, padL, W - padR);

        const gapVals = points.map((p) => p.gap);
        const [gMin, gMax] = signedDomain(gapVals);

        const svg = svgEl("svg", {
            class: "rwkv-chart",
            viewBox: `0 0 ${W} ${H}`,
            width: "100%",
            height: H,
            role: "img",
            "aria-label": "Daily recall chart",
        });

        const gapTop = state.gapOnly ? 14 : 181;
        const gapBot = 242;
        const syGap = makeScale(gMin, gMax, gapBot, gapTop);
        const zeroY = syGap(0);

        if (!state.gapOnly) {
            const [yMin, yMax] = dailyYDomain(points);
            const syTop = makeScale(yMin, yMax, 147, 14);
            const ticks = [yMin, (yMin + yMax) / 2, yMax];
            for (const t of ticks) {
                const y = syTop(t);
                svg.append(svgEl("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: "grid" }));
                svg.append(svgEl("text", { x: padL - 6, y: y + 3.5, "text-anchor": "end", class: "tick" }, `${Math.round(t)}%`));
            }
            const actualSegs = pathSegments(points, (p) => p.day, (p) => p.actual, true);
            const predSegs = pathSegments(points, (p) => p.day, (p) => p.predicted, true);
            drawSeries(svg, predSegs, sx, syTop, "gold dashed", "dot-gold");
            drawSeries(svg, actualSegs, sx, syTop, "blue", "dot-blue");
        }

        // Gap pane grid & zero line
        for (const t of [gMin, 0, gMax]) {
            const y = syGap(t);
            svg.append(svgEl("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: t === 0 ? "zero" : "grid" }));
            svg.append(svgEl("text", { x: padL - 6, y: y + 3.5, "text-anchor": "end", class: "tick" }, `${t > 0 ? "+" : ""}${Math.round(t)}`));
        }

        const barW = Math.max(3, Math.min(18, (plotW / Math.max(1, maxX - minX)) * 0.65));
        for (let i = 0; i < points.length; i++) {
            const p = points[i];
            if (p.gap == null) continue;
            const cx = sx(p.day);
            const y = syGap(p.gap);
            const top = Math.min(y, zeroY);
            const bh = Math.max(1, Math.abs(zeroY - y));
            svg.append(
                svgEl("rect", {
                    x: (cx - barW / 2).toFixed(1),
                    y: top.toFixed(1),
                    width: barW.toFixed(1),
                    height: bh.toFixed(1),
                    rx: 1.5,
                    class: p.gap >= 0 ? "bar-pos" : "bar-neg",
                    opacity: i === selIdx ? "1" : "0.72",
                }),
            );
        }

        // X axis date labels (up to 6 evenly spaced)
        const step = Math.max(1, Math.ceil(points.length / 6));
        for (let i = 0; i < points.length; i += step) {
            const p = points[i];
            svg.append(svgEl("text", { x: sx(p.day), y: H - 6, "text-anchor": "middle", class: "tick" }, fmtDate(p.date)));
        }
        if (points.length > 1 && (points.length - 1) % step !== 0) {
            const last = points[points.length - 1];
            svg.append(svgEl("text", { x: sx(last.day), y: H - 6, "text-anchor": "end", class: "tick" }, fmtDate(last.date)));
        }

        // Selection vertical cursor & highlight dots
        const sel = points[selIdx];
        if (sel) {
            const cx = sx(sel.day);
            svg.append(svgEl("line", { x1: cx, x2: cx, y1: 12, y2: gapBot, class: "cursor" }));
            if (!state.gapOnly) {
                const [yMin, yMax] = dailyYDomain(points);
                const syTop = makeScale(yMin, yMax, 147, 14);
                if (sel.predicted != null) svg.append(svgEl("circle", { cx, cy: syTop(sel.predicted), r: 4, class: "dot-gold" }));
                if (sel.actual != null) svg.append(svgEl("circle", { cx, cy: syTop(sel.actual), r: 4, class: "dot-blue" }));
            }
        }

        const pickAt = (ev) => {
            const rect = svg.getBoundingClientRect();
            const px = ((ev.clientX - rect.left) / Math.max(1, rect.width)) * W;
            let best = 0;
            let dist = Infinity;
            for (let i = 0; i < points.length; i++) {
                const d = Math.abs(sx(points[i].day) - px);
                if (d < dist) {
                    dist = d;
                    best = i;
                }
            }
            if (best !== selIdx) onSelect(best);
        };
        svg.addEventListener("pointermove", (ev) => {
            if (ev.pointerType !== "touch") pickAt(ev);
        });
        svg.addEventListener("pointerdown", pickAt);
        return svg;
    }

    function renderCalibrationChart(points, selIdx, onSelect) {
        const W = Math.max(360, state.chartWidth);
        const H = 274;
        const padL = 44;
        const padR = 16;
        const top = 14;
        const bot = 242;
        const sx = makeScale(0, 100, padL, W - padR);
        const sy = makeScale(0, 100, bot, top);

        const svg = svgEl("svg", {
            class: "rwkv-chart",
            viewBox: `0 0 ${W} ${H}`,
            width: "100%",
            height: H,
            role: "img",
            "aria-label": "Calibration chart",
        });

        for (const t of [0, 25, 50, 75, 100]) {
            const y = sy(t);
            const x = sx(t);
            svg.append(svgEl("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: "grid" }));
            svg.append(svgEl("text", { x: padL - 6, y: y + 3.5, "text-anchor": "end", class: "tick" }, `${t}%`));
            svg.append(svgEl("text", { x, y: H - 6, "text-anchor": "middle", class: "tick" }, `${t}%`));
        }

        // Perfect calibration diagonal y=x
        svg.append(svgEl("line", { x1: sx(0), y1: sy(0), x2: sx(100), y2: sy(100), class: "diag" }));

        const fsrsSegs = pathSegments(points.filter((p) => p.fx != null), (p) => p.fx, (p) => p.fy, false);
        const rwkvSegs = pathSegments(points.filter((p) => p.rx != null), (p) => p.rx, (p) => p.ry, false);
        drawSeries(svg, fsrsSegs, sx, sy, "gold", "dot-gold");
        drawSeries(svg, rwkvSegs, sx, sy, "blue", "dot-blue");

        for (let i = 0; i < points.length; i++) {
            const p = points[i];
            const r = i === selIdx ? 4.5 : 2.5;
            if (p.fx != null) svg.append(svgEl("circle", { cx: sx(p.fx), cy: sy(p.fy), r, class: "dot-gold" }));
            if (p.rx != null) svg.append(svgEl("circle", { cx: sx(p.rx), cy: sy(p.ry), r, class: "dot-blue" }));
        }

        const sel = points[selIdx];
        if (sel) {
            const cx = sx(sel.sortX);
            svg.append(svgEl("line", { x1: cx, x2: cx, y1: top, y2: bot, class: "cursor" }));
        }

        const pickAt = (ev) => {
            const rect = svg.getBoundingClientRect();
            const px = ((ev.clientX - rect.left) / Math.max(1, rect.width)) * W;
            let best = 0;
            let dist = Infinity;
            for (let i = 0; i < points.length; i++) {
                const d = Math.abs(sx(points[i].sortX) - px);
                if (d < dist) {
                    dist = d;
                    best = i;
                }
            }
            if (best !== selIdx) onSelect(best);
        };
        svg.addEventListener("pointermove", (ev) => {
            if (ev.pointerType !== "touch") pickAt(ev);
        });
        svg.addEventListener("pointerdown", pickAt);
        return svg;
    }

    function renderUmChart(points, selIdx, onSelect) {
        const W = Math.max(360, state.chartWidth);
        const H = 274;
        const padL = 48;
        const padR = 16;
        const top = 14;
        const bot = 242;

        const xs = points.map((p) => p.x);
        const xLo = Math.min(...xs);
        const xHi = Math.max(...xs);
        const xPad = Math.max(2.5, (xHi - xLo) * 0.04);
        const sx = makeScale(xLo - xPad, xHi + xPad, padL, W - padR);

        const errs = [];
        for (const p of points) errs.push(p.rwkvErr, p.fsrsErr);
        const [yMin, yMax] = signedDomain(errs);
        const sy = makeScale(yMin, yMax, bot, top);

        const maxCount = Math.max(1, ...points.map((p) => p.count));

        const svg = svgEl("svg", {
            class: "rwkv-chart",
            viewBox: `0 0 ${W} ${H}`,
            width: "100%",
            height: H,
            role: "img",
            "aria-label": "UM+ disagreement chart",
        });

        for (const t of [yMin, 0, yMax]) {
            const y = sy(t);
            svg.append(svgEl("line", { x1: padL, x2: W - padR, y1: y, y2: y, class: t === 0 ? "zero" : "grid" }));
            svg.append(svgEl("text", { x: padL - 6, y: y + 3.5, "text-anchor": "end", class: "tick" }, `${t > 0 ? "+" : ""}${Math.round(t)}`));
        }

        // Volume bars along bottom (max 36px high)
        const barW = Math.max(4, Math.min(18, ((W - padL - padR) / Math.max(1, points.length)) * 0.55));
        for (let i = 0; i < points.length; i++) {
            const p = points[i];
            const bh = (p.count / maxCount) * 36;
            svg.append(
                svgEl("rect", {
                    x: (sx(p.x) - barW / 2).toFixed(1),
                    y: (bot - bh).toFixed(1),
                    width: barW.toFixed(1),
                    height: bh.toFixed(1),
                    rx: 1.5,
                    class: "bar-vol",
                    opacity: i === selIdx ? "0.55" : "0.28",
                }),
            );
        }

        const fsrsSegs = pathSegments(points, (p) => p.x, (p) => p.fsrsErr, false);
        const rwkvSegs = pathSegments(points, (p) => p.x, (p) => p.rwkvErr, false);
        drawSeries(svg, fsrsSegs, sx, sy, "gold", "dot-gold");
        drawSeries(svg, rwkvSegs, sx, sy, "blue", "dot-blue");

        for (let i = 0; i < points.length; i++) {
            const p = points[i];
            const r = i === selIdx ? 4.5 : 2.5;
            svg.append(svgEl("circle", { cx: sx(p.x), cy: sy(p.fsrsErr), r, class: "dot-gold" }));
            svg.append(svgEl("circle", { cx: sx(p.x), cy: sy(p.rwkvErr), r, class: "dot-blue" }));
        }

        // X axis ticks
        const xStep = Math.max(1, Math.ceil(points.length / 6));
        for (let i = 0; i < points.length; i += xStep) {
            const p = points[i];
            svg.append(svgEl("text", { x: sx(p.x), y: H - 6, "text-anchor": "middle", class: "tick" }, `${signedPpFmt.format(p.x)} pp`));
        }

        const sel = points[selIdx];
        if (sel) {
            const cx = sx(sel.x);
            svg.append(svgEl("line", { x1: cx, x2: cx, y1: top, y2: bot, class: "cursor" }));
        }

        const pickAt = (ev) => {
            const rect = svg.getBoundingClientRect();
            const px = ((ev.clientX - rect.left) / Math.max(1, rect.width)) * W;
            let best = 0;
            let dist = Infinity;
            for (let i = 0; i < points.length; i++) {
                const d = Math.abs(sx(points[i].x) - px);
                if (d < dist) {
                    dist = d;
                    best = i;
                }
            }
            if (best !== selIdx) onSelect(best);
        };
        svg.addEventListener("pointermove", (ev) => {
            if (ev.pointerType !== "touch") pickAt(ev);
        });
        svg.addEventListener("pointerdown", pickAt);
        return svg;
    }

    // ---- Tab views ----

    function renderFilesTab() {
        const files = (state.status && state.status.files) || [];
        const rows = files.map((f) => {
            if (f.size == null) {
                return h("tr", null, h("td", { class: "mono" }, f.name), h("td", { colspan: 2, class: "err-text" }, "Unavailable"));
            }
            return h(
                "tr",
                null,
                h("td", { class: "mono" }, f.name),
                h("td", { class: "num" }, fmtBytes(f.size)),
                h("td", { class: "num subtle" }, f.modified ? timeFmt.format(new Date(f.modified)) : ""),
            );
        });
        return h(
            "table",
            { class: "files-table" },
            h("thead", null, h("tr", null, h("th", null, "State files"), h("th", { class: "num" }, "Size"), h("th", { class: "num" }, "Last modified"))),
            h("tbody", null, rows),
        );
    }

    function renderDailyTab() {
        const points = buildDailyPoints();
        const winInput = h("input", {
            type: "number",
            class: "win-input",
            min: 1,
            max: 9999999999,
            value: state.windowSize,
            "aria-label": "Review window size",
            onChange: (ev) => {
                const v = Math.floor(Number(ev.target.value));
                if (Number.isFinite(v) && v >= 1 && v <= 9999999999) {
                    state.windowSize = v;
                    if (state.mode === "window") send(`rwkv:window:${v}`);
                } else {
                    ev.target.value = String(state.windowSize);
                }
            },
        });
        const controls = h(
            "div",
            { class: "controls-bar" },
            h(
                "div",
                { class: "radio-group" },
                h(
                    "label",
                    { class: "opt" },
                    h("input", {
                        type: "radio",
                        name: "daily-mode",
                        checked: state.mode === "day",
                        onChange: () => {
                            state.mode = "day";
                            send("rwkv:window:0");
                            render();
                        },
                    }),
                    "Per day",
                ),
                h(
                    "label",
                    { class: "opt" },
                    h("input", {
                        type: "radio",
                        name: "daily-mode",
                        checked: state.mode === "window",
                        onChange: () => {
                            state.mode = "window";
                            send(`rwkv:window:${state.windowSize}`);
                            render();
                        },
                    }),
                    "Last ",
                    winInput,
                    " reviews",
                ),
            ),
            h(
                "label",
                { class: "opt" },
                h("input", {
                    type: "checkbox",
                    checked: state.gapOnly,
                    onChange: (ev) => {
                        state.gapOnly = ev.target.checked;
                        render();
                    },
                }),
                "Gap only",
            ),
        );

        if (!points.length) {
            return h("div", null, controls, h("p", { class: "notice" }, "No graded reviews in the last 30 days."));
        }

        let idx = state.selected.daily;
        if (idx < 0 || idx >= points.length) idx = points.length - 1;
        state.selected.daily = idx;
        const p = points[idx];
        const dateLabel =
            state.mode === "window" && p.start && p.start !== p.date
                ? `${fmtDate(p.start)} \u2013 ${fmtDate(p.date)}`
                : fmtDate(p.date);
        const predPart = p.predictions !== p.count ? ` \u00b7 ${intFmt.format(p.predictions)} predictions` : "";

        const stepper = h(
            "div",
            { class: "stepper-bar" },
            h("button", { class: "step-btn", disabled: idx <= 0, onClick: () => { state.selected.daily = idx - 1; render(); } }, "\u2039"),
            h("button", { class: "step-btn", disabled: idx >= points.length - 1, onClick: () => { state.selected.daily = idx + 1; render(); } }, "\u203a"),
            h("span", { class: "step-label" }, h("strong", null, dateLabel), ` \u00b7 ${intFmt.format(p.count)} reviews${predPart}`),
        );

        const gapClass = p.gap == null ? "" : p.gap > 0 ? "pos" : p.gap < 0 ? "neg" : "";
        const kpis = [];
        if (!state.gapOnly) {
            kpis.push(
                h("div", { class: "kpi" }, h("span", { class: "kpi-lbl" }, h("span", { class: "swatch blue" }), "Actual recall"), h("strong", { class: "kpi-val blue" }, p.actual != null ? pctFmt.format(p.actual / 100) : "\u2014")),
                h("div", { class: "kpi" }, h("span", { class: "kpi-lbl" }, h("span", { class: "swatch gold dashed" }), "RWKV prediction"), h("strong", { class: "kpi-val gold" }, p.predicted != null ? pctFmt.format(p.predicted / 100) : "\u2014")),
            );
        }
        kpis.push(
            h("div", { class: "kpi" }, h("span", { class: "kpi-lbl" }, "Gap (actual \u2212 predicted)"), h("strong", { class: `kpi-val ${gapClass}` }, p.gap != null ? `${signedPpFmt.format(p.gap)} pp` : "\u2014")),
        );

        const anyPred = points.some((pt) => pt.predicted != null);
        const chart = renderDailyChart(points, idx, (newIdx) => {
            state.selected.daily = newIdx;
            render();
        });

        return h(
            "div",
            null,
            controls,
            stepper,
            h("div", { class: "kpi-strip" }, kpis),
            !anyPred ? h("p", { class: "inline-note" }, "No RWKV predictions are available for this period.") : null,
            chart,
        );
    }

    function renderCalibrationTab() {
        const points = buildCalibrationPoints();
        if (!points.length) {
            return h("p", { class: "notice" }, "No matched RWKV and FSRS predictions yet.");
        }
        let idx = state.selected.calibration;
        if (idx < 0 || idx >= points.length) idx = points.length - 1;
        state.selected.calibration = idx;
        const p = points[idx];

        const rwkvRmse = binRmse(state.comparison.rwkv || [], (b) => b.first - b.second);
        const fsrsRmse = binRmse(state.comparison.fsrs || [], (b) => b.first - b.second);
        const matched = totalCount(state.comparison.rwkv || []);

        const head = h(
            "div",
            { class: "metric-head" },
            h("span", null, `${intFmt.format(matched)} matched reviews`),
            h("span", { class: "subtle" }, "Lower scores are better."),
        );
        const legend = h(
            "div",
            { class: "legend" },
            h("span", null, h("span", { class: "swatch blue" }), `RWKV RMSE ${rwkvRmse != null ? pctFmt.format(rwkvRmse) : "\u2014"}`),
            h("span", null, h("span", { class: "swatch gold" }), `FSRS RMSE ${fsrsRmse != null ? pctFmt.format(fsrsRmse) : "\u2014"}`),
            h("span", { class: "subtle" }, h("span", { class: "swatch diag" }), "Perfect calibration"),
        );

        const rText = p.rx != null ? `RWKV ${ppFmt.format(p.rx)}% \u2192 ${ppFmt.format(p.ry)}% (${intFmt.format(p.rc)})` : "RWKV \u2014";
        const fText = p.fx != null ? `FSRS ${ppFmt.format(p.fx)}% \u2192 ${ppFmt.format(p.fy)}% (${intFmt.format(p.fc)})` : "FSRS \u2014";
        const stepper = h(
            "div",
            { class: "stepper-bar" },
            h("button", { class: "step-btn", disabled: idx <= 0, onClick: () => { state.selected.calibration = idx - 1; render(); } }, "\u2039"),
            h("button", { class: "step-btn", disabled: idx >= points.length - 1, onClick: () => { state.selected.calibration = idx + 1; render(); } }, "\u203a"),
            h("span", { class: "step-label" }, h("span", { class: "blue" }, rText), " \u00b7 ", h("span", { class: "gold" }, fText)),
        );

        const chart = renderCalibrationChart(points, idx, (newIdx) => {
            state.selected.calibration = newIdx;
            render();
        });
        return h("div", null, head, legend, stepper, chart);
    }

    function renderUmTab() {
        const { shown, hidden, total } = buildUmPoints();
        if (!total) {
            return h("p", { class: "notice" }, "No matched RWKV and FSRS predictions yet.");
        }
        const matched = totalCount(state.comparison.um || []);
        const rwkvUm = binRmse(state.comparison.um || [], (b) => b.first);
        const fsrsUm = binRmse(state.comparison.um || [], (b) => b.second);

        const head = h(
            "div",
            { class: "metric-head" },
            h("span", null, `${intFmt.format(matched)} matched reviews`),
            h("span", { class: "subtle" }, "Lower scores are better."),
        );
        const legend = h(
            "div",
            { class: "legend" },
            h("span", null, h("span", { class: "swatch blue" }), `RWKV ${rwkvUm != null ? rwkvUm.toFixed(4) : "\u2014"}`),
            h("span", null, h("span", { class: "swatch gold" }), `FSRS ${fsrsUm != null ? fsrsUm.toFixed(4) : "\u2014"}`),
            h("span", { class: "subtle" }, h("span", { class: "swatch vol" }), "reviews"),
        );

        const filterBar = h(
            "div",
            { class: "filter-bar" },
            h(
                "label",
                { class: "opt" },
                h("input", {
                    type: "checkbox",
                    checked: state.hideSmallUm,
                    onChange: (ev) => {
                        state.hideSmallUm = ev.target.checked;
                        state.selected.um = -1;
                        render();
                    },
                }),
                `Hide groups with fewer than ${UM_MIN_REVIEWS} reviews`,
            ),
            hidden > 0 ? h("span", { class: "subtle" }, `${intFmt.format(hidden)} reviews hidden`) : null,
        );

        if (!shown.length) {
            return h(
                "div",
                null,
                head,
                legend,
                h("p", { class: "notice" }, `No groups have ${UM_MIN_REVIEWS} reviews yet. Clear the filter to show all groups.`),
                filterBar,
            );
        }

        let idx = state.selected.um;
        if (idx < 0 || idx >= shown.length) {
            // Default to the bin with the largest review count (matching Metrics.svelte)
            idx = 0;
            for (let i = 1; i < shown.length; i++) {
                if (shown[i].count > shown[idx].count) idx = i;
            }
        }
        state.selected.um = idx;
        const p = shown[idx];

        const stepper = h(
            "div",
            { class: "stepper-bar" },
            h("button", { class: "step-btn", disabled: idx <= 0, onClick: () => { state.selected.um = idx - 1; render(); } }, "\u2039"),
            h("button", { class: "step-btn", disabled: idx >= shown.length - 1, onClick: () => { state.selected.um = idx + 1; render(); } }, "\u203a"),
            h(
                "span",
                { class: "step-label" },
                h("strong", null, `${signedPpFmt.format(p.x)} pp`),
                ` \u00b7 ${intFmt.format(p.count)} reviews \u00b7 `,
                h("span", { class: "blue" }, `RWKV ${signedPpFmt.format(p.rwkvErr)} pp`),
                " \u00b7 ",
                h("span", { class: "gold" }, `FSRS ${signedPpFmt.format(p.fsrsErr)} pp`),
            ),
        );

        const chart = renderUmChart(shown, idx, (newIdx) => {
            state.selected.um = newIdx;
            render();
        });

        return h("div", null, head, legend, stepper, chart, filterBar);
    }

    function renderMetricBody() {
        if (state.phase !== "loaded") {
            const messages = {
                unavailable: (state.status && state.status.message) || "RWKV state is not ready.",
                failed: "Could not load predictions. See the diagnostic report for details.",
                empty: "No current calibration data. Prepare predictions for this profile to see the graphs.",
                preparing: "Preparing calibration data\u2026",
                reading: "Reading cached predictions\u2026",
            };
            return h("p", { class: "notice" }, messages[state.phase] || messages.reading);
        }
        if (state.tab === "daily") return renderDailyTab();
        if (state.tab === "calibration") return renderCalibrationTab();
        if (state.tab === "um") return renderUmTab();
        return null;
    }

    function render() {
        const root = document.getElementById("app");
        if (!root) return;
        root.textContent = "";

        const st = state.status || { state: "loading", message: "Loading\u2026", model: "", modelLabel: "", precision: "", files: [] };
        const prec = (st.precision || "").replace(/_/g, " ");
        const modelText = [st.modelLabel || st.model, prec].filter(Boolean).join(" \u00b7 ");

        const header = h(
            "header",
            { class: "dash-header" },
            h("strong", { class: `status-pill ${st.state}`, role: "status" }, st.message || ""),
            h("span", { class: "model-badge", title: st.model || "" }, modelText),
        );

        if (state.report) {
            const reportView = h(
                "main",
                { class: "dash-main report-view" },
                h("textarea", { class: "report-box", readOnly: true, value: state.report }),
            );
            const footer = h(
                "footer",
                { class: "dash-footer" },
                h("button", { class: "btn", onClick: () => { state.report = ""; state.copied = false; render(); } }, "Back to dashboard"),
                h("button", { class: "btn primary", onClick: () => send("rwkv:copy") }, state.copied ? "Copied" : "Copy diagnostics"),
            );
            root.append(header, reportView, footer);
            return;
        }

        const tabs = [
            ["daily", "Daily recall"],
            ["calibration", "Calibration"],
            ["um", "UM+"],
            ["files", "State files"],
        ];
        const nav = h(
            "nav",
            { class: "dash-tabs", role: "tablist" },
            tabs.map(([id, label]) =>
                h(
                    "button",
                    {
                        class: `tab-btn${state.tab === id ? " active" : ""}`,
                        role: "tab",
                        "aria-selected": state.tab === id ? "true" : "false",
                        "data-tab": id,
                        onClick: () => {
                            state.tab = id;
                            render();
                        },
                    },
                    label,
                ),
            ),
        );

        const busy = st.state === "loading" || state.phase === "preparing";
        let banner = null;
        if (st.state === "error") {
            banner = h(
                "div",
                { class: "action-banner" },
                h("button", { class: "btn primary", onClick: () => send("rwkv:build") }, "Rebuild state"),
            );
        } else if (busy && state.progress && state.progress.label) {
            const pAttrs = { class: "prog-bar" };
            if (state.progress.maximum > 0 && state.progress.value != null) {
                pAttrs.value = state.progress.value;
                pAttrs.max = state.progress.maximum;
            }
            banner = h(
                "div",
                { class: "progress-banner" },
                h("span", { class: "prog-label" }, state.progress.label),
                h("progress", pAttrs),
            );
        }

        const body = state.tab === "files" ? renderFilesTab() : renderMetricBody();

        const needsPrepare =
            state.tab !== "files" &&
            st.state === "ready" &&
            (state.phase === "empty" ||
                state.phase === "failed" ||
                (state.phase === "loaded" && (!state.comparison.um || state.comparison.um.length === 0)));

        const prepareWrap = needsPrepare
            ? h(
                  "div",
                  { class: "action-banner" },
                  h("button", { class: "btn primary", onClick: () => send("rwkv:prepare") }, "Prepare calibration data"),
              )
            : null;

        const main = h("main", { class: "dash-main" }, banner, body, prepareWrap);

        const footer = h(
            "footer",
            { class: "dash-footer" },
            h("span", { class: "subtle" }, "Prediction cache shared with Search Stats Extended"),
            h("button", { class: "btn", onClick: () => send("rwkv:diagnostics") }, "Export diagnostics\u2026"),
        );

        root.append(header, nav, main, footer);
    }

    window.addEventListener("rwkv-dashboard", (ev) => {
        const detail = (ev && ev.detail) || {};
        if ("status" in detail) {
            state.status = detail.status;
            if (detail.status && detail.status.state !== "loading" && state.phase !== "preparing") {
                state.progress = null;
            }
        }
        if ("phase" in detail) {
            state.phase = detail.phase;
            if (detail.phase !== "preparing") {
                state.progress = null;
            }
        }
        if ("progress" in detail) state.progress = detail.progress;
        if ("daily" in detail) {
            state.daily = detail.daily || [];
            state.selected.daily = state.daily.length - 1;
        }
        if ("comparison" in detail) {
            state.comparison = detail.comparison || { rwkv: [], fsrs: [], um: [] };
            state.selected.calibration = -1;
            state.selected.um = -1;
        }
        if ("report" in detail) {
            state.report = detail.report || "";
            state.copied = false;
        }
        if ("copied" in detail) state.copied = !!detail.copied;
        render();
    });

    if (typeof ResizeObserver !== "undefined") {
        const ro = new ResizeObserver((entries) => {
            for (const entry of entries) {
                const w = Math.round(entry.contentRect.width - 44);
                if (w > 240 && Math.abs(w - state.chartWidth) >= 8) {
                    state.chartWidth = w;
                    if (!state.report && state.phase === "loaded" && state.tab !== "files") {
                        render();
                    }
                }
            }
        });
        window.addEventListener("DOMContentLoaded", () => {
            const app = document.getElementById("app");
            if (app) ro.observe(app);
        });
    }

    window.addEventListener("DOMContentLoaded", () => {
        render();
        send("rwkv:ready");
    });
    if (document.readyState !== "loading") {
        render();
        send("rwkv:ready");
    }
})();
