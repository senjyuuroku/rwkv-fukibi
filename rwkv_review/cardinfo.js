// The fork's rows in Anki's Card Info page (cardinfo.py).
//
// Anki's page draws a table of the card's statistics from its `cardStats`
// call. The add-on answers that call with Anki's own reply and the fork's rows
// in a header; this script keeps them per card and shows them as the fork's
// page does (ts/routes/card-info/lib.ts, `rowsFromStats`): Anki's
// "Retrievability" as "FSRS computed R", the RWKV rows right after it when the
// card has it, the others after "Preset". The page's own table stays as the
// page makes it, hidden; what is shown is a copy of it with the rows added,
// made again whenever the page changes its table.
(function () {
    if (window.rwkvFukibiCardInfo) {
        return;
    }
    let texts = null;
    const known = new Map(); // card id -> {card, rows, retry}
    const asked = new Set(); // cards asked for and not answered yet
    const RETRY_DELAYS = [500, 1000, 2000, 4000, 8000]; // the fork's rwkv-retry.ts
    let retryTimer = null;
    let retryCards = "";
    let attempts = 0;

    function take(payload) {
        if (payload && payload.card) {
            known.set(String(payload.card), payload);
        }
    }

    function textOf(node) {
        return node ? node.textContent.trim() : "";
    }

    function stockRows(table) {
        return Array.from(table.querySelectorAll("tr")).map((tr) => {
            const th = tr.querySelector("th");
            const td = tr.querySelector("td");
            return { label: textOf(th), value: textOf(td), thClass: th ? th.className : "" };
        });
    }

    // lib.ts, rowsFromStats: where each extra row goes
    function merged(rows, extra) {
        const moved = new Set();
        const out = [];
        const hasRecall = rows.some((row) => row.label === texts.retrievability);
        const moveThem = hasRecall && extra.some(([label]) => label === texts.moved[0]);
        for (const row of rows) {
            if (row.label === texts.retrievability) {
                out.push([texts.fsrsRecall, row.value]);
                if (moveThem) {
                    for (const label of texts.moved) {
                        const found = extra.find((item) => item[0] === label);
                        if (found) {
                            out.push(found);
                            moved.add(found);
                        }
                    }
                }
                continue;
            }
            out.push([row.label, row.value]);
            if (row.label === texts.preset) {
                for (const item of extra) {
                    if (!moved.has(item)) {
                        out.push(item);
                    }
                }
            }
        }
        return out;
    }

    function render() {
        if (!texts) {
            return;
        }
        const wanted = [];
        const shown = [];
        for (const table of document.querySelectorAll("table.stats-table:not(.rwkv-fukibi)")) {
            const rows = stockRows(table);
            const idRow = rows.find((row) => row.label === texts.cardId);
            const cardId = idRow ? idRow.value : "";
            const payload = known.get(cardId);
            if (cardId && !payload && !asked.has(cardId)) {
                wanted.push(cardId);
            }
            if (cardId) {
                shown.push(cardId);
            }
            const out = merged(rows, payload ? payload.rows : []);
            const signature = JSON.stringify([table.className, out]);
            let copy = table.nextElementSibling;
            if (!copy || !copy.classList.contains("rwkv-fukibi")) {
                copy = document.createElement("table");
                table.after(copy);
            }
            // (for the tests: when the page's table and the rows first stood in it, in ms since the page was opened)
            if (copy.dataset.card !== cardId) {
                delete copy.dataset.tableAt;
                delete copy.dataset.rowsAt;
            }
            copy.dataset.tableAt ||= String(Math.round(performance.now()));
            if (payload && payload.rows.length && !copy.dataset.rowsAt) {
                copy.dataset.rowsAt = String(Math.round(performance.now()));
            }
            if (copy.dataset.signature !== signature) {
                copy.className = table.className + " rwkv-fukibi";
                copy.dataset.signature = signature;
                copy.dataset.card = cardId;
                const body = document.createElement("tbody");
                const thClass = rows.length ? rows[0].thClass : "";
                for (const [label, value] of out) {
                    const tr = document.createElement("tr");
                    const th = document.createElement("th");
                    th.className = thClass;
                    th.textContent = label;
                    const td = document.createElement("td");
                    td.textContent = value;
                    tr.append(th, td);
                    body.append(tr);
                }
                copy.replaceChildren(body);
            }
            if (table.style.display !== "none") {
                table.style.display = "none";
            }
        }
        // copies whose table is gone
        for (const copy of document.querySelectorAll("table.rwkv-fukibi")) {
            const before = copy.previousElementSibling;
            if (!before || !before.matches("table.stats-table:not(.rwkv-fukibi)")) {
                copy.remove();
            }
        }
        if (wanted.length) {
            ask(wanted, true);
        }
        scheduleRetry(shown);
    }

    async function ask(cards, fresh) {
        cards.forEach((card) => asked.add(card));
        try {
            const reply = await fetch(`/_anki/${texts.handler}`, {
                method: "POST",
                headers: { "Content-Type": "application/binary" },
                body: JSON.stringify({ cards, fresh }),
            });
            for (const payload of await reply.json()) {
                take(payload);
            }
        } catch (error) {
            console.log("rwkv-fukibi card info:", error);
        } finally {
            cards.forEach((card) => asked.delete(card));
        }
        render();
    }

    // the fork's createRwkvCardInfoRetry: again after 0.5, 1, 2, 4 and 8 s
    // while the model is not ready for a card shown
    function scheduleRetry(shown) {
        const ids = shown.join(",");
        if (ids !== retryCards) {
            retryCards = ids;
            attempts = 0;
            clearTimeout(retryTimer);
            retryTimer = null;
        }
        const pending = shown.filter((card) => known.has(card) && known.get(card).retry);
        if (!pending.length) {
            attempts = 0;
            return;
        }
        if (retryTimer !== null || attempts >= RETRY_DELAYS.length) {
            return;
        }
        retryTimer = setTimeout(() => {
            retryTimer = null;
            attempts++;
            ask(pending, false);
        }, RETRY_DELAYS[attempts]);
    }

    const pageFetch = window.fetch;
    window.fetch = async function (input, options) {
        const reply = await pageFetch.apply(this, arguments);
        try {
            const url = typeof input === "string" ? input : input && input.url ? input.url : String(input);
            if (texts && url.endsWith("/_anki/cardStats")) {
                const header = reply.headers.get(texts.header);
                if (header) {
                    take(JSON.parse(decodeURIComponent(header)));
                }
            }
        } catch (error) {
            console.log("rwkv-fukibi card info:", error);
        }
        return reply;
    };

    let started = false;
    window.rwkvFukibiCardInfo = {
        start(given) {
            texts = given;
            if (!started) {
                started = true;
                let renderTimer = null;
                new MutationObserver((changes) => {
                    if (renderTimer !== null) return;
                    if (changes.some((change) => !(change.target.closest ? change.target : change.target.parentElement)?.closest(".rwkv-fukibi"))) {
                        renderTimer = setTimeout(() => {
                            renderTimer = null;
                            render();
                        }, 16);
                    }
                }).observe(document.body, { childList: true, subtree: true, characterData: true });
            }
            render();
        },
        // asked from Anki: the model became ready, or settings changed
        refresh() {
            const cards = Array.from(document.querySelectorAll("table.rwkv-fukibi")).map((copy) => copy.dataset.card).filter(Boolean);
            attempts = 0;
            if (cards.length) {
                ask(cards, false);
            }
        },
        rows() {
            return Array.from(document.querySelectorAll("table.rwkv-fukibi")).map((copy) => ({
                card: copy.dataset.card,
                known: known.has(copy.dataset.card),
                tableAt: Number(copy.dataset.tableAt),
                rowsAt: copy.dataset.rowsAt ? Number(copy.dataset.rowsAt) : null,
                shown: copy.getClientRects().length > 0,
                stockShown: !!copy.previousElementSibling && copy.previousElementSibling.getClientRects().length > 0,
                rows: Array.from(copy.querySelectorAll("tr")).map((tr) => [textOf(tr.querySelector("th")), textOf(tr.querySelector("td"))]),
            }));
        },
    };
})();
