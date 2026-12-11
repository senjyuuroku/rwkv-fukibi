// rwkv-fukibi: the fork's Card Retrievability graph in Anki's statistics page (I6).
// License: GNU AGPL, version 3 or later.
//
// The fork draws FSRS's and RWKV's recall over each other, with a legend
// (ts/routes/graphs/RetrievabilityGraph.svelte, retrievability.ts). Stock Anki's
// page is compiled and has one series: this script puts a copy of Anki's own
// graph in its place (same title, subtitle, range buttons, axes, table and
// styles) and draws the two series in it the way the fork's code does. FSRS's
// series is Anki's own (the reply to the page's `graphs` request carries it in
// a header); RWKV's comes from the add-on. Without RWKV values Anki's graph is
// left as it is (the fork's looks the same then).
(function () {
    if (window.rwkvFukibiStats) {
        return;
    }
    const FSRS_COLOUR = "#2f9e44";
    const RWKV_COLOUR = "#d6a21d";
    const BOUNDS = { width: 600, height: 250, marginLeft: 70, marginRight: 70, marginTop: 20, marginBottom: 25 };
    const NS = "http://www.w3.org/2000/svg";
    const state = { texts: null, fsrs: null, rwkv: null, search: null, range: 0, copy: null, original: null, generation: 0, drawn: 0 };

    // ---- d3's numbers (d3-array ticks, d3-scale nice, d3-array bin) ----------------------
    const e10 = Math.sqrt(50), e5 = Math.sqrt(10), e2 = Math.sqrt(2);
    function tickSpec(start, stop, count) {
        const step = (stop - start) / Math.max(0, count);
        const power = Math.floor(Math.log10(step));
        const error = step / Math.pow(10, power);
        const factor = error >= e10 ? 10 : error >= e5 ? 5 : error >= e2 ? 2 : 1;
        let i1, i2, inc;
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
        if (i2 < i1 && 0.5 <= count && count < 2) return tickSpec(start, stop, count * 2);
        return [i1, i2, inc];
    }
    function ticks(start, stop, count) {
        if (!(count > 0)) return [];
        if (start === stop) return [start];
        const reverse = stop < start;
        const [i1, i2, inc] = reverse ? tickSpec(stop, start, count) : tickSpec(start, stop, count);
        if (!(i2 >= i1)) return [];
        const n = i2 - i1 + 1, out = new Array(n);
        for (let i = 0; i < n; ++i) {
            const k = reverse ? i2 - i : i1 + i;
            out[i] = inc < 0 ? k / -inc : k * inc;
        }
        return out;
    }
    function tickIncrement(start, stop, count) {
        return tickSpec(+start, +stop, +count)[2];
    }
    function nice(domain, count = 10) {
        let [start, stop] = domain, prestep, step, maxIter = 10;
        if (stop < start) [start, stop] = [stop, start];
        while (maxIter-- > 0) {
            step = tickIncrement(start, stop, count);
            if (step === prestep) break;
            if (step > 0) {
                start = Math.floor(start / step) * step;
                stop = Math.ceil(stop / step) * step;
            } else if (step < 0) {
                start = Math.ceil(start * step) / step;
                stop = Math.floor(stop * step) / step;
            } else break;
            prestep = step;
        }
        return [start, stop];
    }
    function range(start, stop, step) {
        const out = [];
        for (let x = start; x < stop; x += step) out.push(x);
        return out;
    }
    // percentageRange.ts
    function quantile(data, q) {
        let count = 0;
        for (const value of data.values()) count += value;
        count *= q;
        for (const [key, value] of data.entries()) {
            count -= value;
            if (count <= 0) return key;
        }
    }
    function minMax(data, q) {
        return [q ? quantile(data, 1 - q) ?? 0 : 0, q ? quantile(data, q) ?? 0 : 100];
    }
    function adjustedScaleAndTicks(min, max, bars) {
        const domain = nice([min, max]);
        let tz = ticks(domain[0], domain[1], bars);
        const minOffset = min - domain[0];
        let size = tz.length >= 2 ? tz[1] - tz[0] : 1;
        if (!Number.isFinite(size) || size < 1) {
            tz = range(min, max, 1);
            size = 1;
        }
        if (minOffset === 0 || (minOffset % size !== 0 && size % minOffset !== 0)) return [domain, tz];
        return [domain.map((n) => n + minOffset), tz.map((n) => n + minOffset)];
    }
    function bins(entries, domain, thresholds) {
        const [x0, x1] = domain;
        let tz = thresholds.slice(), a = 0, b = tz.length;
        while (tz[a] <= x0) ++a;
        while (tz[b - 1] > x1) --b;
        tz = tz.slice(a, b);
        const m = tz.length, out = [];
        for (let i = 0; i <= m; ++i) out.push({ x0: i > 0 ? tz[i - 1] : x0, x1: i < m ? tz[i] : x1, value: 0 });
        for (const [x, count] of entries) {
            if (x0 <= x && x <= x1) {
                let lo = 0, hi = m;
                while (lo < hi) {
                    const mid = (lo + hi) >>> 1;
                    if (x < tz[mid]) hi = mid;
                    else lo = mid + 1;
                }
                out[lo].value += count;
            }
        }
        return out;
    }
    const QUANTILES = { 0: undefined, 1: 1, 2: 0.975, 3: 0.75 };

    // ---- the fork's data (retrievability.ts) ---------------------------------------------
    function numericMap(object) {
        return new Map(Object.entries(object || {}).map(([k, v]) => [Number(k), v]));
    }
    function prepare() {
        const series = [];
        if (state.fsrs) series.push({ key: "fsrs", label: "FSRS", colour: FSRS_COLOUR, data: state.fsrs, map: numericMap(state.fsrs.retrievability) });
        if (state.rwkv) series.push({ key: "rwkv", label: "RWKV", colour: RWKV_COLOUR, data: state.rwkv, map: numericMap(state.rwkv.retrievability) });
        const combined = new Map();
        for (const item of series) for (const [k, v] of item.map) combined.set(k, (combined.get(k) ?? 0) + v);
        if (!combined.size) return null;
        const [xMin, xMax] = minMax(combined, QUANTILES[state.range]);
        const [domain, tz] = adjustedScaleAndTicks(xMin, xMax, 20);
        for (const item of series) {
            item.bins = bins(item.map.entries(), domain, tz);
            item.total = item.bins.reduce((s, b) => s + b.value, 0);
        }
        return { domain, series };
    }
    function number(value) {
        return value.toLocaleString(document.documentElement.lang || undefined, { maximumFractionDigits: 0 });
    }
    function plural(pair, count) {
        return (count === 1 ? pair[0] : pair[1]).replace("§N", number(count));
    }

    // ---- drawing -------------------------------------------------------------------------
    function el(name, attributes, parent) {
        const node = document.createElementNS(NS, name);
        for (const [k, v] of Object.entries(attributes || {})) node.setAttribute(k, v);
        if (parent) parent.appendChild(node);
        return node;
    }
    function axis(group, scale, values, format, bottom) {
        group.textContent = "";
        group.setAttribute("fill", "none");
        group.setAttribute("font-size", "10");
        group.setAttribute("font-family", "sans-serif");
        group.setAttribute("text-anchor", bottom ? "middle" : "end");
        group.setAttribute("direction", "ltr");
        const [r0, r1] = [scale(scale.domain[0]), scale(scale.domain[1])];
        el("path", { class: "domain", stroke: "currentColor", d: bottom ? `M${r0},6V0H${r1}V6` : `M-6,${r0}H0V${r1}H-6` }, group);
        for (const value of values) {
            const at = scale(value);
            const tick = el("g", { class: "tick", opacity: "1", transform: bottom ? `translate(${at},0)` : `translate(0,${at})` }, group);
            el("line", bottom ? { stroke: "currentColor", y2: "6" } : { stroke: "currentColor", x2: "-6" }, tick);
            const text = el("text", bottom ? { fill: "currentColor", y: "9", dy: "0.71em" } : { fill: "currentColor", x: "-9", dy: "0.32em" }, tick);
            text.textContent = format(value);
        }
    }
    function linear(domain, rangeTo) {
        const f = (v) => rangeTo[0] + ((v - domain[0]) / (domain[1] - domain[0] || 1)) * (rangeTo[1] - rangeTo[0]);
        f.domain = domain;
        return f;
    }
    let tooltip = null;
    function showTooltip(html, x, y) {
        if (!tooltip) {
            tooltip = document.createElement("div");
            tooltip.className = "rwkv-fukibi-tooltip";
            tooltip.style.cssText =
                "position:absolute;white-space:nowrap;padding:15px;border-radius:5px;font-family:inherit;font-size:15px;opacity:0;pointer-events:none;transition:opacity var(--transition);color:var(--fg);background:var(--canvas-overlay);box-shadow:0 2px 8px rgba(0,0,0,0.15);z-index:100";
            document.body.appendChild(tooltip);
        }
        tooltip.innerHTML = html;
        const shift = Math.round(tooltip.clientWidth * 1.2 * (x / document.body.clientWidth));
        tooltip.style.left = `${x + 40 - shift}px`;
        tooltip.style.top = `${y + 40}px`;
        tooltip.style.opacity = "1";
    }
    function hideTooltip() {
        if (tooltip) tooltip.style.opacity = "0";
    }
    function query(start, end, property) {
        let till = `"prop:${property}<${(end + 1) / 100}"`;
        if (end === 99) till = till.replace("<", "<=");
        return `"prop:${property}>=${start / 100}" AND ${till}`;
    }

    function draw() {
        const copy = state.copy;
        if (!copy) return;
        const data = prepare();
        const svg = copy.querySelector("svg");
        const bars = svg.querySelector("g.bars");
        const hover = svg.querySelector("g.hover-columns");
        const noData = svg.querySelector(".no-data");
        if (noData) {
            noData.setAttribute("opacity", data ? "0" : "1");
            noData.setAttribute("pointer-events", data ? "none" : "all");
        }
        bars.textContent = "";
        hover.textContent = "";
        const y2 = svg.querySelector(".y2-ticks");
        if (y2) y2.textContent = "";
        legend(data);
        table(data);
        if (!data) return;
        const x = linear(data.domain, [BOUNDS.marginLeft, BOUNDS.width - BOUNDS.marginRight]);
        axis(svg.querySelector(".x-ticks"), x, ticks(data.domain[0], data.domain[1], 7), (n) => number(n) + "%", true);
        let yMax = 0;
        for (const item of data.series) for (const bin of item.bins) yMax = Math.max(yMax, bin.value);
        const yDomain = nice([0, yMax], 10);
        const y = linear(yDomain, [BOUNDS.height - BOUNDS.marginBottom, BOUNDS.marginTop]);
        axis(svg.querySelector(".y-ticks"), y, ticks(yDomain[0], yDomain[1], BOUNDS.height / 50), (n) => number(n), false);
        const width = (bin) => Math.max(0, x(bin.x1) - x(bin.x0) - 1);
        const opacity = data.series.length > 1 ? 0.65 : 1;
        for (const item of data.series) {
            for (const bin of item.bins) {
                el("rect", { rx: "1", x: x(bin.x0), y: y(bin.value), width: width(bin), height: y(0) - y(bin.value), fill: item.colour, "fill-opacity": opacity, "data-series": item.key, "data-from": bin.x0, "data-count": bin.value }, bars);
            }
        }
        data.series[0].bins.forEach((bin, index) => {
            const zone = el("rect", { x: x(bin.x0), y: y(yMax), width: width(bin), height: y(0) - y(yMax) }, hover);
            const text = data.series
                .map((item) => {
                    const prefix = item.label ? `${item.label}: ` : "";
                    return prefix + plural(state.texts.tooltip, item.bins[index].value).replace("§P", `${bin.x0}%-${bin.x1}%`);
                })
                .join("<br>");
            zone.addEventListener("mousemove", (event) => showTooltip(text, event.pageX, event.pageY));
            zone.addEventListener("mouseout", hideTooltip);
            if (data.series.some((item) => item.bins[index].value > 0)) {
                zone.setAttribute("class", "graph-element-clickable");
                zone.addEventListener("click", (event) => {
                    const property = state.rwkv && !event.shiftKey ? "rwkv:r" : "r";
                    const search = state.search || "";
                    window.bridgeCommand && bridgeCommand(`browserSearch: ${search} ${query(bin.x0, bin.x1 - 1, property)}`);
                });
            }
        });
        state.drawn += 1;
    }
    function legend(data) {
        let box = state.copy.querySelector(".rwkv-fukibi-legend");
        if (!data || data.series.length < 2) {
            if (box) box.remove();
            return;
        }
        if (!box) {
            box = document.createElement("div");
            box.className = "rwkv-fukibi-legend legend";
            box.style.cssText = "display:flex;gap:1rem;align-items:center;justify-content:center;margin-top:0.25rem;font-size:0.9rem";
            const svg = state.copy.querySelector("svg");
            svg.parentNode.insertBefore(box, svg);
        }
        box.textContent = "";
        for (const item of data.series) {
            const span = document.createElement("span");
            span.style.cssText = "display:inline-flex;gap:0.35rem;align-items:center";
            const swatch = document.createElement("span");
            swatch.className = "swatch";
            swatch.style.cssText = `width:0.8rem;height:0.8rem;border-radius:2px;background-color:${item.colour}`;
            span.appendChild(swatch);
            span.appendChild(document.createTextNode(item.label));
            box.appendChild(span);
        }
    }
    function table(data) {
        const body = state.copy.querySelector("table tbody");
        if (!body) return;
        const template = body.querySelector("tr");
        if (!template && !state.rowTemplate) return;
        state.rowTemplate = state.rowTemplate || template.cloneNode(true);
        body.textContent = "";
        if (!data) return;
        const both = data.series.length > 1;
        for (const item of data.series) {
            const label = (base) => (both ? `${base} (${item.label})` : base);
            const knowledge = `${plural(state.texts.cards, +item.data.sumByCard.toFixed(0))} / ${plural(state.texts.notes, +item.data.sumByNote.toFixed(0))}`;
            for (const [name, value] of [[label(state.texts.average), number(item.data.average) + "%"], [label(state.texts.knowledge), knowledge]]) {
                const row = state.rowTemplate.cloneNode(true);
                const cells = row.querySelectorAll("td");
                cells[0].textContent = `${name}:`;
                cells[1].textContent = value;
                body.appendChild(row);
            }
        }
    }

    // ---- Anki's graph and the copy -------------------------------------------------------
    function findOriginal() {
        for (const heading of document.querySelectorAll("h1, h2, h3, .title")) {
            if (heading.textContent.trim() !== state.texts.title || heading.closest(".rwkv-fukibi-retrievability")) continue;
            let node = heading.parentElement;
            while (node && node !== document.body && !node.querySelector("svg g.bars")) node = node.parentElement;
            if (node && node !== document.body) return node;
        }
        return null;
    }
    function place() {
        if (!state.rwkv) {
            // the fork's graph is Anki's then
            if (state.copy) {
                state.copy.remove();
                state.copy = null;
            }
            if (state.original) state.original.style.display = "";
            return;
        }
        const original = findOriginal();
        if (!original) return;
        if (state.copy && state.original === original && state.copy.isConnected) {
            draw();
            return;
        }
        if (state.copy) state.copy.remove();
        state.original = original;
        const copy = original.cloneNode(true);
        copy.classList.add("rwkv-fukibi-retrievability");
        original.style.display = "none";
        original.parentNode.insertBefore(copy, original.nextSibling);
        state.copy = copy;
        copy.querySelectorAll("input[type=radio]").forEach((input, index) => {
            input.name = "rwkv-fukibi-range";
            // the page's order: 50%, 95%, 100%, all (PercentageRange.svelte)
            const value = [3, 2, 1, 0][index] ?? 0;
            input.checked = value === state.range;
            input.addEventListener("change", () => {
                if (input.checked) {
                    state.range = value;
                    draw();
                }
            });
        });
        draw();
    }
    function ask(body, generation, tries) {
        fetch(`/_anki/${state.texts.handler}`, { method: "POST", headers: { "Content-Type": "application/binary" }, body: JSON.stringify(body) })
            .then((reply) => reply.json())
            .then((reply) => {
                if (generation !== state.generation) return;
                if (reply.search !== undefined && body.last) {
                    state.search = reply.search;
                    state.fsrs = reply.fsrs;
                }
                state.rwkv = reply.rwkv;
                place();
                if (reply.retry && tries < 120) setTimeout(() => ask(body, generation, tries + 1), 1000);
            })
            .catch(() => {});
    }
    function told(header) {
        const found = JSON.parse(decodeURIComponent(header));
        state.generation += 1;
        state.search = found.search;
        state.fsrs = found.fsrs;
        ask({ search: found.search, fsrs: found.fsrs }, state.generation, 0);
    }
    let started = false;
    function start(texts) {
        state.texts = texts;
        if (started) {
            if (state.rwkv) place();
            return;
        }
        started = true;
        const original = window.fetch;
        window.fetch = function (input, init) {
            const url = typeof input === "string" ? input : input && input.url;
            const promise = original.apply(this, arguments);
            if (url && /\/_anki\/graphs$/.test(url)) {
                promise.then((reply) => {
                    const header = reply.headers.get(state.texts.header);
                    if (header) {
                        // after the page has drawn the reply
                        setTimeout(() => told(header), 0);
                    }
                }).catch(() => {});
            }
            return promise;
        };
        // the page may have asked before this script was in it
        state.generation += 1;
        ask({ last: true }, state.generation, 0);
        let placeTimer = null;
        new MutationObserver(() => {
            if (placeTimer !== null) return;
            placeTimer = setTimeout(() => {
                placeTimer = null;
                if (state.rwkv && (!state.copy || !state.copy.isConnected || (state.original && state.original.style.display !== "none"))) place();
            }, 16);
        }).observe(document.body, { childList: true, subtree: true });
    }
    window.rwkvFukibiStats = { start, state, prepare, ticks, nice, adjustedScaleAndTicks, bins, redraw: place };
})();
