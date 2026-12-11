/* The fork's comparison of RWKV with FSRS in Anki's deck options page (O9, I14).
 *
 * Started by deckoptions.js once its settings are in place. Wording, places,
 * defaults, charts and tables are the fork's (ts/routes/deck-options:
 * RwkvOptions.svelte "Compare", SimulatorModal.svelte with `workload
 * rwkvWorkload compareWorkloads`, SimulatorWorkloadGraph.svelte,
 * SimulatorAgreement.svelte, simulator-agreement.ts; ts/routes/graphs/
 * simulator.ts; ftl/core/deck-config.ftl):
 *
 *   RWKV → Advanced   "Compare", and "Compare RWKV with FSRS", which opens
 *                     "FSRS / RWKV Efficiency Comparison (Experimental)"
 *
 * The simulations run in the add-on (deckoptions.py, workload.py), one preset
 * of the deck's tree after another as in the fork, in the background; the
 * page asks how far they are twice a second. Beside the fork's progress line
 * there is a Cancel button (the fork has none: a new Simulate cancels the
 * run before). Closing the window cancels a run too.
 *
 * The chart is drawn here as the fork's d3 code draws it (scales, ticks,
 * lines, legend, hover); stock Anki's page does not offer its chart code to
 * a script.
 */
function rwkvReviewWorkloadTools(api) {
    "use strict";
    if (window.rwkvReviewWorkloadToolsLoaded) {
        return;
    }
    window.rwkvReviewWorkloadToolsLoaded = true;

    const { init, el, report, openModal, closeModal } = api;
    const ANKI = api.anki || {};
    const W = init.workload || {};
    const T = {
        compare: "Compare",
        button: "Compare RWKV with FSRS",
        title: "FSRS / RWKV Efficiency Comparison (Experimental)",
        daysToSimulate: W.daysToSimulate || "Days to simulate",
        newLimit: W.newLimit || "New cards/day",
        reviewLimit: W.reviewLimit || "Maximum reviews/day",
        bothLearners: "Compare both answer models",
        bothHelp: "Running both answer models takes longer; each uses the same cards, starting state, scenario, and background reviews.",
        learner: "Simulated learner",
        graphLearner: "Answer model for graph",
        learnerFsrs: "FSRS-based learner",
        learnerRwkv: "RWKV-based learner",
        bothRunLearner: "both answer models",
        scorer: "Estimate memorized with",
        scenario: "Performance scenario",
        scenarios: [
            "Steady",
            "Temporary drop: −15 points in the middle third",
            "Persistent drop: −15 points after the first third",
            "Temporary improvement: +10 points in the middle third",
        ],
        scenariosShort: ["steady", "temporary drop", "persistent drop", "temporary improvement"],
        sample: "Sampled cards (0 for all)",
        step: "Retention step (percentage points)",
        runs: "Paired simulation runs",
        agreementMinimum: "Minimum retention shown in agreement (%)",
        assumptions: [
            "Both schedulers use the same cards, starting due dates, simulated learner and average time per grade. Both models estimate memory from each scheduler's simulated answers; change the scoring model without rerunning.",
            "The last year of reviews on other cards is replayed as fixed background activity for RWKV, including in the no-review baseline. The learner and background remain assumptions, and sampled results are estimates. One paired run can be noisy.",
            "More cards, finer steps, background reviews and more runs take longer. Review ordering is approximated.",
            "The day-level comparison excludes simulated learning and relearning steps, easy days, dynamic retention, preset switching and the RWKV-Instant queue.",
        ].join("\n"),
        runDetails: (o) => `Run ${o.run}, ${o.preset}, ${o.learner}, ${o.scenario}: ${o.sampled} of ${o.total} cards simulated; ${o.estimated} sampled cards used estimated FSRS states; ${o.background} reviews in the one-year background pattern; ${o.days} days, ${o.runs} paired runs, ${o.step}-point retention step.`,
        advancedSettings: W.advancedSettings || "Advanced Settings",
        maximumInterval: W.maximumInterval || "Maximum interval",
        reviewSortOrder: W.reviewSortOrder || "Review sort order",
        newCardsIgnoreReviewLimit: W.newCardsIgnoreReviewLimit || "New cards ignore review limit",
        smooth: W.smooth || "Smooth graph",
        suspendLeeches: W.suspendLeeches || "Suspend leeches",
        leechThreshold: W.leechThreshold || "Leech threshold",
        simulate: W.simulate || "Simulate",
        clear: W.clear || "Clear Last Simulation",
        save: W.save || "Save Changes to Preset",
        saveConfirm: W.saveConfirm || "Overwrite the options in your current preset with the options that are currently set in the simulator?",
        processing: ANKI.processing || "Processing...",
        cancel: ANKI.cancel || "Cancel",
        progress: (pct, current, total) => `RWKV workload: ${pct.toFixed(1)}% (${current}/${total})`,
        radios: [
            ["ratio", "Net efficiency"], // (the fork's words; stock Anki's are "Efficiency")
            ["count", W.radioCount || "Reviews"],
            ["time", W.radioTime || "Time"],
            ["memorized", W.radioMemorized || "Memorized"],
            ["weightedMemorized", "R*f(S)"],
            ["weightedRatio", "Net R*f(S)/t"],
        ],
        graphAnswerNote: "The graph shows the selected answer model for paired runs. Single-model runs keep their original answer model.",
        matchedHelp: [
            "The chart compares the same requested retention, which can produce different simulated memory.",
            "Below, each FSRS point is matched with the cheapest RWKV point on the tested grid with at least as much simulated memory.",
            "Negative savings mean RWKV took more time; unmatched targets are excluded. Selecting the cheapest point can make savings look optimistic when runs are noisy.",
        ].join("\n"),
        noMatch: "No tested points matched in simulated memory.",
        saving: (name) => `${name}: RWKV time saving`,
        savingValue: (worst, best, matched, targets) => `${worst} to ${best} (${matched}/${targets} FSRS targets matched)`,
        agreementTitle: "Scheduler agreement on net efficiency",
        agreementHelp: [
            "Each cell compares RWKV scheduling with FSRS scheduling at the same requested retention.",
            "The two lines use FSRS and RWKV to predict answers; each line shows the percentage change using FSRS and RWKV to estimate memory, in that order.",
            "A winner requires all four comparisons to agree. Differences shown as 0.0% count as ties. A percentage is unavailable if review time is zero or FSRS efficiency is not positive.",
            "These are unsmoothed simulated averages, not proof of a real-world advantage; small differences may be noise. Smoothing the graph does not change this table.",
            "To compare horizons, change Days to simulate and run again. Each row keeps its own settings and card sample.",
        ].join("\n"),
        agreementMemoryOrder: "Memory estimates: FSRS / RWKV",
        agreementRetention: "Requested retention",
        agreementRun: (run, preset, days) => `Run ${run}: ${preset}, ${days} days`,
        agreement: { fsrs: "FSRS scheduler higher", rwkv: "RWKV scheduler higher", mixed: "Mixed / tied", unavailable: "Unavailable" },
        fsrsAnswers: "FSRS answers",
        rwkvAnswers: "RWKV answers",
        agreementEmpty: "No tested retentions at or above the minimum.",
        desiredRetention: ANKI.desiredRetention || "Desired retention",
        noData: W.noData || "No data",
        bothScorers: "Comparison did not return both scoring models",
        bothAnswers: "Comparison did not return both answer models",
    };
    const FSRS = 0;
    const RWKV = 1;
    const COMPARISON_SAMPLE_LIMIT_DEFAULT = 250;
    const COMPARISON_TARGET_STEP_DEFAULT = 10;
    const POLL_MS = 100; // poll faster than the fork's 500 ms so short runs show progress and finish promptly
    const COLORS = { fsrs: "#1f77b4", rwkv: "#ff7f0e" }; // d3's schemeCategory10, as the fork's chart
    const BOUNDS = { width: 600, height: 250, marginLeft: 70, marginRight: 180, marginTop: 20, marginBottom: 25 };

    const STYLE = `
.rwkv-workload-modal .modal-body > .comparison-controls { display: flex; flex-direction: column; gap: 0.25rem; }
.rwkv-workload-modal label.rwkv-workload-select { display: block; margin: 0.25rem 0; }
.rwkv-workload-modal label.rwkv-workload-select select { margin-top: 0.25rem; }
.rwkv-workload-modal .rwkv-workload-note { white-space: pre-line; }
.rwkv-workload-modal .simulator-progress { margin-top: 0.5rem; }
.rwkv-workload-modal .simulator-progress .progress { height: 0.5rem; margin-top: 0.25rem; }
.rwkv-workload-modal .rwkv-workload-buttons .btn { margin: 0 0.375rem 0.375rem 0; }
.rwkv-workload-modal .rwkv-workload-graph { margin-top: 1rem; }
.rwkv-workload-modal .radio-group { display: flex; flex-wrap: wrap; gap: 0.25rem 1rem; justify-content: center; margin-bottom: 0.5rem; }
.rwkv-workload-modal .radio-group label { cursor: pointer; }
.rwkv-workload-modal .svg-container { width: 100%; aspect-ratio: 600 / 250; display: flex; align-items: center; }
.rwkv-workload-modal svg.rwkv-workload-chart { width: 100%; height: 100%; color: var(--fg); font-size: 10px; }
.rwkv-workload-modal svg.rwkv-workload-chart .tick line, .rwkv-workload-modal svg.rwkv-workload-chart .domain { stroke: var(--fg-faint, currentColor); }
.rwkv-workload-modal svg.rwkv-workload-chart .tick text { fill: currentColor; }
.rwkv-workload-modal svg.rwkv-workload-chart .no-data text { fill: var(--fg-subtle); font-size: 14px; }
.rwkv-workload-modal table.rwkv-workload-table { margin: 0.5rem auto; }
.rwkv-workload-modal table.rwkv-workload-table td { padding: 0.125rem 0.5rem; }
.rwkv-workload-modal table.rwkv-workload-table td:first-child { text-align: right; font-weight: 600; }
.rwkv-workload-modal .agreement { margin: 1.5rem 0; }
.rwkv-workload-modal .agreement-scroll { overflow-x: auto; }
.rwkv-workload-modal .agreement table { border-collapse: collapse; font-size: 0.85rem; }
.rwkv-workload-modal .agreement th, .rwkv-workload-modal .agreement td { border: 1px solid var(--border); padding: 0.5rem; vertical-align: top; }
.rwkv-workload-modal .agreement th { min-width: 9rem; }
.rwkv-workload-modal .agreement td { min-width: 10rem; }
.rwkv-workload-modal .agreement td.rwkv { background: rgba(230, 126, 34, 0.2); }
.rwkv-workload-modal .agreement td.fsrs { background: rgba(52, 152, 219, 0.2); }
.rwkv-workload-modal .agreement td.mixed { background: rgba(128, 128, 128, 0.15); }
.rwkv-workload-modal .agreement td.unavailable { opacity: 0.7; }
.rwkv-workload-tooltip { position: absolute; z-index: 2000; pointer-events: none; background: var(--canvas-elevated, white); color: var(--fg); border: 1px solid var(--border); border-radius: 0.25rem; padding: 0.375rem 0.5rem; font-size: 0.8rem; white-space: nowrap; box-shadow: 0 0.25rem 0.75rem rgba(0, 0, 0, 0.15); }
`;

    // ---- talking to the add-on ---------------------------------------------------------

    function ask(kind, values) {
        return new Promise((resolve) => {
            globalThis.pycmd(`${init.prefix}workload:${kind}:${JSON.stringify(values || {})}`, (reply) => resolve(reply));
        });
    }

    const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

    // ---- numbers as the fork's page writes them ---------------------------------------

    const language = document.documentElement.lang || undefined;
    function percentFormat(digits) {
        try {
            return new Intl.NumberFormat(language, { style: "percent", minimumFractionDigits: digits, maximumFractionDigits: digits });
        } catch (_) {
            return new Intl.NumberFormat(undefined, { style: "percent", minimumFractionDigits: digits, maximumFractionDigits: digits });
        }
    }
    const percent0 = percentFormat(0);
    const percent1 = percentFormat(1);
    function plural(forms, count) {
        // the page's tr: Anki's text for 1 and for 2, the number put in
        const [one, other] = forms || ["{} ", "{}"];
        return (count === 1 ? one : other).replace("{}", String(count));
    }
    function timeSpan(seconds) {
        // @tslib/time timeSpan(seconds, short): the largest unit that fits
        const units = [[365 * 86400, "y"], [30 * 86400, "mo"], [86400, "d"], [3600, "h"], [60, "m"], [1, "s"]];
        const abs = Math.abs(seconds);
        for (const [size, unit] of units) {
            if (abs >= size || size === 1) {
                const value = seconds / size;
                return `${Math.round(value * 10) / 10}${unit}`;
            }
        }
        return `${seconds}s`;
    }

    // ---- the fork's simulator.ts ------------------------------------------------------------

    function centeredMovingAverage(y, windowSize) {
        const size = Math.max(1, Math.floor(windowSize));
        if (size <= 1) {
            return [...y];
        }
        const before = Math.floor((size - 1) / 2);
        const after = size - 1 - before;
        const out = [];
        for (let i = 0; i < y.length; i++) {
            let sum = 0;
            let count = 0;
            for (let j = Math.max(0, i - before); j <= Math.min(y.length - 1, i + after); j++) {
                sum += y[j];
                count++;
            }
            out.push(sum / count);
        }
        return out;
    }

    function smoothPointsByLabel(points, windowSize) {
        if (windowSize <= 1) {
            return [...points];
        }
        const grouped = new Map();
        for (const point of points) {
            const group = grouped.get(point.label) || [];
            group.push(point);
            grouped.set(point.label, group);
        }
        return Array.from(grouped.values()).flatMap((group) => {
            const sorted = [...group].sort((a, b) => a.x - b.x);
            const t = centeredMovingAverage(sorted.map((p) => p.timeCost), windowSize);
            const c = centeredMovingAverage(sorted.map((p) => p.count), windowSize);
            const m = centeredMovingAverage(sorted.map((p) => p.memorized), windowSize);
            const w = centeredMovingAverage(sorted.map((p) => p.weightedMemorized ?? 0), windowSize);
            return sorted.map((point, i) => ({ ...point, timeCost: t[i], count: c[i], memorized: m[i], weightedMemorized: point.weightedMemorized === undefined ? undefined : w[i] }));
        });
    }

    function minOf(values) {
        let found;
        for (const value of values) {
            if (value != null && (found === undefined || value < found)) {
                found = value;
            }
        }
        return found;
    }

    function maxOf(values) {
        let found;
        for (const value of values) {
            if (value != null && (found === undefined || value > found)) {
                found = value;
            }
        }
        return found;
    }

    function rwkvRelativePerformance(fsrs, rwkv) {
        if (!Number.isFinite(fsrs) || !Number.isFinite(rwkv) || fsrs <= 0 || rwkv < 0) {
            return undefined;
        }
        return { change: (rwkv - fsrs) / fsrs };
    }

    /** rwkvSameMemorizedSavings: only sampled points within the same paired run and preset. */
    function rwkvSameMemorizedSavings(data) {
        const curves = new Map();
        for (const point of data) {
            if (!point.comparisonKey || !point.comparisonEngine) {
                continue;
            }
            const curve = curves.get(point.comparisonKey) || { name: point.comparisonLabel ?? "Comparison", fsrs: [], rwkv: [] };
            curve[point.comparisonEngine].push(point);
            curves.set(point.comparisonKey, curve);
        }
        return Array.from(curves.values()).flatMap((curve) => {
            const targets = curve.fsrs.filter((p) => Number.isFinite(p.memorized) && Number.isFinite(p.timeCost) && p.timeCost > 0);
            const savings = targets.flatMap((target) => {
                const cost = minOf(curve.rwkv.filter((p) => Number.isFinite(p.memorized) && p.memorized >= target.memorized && Number.isFinite(p.timeCost) && p.timeCost >= 0).map((p) => p.timeCost));
                return cost === undefined ? [] : [(target.timeCost - cost) / target.timeCost];
            });
            if (!savings.length) {
                return [];
            }
            return [{ label: T.saving(curve.name), value: T.savingValue(percent1.format(minOf(savings)), percent1.format(maxOf(savings)), savings.length, targets.length) }];
        });
    }

    // d3-array's ticks and d3-scale's nice, for a linear scale
    const e10 = Math.sqrt(50);
    const e5 = Math.sqrt(10);
    const e2 = Math.sqrt(2);
    function tickSpec(start, stop, count) {
        const step = (stop - start) / Math.max(0, count);
        const power = Math.floor(Math.log10(step));
        const error = step / Math.pow(10, power);
        const factor = error >= e10 ? 10 : error >= e5 ? 5 : error >= e2 ? 2 : 1;
        let i1;
        let i2;
        let inc;
        if (power < 0) {
            inc = Math.pow(10, -power) / factor;
            i1 = Math.round(start * inc);
            i2 = Math.round(stop * inc);
            if (i1 / inc < start) ++i1;
            if (i2 / inc > stop) --i2;
            inc = -inc;
        } else {
            inc = Math.pow(10, power) * factor;
            i1 = Math.round(start / inc);
            i2 = Math.round(stop / inc);
            if (i1 * inc < start) ++i1;
            if (i2 * inc > stop) --i2;
        }
        if (i2 < i1 && 0.5 <= count && count < 2) {
            return tickSpec(start, stop, count * 2);
        }
        return [i1, i2, inc];
    }
    function ticks(start, stop, count) {
        if (!(count > 0)) {
            return [];
        }
        if (start === stop) {
            return [start];
        }
        const reverse = stop < start;
        const [i1, i2, inc] = reverse ? tickSpec(stop, start, count) : tickSpec(start, stop, count);
        if (!(i2 >= i1)) {
            return [];
        }
        const n = i2 - i1 + 1;
        const out = new Array(n);
        for (let i = 0; i < n; ++i) {
            out[i] = inc < 0 ? (i1 + i) / -inc : (i1 + i) * inc;
        }
        return reverse ? out.reverse() : out;
    }
    function tickIncrement(start, stop, count) {
        stop = +stop;
        start = +start;
        count = +count;
        return tickSpec(start, stop, count)[2];
    }
    function nice(start, stop, count = 10) {
        let prestep;
        while (true) {
            const step = tickIncrement(start, stop, count);
            if (step === prestep || step === 0 || !Number.isFinite(step)) {
                return [start, stop];
            }
            if (step > 0) {
                start = Math.floor(start / step) * step;
                stop = Math.ceil(stop / step) * step;
            } else if (step < 0) {
                start = Math.ceil(start * step) / step;
                stop = Math.floor(stop * step) / step;
            }
            prestep = step;
        }
    }
    function linear(domain, range) {
        const [d0, d1] = domain;
        const [r0, r1] = range;
        const scale = (v) => (d1 === d0 ? (r0 + r1) / 2 : r0 + ((v - d0) / (d1 - d0)) * (r1 - r0));
        scale.invert = (r) => (r1 === r0 ? d0 : d0 + ((r - r0) / (r1 - r0)) * (d1 - d0));
        scale.domain = domain;
        return scale;
    }

    const SVG = "http://www.w3.org/2000/svg";
    function svgEl(tag, attrs) {
        const node = document.createElementNS(SVG, tag);
        for (const [key, value] of Object.entries(attrs || {})) {
            node.setAttribute(key, String(value));
        }
        return node;
    }

    function escapeHtml(text) {
        return String(text ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
    }

    let tooltip = null;
    function showTooltip(html, x, y) {
        if (!tooltip) {
            tooltip = el("div", "rwkv-workload-tooltip");
            document.body.append(tooltip);
        }
        tooltip.innerHTML = html;
        tooltip.style.display = "block";
        tooltip.style.left = `${x + 15}px`;
        tooltip.style.top = `${y + 15}px`;
    }
    function hideTooltip() {
        if (tooltip) {
            tooltip.style.display = "none";
        }
    }

    /** renderWorkloadChart and _renderSimulationChart, for the comparison's points. */
    function renderWorkloadChart(svg, data, subgraph) {
        const bounds = BOUNDS;
        svg.replaceChildren();
        const valid = data.filter((d) => d !== undefined).sort((a, b) => a.label - b.label || a.x - b.x);
        const xs = valid.map((d) => d.x);
        const dataXMin = minOf(xs) ?? 1;
        const dataXMax = maxOf(xs) ?? 99;
        const singleX = dataXMin === dataXMax;
        const xMin = singleX ? Math.max(1, dataXMin - 1) : dataXMin;
        const xMax = singleX ? Math.min(99, dataXMax + 1) : dataXMax;
        const x = linear([xMin, xMax], [bounds.marginLeft, bounds.width - bounds.marginRight]);
        const yOf = {
            ratio: (d) => (3600 * (d.memorized - d.reviewless_end_memorized)) / d.timeCost,
            weightedRatio: (d) => (3600 * (d.weightedMemorized - d.reviewless_end_weighted_memorized)) / d.timeCost,
            time: (d) => d.timeCost / d.learnSpan,
            count: (d) => d.count / d.learnSpan,
            memorized: (d) => d.memorized,
            weightedMemorized: (d) => d.weightedMemorized,
        }[subgraph];
        const points = valid.map((d) => ({ ...d, y: yOf(d) })).filter((p) => Number.isFinite(p.y));
        const formatY = {
            ratio: (v) => `${v.toFixed(2)} net memorized cards per hour`, // (the fork's words)
            weightedRatio: (v) => `${v.toFixed(2)} net R*f(S) per hour`,
            time: (v) => plural(W.minutesPerDay, parseFloat((v / 60).toPrecision(2))),
            count: (v) => plural(W.reviewsPerDay, Math.round(v)),
            memorized: (v) => String(W.memorizedTooltip || "{} cards memorized").replace("{}", Math.round(v).toFixed(0)),
            weightedMemorized: (v) => `${v.toFixed(2)} R*f(S)`,
        }[subgraph];
        const yTickFormat = (n) => (subgraph === "time" ? timeSpan(n) : String(n));
        const xTickFormat = (n) => percent0.format(n / 100);
        if (!points.length) {
            const g = svgEl("g", { class: "no-data" });
            const text = svgEl("text", { x: bounds.width / 2, y: bounds.height / 2, "text-anchor": "middle" });
            text.textContent = T.noData;
            g.append(text);
            svg.append(g);
            svg.dataset.drawn = "0";
            return;
        }
        const baselineValue = { memorized: points[0].reviewless_end_memorized, weightedMemorized: points[0].reviewless_end_weighted_memorized }[subgraph];
        const domainBaseline = { memorized: minOf(points.map((p) => p.reviewless_end_memorized)), weightedMemorized: minOf(points.map((p) => p.reviewless_end_weighted_memorized)) }[subgraph] ?? 0;
        const higherIsBetter = !["time", "count"].includes(subgraph);
        const yMax = maxOf(points.map((p) => p.y));
        const yMin = Math.min(minOf(points.map((p) => p.y)), domainBaseline);
        const yCount = bounds.height / 50;
        const [n0, n1] = nice(yMin, yMax, yCount);
        const y = linear([n0, n1], [bounds.height - bounds.marginBottom, bounds.marginTop]);
        // axes
        const xAxis = svgEl("g", { class: "x-ticks", transform: `translate(0,${bounds.height - bounds.marginBottom})`, direction: "ltr" });
        xAxis.append(svgEl("path", { class: "domain", fill: "none", d: `M${x(xMin)},0H${x(xMax)}` }));
        for (const value of ticks(xMin, xMax, 7)) {
            const tick = svgEl("g", { class: "tick", transform: `translate(${x(value)},0)` });
            tick.append(svgEl("line", { y2: 6 }));
            const label = svgEl("text", { y: 9, dy: "0.71em", "text-anchor": "middle", fill: "currentColor" });
            label.textContent = xTickFormat(value);
            tick.append(label);
            xAxis.append(tick);
        }
        const yAxis = svgEl("g", { class: "y-ticks", transform: `translate(${bounds.marginLeft},0)`, direction: "ltr" });
        yAxis.append(svgEl("path", { class: "domain", fill: "none", d: `M0,${y(n0)}V${y(n1)}` }));
        for (const value of ticks(n0, n1, yCount)) {
            const tick = svgEl("g", { class: "tick", transform: `translate(0,${y(value)})` });
            tick.append(svgEl("line", { x2: -6 }));
            const label = svgEl("text", { x: -9, dy: "0.32em", "text-anchor": "end", fill: "currentColor" });
            label.textContent = yTickFormat(value);
            tick.append(label);
            yAxis.append(tick);
        }
        svg.append(xAxis, yAxis);
        // lines, one for each label
        const groups = new Map();
        for (const p of points) {
            const group = groups.get(p.label) || [];
            group.push(p);
            groups.set(p.label, group);
        }
        const colors = new Map(Array.from(groups.keys()).map((label, index) => {
            const engine = groups.get(label)[0].comparisonEngine;
            return [label, engine ? COLORS[engine] : ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"][index % 10]];
        }));
        const lines = svgEl("g", { class: "lines", fill: "none", "stroke-width": 1.5, "stroke-linejoin": "round", "stroke-linecap": "round" });
        for (const [label, group] of groups) {
            const d = group.map((p, i) => `${i ? "L" : "M"}${x(p.x)},${y(p.y)}`).join("");
            lines.append(svgEl("path", { "vector-effect": "non-scaling-stroke", stroke: colors.get(label), d, "data-group": label }));
        }
        svg.append(lines);
        if (baselineValue !== undefined) {
            svg.append(svgEl("line", { class: "baseline", x1: x(xMin), x2: x(xMax), y1: y(baselineValue), y2: y(baselineValue), stroke: "black", "stroke-dasharray": "5,5", "stroke-width": 1 }));
        }
        const focus = svgEl("line", { class: "focus-line", y1: bounds.marginTop, y2: bounds.height - bounds.marginBottom, stroke: "black", "stroke-width": 1, style: "opacity: 0" });
        svg.append(focus);
        const longest = Array.from(groups.values()).reduce((a, b) => (a.length > b.length ? a : b));
        const barWidth = bounds.width / longest.length;
        const hover = svgEl("g", { class: "hover-columns" });
        for (const point of longest) {
            const px = x(point.x);
            const rect = svgEl("rect", { x: px - barWidth / 2, y: bounds.marginTop, width: barWidth, height: bounds.height - bounds.marginTop - bounds.marginBottom, fill: "transparent" });
            rect.addEventListener("mousemove", (event) => {
                focus.setAttribute("x1", px);
                focus.setAttribute("x2", px);
                focus.style.opacity = 1;
                let html = `${T.desiredRetention}: ${xTickFormat(point.x)}<br>`;
                const comparisons = new Map();
                for (const [label, group] of groups) {
                    const path = svg.querySelector(`path[data-group="${label}"]`);
                    if (path && path.classList.contains("hidden")) {
                        continue;
                    }
                    const found = group.find((p) => Math.abs(x(p.x) - px) < 0.001);
                    if (!found) {
                        continue;
                    }
                    html += `<span style="color:${colors.get(label)}">■</span> ${escapeHtml(found.labelName ?? `#${label}`)}: ${escapeHtml(formatY(found.y))}<br>`;
                    if (found.comparisonEngine && found.comparisonKey) {
                        const entry = comparisons.get(found.comparisonKey) || {};
                        entry[found.comparisonEngine] = found.y;
                        entry.label = found.comparisonLabel;
                        comparisons.set(found.comparisonKey, entry);
                    }
                }
                if (higherIsBetter !== undefined) {
                    for (const c of comparisons.values()) {
                        if (c.fsrs === undefined || c.rwkv === undefined) {
                            continue;
                        }
                        const relative = rwkvRelativePerformance(c.fsrs, c.rwkv);
                        if (!relative) {
                            continue;
                        }
                        const sign = relative.change > 0 ? "+" : "";
                        html += `<strong>RWKV vs FSRS${c.label ? ` (${escapeHtml(c.label)})` : ""}: ${sign}${(relative.change * 100).toFixed(1)}%</strong><br>`;
                    }
                }
                showTooltip(html, event.pageX, event.pageY);
            });
            rect.addEventListener("mouseout", () => {
                focus.style.opacity = 0;
                hideTooltip();
            });
            hover.append(rect);
        }
        svg.append(hover);
        const legend = svgEl("g", { class: "legend", "font-family": "sans-serif", "font-size": 10, "text-anchor": "start" });
        Array.from(groups.keys()).forEach((label, i) => {
            const entry = svgEl("g", { cursor: "pointer", "data-group": label });
            const text = svgEl("text", { x: bounds.width - bounds.marginRight + 52, y: 14, dy: `${i * 1.2}em` });
            const mark = svgEl("tspan", { fill: colors.get(label) });
            mark.textContent = "■ ";
            const name = svgEl("tspan", { fill: "currentColor" });
            name.textContent = groups.get(label)[0].labelName ?? `#${label}`;
            text.append(mark, name);
            entry.append(text);
            entry.addEventListener("click", () => {
                const path = svg.querySelector(`path[data-group="${label}"]`);
                const hidden = path.classList.contains("hidden");
                path.classList.toggle("hidden", !hidden);
                path.style.display = hidden ? "" : "none";
                entry.style.opacity = hidden ? 1 : 0.5;
            });
            legend.append(entry);
        });
        svg.append(legend);
        svg.dataset.drawn = String(groups.size);
    }

    // ---- simulator-agreement.ts ----------------------------------------------------------------

    function efficiency(response, retention) {
        if (!response) {
            return undefined;
        }
        const memorized = (response.memorized || {})[retention];
        const cost = (response.cost || {})[retention];
        const baseline = response.reviewless_end_memorized;
        if (!Number.isFinite(memorized) || !Number.isFinite(cost) || !Number.isFinite(baseline) || cost <= 0) {
            return undefined;
        }
        return (3600 * (memorized - baseline)) / cost;
    }

    function change(fsrs, rwkv, retention) {
        const a = efficiency(fsrs, retention);
        const b = efficiency(rwkv, retention);
        if (a === undefined || a <= 0 || b === undefined) {
            return undefined;
        }
        return (b - a) / a;
    }

    function agreementCells(run) {
        const learners = [run.fsrsAnswers, run.rwkvAnswers];
        const targets = new Set();
        for (const learner of learners) {
            for (const score of [learner.fsrs_scored_by_fsrs, learner.rwkv_scored_by_fsrs, learner.fsrs_scored_by_rwkv, learner.rwkv_scored_by_rwkv]) {
                for (const retention of Object.keys((score && score.memorized) || {})) {
                    targets.add(Number(retention));
                }
            }
        }
        return [...targets].sort((a, b) => a - b).map((retention) => {
            const changes = learners.map((learner) => [
                change(learner.fsrs_scored_by_fsrs, learner.rwkv_scored_by_fsrs, retention),
                change(learner.fsrs_scored_by_rwkv, learner.rwkv_scored_by_rwkv, retention),
            ]);
            const values = changes.flat();
            let agreement = "unavailable";
            if (values.every((v) => v !== undefined)) {
                if (values.every((v) => v >= 0.0005)) {
                    agreement = "rwkv";
                } else if (values.every((v) => v <= -0.0005)) {
                    agreement = "fsrs";
                } else {
                    agreement = "mixed";
                }
            }
            return { retention, agreement, changes };
        });
    }

    function formatChange(value) {
        if (value === undefined) {
            return "—";
        }
        if (Math.abs(value) < 0.0005) {
            return percent1.format(0);
        }
        return `${value > 0 ? "+" : ""}${percent1.format(value)}`;
    }

    function agreementSection(runs, minimum) {
        const section = el("section", "agreement");
        section.setAttribute("aria-label", T.agreementTitle);
        section.append(el("h5", "", T.agreementTitle), el("p", "text-muted rwkv-workload-note", T.agreementHelp));
        const rows = runs.map((run) => ({ ...run, cells: new Map(agreementCells(run).map((cell) => [cell.retention, cell])) }));
        const retentions = [...new Set(rows.flatMap((row) => [...row.cells.keys()]))].filter((r) => r >= minimum).sort((a, b) => a - b);
        if (!retentions.length) {
            section.append(el("p", "", T.agreementEmpty));
            return section;
        }
        section.append(el("p", "text-muted", T.agreementMemoryOrder));
        const scroll = el("div", "agreement-scroll");
        const table = el("table");
        const head = el("tr");
        const corner = el("th", "", T.agreementRetention);
        corner.scope = "col";
        head.append(corner);
        for (const retention of retentions) {
            const th = el("th", "", `${retention}%`);
            th.scope = "col";
            head.append(th);
        }
        const thead = el("thead");
        thead.append(head);
        const tbody = el("tbody");
        for (const row of rows) {
            const tr = el("tr");
            const th = el("th", "", T.agreementRun(row.run, row.preset, row.days));
            th.scope = "row";
            tr.append(th);
            for (const retention of retentions) {
                const cell = row.cells.get(retention);
                const td = el("td", cell ? cell.agreement : "unavailable");
                if (cell) {
                    td.append(el("strong", "", T.agreement[cell.agreement]), el("div", "", T.fsrsAnswers), el("div", "", `${formatChange(cell.changes[0][0])} / ${formatChange(cell.changes[0][1])}`), el("div", "", T.rwkvAnswers), el("div", "", `${formatChange(cell.changes[1][0])} / ${formatChange(cell.changes[1][1])}`));
                } else {
                    td.textContent = "—";
                }
                tr.append(td);
            }
            tbody.append(tr);
        }
        table.append(thead, tbody);
        scroll.append(table);
        section.append(scroll);
        return section;
    }

    // ---- the window --------------------------------------------------------------------------

    const style = el("style");
    style.textContent = STYLE;
    document.head.append(style);

    const view = {
        days: 365,
        newLimit: 20,
        reviewLimit: 9999,
        maxInterval: 36500,
        reviewOrder: 0,
        newCardsIgnoreReviewLimit: false,
        smooth: false, // `smooth = !compareWorkloads`
        suspendLeeches: false,
        leechThreshold: 8,
        both: false,
        learner: FSRS,
        scorer: FSRS,
        scenario: 0,
        sample: COMPARISON_SAMPLE_LIMIT_DEFAULT,
        step: COMPARISON_TARGET_STEP_DEFAULT,
        repetitions: 1,
        agreementMinimum: 50,
        subgraph: "ratio",
    };
    let defaults = { ...view };
    let simulating = false;
    let unavailable = "";
    let runNumber = 0; // simulationNumber
    let progress = null; // { current, total }
    let byScorer = { fsrs: [[], []], rwkv: [[], []], otherFsrs: [[], []], otherRwkv: [[], []] };
    let agreementRuns = [];
    let notes = [];
    let cancelled = false;

    const modal = el("div", "modal fade rwkv-workload-modal");
    modal.id = "rwkv-workload-modal";
    modal.tabIndex = -1;
    modal.setAttribute("aria-hidden", "true");
    modal.setAttribute("aria-labelledby", "rwkv-workload-title");
    const dialog = el("div", "modal-dialog modal-xl");
    const content = el("div", "modal-content");
    const header = el("div", "modal-header");
    const title = el("h5", "modal-title", T.title);
    title.id = "rwkv-workload-title";
    const close = el("button", "btn-close");
    close.type = "button";
    close.setAttribute("aria-label", "Close");
    header.append(title, close);
    const body = el("div", "modal-body");
    const controlsBox = el("div", "comparison-controls");

    const rows = [];
    function row(make) {
        const node = make();
        rows.push(node);
        return node;
    }
    const set = (name) => (value) => {
        view[name] = value;
        api.refresh();
        draw();
    };
    const get = (name) => () => view[name];

    function selectLabel(text, id, choices, name) {
        const label = el("label", "rwkv-workload-select");
        const caption = el("span", "", text);
        const select = el("select", "form-select");
        select.id = id;
        for (const [value, shown] of choices) {
            const option = el("option", "", shown);
            option.value = String(value);
            select.append(option);
        }
        select.addEventListener("change", () => set(name)(Number(select.value)));
        label.append(caption, select);
        return { label, select, caption };
    }

    const daysRow = row(() => api.spinRow({ id: "rwkv-workload-days", title: T.daysToSimulate, min: 1, max: 100000, fallback: 365, get: get("days"), set: set("days") }));
    const fallbacks = {
        newLimit: { id: "rwkv-workload-new-limit", title: T.newLimit, min: 0, max: 9999, fallback: 20, get: get("newLimit"), set: set("newLimit") },
        reviewLimit: { id: "rwkv-workload-review-limit", title: T.reviewLimit, min: 0, max: 9999, fallback: 200, get: get("reviewLimit"), set: set("reviewLimit") },
        maxInterval: { id: "rwkv-workload-max-interval", title: T.maximumInterval, min: 1, max: 36500, fallback: 36500, get: get("maxInterval"), set: set("maxInterval") },
        newCardsIgnoreReviewLimit: { id: "rwkv-workload-ignore-review-limit", title: T.newCardsIgnoreReviewLimit, global: true, fallback: false, get: get("newCardsIgnoreReviewLimit"), set: set("newCardsIgnoreReviewLimit") },
        suspendLeeches: { id: "rwkv-workload-suspend-leeches", title: T.suspendLeeches, fallback: false, get: get("suspendLeeches"), set: set("suspendLeeches") },
        leechThreshold: { id: "rwkv-workload-leech-threshold", title: T.leechThreshold, min: 1, max: 9999, fallback: 8, get: get("leechThreshold"), set: set("leechThreshold") },
    }; // their defaults are the preset's, as in the fork (`defaultValue={$config...}`)
    const newRow = row(() => api.spinRow(fallbacks.newLimit));
    const reviewRow = row(() => api.spinRow(fallbacks.reviewLimit));
    const bothRow = row(() => api.switchRow({ id: "rwkv-workload-both", title: T.bothLearners, fallback: false, get: get("both"), set: set("both") }));
    const bothHelp = el("p", "text-muted", T.bothHelp);
    const learner = selectLabel(T.learner, "rwkv-workload-learner", [[FSRS, T.learnerFsrs], [RWKV, T.learnerRwkv]], "learner");
    const scorer = selectLabel(T.scorer, "rwkv-workload-scorer", [[FSRS, "FSRS"], [RWKV, "RWKV"]], "scorer");
    const scenario = selectLabel(T.scenario, "rwkv-workload-scenario", T.scenarios.map((text, i) => [i, text]), "scenario");
    const sampleRow = row(() => api.spinRow({ id: "rwkv-workload-sample", title: T.sample, min: 0, max: 100000, fallback: COMPARISON_SAMPLE_LIMIT_DEFAULT, get: get("sample"), set: set("sample") }));
    const stepRow = row(() => api.spinRow({ id: "rwkv-workload-step", title: T.step, min: 1, max: 70, fallback: COMPARISON_TARGET_STEP_DEFAULT, get: get("step"), set: set("step") }));
    const runsRow = row(() => api.spinRow({ id: "rwkv-workload-runs", title: T.runs, min: 1, max: 100, fallback: 1, get: get("repetitions"), set: set("repetitions") }));
    const minimumRow = row(() => api.spinRow({ id: "rwkv-workload-agreement-minimum", title: T.agreementMinimum, min: 30, max: 99, fallback: 50, get: get("agreementMinimum"), set: set("agreementMinimum") }));
    const assumptions = el("p", "text-muted rwkv-workload-note", T.assumptions);
    assumptions.id = "rwkv-workload-assumptions";
    const notesBox = el("div");
    const advanced = el("details");
    advanced.append(el("summary", "", T.advancedSettings));
    const maxRow = api.spinRow(fallbacks.maxInterval);
    const order = selectLabel(T.reviewSortOrder, "rwkv-workload-review-order", (W.reviewOrders || [[0, "Due date, then random"]]), "reviewOrder");
    const orderItem = el("div", "rwkv-plain-row");
    orderItem.append(el("div", "setting-title", T.reviewSortOrder), order.select);
    const ignoreRow = api.switchRow(fallbacks.newCardsIgnoreReviewLimit);
    const smoothRow = api.switchRow({ id: "rwkv-workload-smooth", title: T.smooth, fallback: false, get: get("smooth"), set: set("smooth") });
    const suspendRow = api.switchRow(fallbacks.suspendLeeches);
    const thresholdRow = api.spinRow(fallbacks.leechThreshold);
    advanced.append(maxRow, orderItem, ignoreRow, smoothRow, suspendRow, thresholdRow);
    const warning = el("div", "alert alert-info");
    warning.id = "rwkv-workload-unavailable";
    const buttons = el("div", "rwkv-workload-buttons");
    const simulateButton = el("button", "btn btn-primary", T.simulate);
    simulateButton.type = "button";
    simulateButton.id = "rwkv-workload-simulate";
    const clearButton = el("button", "btn btn-primary", T.clear);
    clearButton.type = "button";
    clearButton.id = "rwkv-workload-clear";
    const saveButton = el("button", "btn btn-primary", T.save);
    saveButton.type = "button";
    saveButton.id = "rwkv-workload-save";
    const processing = el("span", "", T.processing);
    processing.id = "rwkv-workload-processing";
    const progressBox = el("div", "simulator-progress");
    progressBox.id = "rwkv-workload-progress";
    const progressText = el("div");
    const bar = el("div", "progress");
    bar.setAttribute("role", "progressbar");
    bar.setAttribute("aria-valuemin", "0");
    bar.setAttribute("aria-valuemax", "100");
    const barFill = el("div", "progress-bar");
    bar.append(barFill);
    const cancelButton = el("button", "btn btn-secondary btn-sm", T.cancel);
    cancelButton.type = "button";
    cancelButton.id = "rwkv-workload-cancel";
    progressBox.append(progressText, bar, cancelButton);
    buttons.append(simulateButton, clearButton, saveButton, processing, progressBox);
    controlsBox.append(daysRow, newRow, reviewRow, bothRow, bothHelp, learner.label, scorer.label, scenario.label, sampleRow, stepRow, runsRow, minimumRow, assumptions, notesBox, advanced, warning, buttons);
    const agreementBox = el("div");
    agreementBox.id = "rwkv-workload-agreement";
    const graph = el("div", "rwkv-workload-graph");
    const radios = el("div", "radio-group");
    for (const [value, text] of T.radios) {
        const label = el("label");
        const input = el("input");
        input.type = "radio";
        input.name = "rwkv-workload-subgraph";
        input.value = value;
        input.addEventListener("change", () => input.checked && set("subgraph")(value));
        label.append(input, " " + text);
        radios.append(label);
    }
    const answerNote = el("p", "text-muted", T.graphAnswerNote);
    const svgBox = el("div", "svg-container");
    const svg = svgEl("svg", { class: "rwkv-workload-chart", viewBox: `0 0 ${BOUNDS.width} ${BOUNDS.height}` });
    svgBox.append(svg);
    const matchedHelp = el("p", "text-muted rwkv-workload-note", T.matchedHelp);
    const savingsBox = el("div");
    savingsBox.id = "rwkv-workload-savings";
    graph.append(radios, answerNote, svgBox, matchedHelp, savingsBox);
    body.append(controlsBox, agreementBox, graph);
    content.append(header, body);
    dialog.append(content);
    modal.append(dialog);
    document.body.append(modal);

    // ---- drawing what there is -----------------------------------------------------------------

    function visible(primary, other, learnerShown) {
        const paired = new Map(agreementRuns.map((run) => [run.run, run.graphLearner]));
        const original = (point) => paired.get(Math.floor(point.label / 1000));
        return [
            ...primary.filter((p) => original(p) === undefined || original(p) === learnerShown),
            ...other.filter((p) => original(p) !== undefined && original(p) !== learnerShown),
        ];
    }

    function draw() {
        const showBoth = view.both;
        bothHelp.style.display = showBoth ? "" : "none";
        learner.caption.textContent = showBoth ? T.graphLearner : T.learner;
        minimumRow.style.display = showBoth || agreementRuns.length ? "" : "none";
        thresholdRow.style.display = view.suspendLeeches ? "" : "none";
        learner.select.value = String(view.learner);
        scorer.select.value = String(view.scorer);
        scenario.select.value = String(view.scenario);
        order.select.value = String(view.reviewOrder);
        for (const input of radios.querySelectorAll("input")) {
            input.checked = input.value === view.subgraph;
        }
        warning.textContent = unavailable;
        warning.style.display = unavailable ? "" : "none";
        simulateButton.disabled = !!unavailable || simulating;
        processing.style.display = simulating ? "" : "none";
        const pct = progress && progress.total ? Math.min(100, Math.max(0, (progress.current / progress.total) * 100)) : undefined;
        progressBox.style.display = simulating && pct !== undefined ? "" : "none";
        if (pct !== undefined) {
            progressText.textContent = T.progress(pct, progress.current, progress.total);
            bar.setAttribute("aria-valuenow", String(pct));
            barFill.style.width = `${pct}%`;
        }
        notesBox.replaceChildren(...notes.map((note) => el("div", "text-muted", note.text)));
        agreementBox.replaceChildren(...(agreementRuns.length ? [agreementSection(agreementRuns, view.agreementMinimum)] : []));
        answerNote.style.display = agreementRuns.length ? "" : "none";
        const fsrsPoints = visible(byScorer.fsrs[view.scorer], byScorer.otherFsrs[view.scorer], view.learner);
        const rwkvPoints = visible(byScorer.rwkv[view.scorer], byScorer.otherRwkv[view.scorer], view.learner);
        const render = view.smooth ? [...smoothPointsByLabel(fsrsPoints, 7), ...smoothPointsByLabel(rwkvPoints, 7)] : [...fsrsPoints, ...rwkvPoints];
        renderWorkloadChart(svg, render, view.subgraph);
        const savings = rwkvSameMemorizedSavings([...fsrsPoints, ...rwkvPoints]);
        matchedHelp.style.display = render.length ? "" : "none";
        savingsBox.replaceChildren();
        if (render.length) {
            if (savings.length) {
                const table = el("table", "rwkv-workload-table");
                for (const { label, value } of savings) {
                    const tr = el("tr");
                    tr.append(el("td", "", label), el("td", "", value));
                    table.append(tr);
                }
                savingsBox.append(table);
            } else {
                savingsBox.append(el("p", "text-muted", T.noMatch));
            }
        }
        window.rwkvReviewWorkload.shown = { points: render.length, savings, notes: notes.map((n) => n.text), agreement: agreementRuns.length };
    }

    // ---- the runs (SimulatorModal.svelte simulateWorkload) -------------------------------------

    function pointsFromResponses(responses, run, engine, learnSpan) {
        let offset = 0;
        return responses.flatMap(({ name, response }, responseIndex) => {
            offset += 1;
            const label = run * 1000 + offset * 2 + (engine === "rwkv" ? 1 : 0);
            const comparisonLabel = `${name.replace(/\s+\((?:Fixed DR|RWKV)\)(\))?$/, "$1")} (run ${run})`;
            return Object.entries(response.memorized || {}).map(([dr, memorized]) => ({
                x: parseInt(dr, 10),
                timeCost: (response.cost || {})[dr],
                memorized,
                weightedMemorized: (response.weighted_memorized || {})[dr],
                reviewless_end_memorized: response.reviewless_end_memorized,
                reviewless_end_weighted_memorized: response.reviewless_end_weighted_memorized,
                count: (response.review_count || {})[dr] ?? 0,
                label,
                labelName: `${name} (run ${run})`,
                learnSpan,
                comparisonEngine: engine,
                comparisonKey: `${run}:${responseIndex}:0`,
                comparisonLabel,
            }));
        });
    }

    function requestValues() {
        return {
            days_to_simulate: view.days,
            new_limit: view.newLimit,
            review_limit: view.reviewLimit,
            max_interval: view.maxInterval,
            review_order: view.reviewOrder,
            new_cards_ignore_review_limit: view.newCardsIgnoreReviewLimit,
            suspend_after_lapse_count: view.suspendLeeches ? view.leechThreshold : null,
            rwkv_workload_sample_limit: view.sample,
            rwkv_workload_target_step: view.step,
            rwkv_workload_state_update_interval: 1,
            rwkv_comparison: { learner: view.learner, scenario: view.scenario, repetitions: view.repetitions, compare_both_learners: view.both },
        };
    }

    async function runJob(index, values) {
        const started = await ask("start", { index, request: values });
        if (!started || started.error) {
            throw new Error((started && started.error) || "the simulation could not be started");
        }
        while (true) {
            await delay(POLL_MS);
            const state = await ask("poll", {});
            if (state && state.total && simulating) {
                progress = { current: state.current, total: state.total };
                draw();
            }
            if (!state || state.done) {
                if (!state || state.error) {
                    throw new Error((state && state.error) || "something went wrong");
                }
                return state.result;
            }
        }
    }

    async function simulate() {
        if (simulating) {
            return;
        }
        simulating = true;
        cancelled = false;
        progress = undefined;
        draw();
        if (!(await refreshAvailability())) {
            simulating = false;
            draw();
            return;
        }
        const values = requestValues();
        const presets = (await ask("presets", {})) || [];
        const fsrsResponses = [[], []];
        const rwkvResponses = [[], []];
        const otherFsrs = [[], []];
        const otherRwkv = [[], []];
        const agreements = [];
        try {
            for (let index = 0; index < presets.length; index++) {
                const name = presets[index].name;
                const result = await runJob(index, values);
                const fsrsScores = [result.fsrs_scored_by_fsrs, result.fsrs_scored_by_rwkv];
                const rwkvScores = [result.rwkv_scored_by_fsrs, result.rwkv_scored_by_rwkv];
                if (fsrsScores.some((s) => !s) || rwkvScores.some((s) => !s)) {
                    throw new Error(T.bothScorers);
                }
                const plain = name.replace(/\s+\(RWKV\)$/, "");
                if (values.rwkv_comparison.compare_both_learners) {
                    const other = result.other_learner;
                    if (!other || !other.fsrs_scored_by_fsrs || !other.rwkv_scored_by_fsrs || !other.fsrs_scored_by_rwkv || !other.rwkv_scored_by_rwkv) {
                        throw new Error(T.bothAnswers);
                    }
                    const primaryIsRwkv = values.rwkv_comparison.learner === RWKV;
                    agreements.push({ run: runNumber + 1, preset: plain, days: values.days_to_simulate, graphLearner: values.rwkv_comparison.learner, fsrsAnswers: primaryIsRwkv ? other : result, rwkvAnswers: primaryIsRwkv ? result : other });
                    for (let s = 0; s < 2; s++) {
                        otherFsrs[s].push({ name: name.replace(/\s+\(RWKV\)$/, " (Fixed DR)"), response: s === 0 ? other.fsrs_scored_by_fsrs : other.fsrs_scored_by_rwkv });
                        otherRwkv[s].push({ name, response: s === 0 ? other.rwkv_scored_by_fsrs : other.rwkv_scored_by_rwkv });
                    }
                }
                for (let s = 0; s < 2; s++) {
                    fsrsResponses[s].push({ name: name.replace(/\s+\(RWKV\)$/, " (Fixed DR)"), response: fsrsScores[s] });
                    rwkvResponses[s].push({ name, response: rwkvScores[s] });
                }
                let learnerText = values.rwkv_comparison.learner === RWKV ? T.learnerRwkv : T.learnerFsrs;
                if (values.rwkv_comparison.compare_both_learners) {
                    learnerText = T.bothRunLearner;
                }
                notes = [...notes, {
                    run: runNumber + 1,
                    text: T.runDetails({
                        run: String(runNumber + 1), preset: name, learner: learnerText,
                        scenario: T.scenariosShort[values.rwkv_comparison.scenario] || T.scenariosShort[0],
                        sampled: String(result.sampled_cards), total: result.total_cards, estimated: String(result.estimated_fsrs_states),
                        background: String(result.background_reviews), days: values.days_to_simulate, runs: String(values.rwkv_comparison.repetitions), step: String(values.rwkv_workload_target_step),
                    }),
                }];
                draw();
            }
        } catch (error) {
            if (!cancelled) {
                window.alert(String(error));
            }
        } finally {
            simulating = false;
            progress = undefined;
            if (fsrsResponses[0].length && rwkvResponses[0].length) {
                runNumber += 1;
                for (let s = 0; s < 2; s++) {
                    byScorer.fsrs[s] = byScorer.fsrs[s].concat(pointsFromResponses(fsrsResponses[s], runNumber, "fsrs", values.days_to_simulate));
                    byScorer.rwkv[s] = byScorer.rwkv[s].concat(pointsFromResponses(rwkvResponses[s], runNumber, "rwkv", values.days_to_simulate));
                    byScorer.otherFsrs[s] = byScorer.otherFsrs[s].concat(pointsFromResponses(otherFsrs[s], runNumber, "fsrs", values.days_to_simulate));
                    byScorer.otherRwkv[s] = byScorer.otherRwkv[s].concat(pointsFromResponses(otherRwkv[s], runNumber, "rwkv", values.days_to_simulate));
                }
                agreementRuns = [...agreementRuns, ...agreements];
            }
            window.rwkvReviewWorkload.runs = runNumber;
            draw();
        }
    }

    function clearSimulation() {
        const last = runNumber;
        agreementRuns = agreementRuns.filter((run) => run.run !== last);
        notes = notes.filter((note) => note.run !== last);
        for (const key of Object.keys(byScorer)) {
            byScorer[key] = byScorer[key].map((points) => points.filter((p) => Math.floor(p.label / 1000) !== last));
        }
        runNumber = Math.max(0, runNumber - 1);
        window.rwkvReviewWorkload.runs = runNumber;
        draw();
    }

    async function refreshAvailability() {
        try {
            const reply = await ask("available", {});
            unavailable = reply && reply.available === false ? String(reply.message || "") : "";
        } catch (_) {
            unavailable = "";
        }
        draw();
        return !unavailable;
    }

    async function saveToPreset() {
        if (!window.confirm(T.saveConfirm)) {
            return;
        }
        const done = api.setPageValues
            ? await api.setPageValues({
                newPerDay: view.newLimit,
                reviewsPerDay: view.reviewLimit,
                maximumReviewInterval: view.maxInterval,
                newCardsIgnoreReviewLimit: view.newCardsIgnoreReviewLimit,
                reviewOrder: view.reviewOrder,
                suspendLeeches: view.suspendLeeches,
                leechThreshold: view.leechThreshold,
            })
            : {};
        window.rwkvReviewWorkload.saved = done;
    }

    function presetName() {
        const label = document.querySelector(".button-bar .select-container .label");
        const shown = label ? label.textContent.trim() : "";
        const at = shown.lastIndexOf(" (");
        return at > 0 ? shown.slice(0, at) : shown;
    }

    async function open() {
        document.activeElement && document.activeElement.blur && document.activeElement.blur();
        try {
            const given = await ask("defaults", { preset: presetName() });
            if (given && !given.error) {
                for (const [name, o] of Object.entries(fallbacks)) {
                    if (name in given) {
                        o.fallback = given[name];
                    }
                }
                defaults = { ...view, ...given, reviewLimit: 9999 }; // the fork's button: `reviewLimit = 9999`
                if (!openedOnce) {
                    Object.assign(view, defaults);
                } else {
                    view.reviewLimit = 9999;
                }
            }
        } catch (error) {
            report(error);
        }
        openedOnce = true;
        api.refresh();
        draw();
        openModal(modal);
        void refreshAvailability();
    }
    let openedOnce = false;

    function cancel() {
        if (simulating) {
            cancelled = true;
            globalThis.pycmd(`${init.prefix}workload:cancel:{}`);
        }
    }

    simulateButton.addEventListener("click", () => void simulate());
    clearButton.addEventListener("click", clearSimulation);
    saveButton.addEventListener("click", () => void saveToPreset().catch(report));
    cancelButton.addEventListener("click", cancel);
    close.addEventListener("click", () => {
        cancel();
        closeModal(modal);
    });
    const observer = new MutationObserver(() => {
        if (!modal.classList.contains("show")) {
            cancel(); // closed by Escape or a click beside it
            hideTooltip();
        }
    });
    observer.observe(modal, { attributes: true, attributeFilter: ["class"] });

    // ---- the button in RWKV's "Advanced" (RwkvOptions.svelte) ------------------------------------

    const advancedSection = document.getElementById("rwkv-advanced");
    const heading = el("h2", "rwkv-subheading", T.compare);
    heading.id = "rwkv-compare-heading";
    const holder = el("div", "d-flex flex-wrap gap-2 rwkv-buttons");
    const button = el("button", "btn btn-outline-primary", T.button);
    button.type = "button";
    button.id = "rwkv-compare";
    button.addEventListener("click", (event) => {
        event.preventDefault();
        void open();
    });
    holder.append(button);
    if (advancedSection) {
        advancedSection.append(heading, holder);
    }

    window.rwkvReviewWorkload = { modal, view, open, simulate, clearSimulation, cancel, draw, runs: 0, shown: null, rows: { daysRow, newRow, reviewRow, maxRow, thresholdRow } };
    draw();
}
