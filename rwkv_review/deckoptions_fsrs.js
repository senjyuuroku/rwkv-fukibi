/* The fork's FSRS-6 tools in Anki's deck options page.
 *
 * Started by deckoptions.js once its settings are in place. Wording, places
 * and stored keys are the fork's (ts/routes/deck-options: FsrsOptions.svelte,
 * FsrsOptionsOuter.svelte, ApplyScheduleModal.svelte, MaximumIntervalInputRow.svelte,
 * apply-schedule.ts, optimize-comparison.ts, custom-decay-table.ts,
 * fsrs-search-settings.ts, minimum-interval.ts; ftl/core/deck-config.ftl):
 *
 *   FSRS header   "Apply Schedule to All Presets", with the fork's window
 *   FSRS          "New card intervals at graduation", before the parameters;
 *                 "Optimize Search Filter" over Anki's search field, and
 *                 "Evaluation Search Filter" (the preset's
 *                 `fsrsEvaluationSearch`); "Check Health" after "Optimize";
 *                 after an optimisation, the fork's "Optimization Result"
 *   Advanced      "Maximum interval" as text: 1d, 1w, 1m, 1y (stored in days)
 *
 * What the page computes in Anki's backend is asked of the add-on
 * (deckoptions.py, fsrs_tools.py): the intervals of the table, the
 * comparison after "Optimize" (the page's own request, marked by a header),
 * "Check Health" and the decay table. "Apply Schedule to All Presets" is
 * applied by the add-on to what the page saves. FSRS-7 is not offered.
 */
function rwkvReviewFsrsTools(api) {
    "use strict";
    if (window.rwkvReviewFsrsToolsLoaded) {
        return;
    }
    window.rwkvReviewFsrsToolsLoaded = true;

    const { init, root, el, report, openModal, closeModal } = api;
    const ANKI = api.anki || {};
    const HEADER = "Rwkv-Fukibi-Fsrs";
    const TEXT = {
        applySchedule: "Apply Schedule to All Presets",
        applyDescription: "Choose what to copy from the current preset. Click Save in Deck Options to save the changes.",
        copy: [
            ["scheduler", "Scheduler", "The selected review scheduler."],
            ["retention", "Desired Retention", "The preset's desired retention. Deck-specific retention overrides remain unchanged."],
            ["fallback", "Fallback", "The due-date calculator for RWKV-Instant presets. Other review schedulers calculate their own due dates."],
            ["settings", "Settings", "FSRS and RWKV preset model settings, including parameters, interval limits, optimization options, Dynamic DR, and repeat spacing."],
        ],
        apply: "Apply",
        newCardIntervals: "New card intervals at graduation",
        currentDr: "Current DR",
        selectedDr: "Selected DR",
        followUps: ["Again -> Good", "Again -> Again", "Good -> Again", "Good -> Good"],
        optimizeSearch: "Optimize Search Filter",
        evaluationSearch: "Evaluation Search Filter",
        checkHealth: "Check Health",
        result: "Optimization Result",
        metric: "Metric",
        current: "Current",
        optimized: "Optimized",
        delta: "Delta",
        logLoss: "Log loss",
        rmse: "RMSE (bins)",
        decayTable: "Load Custom Decay Table",
        decay: "Decay",
        baseline: "(optimized)",
        keep: "Keep Current",
        use: "Use Optimized",
    };
    // custom-decay-table.ts
    const DECAYS = [0.1, 0.15, 0.2, 0.25, 0.35, 0.4];
    const EVALUATION_SEARCH = "fsrsEvaluationSearch";
    const COPY_ICON = "M19,21H8V7H19M19,5H8A2,2 0 0,0 6,7V21A2,2 0 0,0 8,23H19A2,2 0 0,0 21,21V7A2,2 0 0,0 19,5M16,1H4A2,2 0 0,0 2,3V17H4V3H16V1Z";

    const STYLE = `
button.rwkv-apply-schedule { align-items: center; background: transparent; border: 0; border-radius: 0.25rem; box-shadow: none; color: var(--border-focus); cursor: pointer; display: inline-flex; font-size: 0.75rem; gap: 0.375rem; margin: 0; min-height: 2rem; padding: 0.25rem 0; text-align: start; }
button.rwkv-apply-schedule:hover { background: transparent; text-decoration: underline; }
button.rwkv-apply-schedule:focus-visible { outline: 2px solid var(--border-focus) !important; outline-offset: 2px; }
.rwkv-copy-icon { display: inline-flex; fill: currentColor; flex-shrink: 0; height: 0.875rem; width: 0.875rem; }
.rwkv-copy-icon svg { height: 100%; width: 100%; }
@media (pointer: coarse) { button.rwkv-apply-schedule { min-height: 44px; } }
.rwkv-copy-option label { line-height: inherit; }
.rwkv-copy-option input { margin-inline-end: 0.25rem; }
.rwkv-copy-option p { color: var(--fg-subtle); font-size: 0.85rem; margin: 0.25rem 0 0.75rem; }
.rwkv-inline-heading { align-items: center; display: flex; flex-wrap: wrap; gap: 0.5rem 1rem; justify-content: space-between; margin-bottom: 1rem; }
.rwkv-inline-heading h1 { border: 0 !important; font-size: 1.5rem; margin: 0; padding: 0 !important; }
.rwkv-inline-heading .help-badge { position: static !important; }
.rwkv-interval-preview { margin-bottom: 0.75rem; overflow-x: auto; }
.rwkv-interval-preview-title { font-weight: 600; margin-bottom: 0.375rem; }
.rwkv-interval-preview-table { border-collapse: collapse; font-size: 0.9rem; width: 100%; }
.rwkv-interval-preview-table th, .rwkv-interval-preview-table td { border: 1px solid var(--border); padding: 0.35rem 0.5rem; text-align: left; white-space: nowrap; }
.rwkv-interval-preview-table thead th { background: var(--canvas-elevated); }
.rwkv-interval-preview-table tr.interval-again th, .rwkv-interval-preview-table tr.interval-again td { color: var(--fg-red, #b42318); }
.rwkv-interval-preview-table tr.interval-hard th, .rwkv-interval-preview-table tr.interval-hard td { color: var(--fg-orange, #b54708); }
.rwkv-interval-preview-table tr.interval-good th, .rwkv-interval-preview-table tr.interval-good td { color: var(--fg-green, #027a48); }
.rwkv-interval-preview-table tr.interval-easy th, .rwkv-interval-preview-table tr.interval-easy td { color: var(--fg-light-green, #12b76a); }
.rwkv-optimization-popup-backdrop { align-items: center; background: rgba(0, 0, 0, 0.45); display: flex; inset: 0; justify-content: center; padding: 1rem; position: fixed; z-index: 1060; }
.rwkv-optimization-popup { background: var(--canvas); border: 1px solid var(--border); border-radius: 0.5rem; box-shadow: 0 0.75rem 2.25rem rgba(0, 0, 0, 0.2); max-width: calc(100vw - 2rem); overflow-x: auto; width: min(760px, 95vw); }
.rwkv-optimization-popup-header { font-weight: 700; padding: 0.75rem 1rem 0.5rem; }
.rwkv-optimization-popup-table { border-collapse: collapse; font-size: 0.9rem; margin: 0 1rem 0.75rem; width: calc(100% - 2rem); }
.rwkv-optimization-popup-table th, .rwkv-optimization-popup-table td { border: 1px solid var(--border); padding: 0.35rem 0.5rem; text-align: right; white-space: nowrap; }
.rwkv-optimization-popup-table th:first-child, .rwkv-optimization-popup-table td:first-child { text-align: left; }
.rwkv-optimization-popup-footer { display: flex; gap: 0.5rem; justify-content: flex-end; padding: 0 1rem 1rem; }
.rwkv-optimization-popup-actions { padding: 0 1rem 0.25rem; }
.rwkv-optimization-popup .btn { margin-bottom: 0.375rem; }
.rwkv-optimize-delta.better { color: var(--fg-green, #027a48); font-weight: 600; }
.rwkv-optimize-delta.worse { color: var(--fg-red, #b42318); font-weight: 600; }
.rwkv-optimize-delta.equal { color: var(--fg, inherit); }
input.rwkv-maximum-interval { -webkit-appearance: none; appearance: none; width: 100%; }
`;

    // ---- talking to the add-on --------------------------------------------------------

    const waiting = {};
    let asked = 0;

    function send(kind, values, callback) {
        const message = `${init.prefix}fsrs:${kind}:${JSON.stringify(values || {})}`;
        if (callback) {
            globalThis.pycmd(message, callback);
        } else {
            globalThis.pycmd(message);
        }
    }

    /** A request whose answer comes later (`rwkvReviewFsrsReply`). */
    function ask(kind, values) {
        const id = ++asked;
        return new Promise((resolve) => {
            waiting[id] = resolve;
            send(kind, Object.assign({ id }, values));
        });
    }

    window.rwkvReviewFsrsReply = (id, result) => {
        const resolve = waiting[id];
        delete waiting[id];
        if (resolve) {
            resolve(result);
        }
    };

    // ---- the page ----------------------------------------------------------------------

    const column = root ? root.querySelector(".container-columns > div") : null;
    const sections = column ? Array.from(column.children).filter((node) => node.classList.contains("row-columns")) : [];
    const fsrsSection = sections.find((section) => {
        const h1 = section.querySelector("h1");
        return h1 && h1.textContent.trim() === "FSRS";
    }) || sections[4] || null;

    function titled(text) {
        if (!root || !text) {
            return null;
        }
        const title = Array.from(root.querySelectorAll(".setting-title")).find((node) => !node.closest(".modal") && node.textContent.trim() === text);
        return title ? title.closest(".item") : null;
    }

    function presetName() {
        const label = document.querySelector(".button-bar .select-container .label");
        const shown = label ? label.textContent.trim() : "";
        const at = shown.lastIndexOf(" (");
        return at > 0 ? shown.slice(0, at) : shown;
    }

    function paramsArea() {
        return fsrsSection ? fsrsSection.querySelector("textarea") : null;
    }

    function readParams(text) {
        const values = String(text || "").replace(/ /g, "").split(",").filter((part) => part).map(Number);
        return values.every((value) => Number.isFinite(value)) ? values : null;
    }

    function retentionInput() {
        if (!fsrsSection) {
            return null;
        }
        return Array.from(fsrsSection.querySelectorAll(".spin-box input")).find((input) => !input.closest(".modal")) || null;
    }

    function searchInput() {
        if (!fsrsSection) {
            return null;
        }
        return Array.from(fsrsSection.querySelectorAll("input[type=text]")).find((input) => !input.closest(".modal") && !input.closest("[id^=rwkv]") && !input.classList.contains("rwkv-evaluation-search") && (input.placeholder || "").startsWith("preset:")) || null;
    }

    function stepsText(title) {
        const item = titled(title);
        const input = item ? item.querySelector("input[type=text]") : null;
        return input ? input.value : null;
    }

    function maximumInput() {
        const item = titled(ANKI.maximumInterval);
        return item ? item.querySelector(".spin-box input") : null;
    }

    function ignoreBefore() {
        const input = root ? root.querySelector("input[type=date]") : null;
        const value = input ? input.value : "";
        return value && value !== "1970-01-01" ? value : "";
    }

    function evaluationSearch() {
        const value = api.data()[EVALUATION_SEARCH];
        return typeof value === "string" ? value : "";
    }

    function optimizeSearch() {
        const input = searchInput();
        return input ? input.value || input.placeholder : "";
    }

    const style = el("style");
    style.textContent = STYLE;
    document.head.append(style);

    // ---- what the page asks of Anki's backend --------------------------------------------

    let suppress = null; // the page's own message after an optimisation that the fork does not show

    const fsrsAlert = (message) => {
        if (suppress && Date.now() < suppress.until && String(message) === suppress.text) {
            suppress = null;
            return;
        }
        fsrsAlert.page(message);
    };
    fsrsAlert.page = window.alert.bind(window); // what shows a message (the tests read it here)
    window.alert = fsrsAlert;

    const pageFetch = window.fetch;
    window.fetch = function (input, options) {
        const url = typeof input === "string" ? input : input && input.url;
        const call = url ? String(url).split("?")[0].split("/").pop() : "";
        if (call === "computeFsrsParams" || call === "evaluateParamsLegacy") {
            const headers = new Headers((options && options.headers) || undefined);
            headers.set(HEADER, encodeURIComponent(JSON.stringify({ evaluationSearch: evaluationSearch() })));
            const marked = Object.assign({}, options || {}, { headers });
            return pageFetch.call(this, input, marked).then((response) => {
                const comparison = response.headers.get(HEADER);
                if (comparison) {
                    try {
                        compared(JSON.parse(decodeURIComponent(comparison)));
                    } catch (error) {
                        report(error);
                    }
                }
                return response;
            });
        }
        return pageFetch.apply(this, arguments);
    };

    // ---- "Optimization Result" (FsrsOptions.svelte, optimize-comparison.ts) ----------------

    const metric = (value) => value.toFixed(4);
    const delta = (value) => (value === 0 ? "0.0000" : `${value > 0 ? "+" : ""}${value.toFixed(4)}`);
    const percent = (oldValue, newValue) => {
        if (oldValue === 0) {
            return newValue === 0 ? 0 : undefined;
        }
        return ((newValue - oldValue) / oldValue) * 100;
    };
    const percentText = (value) => {
        if (value === undefined) {
            return "n/a";
        }
        return value === 0 ? "0.00%" : `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
    };
    const deltaClass = (value) => (value < 0 ? "better" : value > 0 ? "worse" : "equal");

    function deltaCell(oldValue, newValue) {
        const change = newValue - oldValue;
        return el("td", `rwkv-optimize-delta ${deltaClass(change)}`, `${delta(change)} (${percentText(percent(oldValue, newValue))})`);
    }

    function table(head, rows) {
        const box = el("table", "rwkv-optimization-popup-table");
        const top = el("thead");
        const line = el("tr");
        for (const text of head) {
            line.append(el("th", "", text));
        }
        top.append(line);
        const body = el("tbody");
        for (const cells of rows) {
            const row = el("tr");
            row.append(...cells);
            body.append(row);
        }
        box.append(top, body);
        return box;
    }

    let shownComparison = null;

    /** Writes parameters into the page's own field, as typing them would. */
    function setParams(params) {
        const area = paramsArea();
        if (!area) {
            return false;
        }
        area.value = params.map(String).join(", ");
        area.dispatchEvent(new FocusEvent("blur"));
        return true;
    }

    function compared(comparison) {
        window.rwkvReviewFsrsLast = comparison; // (for the tests)
        // the page now says the parameters are optimal: they are left as they are until chosen
        suppress = { text: ANKI.optimal, until: Date.now() + 10000 };
        if (comparison.healthCheckPassed === true) {
            setTimeout(() => window.alert(ANKI.goodFit), 200);
        }
        showComparison(comparison);
    }

    function showComparison(comparison) {
        closeComparison();
        const backdrop = el("div", "rwkv-optimization-popup-backdrop");
        backdrop.id = "rwkv-optimization-result";
        const popup = el("div", "rwkv-optimization-popup");
        const { current, optimized } = comparison;
        popup.append(
            el("div", "rwkv-optimization-popup-header", TEXT.result),
            table([TEXT.metric, TEXT.current, TEXT.optimized, TEXT.delta], [
                [el("th", "", TEXT.logLoss), el("td", "", metric(current.logLoss)), el("td", "", metric(optimized.logLoss)), deltaCell(current.logLoss, optimized.logLoss)],
                [el("th", "", TEXT.rmse), el("td", "", metric(current.rmseBins)), el("td", "", metric(optimized.rmseBins)), deltaCell(current.rmseBins, optimized.rmseBins)],
            ]),
        );
        const actions = el("div", "rwkv-optimization-popup-actions");
        const load = el("button", "btn btn-outline-primary", TEXT.decayTable);
        load.type = "button";
        load.id = "rwkv-decay-table";
        const params = comparison.optimizedParams || [];
        load.disabled = !(params.length > 0 && params.length < 34);
        actions.append(load);
        const decayBox = el("div");
        load.addEventListener("click", async () => {
            load.disabled = true;
            load.textContent = ANKI.processing || "Processing...";
            const reply = await ask("decay", { search: comparison.search, ignoreBeforeMs: comparison.ignoreRevlogsBeforeMs, params, decays: DECAYS });
            load.disabled = false;
            load.textContent = TEXT.decayTable;
            if (!reply || reply.error) {
                if (reply && !reply.interrupted) {
                    window.alert(reply.error);
                }
                return;
            }
            const rows = [{ decay: params[params.length - 1] || 0, baseline: true, logLoss: optimized.logLoss, rmseBins: optimized.rmseBins }, ...reply.rows];
            decayBox.replaceChildren(table([TEXT.decay, TEXT.logLoss, TEXT.delta, TEXT.rmse, TEXT.delta], rows.map((row) => [
                el("th", "", `${row.decay.toFixed(2)}${row.baseline ? ` ${TEXT.baseline}` : ""}`),
                el("td", "", metric(row.logLoss)),
                deltaCell(optimized.logLoss, row.logLoss),
                el("td", "", metric(row.rmseBins)),
                deltaCell(optimized.rmseBins, row.rmseBins),
            ])));
        });
        const footer = el("div", "rwkv-optimization-popup-footer");
        const keep = el("button", "btn btn-secondary", TEXT.keep);
        keep.type = "button";
        keep.id = "rwkv-keep-current";
        keep.addEventListener("click", closeComparison);
        const use = el("button", "btn btn-primary", TEXT.use);
        use.type = "button";
        use.id = "rwkv-use-optimized";
        use.addEventListener("click", () => {
            setParams(params);
            closeComparison();
        });
        footer.append(keep, use);
        popup.append(actions, decayBox, footer);
        backdrop.append(popup);
        document.body.append(backdrop);
        shownComparison = backdrop;
    }

    function closeComparison() {
        if (shownComparison) {
            shownComparison.remove();
            shownComparison = null;
        }
    }

    // ---- "Optimize Search Filter", "Evaluation Search Filter", "Check Health" ---------------

    function searchFilters() {
        const input = searchInput();
        const box = input ? input.closest(".config-input") : null;
        if (!box || document.getElementById("rwkv-evaluation-search")) {
            return;
        }
        const pattern = fsrsSection.querySelector(".setting-title");
        const title = (text) => {
            const node = pattern ? pattern.cloneNode(false) : el("div", "setting-title");
            node.textContent = text;
            node.classList.add("rwkv-search-title");
            return node;
        };
        const own = box.cloneNode(true);
        const revert = own.querySelector(".revert");
        if (revert) {
            revert.replaceChildren();
        }
        const evaluation = own.querySelector("input");
        evaluation.id = "rwkv-evaluation-search";
        evaluation.classList.add("rwkv-evaluation-search");
        evaluation.value = evaluationSearch();
        evaluation.addEventListener("input", () => {
            // fsrs-search-settings.ts: written only when it changes what is read
            const value = evaluation.value;
            if (value !== evaluationSearch()) {
                api.store().update((current) => Object.assign({}, current || {}, { [EVALUATION_SEARCH]: value }));
            }
        });
        box.before(title(TEXT.optimizeSearch));
        box.after(title(TEXT.evaluationSearch), own);
        api.onRefresh(() => {
            if (document.activeElement !== evaluation) {
                evaluation.value = evaluationSearch();
            }
        });
        ticks.push(() => {
            const page = searchInput();
            if (page && evaluation.placeholder !== page.placeholder) {
                evaluation.placeholder = page.placeholder;
            }
        });
    }

    let checking = false;

    function checkHealthButton() {
        const optimize = fsrsSection ? Array.from(fsrsSection.querySelectorAll("button.btn")).find((button) => !button.closest(".modal") && button.textContent.trim() === ANKI.optimize) : null;
        if (!optimize || document.getElementById("rwkv-check-health")) {
            return;
        }
        const button = el("button", optimize.className, TEXT.checkHealth);
        button.type = "button";
        button.id = "rwkv-check-health";
        const show = () => {
            button.classList.toggle("btn-warning", checking);
            button.classList.toggle("btn-primary", !checking);
            button.textContent = checking ? ANKI.cancel || "Cancel" : TEXT.checkHealth;
        };
        button.addEventListener("click", async () => {
            if (checking) {
                send("abort");
                return;
            }
            document.activeElement && document.activeElement.blur && document.activeElement.blur();
            checking = true;
            show();
            const reply = await ask("health", {
                preset: presetName(),
                search: evaluationSearch().trim() || optimizeSearch(),
                ignoreBefore: ignoreBefore(),
                relearnSteps: stepsText(ANKI.relearningSteps),
            });
            checking = false;
            show();
            if (!reply || reply.error) {
                if (reply && !reply.interrupted) {
                    window.alert(reply.error);
                }
                return;
            }
            setTimeout(() => window.alert(`Log loss: ${reply.logLoss.toFixed(4)}, RMSE(bins): ${(reply.rmseBins * 100).toFixed(2)}%. ${ANKI.smallerIsBetter}`), 200);
        });
        optimize.after(" ", button);
    }

    // ---- "New card intervals at graduation" ------------------------------------------------

    const firstRetention = {}; // the "Current DR" of each preset: as it was when first shown
    let preview = null;
    let previewKey = "";

    function intervalTable() {
        const area = paramsArea();
        const block = area ? area.closest(".ms-1") : null;
        if (!block) {
            if (preview) {
                preview.hidden = true;
            }
            return;
        }
        if (!preview) {
            preview = el("div", "rwkv-interval-preview ms-1 me-1");
            preview.id = "rwkv-new-card-intervals";
            preview.hidden = true;
        }
        if (preview.nextElementSibling !== block) {
            block.before(preview);
        }
        const retention = retentionInput();
        const selected = retention && retention.value !== "" ? Number(retention.value) / 100 : null;
        const preset = presetName();
        if (selected !== null && !(preset in firstRetention)) {
            firstRetention[preset] = selected;
        }
        const values = {
            preset,
            params: readParams(area.value),
            currentRetention: preset in firstRetention ? firstRetention[preset] : selected,
            selectedRetention: selected,
            learnSteps: stepsText(ANKI.learningSteps),
            relearnSteps: stepsText(ANKI.relearningSteps),
            maximumInterval: maximumInput() ? Number(maximumInput().value) : null,
            sameDay: api.outside().sameDay,
            skipQueues: api.outside().skipQueues,
        };
        const key = JSON.stringify(values);
        if (key === previewKey) {
            return;
        }
        previewKey = key;
        send("intervals", values, (reply) => {
            if (key !== previewKey) {
                return;
            }
            if (!reply || reply.error || !Array.isArray(reply.current)) {
                preview.hidden = true;
                return;
            }
            drawPreview(values, reply);
        });
    }

    function drawPreview(values, reply) {
        const names = [ANKI.again, ANKI.hard, ANKI.good, ANKI.easy, ...TEXT.followUps];
        const classes = ["interval-again", "interval-hard", "interval-good", "interval-easy", "", "", "", ""];
        const head = el("thead");
        const top = el("tr");
        const share = (value) => `${(value * 100).toFixed(2)}%`;
        top.append(el("th"), el("th", "", `${TEXT.currentDr} (${share(values.currentRetention)})`), el("th", "", `${TEXT.selectedDr} (${share(values.selectedRetention)})`));
        head.append(top);
        const body = el("tbody");
        names.forEach((name, index) => {
            const row = el("tr", classes[index]);
            row.append(el("th", "", name), el("td", "", reply.current[index]), el("td", "", reply.selected[index]));
            body.append(row);
        });
        const box = el("table", "rwkv-interval-preview-table");
        box.append(head, body);
        preview.replaceChildren(el("div", "rwkv-interval-preview-title", TEXT.newCardIntervals), box);
        preview.hidden = false;
    }

    // ---- "Maximum interval" as text (MaximumIntervalInputRow.svelte, minimum-interval.ts) ------

    const DAY = 86400;
    const MAXIMUM_UNITS = [["y", 365 * DAY], ["m", 30 * DAY], ["w", 7 * DAY], ["d", DAY], ["s", 1]];

    function maximumToString(days) {
        const seconds = Math.max(1, Math.round(days)) * DAY;
        const found = MAXIMUM_UNITS.find(([, unit]) => seconds % unit === 0) || MAXIMUM_UNITS[3];
        return `${seconds / found[1]}${found[0]}`;
    }

    function stringToMaximum(text) {
        const match = String(text).trim().match(/^([1-9]\d*)([sdwmy])$/i);
        if (!match) {
            return undefined;
        }
        const unit = MAXIMUM_UNITS.find(([suffix]) => suffix === match[2].toLowerCase())[1];
        const seconds = Math.min(Number(match[1]) * unit, 36500 * DAY);
        return Math.min(Math.max(1, Math.ceil(seconds / DAY)), 36500);
    }

    function maximumInterval() {
        const input = maximumInput();
        const spin = input ? input.closest(".spin-box") : null;
        if (!spin || document.getElementById("rwkv-maximum-interval")) {
            return;
        }
        const text = el("input", "rwkv-maximum-interval");
        text.type = "text";
        text.id = "rwkv-maximum-interval";
        text.setAttribute("aria-label", ANKI.maximumInterval || "Maximum interval");
        spin.before(text);
        spin.style.display = "none";
        const shown = () => {
            const val = Number(maximumInput().value);
            return Number.isFinite(val) ? maximumToString(val) : "";
        };
        text.value = shown();
        const commit = () => {
            const parsed = stringToMaximum(text.value);
            const page = maximumInput();
            if (parsed !== undefined && page) {
                // the page's own field takes the days, as typing them would
                page.value = String(parsed);
                page.dispatchEvent(new Event("input", { bubbles: true }));
                page.dispatchEvent(new Event("change", { bubbles: true }));
                page.dispatchEvent(new FocusEvent("blur"));
            }
            text.value = shown();
        };
        text.addEventListener("change", commit);
        text.addEventListener("blur", commit);
        text.addEventListener("keydown", (event) => {
            if (event.key === "Enter") {
                text.blur();
            }
        });
        ticks.push(() => {
            const page = maximumInput();
            if (page && document.activeElement !== text) {
                const val = Number(page.value);
                const formatted = Number.isFinite(val) ? maximumToString(val) : "";
                if (formatted && text.value !== formatted) {
                    text.value = formatted;
                }
            }
        });
    }

    // ---- "Apply Schedule to All Presets" (ApplyScheduleModal.svelte) --------------------------

    let applyWaiting = false;

    function applySchedule() {
        const header = fsrsSection ? fsrsSection.querySelector(".container > .position-relative") : null;
        const h1 = header ? header.querySelector("h1") : null;
        if (!h1 || document.getElementById("rwkv-apply-schedule")) {
            return;
        }
        const button = el("button", "rwkv-apply-schedule");
        button.type = "button";
        button.id = "rwkv-apply-schedule";
        const icon = el("span", "rwkv-copy-icon");
        icon.setAttribute("aria-hidden", "true");
        icon.innerHTML = `<svg viewBox="0 0 24 24"><path d="${COPY_ICON}"></path></svg>`;
        button.append(icon, TEXT.applySchedule);
        header.classList.add("rwkv-inline-heading");
        h1.after(button);

        const modal = el("div", "modal fade");
        modal.id = "rwkv-apply-schedule-modal";
        modal.tabIndex = -1;
        modal.setAttribute("aria-labelledby", "rwkv-apply-schedule-title");
        modal.setAttribute("aria-hidden", "true");
        const dialog = el("div", "modal-dialog");
        const content = el("div", "modal-content");
        const head = el("div", "modal-header");
        const title = el("h5", "modal-title", TEXT.applySchedule);
        title.id = "rwkv-apply-schedule-title";
        head.append(title);
        const body = el("div", "modal-body");
        body.append(el("p", "", TEXT.applyDescription));
        const boxes = {};
        for (const [name, label, description] of TEXT.copy) {
            const option = el("div", "rwkv-copy-option");
            const holder = el("label");
            const box = el("input");
            box.type = "checkbox";
            box.checked = true;
            box.dataset.copy = name;
            holder.append(box, " ", label);
            option.append(holder, el("p", "", description));
            body.append(option);
            boxes[name] = box;
        }
        const footer = el("div", "modal-footer");
        const cancel = el("button", "btn btn-secondary", ANKI.cancel || "Cancel");
        cancel.type = "button";
        const apply = el("button", "btn btn-primary", TEXT.apply);
        apply.type = "button";
        apply.id = "rwkv-apply-schedule-apply";
        footer.append(cancel, apply);
        content.append(head, body, footer);
        dialog.append(content);
        modal.append(dialog);
        document.body.append(modal);
        const allowed = () => {
            apply.disabled = !Object.values(boxes).some((box) => box.checked);
        };
        for (const box of Object.values(boxes)) {
            box.addEventListener("change", allowed);
        }
        button.addEventListener("click", () => {
            document.activeElement && document.activeElement.blur && document.activeElement.blur();
            for (const box of Object.values(boxes)) {
                box.checked = true; // the fork's defaults, every time the window opens
            }
            allowed();
            openModal(modal);
        });
        cancel.addEventListener("click", () => closeModal(modal));
        apply.addEventListener("click", () => {
            const options = { source: presetName() };
            for (const [name, box] of Object.entries(boxes)) {
                options[name] = box.checked;
            }
            send("apply", options);
            applyWaiting = true;
            closeModal(modal);
        });
        // closed with the copy waiting: asked as the fork's page asks about unsaved changes
        const anki = globalThis.anki || {};
        const pageAsks = anki.deckOptionsPendingChanges;
        if (typeof pageAsks === "function") {
            anki.deckOptionsPendingChanges = async () => {
                if (applyWaiting) {
                    if (window.confirm(ANKI.discard || "Discard changes?")) {
                        applyWaiting = false;
                        send("close");
                    }
                    return;
                }
                return pageAsks();
            };
        }
    }

    // ---- start ---------------------------------------------------------------------------

    const ticks = [];
    for (const part of [applySchedule, searchFilters, checkHealthButton, maximumInterval]) {
        try {
            part();
        } catch (error) {
            report(error);
        }
    }
    ticks.push(intervalTable);
    // React to user edits right away, with a slower fallback poll for Svelte-driven toggles.
    const tick = () => {
        for (const part of ticks) {
            try {
                part();
            } catch (error) {
                report(error);
            }
        }
    };
    let pendingTick = null;
    const scheduleTick = () => {
        if (pendingTick === null) {
            pendingTick = setTimeout(() => {
                pendingTick = null;
                if (!document.getElementById("rwkv-evaluation-search")) {
                    searchFilters();
                }
                if (!document.getElementById("rwkv-check-health")) {
                    checkHealthButton();
                }
                tick();
            }, 30);
        }
    };
    const host = root || document;
    host.addEventListener("input", scheduleTick, true);
    host.addEventListener("change", scheduleTick, true);
    tick();
    setInterval(() => {
        // (the parts that need FSRS on appear when it is turned on)
        if (!document.getElementById("rwkv-evaluation-search")) {
            searchFilters();
        }
        if (!document.getElementById("rwkv-check-health")) {
            checkHealthButton();
        }
        tick();
    }, 1000);
    window.rwkvReviewFsrs = { setParams, showComparison, closeComparison };
}
