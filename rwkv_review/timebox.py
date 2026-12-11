"""While a timebox runs: a bar under the answer buttons, and how the time is going.

The fork's reviewer draws a thin bar across the bottom that shrinks as the
timebox runs out, and writes above the Edit button
"m:ss (N revs., Avg: X s/card, Exp: Y)": the time left, the answers given in
this timebox, the seconds an answer has taken on average, and how many
answers the whole timebox will hold at that pace (qt/aqt/reviewer.py,
`_bottomHTML`, `_timebox_elapsed_secs`, `_timebox_reps`;
qt/aqt/data/web/js/reviewer-bottom.ts; css/reviewer-bottom.scss). The
timebox itself is Anki's (Preferences → Review → "Timebox time limit").

Stock Anki lets an add-on change a page before it is loaded
(`webview_will_set_content`): the two elements, the fork's styles and its
script go into the reviewer's bottom bar there. The script is the fork's,
but for the clock: the fork counts the seconds in the timer that also runs
the answer time, which an add-on cannot reach; here a timer of its own is
started whenever the reviewer says where the timebox stands, which is at
every question, as in the fork. Nothing here needs Anki's windows.
"""

from __future__ import annotations

import re
import time
from typing import Any

# css/reviewer-bottom.scss, what the fork adds (and ts/lib/sass/card-counts.scss for the limit)
STYLE = """
#timebox-summary { color: var(--state-learn); left: 0; max-width: calc(100vw - 180px); overflow: hidden; text-align: start; text-overflow: ellipsis; transform: translateY(-100%); }
.fuzz-delta { color: var(--fg-subtle); font-style: italic; }
#timebox-progress { height: 3px; width: 100%; }
#timebox-progress div { background: var(--state-learn); height: 100%; width: 100%; }
.review-limit { color: var(--fg-subtle); }
"""

# js/reviewer-bottom.ts: `setTimeboxProgress`, `updateTimeboxProgress`
SCRIPT = """
(function () {
    if (typeof window.setTimeboxProgress === "function") {
        return; // this Anki draws the timebox itself
    }
    let timeboxElapsed = 0;
    let timeboxLimit = 0;
    let timeboxReps = 0;
    let ticking;

    function formatTime(seconds) {
        const m = Math.floor(seconds / 60);
        const s = seconds % 60;
        return `${m}:${String(s).padStart(2, "0")}`;
    }

    function updateTimeboxProgress() {
        const container = document.getElementById("timebox-progress");
        const progressNode = document.querySelector("#timebox-progress div");
        const summaryNode = document.getElementById("timebox-summary");
        if (!container || !progressNode || !summaryNode) {
            return;
        }
        container.toggleAttribute("hidden", timeboxLimit === 0);
        if (timeboxLimit === 0) {
            progressNode.style.width = "0";
            summaryNode.textContent = "";
            return;
        }
        const remaining = Math.max(timeboxLimit - timeboxElapsed, 0);
        const progress = remaining / timeboxLimit;
        const hasPace = timeboxReps > 0 && timeboxElapsed > 0;
        const pace = hasPace ? timeboxElapsed / timeboxReps : 0;
        const paceText = hasPace ? `${Math.round(pace)} s/card` : "-- s/card";
        const expectedText = hasPace ? String(Math.floor(timeboxLimit / pace)) : "--";
        progressNode.style.width = `${progress * 100}%`;
        summaryNode.textContent = `${formatTime(remaining)} (${timeboxReps} revs., Avg: ${paceText}, Exp: ${expectedText})`;
    }

    window.setTimeboxProgress = function (elapsed, limit, reps = 0) {
        timeboxElapsed = elapsed;
        timeboxLimit = limit;
        timeboxReps = reps;
        updateTimeboxProgress();
        // a second at a time from here, as the fork's clock runs from each question
        if (ticking !== undefined) {
            clearInterval(ticking);
            ticking = undefined;
        }
        if (timeboxLimit !== 0) {
            ticking = setInterval(function () {
                if (timeboxLimit === 0 || timeboxElapsed >= timeboxLimit) {
                    clearInterval(ticking);
                    ticking = undefined;
                    return;
                }
                timeboxElapsed += 1;
                updateTimeboxProgress();
            }, 1000);
        }
    };
})();
"""

SUMMARY = "<span id=timebox-summary class=stattxt></span>"


def bottom_bar(body: str, limit: int) -> str:
    """The reviewer's bottom bar with the fork's two elements: the summary
    inside the Edit button, the bar after the table. `limit`: the timebox in
    seconds, 0 for none. A bar built in another way than Anki 26.09 builds
    it gets the script alone, which then finds nothing to draw on."""
    if "timebox-summary" not in body:
        body = body.replace("</button></td>", SUMMARY + "</button></td>", 1)
    if "timebox-progress" not in body:
        bar = "<div id=timebox-progress%s><div></div></div>\n" % ("" if limit else " hidden")
        body = re.sub(r"(</table>\s*)(</center>)", lambda found: found.group(1) + bar + found.group(2), body, count=1)
    return body + f"\n<script>{SCRIPT}</script>\n"


def standing(col: Any) -> tuple[int, int, int]:
    """Where the timebox stands: seconds since it began, its length in
    seconds (0: none), answers given in it (`_timebox_elapsed_secs`,
    `_timebox_reps`)."""
    limit = int(col.conf.get("timeLim", 0) or 0)
    if not limit:
        return 0, 0, 0
    started = getattr(col, "_startTime", None)
    elapsed = max(0, int(time.time() - started)) if started is not None else 0
    reps = col.sched.reps
    return elapsed, limit, max(0, reps - getattr(col, "_startReps", reps))


def call(col: Any) -> str:
    """What is run in the bottom bar at every question."""
    return "if (typeof setTimeboxProgress === 'function') { setTimeboxProgress(%d, %d, %d); }" % standing(col)
