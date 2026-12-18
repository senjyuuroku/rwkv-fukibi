/* The fork's RWKV settings in Anki's deck options page.
 *
 * Anki runs this in the page once it has loaded (deckoptions.py). The page
 * hands add-ons, through the promise `$deckOptions`, a store with the extra
 * values of the preset being edited ("auxData"): everything Anki keeps in a
 * preset without knowing it, which is where the fork's "jschoreels.rwkv" and
 * "jschoreels.fsrs" are. What is changed in that store is saved by the
 * page's own Save, for each preset, and counts as a change when the window
 * is closed.
 *
 * Wording, order and defaults are the fork's (ts/routes/deck-options:
 * SchedulerOptions, SchedulerSelect, RwkvOptions, RwkvRepeatSpacing,
 * LapseOptions, DailyLimits; ftl/core/deck-config.ftl, English), and so is
 * the place of each setting where the page is built as this expects:
 *
 *   Daily Limits   "Same-day reviews ignore review limit"
 *   Lapses         the two collection-wide switches; "Only mark if young
 *                  again" at the end, while the leech action is to suspend
 *   Easy Days      "Enable load balancer", first
 *   FSRS           "Review scheduler" and "Fallback" (the fork's "Scheduler"):
 *                  FSRS, RWKV-Curve, RWKV-Instant
 *   Display Order  "Intraday learning/review order", after the interday one
 *   RWKV           a section of its own after it: RWKV-Instant's rows, then
 *                  RWKV-Curve's ("Answer intervals", "Enforce Again ≤ Hard ≤
 *                  Good ≤ Easy intervals", "Reschedule Cards with RWKV-Curve
 *                  Intervals"), "Maintenance" ("Build Cache"),
 *                  and "Advanced" ("Model size", the queue's updates, and
 *                  "Compare": deckoptions_workload.js)
 *
 * Otherwise, or with `placement: "addons"`, all of it goes into the page's
 * "Add-ons" section, which is the place Anki offers.
 *
 * Only what the add-on does is offered: no FSRS-7, no rescheduling. One
 * setting is kept for the fork without acting here, and says so: the
 * intraday order (see docs/TECHNICAL.md).
 *
 * Some values are not in a preset: the two collection-wide switches, Anki's
 * load balancer, the deck's "Also honor subdeck minimums", and the model
 * with "Use one model for RWKV", which the fork keeps in the profile. They
 * are told to the add-on as they change, and it writes them when the page
 * has saved.
 *
 * "Only mark if young again" is kept where stock Anki keeps a lapse setting
 * it does not know: `lapse.leechOnlyIfYoung` in the preset's extra values,
 * which is the fork's own name for it in the preset's older form (see
 * settings.py).
 */
function rwkvReviewDeckOptions(init) {
    "use strict";
    if (window.rwkvReviewDeckOptionsLoaded) {
        return;
    }
    window.rwkvReviewDeckOptionsLoaded = true;

    const RWKV = "jschoreels.rwkv";
    const FSRS = "jschoreels.fsrs";
    const INSTANT = "rwkv_review_instant_order_enabled";
    const CURVE = "rwkv_review_enabled";
    const ENFORCE = "rwkv_review_enforce_grade_order"; // stored only when off
    const REVIEWS = "rwkv_review_min_intervening_reviews";
    const SECONDS = "rwkv_review_min_elapsed_secs";
    const MINIMUM = "rwkv_review_minimum_reviews_per_day";
    const SAME_DAY_LIMIT = "same_day_reviews_ignore_review_limit";
    const PRECOMPUTE = "rwkv_review_precompute_next_card";
    const CANDIDATES = "rwkv_review_candidate_refresh_enabled";
    const INTERVAL = "rwkv_review_refresh_interval";
    // the fork's display options (ts/routes/deck-options/display-order-settings.ts)
    const DISPLAY = "jschoreels.deckoptions";
    const INTRADAY = "intraday_learning_mix";
    const INTRADAY_LEGACY = "intraday_learning_before_reviews";
    const MIX = 0;
    const BEFORE = 2;
    // "Only mark if young again" (rslib/src/deckconfig/schema11.rs, LapseConfSchema11)
    const LAPSE = "lapse";
    const YOUNG = "leechOnlyIfYoung";
    // the fork's defaults (rslib/src/deckconfig/mod.rs); a value equal to its
    // default is not stored, as in the fork
    // "Same-Day Repeats" where nothing is stored: none (the add-on's default; the
    // fork's is 5 reviews and 30 seconds). Both are always written, so that the fork
    // reads what is shown here.
    const DEFAULT_REVIEWS = 5;
    const DEFAULT_SECONDS = 30;

    const TEXT = {
        global: "Affects the entire collection.",
        revert: "Restore this setting to its default value.",
        scheduler: "Review scheduler",
        recommended: "Recommended: RWKV-Instant",
        schedulerHelp:
            "RWKV is a neural network designed to improve predictions of retrievability: "
            + "the chance of remembering a card. It has two variants: Curve sets answer "
            + "intervals, while Instant selects reviews. Instant is recommended, but it "
            + "adapts to your reviews on the fly, so the due count can fluctuate considerably "
            + "during a session. Setting a daily review limit is recommended.",
        schedulerOnlyInstant:
            "FSRS-7 is in the fork only; FSRS here is the FSRS of this Anki (FSRS-6).",
        fsrsDescription:
            "FSRS uses your review history to predict retrievability and schedule reviews "
            + "at your desired retention. FSRS-7 provides more accurate predictions than "
            + "FSRS-6 on average.",
        readMore: "Read more about RWKV",
        readMoreUrl: "https://github.com/JSchoreels/anki/blob/main/RWKV_FAQ.md",
        readMoreFsrs: "Read more about FSRS",
        readMoreFsrsUrl: "https://github.com/open-spaced-repetition/srs-benchmark",
        firstReview: "Predict R for new cards based on creation time",
        firstReviewHelp:
            "Use the time since a new card was created when predicting R before its first "
            + "learning review. The first answer is recorded with elapsed time unknown, so "
            + "creation time does not affect later predictions. This is always enabled.",
        fallback: "Fallback",
        fallbackHelp:
            "Writes due dates for mobile sync and statistics. Instant selects reviews "
            + "independently of these dates.",
        // RWKV-Curve (RwkvOptions.svelte; deck-config-rwkv-curve-*, -review-enforce-grade-order)
        curve: "RWKV-Curve",
        curveSubtitle: "Answer intervals",
        curveDescription:
            "Curve replaces FSRS due dates with RWKV dates, useful for your next synced "
            + "mobile session. Instant ignores these dates.",
        enforce: "Enforce Again ≤ Hard ≤ Good ≤ Easy intervals",
        enforceHelp:
            "Keep Again, Hard, Good, and Easy in a sensible interval order. When RWKV's "
            + "four predictions disagree, Anki gently balances the conflicting predictions "
            + "before choosing the intervals. Turn this off to use the raw RWKV-Curve "
            + "results.",
        section: "RWKV",
        instant: "RWKV-Instant",
        badge: "Recommended",
        subtitle: "Review queue",
        description:
            "Instant replaces FSRS and Curve for review selection; scheduled due dates are ignored.",
        minimum: "Minimum reviews per day",
        minimumTabs: { preset: "Preset", deck: "This deck", today: "Today only" },
        minimumHelp:
            "If RWKV-Instant finds fewer reviews than this daily target, pull forward the "
            + "lowest-retrievability review cards from this deck and its subdecks until the "
            + "target is met. Reviews already completed today count toward the target. The "
            + "normal maximum review limits and same-day repeat safeguards still apply. "
            + "Choose `This deck` to set a separate minimum or `Preset` to use the shared "
            + "minimum. Choose `Today only` to change this deck's minimum until the next "
            + "study day. Set it to 0 to disable the minimum.",
        subdecks: "Also honor subdeck minimums",
        subdecksHelp:
            "When studying this deck, also meet the minimum reviews set on its direct "
            + "subdecks. A subdeck can also honor its own subdecks' minimums by enabling "
            + "this option. Reviews selected for subdeck minimums count toward this deck's "
            + "minimum, but may add reviews beyond it. Turn this off to use this deck's "
            + "minimum across its whole tree. This option belongs to the deck, not its "
            + "preset; you can apply it to all subdecks when saving.",
        applyToSubdecks: "Apply this setting to all subdecks on save",
        sameDayRepeats: "Same-Day Repeats",
        spacing: ["Minimum", "and", "between repeats"],
        spacingTitle: "Minimum spacing between repeats",
        spacingHelp:
            "Before RWKV repeats a card, both minimums must be met: the number of other "
            + "reviews in the selected deck tree and the time since the card's last review. "
            + "Set either value to 0 to remove that minimum.",
        spacingReviews: "Minimum other reviews before a repeat",
        spacingSeconds: "Minimum seconds before a repeat",
        review: ["review", "reviews"],
        second: ["second", "seconds"],
        maintenance: "Maintenance",
        buildCache: "Build Cache",
        buildCacheTitle: "Rebuild RWKV review state from history.",
        rebuilding: "Rebuilding RWKV State...",
        reschedule: "Reschedule Cards with RWKV-Curve Intervals",
        rescheduling: "Rescheduling Cards with RWKV-Curve Intervals...",
        // "Model size" (RwkvModelOptions.svelte; deck-config-rwkv-model-*)
        model: "Prediction model",
        modelHeading: "Model size",
        modelSummary: (cards, notes) => `Estimated model state for ${cards} cards and ${notes} notes.`,
        modelLayouts: {
            paired: "Both schedulers · separate models",
            shared: "Both schedulers · one shared model",
            curve: "Curve only",
            instant: "Instant only",
        },
        modelSizes: { legacy: "Big", sm72e25: "Small", tiny: "Tiny" },
        modelDefault: "Default",
        modelPerCardNote: (size) => `${size} per card + note`,
        modelPerCardNoteRange: (low, high) =>
            `Average over benchmark collections. The stored state grows with a card's answers: about ${low} after its first answer, up to ${high} from its 16th answer.`,
        modelStateRamDisk: "Estimated state RAM / disk",
        modelStateUnavailable: "Estimate unavailable",
        modelLogloss: "LogLoss",
        modelCurve: "Curve",
        modelInstant: "Instant",
        modelBaseline: "Baseline",
        modelNotUsed: "Not used",
        modelRebuildBaseline: "Model replay time: baseline",
        modelRebuildSaving: (percent) => `About ${percent}% less model replay time`,
        modelLossLegend: "LogLoss is relative to Big with the same scheduler settings; lower is better.",
        modelEstimatesHelp: "About these estimates",
        modelEstimates: [
            "State estimates use this profile's card and note counts and the selected storage "
            + "precision. They include model state only, not model weights, shared state, cache "
            + "overhead, or other Anki memory and disk use. Actual usage can be lower when some "
            + "cards have no state.",
            "Factory LogLoss comes from 722 held-out users; the figures can vary across collections.",
            "Replay-time comparisons use a synthetic benchmark at the default state precision. "
            + "They exclude history loading and cache writes; your results depend on your computer "
            + "and review history.",
            "If you use Instant without Curve, the size's Instant model always runs alone. FSRS "
            + "supplies due dates and memory states, and RWKV workload simulation is unavailable.",
            "Older small models saved by earlier versions switch to Small when you save.",
        ],
        modelResults: ["Results: ", "Model Factory results", " · ", "Matched backup comparison"],
        modelResultsUrls: [
            "https://jschoreels.github.io/anki-rwkv/factory.html",
            "https://github.com/JSchoreels/anki/blob/main/docs/rwkv-sm56-2026-10-24.MD#matched-native-backup-check",
        ],
        modelSm92: "Show-time retrain of the release (SM92)",
        modelSm92Description: "Kept from an earlier version: one model for both schedulers. Pick a size above to switch.",
        singleModel: "Use one model for RWKV",
        singleModelExplanation:
            "When your presets use both RWKV-Instant and RWKV-Curve (including as Instant's "
            + "fallback), each normally uses its own model of the chosen size. Turn this on to use "
            + "the size's Curve model for both: it uses less memory, but Instant predictions are "
            + "slightly less accurate.",
        profileScope:
            "Applies to all decks in this profile on this computer. These settings do not sync. "
            + "Saving a different model prompts you to rebuild RWKV state when needed.",
        sameDayLimit: "Same-day reviews ignore review limit",
        sameDayLimitHelp:
            "Cards already answered during the current scheduler day can be shown again "
            + "after the maximum reviews/day limit is reached. Repeated answers do not "
            + "reduce the number of other review cards available that day. Intraday "
            + "learning and relearning cards already behave this way.",
        sameDay: "Allow same day review for (re)learning steps",
        skipQueues: "Skip learning/relearning queues with FSRS/RWKV",
        advanced: "Advanced",
        precompute: "Precompute next card before this card answer",
        precomputeHelp:
            "Update the answered card's score and use the scores computed before your "
            + "answer for the other cards, then update the queue in the background. This "
            + "can show the next card faster. Anki still waits when the queue must be rebuilt.",
        candidates: "Use faster, approximate queue updates",
        candidatesHelp:
            "After the first full update, RWKV rechecks only the cards most likely to "
            + "appear next. This makes queue updates faster for large decks, but other "
            + "cards keep an older estimate until a later update. Anki automatically bounds "
            + "the number rechecked at once. This setting applies when precomputation is on.",
        interval: "Update the RWKV queue every",
        intervalHelp:
            "How many answers to wait between RWKV queue updates. 1 updates the queue "
            + "after every answer. Higher values reduce the work RWKV does while you "
            + "review, but the queue may use older estimates between updates. With "
            + "precomputation off and retrievability ordering, Anki updates after every answer.",
        intraday: "Intraday learning/review order",
        intradayHelp:
            "With FSRS retrievability or Relative Overdueness sorting, show due intraday "
            + "learning and relearning cards before or after the other cards, keeping the "
            + "selected sort within each group. Mix keeps them in the shared sorted order. "
            + "Future learning steps still wait until their due time. With other review "
            + "sort orders, due intraday learning cards already have priority.",
        intradayOnlyFork:
            "This add-on keeps the setting where the fork reads it, and does not act on it: "
            + "with RWKV-Instant, due learning cards come first in the fork as well, and a "
            + "preset with FSRS is ordered by Anki itself.",
        intradayNote: "Anki will use the display order from the deck you select to study, and not any subdecks it may have.",
        mixChoices: [[0, "Mix with reviews"], [1, "Show after reviews"], [2, "Show before reviews"]],
        displayOrder: "Display Order",
        dailyLimits: "Daily Limits",
        lapses: "Lapses",
        easyDays: "Easy Days",
        // EasyDays.svelte; deck-config-load-balancer-enabled
        loadBalancer: "Enable load balancer",
        loadBalancerHelp:
            "Redistributes day-based review intervals within the available fuzz range to "
            + "smooth out workload. Affects the entire collection.",
        // LapseOptions.svelte; deck-config-leech-only-if-young
        leechYoung: "Only mark if young again",
        leechYoungHelp:
            "If enabled, cards are only marked as leeches at the configured threshold when "
            + "pressing Again makes the card young again: stability under 21 days with FSRS, "
            + "or interval under 21 days without FSRS.",
        // the manual's chapters the fork's help points to (ts/lib/tslib/help-page.ts)
        manual: {
            fsrs: "https://docs.ankiweb.net/deck-options.html#fsrs",
            maximumReviewsday: "https://docs.ankiweb.net/manual/deck-options#maximum-reviewsday",
            waiting: "https://docs.ankiweb.net/leeches.html#waiting",
        },
    };
    const ANKI = isObject(init.anki) ? init.anki : {};

    // The fork's styles for what stock Anki has no component for, and plain
    // ones for rows where no row of the page could be taken as a pattern.
    const STYLE = `
.rwkv-scheduler-options { container: rwkv-scheduler-controls / inline-size; }
.rwkv-scheduler-select { display: grid; grid-template-columns: 5fr 8fr; align-items: center; gap: 0.625rem; padding: 0.5rem 0.25rem; }
@container rwkv-scheduler-controls (max-width: 620px) {
    .rwkv-scheduler-select { grid-template-columns: 1fr; gap: 0.5rem; }
}
.rwkv-scheduler-label { display: flex; align-items: center; gap: 0.25rem; }
.rwkv-scheduler-recommendation { margin: 0.125rem 0 0; color: var(--fg-subtle); font-size: 0.75rem; }
.rwkv-star { color: var(--border-focus); margin-inline-end: 0.125rem; }
.rwkv-scheduler-choices { display: flex; flex-wrap: wrap; gap: 0.375rem; }
.rwkv-scheduler-choices label { position: relative; flex: 1 0 auto; margin: 0; padding: 0.375rem 0.5rem; border: 1px solid var(--border); border-radius: 0.375rem; color: var(--fg-subtle); cursor: pointer; font-size: 0.75rem; text-align: center; white-space: nowrap; }
.rwkv-scheduler-choices input { position: absolute; opacity: 0; width: 1px; height: 1px; }
.rwkv-scheduler-choices label:hover { background: var(--canvas-elevated); color: var(--fg); }
.rwkv-scheduler-choices label.active { background: color-mix(in srgb, var(--border-focus) 12%, var(--canvas-elevated)); border-color: var(--border-focus); color: var(--border-focus); }
.rwkv-scheduler-choices label:focus-within { outline: 2px solid var(--border-focus); outline-offset: 2px; }
.rwkv-mode-heading { align-items: center; display: flex; flex-wrap: wrap; gap: 0.375rem 0.625rem; margin: 0 0 0.25rem; }
.rwkv-mode-heading h2 { color: var(--fg); font-size: 1.0625rem; font-weight: 600; line-height: 1.4; margin: 0; }
.rwkv-mode-subtitle { color: var(--fg-subtle); font-size: 0.8125rem; }
.rwkv-mode-badge { background: var(--canvas-inset); border: 1px solid var(--border-subtle); border-radius: 1rem; color: var(--fg-link); font-size: 0.6875rem; font-weight: 500; line-height: 1.4; padding: 0.125rem 0.5rem; }
.rwkv-mode-divider { border-top: 1px solid var(--border-subtle); margin-top: 1.5rem; padding-top: 1.25rem; }
.rwkv-description { color: var(--fg-subtle); font-size: 0.875rem; font-style: italic; margin: 0.25rem 0 0.375rem; }
h2.rwkv-subheading { color: var(--fg-subtle); font-size: 0.875rem; font-weight: 600; margin: 1rem 0 0.25rem; }
.rwkv-note { color: var(--fg-subtle); font-size: 0.8125rem; line-height: 1.45; margin: 0.25rem 0 0.5rem; }
.rwkv-check { display: block; line-height: inherit; margin: 0.125rem 0 0.25rem; }
.rwkv-check input { margin-inline-end: 0.375rem; }
.rwkv-min-tabs { display: inline-flex; gap: 0.25rem; margin-inline-end: 0.5rem; flex-wrap: wrap; }
.rwkv-min-tab { background: transparent; border: 1px solid var(--border); border-radius: 0.375rem; color: var(--fg-subtle); cursor: pointer; font-size: 0.75rem; padding: 0.2rem 0.5rem; white-space: nowrap; }
.rwkv-min-tab:hover { background: var(--canvas-elevated); color: var(--fg); }
.rwkv-min-tab.active { background: color-mix(in srgb, var(--border-focus) 12%, var(--canvas-elevated)); border-color: var(--border-focus); color: var(--border-focus); }
.rwkv-repeat-spacing { align-items: center; border: 0; display: flex; flex-wrap: wrap; font-size: 0.875rem; gap: 0.375rem; margin: 0.5rem 0; min-inline-size: 0; padding: 0; }
.rwkv-repeat-value { --buttons-size: 14px; align-items: center; color: var(--fg-faint); display: inline-flex; gap: 0.125rem; }
.rwkv-repeat-value:hover, .rwkv-repeat-value:focus-within { color: var(--fg-subtle); }
.rwkv-repeat-input { align-items: center; background: var(--canvas-inset); border: 1px solid var(--border); border-radius: var(--border-radius); color: var(--fg); display: flex; gap: 0.25rem; margin: 0; padding-inline-end: 0.5rem; }
.rwkv-repeat-input:focus-within { border-color: var(--border-focus); }
.rwkv-repeat-input .spin-box { background: transparent; border: 0; width: 5rem; }
.rwkv-repeat-input input { min-width: 0; width: 0; }
.rwkv-repeat-unit { color: var(--fg-subtle); font-size: 0.75rem; white-space: nowrap; }
.rwkv-title { cursor: help; }
.rwkv-title:hover { text-decoration: underline dotted var(--fg-subtle); }
button.rwkv-scheduler-help { align-items: center; background: transparent; border: 0; border-radius: 50%; box-shadow: none; color: var(--fg-subtle); cursor: help; display: inline-flex; flex-shrink: 0; height: 1.5rem; justify-content: center; margin: 0; padding: 0; width: 1.5rem; }
button.rwkv-scheduler-help:hover { color: var(--fg); }
button.rwkv-scheduler-help:focus-visible { outline: 2px solid var(--border-focus) !important; outline-offset: 2px; }
button.rwkv-scheduler-help span { align-items: center; border: 1px solid var(--border); border-radius: 50%; display: inline-flex; font-size: 0.7rem; height: 1rem; justify-content: center; width: 1rem; }
@media (pointer: coarse) { button.rwkv-scheduler-help { height: 44px; width: 44px; } }
.rwkv-with-help { align-items: center; display: flex; gap: 0.25rem; }
button.rwkv-revert { background: none; border: 0; box-shadow: none; color: inherit; cursor: pointer; padding: 0 0.25rem; }
button.rwkv-revert.hide { display: none; }
.rwkv-plain-row { align-items: center; display: flex; gap: 0.5rem; justify-content: space-between; padding: 0.25rem 0; }
.rwkv-plain-row > div:last-child { align-items: center; display: flex; gap: 0.25rem; }
.rwkv-advanced { border-top: 1px solid var(--border-subtle); margin-top: 1rem; padding-top: 0.75rem; }
.rwkv-advanced summary { cursor: pointer; font-weight: 600; margin-bottom: 0.75rem; }
.rwkv-plain-row select { max-width: 16rem; }
.rwkv-plain-spin { width: 6rem; }
.rwkv-plain-spin input { width: 100%; }
.rwkv-buttons { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.rwkv-buttons .btn { margin-bottom: 0.375rem; }
.rwkv-model p { margin: 0.35rem 0 0; }
.rwkv-model-heading h3 { font-size: 0.9375rem; font-weight: 600; margin: 0; }
.rwkv-model-heading p, .rwkv-model-legend, .rwkv-model-estimates-help, .rwkv-model-sharing p, .rwkv-model-profile-scope { color: var(--fg-subtle); font-size: 0.8125rem; line-height: 1.45; }
.rwkv-model-sizes { display: grid; gap: 0.5rem; grid-template-columns: repeat(3, minmax(0, 1fr)); margin-top: 0.75rem; }
.rwkv-model-size { background: var(--canvas-elevated); border: 1px solid var(--border); border-radius: 0.4rem; cursor: pointer; display: block; margin: 0; min-width: 0; padding: 0.75rem; }
.rwkv-model-size.selected { background: color-mix(in srgb, var(--border-focus) 12%, var(--canvas-elevated)); border-color: var(--border-focus); }
.rwkv-model-size:focus-within { outline: 2px solid var(--border-focus); outline-offset: 1px; }
.rwkv-size-header { align-items: center; display: flex; flex-wrap: wrap; gap: 0.4rem; }
.rwkv-size-header input { accent-color: var(--border-focus); margin: 0; }
.rwkv-size-label { font-weight: 600; }
.rwkv-default-badge { background: var(--canvas); border-radius: 0.2rem; color: var(--fg-subtle); font-size: 0.6875rem; padding: 0.1rem 0.3rem; }
.rwkv-size-details { display: block; }
.rwkv-per-card { color: var(--fg-subtle); display: block; font-size: 0.75rem; margin-top: 0.35rem; }
.rwkv-size-stats { border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 0.15rem; margin-top: 0.5rem; padding-top: 0.5rem; }
.rwkv-state-size { font-size: 1.1rem; font-weight: 600; }
.rwkv-stat-caption { color: var(--fg-subtle); font-size: 0.6875rem; }
.rwkv-loss-row { display: flex; font-size: 0.75rem; gap: 0.4rem; justify-content: space-between; }
.rwkv-loss-row span:first-child { color: var(--fg-subtle); }
.rwkv-loss-row span:last-child { font-variant-numeric: tabular-nums; }
.rwkv-rebuild-saving { color: color-mix(in srgb, var(--fg) 65%, #32a86a); font-size: 0.75rem; font-weight: 600; margin-top: 0.2rem; }
.rwkv-rebuild-baseline { color: var(--fg-subtle); font-size: 0.75rem; margin-top: 0.2rem; }
.rwkv-model p.rwkv-model-legend { margin-top: 0.65rem; }
.rwkv-model-estimates-help { margin-top: 0.5rem; }
.rwkv-model-estimates-help summary { color: var(--fg-link); cursor: pointer; font-weight: inherit; margin-bottom: 0; }
.rwkv-model-sharing { border-top: 1px solid var(--border-subtle); margin-top: 1rem; padding-top: 0.75rem; }
.rwkv-model-row { align-items: center; display: flex; gap: 0.75rem; min-height: 2rem; }
.rwkv-single-model-label { flex: 1; font-weight: 600; margin: 0; }
.rwkv-model p.rwkv-model-profile-scope { border-top: 1px solid var(--border-subtle); margin-top: 1rem; padding-top: 0.75rem; }
.rwkv-kept-choice .rwkv-per-card { line-height: 1.45; }
@media (max-width: 600px) {
    .rwkv-model-sizes { grid-template-columns: 1fr; }
    .rwkv-model-size:not(.rwkv-kept-choice) { display: grid; gap: 0 0.75rem; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .rwkv-model-size:not(.rwkv-kept-choice) .rwkv-size-header { align-self: start; }
    .rwkv-model-size:not(.rwkv-kept-choice) .rwkv-size-details { display: contents; }
    .rwkv-model-size:not(.rwkv-kept-choice) .rwkv-per-card { grid-column: 1; }
    .rwkv-model-size:not(.rwkv-kept-choice) .rwkv-size-stats { border-left: 1px solid var(--border); border-top: 0; grid-column: 2; grid-row: 1 / span 2; margin: 0; padding: 0 0 0 0.75rem; }
}
`;

    function isObject(value) {
        return value !== null && typeof value === "object" && !Array.isArray(value);
    }

    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) {
            node.className = className;
        }
        if (text !== undefined) {
            node.textContent = text;
        }
        return node;
    }

    function report(error) {
        const text = String((error && error.stack) || error);
        try {
            globalThis.pycmd(init.prefix + "error:" + text);
        } catch (_) {
            console.error(text);
        }
    }

    // ---- values -----------------------------------------------------------

    let store = null; // the current preset's extra values
    let data = {};
    // not in a preset: kept here, and told to the add-on, until the page saves
    const models = isObject(init.models) ? init.models : {};
    const outside = {
        deck: init.deck,
        sameDay: !!init.sameDay,
        skipQueues: !!init.skipQueues,
        respectSubdecks: !!init.respectSubdecks,
        applyToSubdecks: false,
        minimumDeckOverride: typeof init.minimumDeckOverride === "number" ? init.minimumDeckOverride : null,
        minimumTodayOverride: typeof init.minimumTodayOverride === "number" ? init.minimumTodayOverride : null,
        minimumTodayActive: !!init.minimumTodayActive,
        loadBalancer: init.loadBalancer !== false, // Anki's own: on unless turned off
        // the profile's: the model's size and "Use one model for RWKV"
        model: typeof models.model === "string" ? models.model : "sm72e25",
        singleModel: models.singleModel === true,
    };
    const controls = []; // each brings one control in line with the values
    const onlyWithInstant = []; // shown while the preset uses RWKV-Instant
    const onlyWithCurve = []; // shown while it uses RWKV-Curve (its scheduler, or Instant's fallback)
    const onlyWithRwkv = []; // shown while it uses either
    const onlyWhenSuspending = []; // shown while the preset's leech action is to suspend

    function group(key) {
        return isObject(data[key]) ? data[key] : {};
    }

    function instant() {
        const stored = group(RWKV);
        if (INSTANT in stored) {
            return !!stored[INSTANT];
        }
        if (stored[CURVE] === true) {
            return false; // the fork saved it with RWKV-Curve as its scheduler
        }
        return !!init.enabledByDefault; // a preset the fork never saw
    }

    // ---- RWKV-Curve --------------------------------------------------------------------

    function curve() {
        return group(RWKV)[CURVE] === true;
    }

    /** The fork's `withScheduler`: RWKV-Instant keeps the fallback as it is. */
    function putScheduler(choice) {
        if (choice === "rwkv-instant") {
            putInstant(true);
            return;
        }
        putCurve(choice === "rwkv-curve");
        putInstant(false);
    }

    /** The fork's `withDueDateScheduler`: RWKV-Curve stored only when on. */
    function putCurve(on) {
        put(RWKV, CURVE, true, !on);
    }

    function schedulerChoice() {
        return instant() ? "rwkv-instant" : curve() ? "rwkv-curve" : "fsrs";
    }

    /** RWKV-Curve's rows in the RWKV section (RwkvOptions.svelte). */
    function curveRows() {
        const heading = el("div", "rwkv-mode-heading rwkv-curve-heading");
        heading.id = "rwkv-curve-heading";
        heading.append(el("h2", "", TEXT.curve), el("span", "rwkv-mode-subtitle", TEXT.curveSubtitle));
        const description = el("p", "rwkv-description rwkv-curve-description", TEXT.curveDescription);
        const enforce = switchRow({
            id: "rwkv-enforce-grade-order",
            title: TEXT.enforce,
            help: "enforce",
            fallback: true,
            get: () => group(RWKV)[ENFORCE] !== false,
            set: (v) => put(RWKV, ENFORCE, false, v),
        });
        controls.push(() => heading.classList.toggle("rwkv-mode-divider", instant()));
        const rows = [heading, description, enforce, rescheduleButton()];
        onlyWithCurve.push(...rows);
        return rows;
    }

    /**
     * The fork's "Reschedule Cards with RWKV-Curve Intervals" (C7): the page is
     * saved, then the review cards of this deck and its subdecks get the curve's
     * intervals (reschedule.py).
     */
    function rescheduleButton() {
        const holder = el("div", "rwkv-buttons rwkv-reschedule");
        const button = el("button", "btn btn-outline-primary", TEXT.reschedule);
        button.type = "button";
        button.id = "rwkv-reschedule";
        button.addEventListener("click", (event) => {
            event.preventDefault();
            const save = document.querySelector(".button-bar button.primary");
            button.disabled = true;
            button.textContent = TEXT.rescheduling;
            if (!save) {
                // no Save button where Anki 26.09 has it: rescheduled without saving
                globalThis.pycmd(init.prefix + "reschedule-now");
            } else {
                globalThis.pycmd(init.prefix + JSON.stringify(outside));
                globalThis.pycmd(init.prefix + "reschedule");
                save.click(); // Anki closes the window when it has saved
            }
            // still here: the page did not save (it says why), or was not asked to
            setTimeout(() => {
                if (save) {
                    globalThis.pycmd(init.prefix + "reschedule-cancelled");
                }
                button.disabled = false;
                button.textContent = TEXT.reschedule;
            }, 8000);
        });
        holder.append(button);
        return holder;
    }

    function count(name, fallback) {
        const value = group(RWKV)[name];
        const number = Number(value);
        if (value === null || value === undefined || !Number.isFinite(number)) {
            return fallback;
        }
        return Math.max(0, Math.trunc(number));
    }

    /** Stores one value of the preset; `leaveOut`: as the fork does for a default. */
    function put(key, name, value, leaveOut) {
        const shown = instant();
        store.update((current) => {
            const next = Object.assign({}, isObject(current) ? current : {});
            const fields = Object.assign({}, isObject(next[key]) ? next[key] : {});
            if (leaveOut) {
                delete fields[name];
            } else {
                fields[name] = value;
            }
            if (Object.keys(fields).length) {
                next[key] = fields;
            } else {
                delete next[key];
            }
            // A preset that is changed here gets the scheduler it is shown
            // with written out where the fork would read it otherwise: on,
            // where it is on only by the add-on's reading (beside a stored
            // RWKV-Curve, or by `presets_without_a_choice_use_rwkv`); off,
            // where that setting would turn it on. Off is the fork's default
            // and is otherwise not stored, as in the fork.
            const rwkv = Object.assign({}, isObject(next[RWKV]) ? next[RWKV] : {});
            if (name !== INSTANT && !(INSTANT in rwkv) && (shown || (init.enabledByDefault && rwkv[CURVE] !== true))) {
                rwkv[INSTANT] = shown;
                next[RWKV] = rwkv;
            }
            // and "Same-Day Repeats" as shown, where nothing is stored (the fork would read 5 and 30)
            if ((rwkv[INSTANT] === true || rwkv[CURVE] === true) && (!(REVIEWS in rwkv) || !(SECONDS in rwkv))) {
                if (!(REVIEWS in rwkv)) {
                    rwkv[REVIEWS] = DEFAULT_REVIEWS;
                }
                if (!(SECONDS in rwkv)) {
                    rwkv[SECONDS] = DEFAULT_SECONDS;
                }
                next[RWKV] = rwkv;
            }
            return next;
        });
    }

    /** The preset's scheduler, stored as the fork stores it (see `put`). */
    function putInstant(on) {
        const explicitOff = !!init.enabledByDefault && !curve();
        put(RWKV, INSTANT, on, !on && !explicitOff);
    }

    function intradayMix() {
        const stored = group(DISPLAY);
        const value = stored[INTRADAY];
        if (value === 0 || value === 1 || value === 2) {
            return value;
        }
        return !(INTRADAY in stored) && stored[INTRADAY_LEGACY] === true ? BEFORE : MIX;
    }

    /** As the fork's page stores it: nothing while the value is the one read. */
    function putIntradayMix(value) {
        if (intradayMix() === value && !(INTRADAY_LEGACY in group(DISPLAY))) {
            return;
        }
        store.update((current) => {
            const next = Object.assign({}, isObject(current) ? current : {});
            const fields = Object.assign({}, isObject(next[DISPLAY]) ? next[DISPLAY] : {});
            delete fields[INTRADAY_LEGACY];
            fields[INTRADAY] = value;
            next[DISPLAY] = fields;
            return next;
        });
    }

    // ---- "Only mark if young again" ------------------------------------------

    function leechYoung() {
        return group(LAPSE)[YOUNG] === true;
    }

    /** `value`: true, false, or undefined for no entry (off, as the fork leaves its default out). */
    function storeLeechYoung(value) {
        store.update((current) => {
            const next = Object.assign({}, isObject(current) ? current : {});
            const fields = Object.assign({}, isObject(next[LAPSE]) ? next[LAPSE] : {});
            if (value === undefined) {
                delete fields[YOUNG];
            } else {
                fields[YOUNG] = value;
            }
            if (Object.keys(fields).length) {
                next[LAPSE] = fields;
            } else {
                delete next[LAPSE];
            }
            return next;
        });
    }

    /** Whether the preset shown is one the fork saved with the option on in
     * its own field, which stock Anki leaves out when it saves the preset. */
    function savedByForkAsYoung() {
        const names = Array.isArray(init.leechYoungFromFork) ? init.leechYoungFromFork : [];
        const label = document.querySelector(".button-bar .select-container .label");
        const shown = label ? label.textContent.trim() : "";
        return names.some((name) => shown.startsWith(name + " ("));
    }

    function putLeechYoung(on) {
        // (off for a preset of the fork's: written out, or the fork's field would still say on)
        storeLeechYoung(on ? true : savedByForkAsYoung() ? false : undefined);
    }

    /** Such a preset gets the value among what the page saves as soon as it
     * is shown: the page then saves it with the preset, where Anki alone
     * would drop it. (After the page has drawn the preset's name.) */
    function keepForksLeechYoung() {
        if (!(YOUNG in group(LAPSE)) && savedByForkAsYoung()) {
            storeLeechYoung(true);
        }
    }

    /** The page's "Leech action" shows the choice in words: the text for "Suspend Card". */
    function leechActionLabel() {
        const titles = root ? root.querySelectorAll(".setting-title") : [];
        for (const title of titles) {
            if (title.textContent.trim() === init.leechAction) {
                const item = title.closest(".item");
                return item ? item.querySelector(".select-container .label") : null;
            }
        }
        return null;
    }

    function suspendsLeeches() {
        const label = leechActionLabel();
        return !label || !init.leechSuspend || label.textContent.trim() === init.leechSuspend;
    }

    function putOutside(name, value) {
        outside[name] = value;
        globalThis.pycmd(init.prefix + JSON.stringify(outside));
        refresh();
    }

    function refresh() {
        const on = instant();
        for (const node of onlyWithInstant) {
            node.style.display = on ? "" : "none";
        }
        const curveOn = curve();
        for (const node of onlyWithCurve) {
            node.style.display = curveOn ? "" : "none";
        }
        for (const node of onlyWithRwkv) {
            node.style.display = on || curveOn ? "" : "none";
        }
        const suspends = suspendsLeeches();
        for (const node of onlyWhenSuspending) {
            node.style.display = suspends ? "" : "none";
        }
        for (const sync of controls) {
            sync();
        }
    }

    // ---- rows, after the page's own where there is one to copy -----------------

    const root = document.querySelector(".deck-options-page");

    function pattern(test) {
        const items = root ? root.querySelectorAll(".dynamically-slottable > .item") : [];
        for (const item of items) {
            if (test(item)) {
                return item;
            }
        }
        return null;
    }

    const switchPattern = pattern(
        (item) => item.querySelector(".setting-title") && item.querySelector("input.form-check-input")
            && !item.querySelector("ul, select, .spin-box"),
    );
    const spinPattern = pattern(
        (item) => item.querySelector(".setting-title") && item.querySelector(".spin-box input")
            && !item.querySelector("ul, select, .suffix"),
    );
    const globalIcon = root ? root.querySelector(".setting-title .inline-icon") : null;
    const revertPattern = root ? root.querySelector(".config-input .revert > div") : null;
    const itemClass = (switchPattern || spinPattern || { className: "item" }).className;

    // ---- help, in the fork's help windows -------------------------------------------
    //
    // The fork opens a help window when a setting's name is clicked: the
    // section's settings in a list, the chosen one's text beside it
    // (HelpModal.svelte). Where the add-on's rows stand in a section of the
    // page's own, the page's window for that section gets their entries, in
    // the fork's places; the RWKV section and Easy Days, which have none in
    // stock Anki, get a window made after the page's own.

    // key: [where, position in the fork's list, title, text, options]
    const HELP = {
        sameDayLimit: ["limits", 2, () => TEXT.sameDayLimit, () => [TEXT.sameDayLimitHelp], { url: TEXT.manual.maximumReviewsday }],
        leechYoung: ["lapses", 4, () => TEXT.leechYoung, () => [leechYoungHelpHtml()], { url: TEXT.manual.waiting }],
        intraday: ["order", 4, () => TEXT.intraday, () => [TEXT.intradayHelp, TEXT.intradayNote, TEXT.intradayOnlyFork], {}],
        scheduler: ["fsrs", 1, () => TEXT.scheduler, () => [heading("RWKV"), TEXT.schedulerHelp, heading("FSRS"), TEXT.fsrsDescription, TEXT.schedulerOnlyInstant], {
            url: TEXT.manual.fsrs,
            references: [[TEXT.readMore, TEXT.readMoreUrl], [TEXT.readMoreFsrs, TEXT.readMoreFsrsUrl]],
        }],
        fallback: ["fsrs", 2, () => TEXT.fallback, () => [TEXT.fallbackHelp, TEXT.schedulerOnlyInstant], {}],
        loadBalancer: ["easy", 0, () => TEXT.loadBalancer, () => [TEXT.loadBalancerHelp], { url: TEXT.manual.fsrs, global: true, fsrsOnly: true }],
        enforce: ["rwkv", -1, () => TEXT.enforce, () => [TEXT.enforceHelp], {}], // first in the fork's list
        minimum: ["rwkv", 0, () => TEXT.minimum, () => [TEXT.minimumHelp], {}],
        subdecks: ["rwkv", 1, () => TEXT.subdecks, () => [TEXT.subdecksHelp], {}],
        candidates: ["rwkv", 2, () => TEXT.candidates, () => [TEXT.candidatesHelp], {}],
        precompute: ["rwkv", 3, () => TEXT.precompute, () => [TEXT.precomputeHelp], {}],
        interval: ["rwkv", 4, () => TEXT.interval, () => [TEXT.intervalHelp], {}],
        firstReview: ["rwkv", 5, () => TEXT.firstReview, () => [TEXT.firstReviewHelp], {}],
        spacing: ["rwkv", 6, () => TEXT.spacingTitle, () => [TEXT.spacingHelp], {}],
    };
    const helpOpeners = {}; // key -> opens its window at its entry
    const helpWindows = []; // what was made: for the tests

    function heading(text) {
        return el("h3", "", text);
    }

    function leechYoungHelpHtml() {
        // the fork's text renders `Again` as code
        const p = el("p");
        const [before, after] = TEXT.leechYoungHelp.split("Again");
        p.append(before, el("code", "", "Again"), after);
        return p;
    }

    /** A setting's name opens the fork's help window at its entry. */
    function help(item, title, key) {
        title.classList.add("rwkv-title");
        title.dataset.rwkvHelp = key;
        title.addEventListener("click", (event) => {
            event.preventDefault();
            event.stopPropagation();
            openHelp(key);
        });
    }

    function openHelp(key) {
        const open = helpOpeners[key];
        if (open) {
            open();
        }
    }

    /** The fork's question-mark button (SchedulerHelpButton.svelte). */
    function helpButton(title, open) {
        const button = el("button", "rwkv-scheduler-help");
        button.type = "button";
        button.setAttribute("aria-label", `${ANKI.help || "Help"}: ${title}`);
        const mark = el("span", "", "?");
        mark.setAttribute("aria-hidden", "true");
        button.append(mark);
        button.addEventListener("click", (event) => {
            event.preventDefault();
            event.stopPropagation();
            open();
        });
        return button;
    }

    function moreInfo(url, name) {
        // tr.help_for_more_info, with the link the fork puts in (HelpSection.svelte)
        const box = el("p");
        const text = String(ANKI.moreInfo || "For more information, see LINK in the manual.");
        const at = text.indexOf("LINK");
        const link = el("a", "", name);
        link.href = url;
        link.title = String(ANKI.openManual || "Open NAME in the manual").replace("NAME", name);
        box.append(at < 0 ? text : text.slice(0, at), link, at < 0 ? "" : text.slice(at + 4));
        return box;
    }

    /** One entry's text, as HelpSection.svelte lays it out. */
    function helpItem(template, key) {
        const [, , title, texts, options] = HELP[key];
        const item = el("div", "carousel-item");
        item.dataset.rwkvHelp = key;
        const rowTemplate = template ? template.querySelector(".row") : null;
        const row = rowTemplate ? rowTemplate.cloneNode(false) : el("div", "row");
        const h2Template = template ? template.querySelector("h2") : null;
        const h2 = h2Template ? h2Template.cloneNode(false) : el("h2");
        h2.textContent = title();
        row.append(h2);
        if (options.global) {
            const icon = root ? root.querySelector(".modal .carousel-item .icon") : null;
            if (icon) {
                const own = icon.cloneNode(true);
                own.title = TEXT.global;
                row.append(" ", own);
            }
        }
        for (const text of texts()) {
            row.append(typeof text === "string" ? el("p", "", text) : text);
        }
        item.append(row);
        if (options.url || options.references) {
            item.append(el("hr"));
            const redirectTemplate = root ? root.querySelector(".modal .carousel-item .chapter-redirect") : null;
            const redirect = redirectTemplate ? redirectTemplate.cloneNode(false) : el("div", "chapter-redirect");
            if (options.references) {
                const list = el("ul");
                for (const [label, url] of options.references) {
                    const link = el("a", "", label);
                    link.href = url;
                    const li = el("li");
                    li.append(link);
                    list.append(li);
                }
                redirect.append(list);
            }
            if (options.url) {
                redirect.append(moreInfo(options.url, title()));
            }
            item.append(redirect);
        }
        return item;
    }

    function keysFor(where) {
        return Object.keys(HELP).filter((key) => where === "*" || HELP[key][0] === where).sort((a, b) => HELP[a][1] - HELP[b][1]);
    }

    /** Shows `item` in a carousel without Bootstrap's own (the page's) instance. */
    function showItem(carousel, item, buttons, button) {
        for (const node of carousel.querySelectorAll(".carousel-item")) {
            node.classList.remove("active", "carousel-item-start", "carousel-item-end", "carousel-item-next", "carousel-item-prev");
        }
        item.classList.add("active");
        // the page's list follows Bootstrap's event: none of its own is chosen now
        const event = new Event("slide.bs.carousel");
        event.to = Array.from(carousel.querySelectorAll(".carousel-item")).indexOf(item);
        event.rwkvOwn = true;
        carousel.dispatchEvent(event);
        for (const other of buttons) {
            other.classList.toggle("active", other === button);
        }
    }

    /** The page's own window for a section, with the add-on's entries in it. */
    function extendHelp(section, where) {
        const modal = section ? section.querySelector(".help-badge .modal") : null;
        const badge = section ? section.querySelector(".help-badge button.badge") : null;
        const list = modal ? modal.querySelector("nav ul") : null;
        const carousel = modal ? modal.querySelector(".carousel") : null;
        const inner = carousel ? carousel.querySelector(".carousel-inner") : null;
        if (!modal || !badge || !list || !list.firstElementChild || !inner || !inner.firstElementChild) {
            return false;
        }
        const pageButtons = Array.from(list.querySelectorAll("li button"));
        const template = inner.firstElementChild;
        const mine = [];
        for (const key of keysFor(where)) {
            const li = list.firstElementChild.cloneNode(true);
            const button = li.querySelector("button");
            button.classList.remove("active", "d-none");
            button.textContent = HELP[key][2]();
            button.dataset.rwkvHelp = key;
            list.insertBefore(li, list.children[HELP[key][1]] || null);
            const item = helpItem(template, key);
            inner.append(item);
            mine.push(button);
            const show = () => showItem(carousel, item, mine, button);
            button.addEventListener("click", show);
            helpOpeners[key] = () => {
                badge.click();
                show();
            };
        }
        carousel.addEventListener("slide.bs.carousel", (event) => {
            if (!event.rwkvOwn) {
                for (const button of mine) {
                    button.classList.remove("active");
                }
            }
        });
        // the page's own entries, for the question-mark buttons beside its rows
        section.rwkvOpenPageHelp = (index) => {
            badge.click();
            if (pageButtons[index]) {
                pageButtons[index].click();
            }
        };
        helpWindows.push({ where, modal });
        return true;
    }

    /** A help window of the add-on's, made after the page's own (HelpModal.svelte). */
    function ownHelp(header, where, title, url) {
        const pattern = root ? root.querySelector(".help-badge .modal") : null;
        const keys = keysFor(where);
        if (!pattern || !keys.length) {
            return false;
        }
        const modal = pattern.cloneNode(true);
        modal.classList.add("rwkv-help-modal");
        modal.dataset.rwkvHelp = where;
        const heading_ = modal.querySelector(".modal-title");
        if (heading_) {
            heading_.textContent = title;
        }
        const redirect = modal.querySelector(".modal-header .chapter-redirect");
        if (redirect) {
            if (url) {
                redirect.replaceChildren(moreInfo(url, title));
            } else {
                redirect.remove();
            }
        }
        const list = modal.querySelector("nav ul");
        const carousel = modal.querySelector(".carousel");
        const inner = carousel.querySelector(".carousel-inner");
        const liTemplate = list.firstElementChild;
        const template = inner.firstElementChild;
        list.replaceChildren();
        inner.replaceChildren();
        const buttons = [];
        for (const key of keys) {
            const li = liTemplate.cloneNode(true);
            const button = li.querySelector("button");
            button.classList.remove("active", "d-none");
            button.textContent = HELP[key][2]();
            button.dataset.rwkvHelp = key;
            const item = helpItem(template, key);
            if (HELP[key][4].fsrsOnly && init.fsrs === false) {
                button.classList.add("d-none");
                item.classList.add("d-none");
            }
            list.append(li);
            inner.append(item);
            buttons.push(button);
            const show = () => showItem(carousel, item, buttons, button);
            button.addEventListener("click", show);
            helpOpeners[key] = () => {
                openModal(modal);
                show();
            };
        }
        const first = inner.querySelector(".carousel-item:not(.d-none)");
        if (first) {
            first.classList.add("active");
            buttons[Array.from(inner.children).indexOf(first)].classList.add("active");
        }
        for (const close of modal.querySelectorAll(".btn-close, .modal-footer .btn")) {
            close.removeAttribute("data-bs-dismiss");
            close.addEventListener("click", () => closeModal(modal));
        }
        document.body.append(modal);
        if (header) {
            const pageBadge = root.querySelector(".help-badge");
            let holder = header.querySelector(".help-badge");
            if (!holder) {
                holder = pageBadge ? pageBadge.cloneNode(false) : el("div", "help-badge position-absolute");
                header.append(holder);
            }
            const badge = pageBadge ? pageBadge.querySelector("button.badge") : null;
            if (badge) {
                const own = badge.cloneNode(true);
                own.addEventListener("click", () => openModal(modal));
                holder.replaceChildren(own);
            }
        }
        helpWindows.push({ where, modal });
        return true;
    }

    /** Bootstrap's look for a window the page's own Bootstrap does not know. */
    function openModal(modal) {
        if (modal.classList.contains("show")) {
            return;
        }
        const backdrop = el("div", "modal-backdrop fade");
        modal.rwkvBackdrop = backdrop;
        document.body.append(backdrop);
        modal.style.display = "block";
        modal.removeAttribute("aria-hidden");
        modal.setAttribute("aria-modal", "true");
        modal.setAttribute("role", "dialog");
        document.body.classList.add("modal-open");
        void modal.offsetWidth; // (so that the fade runs)
        backdrop.classList.add("show");
        modal.classList.add("show");
        modal.rwkvKeys = (event) => {
            if (event.key === "Escape") {
                closeModal(modal);
            }
        };
        document.addEventListener("keydown", modal.rwkvKeys);
        modal.rwkvOutside = (event) => {
            if (event.target === modal) {
                closeModal(modal);
            }
        };
        modal.addEventListener("click", modal.rwkvOutside);
    }

    function closeModal(modal) {
        if (!modal.classList.contains("show")) {
            return;
        }
        modal.classList.remove("show");
        modal.style.display = "none";
        modal.setAttribute("aria-hidden", "true");
        modal.removeAttribute("aria-modal");
        document.removeEventListener("keydown", modal.rwkvKeys);
        modal.removeEventListener("click", modal.rwkvOutside);
        if (modal.rwkvBackdrop) {
            modal.rwkvBackdrop.remove();
        }
        if (!document.querySelector(".modal.show")) {
            document.body.classList.remove("modal-open");
        }
    }

    function setTitle(title, text, global) {
        title.textContent = text;
        if (global) {
            if (globalIcon) {
                const icon = globalIcon.cloneNode(true);
                icon.title = TEXT.global;
                title.append(" ", icon);
            } else {
                title.title = TEXT.global;
            }
        }
    }

    /** A revert arrow like the page's, or a plain one. */
    function revertButton() {
        const own = revertPattern ? revertPattern.cloneNode(true) : null;
        const button = own ? own.querySelector("button") : null;
        if (button) {
            return { box: own, button };
        }
        const plain = el("button", "rwkv-revert", "↺");
        return { box: plain, button: plain };
    }

    /** Wires a revert arrow: shown while the value is not the default. */
    function revert(parts, isDefault, restore) {
        parts.button.title = TEXT.revert;
        parts.button.addEventListener("click", (event) => {
            event.preventDefault();
            restore();
        });
        return () => parts.box.classList.toggle("hide", isDefault());
    }

    function plainRow(input) {
        const item = el("div", itemClass);
        const row = el("div", "rwkv-plain-row");
        const title = el("div", "setting-title");
        const side = el("div");
        const arrow = revertButton();
        side.append(arrow.box, input);
        row.append(title, side);
        item.append(row);
        return { item, title, box: arrow.box, button: arrow.button };
    }

    function switchRow(o) {
        let parts = null;
        let input = null;
        if (switchPattern) {
            const item = switchPattern.cloneNode(true);
            const button = item.querySelector(".revert button");
            parts = { item, title: item.querySelector(".setting-title"), box: button && button.parentElement, button };
            input = item.querySelector("input.form-check-input");
            const label = item.querySelector("label");
            if (label) {
                label.removeAttribute("for"); // a click on the title shows the help
            }
        }
        if (!parts || !parts.button || !input) {
            const holder = el("div", "form-check form-switch");
            input = el("input", "form-check-input");
            input.type = "checkbox";
            holder.append(input);
            parts = plainRow(holder);
        }
        input.id = o.id;
        input.disabled = false;
        input.setAttribute("aria-label", o.title);
        setTitle(parts.title, o.title, o.global);
        if (o.help) {
            help(parts.item, parts.title, o.help);
        }
        input.addEventListener("change", () => o.set(input.checked));
        const showRevert = revert(parts, () => o.get() === o.fallback, () => o.set(o.fallback));
        controls.push(() => {
            input.checked = o.get();
            showRevert();
        });
        return parts.item;
    }

    /** A number field with the page's arrows. Returns what brings it in line. */
    function spin(box, o) {
        const input = box.querySelector("input");
        input.type = "number";
        input.id = o.id;
        input.min = String(o.min);
        input.max = String(o.max);
        input.step = "1";
        input.setAttribute("aria-label", o.label);
        const down = box.querySelector(".decrement");
        const up = box.querySelector(".increment");
        const within = (value) => Math.min(o.max, Math.max(o.min, value));
        input.addEventListener("input", () => {
            // as typed, so that a Save does not miss it; the field is put right on leaving
            const value = Number(input.value);
            if (input.value !== "" && Number.isInteger(value) && value === within(value)) {
                o.set(value);
            }
        });
        input.addEventListener("change", () => {
            const value = Math.trunc(Number(input.value));
            o.set(Number.isFinite(value) && input.value !== "" ? within(value) : o.get());
            input.value = String(o.get());
        });
        if (down) {
            down.addEventListener("click", () => o.set(within(o.get() - 1)));
        }
        if (up) {
            up.addEventListener("click", () => o.set(within(o.get() + 1)));
        }
        return () => {
            const value = o.get();
            if (document.activeElement !== input || Number(input.value) !== value) {
                input.value = String(value);
            }
            if (down) {
                down.classList.toggle("active", value > o.min);
            }
            if (up) {
                up.classList.toggle("active", value < o.max);
            }
        };
    }

    function spinBox() {
        const pattern_ = spinPattern && spinPattern.querySelector(".spin-box");
        if (pattern_) {
            return pattern_.cloneNode(true);
        }
        const box = el("div", "spin-box rwkv-plain-spin");
        box.append(el("input"));
        return box;
    }

    function spinRow(o) {
        let parts = null;
        let box = null;
        if (spinPattern) {
            const item = spinPattern.cloneNode(true);
            const button = item.querySelector(".revert button");
            parts = { item, title: item.querySelector(".setting-title"), box: button && button.parentElement, button };
            box = item.querySelector(".spin-box");
        }
        if (!parts || !parts.button || !box) {
            box = spinBox();
            parts = plainRow(box);
        }
        setTitle(parts.title, o.title, false);
        if (o.help) {
            help(parts.item, parts.title, o.help);
        }
        const sync = spin(box, { id: o.id, label: o.title, min: o.min, max: o.max, get: o.get, set: o.set });
        const showRevert = revert(parts, () => o.get() === o.fallback, () => o.set(o.fallback));
        controls.push(() => {
            sync();
            showRevert();
        });
        return parts.item;
    }

    /** A row with a list to choose from. */
    function selectRow(o) {
        const select = el("select", "form-select");
        select.id = o.id;
        select.setAttribute("aria-label", o.title);
        for (const [value, label] of o.choices) {
            const option = el("option", "", label);
            option.value = String(value);
            select.append(option);
        }
        const parts = plainRow(select);
        setTitle(parts.title, o.title, false);
        help(parts.item, parts.title, o.help);
        select.addEventListener("change", () => o.set(Number(select.value)));
        const showRevert = revert(parts, () => o.get() === o.fallback, () => o.set(o.fallback));
        controls.push(() => {
            select.value = String(o.get());
            showRevert();
        });
        return parts.item;
    }

    /** The fork's SchedulerSelect: a title with what is recommended, and the choices. */
    function choiceRow(o) {
        const item = el("div", itemClass + " rwkv-scheduler-options");
        item.id = o.id;
        const row = el("div", "rwkv-scheduler-select");
        const left = el("div");
        const label = el("div", "rwkv-scheduler-label");
        const title = el("span", "setting-title", o.title);
        title.id = o.id + "-label";
        label.append(title);
        left.append(label);
        if (o.recommended) {
            const line = el("p", "rwkv-scheduler-recommendation");
            line.id = o.id + "-recommendation";
            const star = el("span", "rwkv-star", "★");
            star.setAttribute("aria-hidden", "true");
            line.append(star, " " + o.recommended);
            left.append(line);
        }
        const choices = el("div", "rwkv-scheduler-choices");
        choices.setAttribute("role", "radiogroup");
        choices.setAttribute("aria-labelledby", title.id);
        const labels = [];
        for (const choice of o.choices) {
            const chip = el("label");
            const input = el("input");
            input.type = "radio";
            input.name = o.id;
            input.value = choice.value;
            input.addEventListener("change", () => {
                if (input.checked) {
                    o.set(choice.value);
                }
            });
            chip.append(input, " " + choice.label);
            choices.append(chip);
            labels.push([chip, input, choice.value]);
        }
        row.append(left, choices);
        item.append(row);
        help(item, title, o.help);
        label.append(helpButton(o.title, () => openHelp(o.help)));
        controls.push(() => {
            const value = o.get();
            for (const [chip, input, own] of labels) {
                input.checked = own === value;
                chip.classList.toggle("active", own === value);
            }
        });
        return item;
    }

    /** The fork's RwkvRepeatSpacing: "Minimum [N reviews] and [S seconds] between repeats". */
    function repeatSpacing() {
        const item = el("div", itemClass);
        const set = el("fieldset", "rwkv-repeat-spacing");
        set.id = "rwkv-repeat-spacing";
        set.append(el("legend", "visually-hidden", TEXT.spacingTitle));
        const titles = [];
        const part = (text) => {
            const title = el("div", "setting-title", text);
            titles.push(title);
            return title;
        };
        const value = (o) => {
            const holder = el("div", "rwkv-repeat-value");
            const label = el("label", "rwkv-repeat-input");
            const box = spinBox();
            const unit = el("span", "rwkv-repeat-unit");
            unit.setAttribute("aria-hidden", "true");
            label.append(el("span", "visually-hidden", o.label), box, unit);
            const arrow = revertButton();
            holder.append(label, arrow.box);
            const sync = spin(box, o);
            const showRevert = revert(arrow, () => o.get() === o.fallback, () => o.set(o.fallback));
            controls.push(() => {
                sync();
                showRevert();
                unit.textContent = o.unit[o.get() === 1 ? 0 : 1];
            });
            return holder;
        };
        set.append(
            part(TEXT.spacing[0]),
            value({
                id: "rwkv-repeat-reviews",
                label: TEXT.spacingReviews,
                unit: TEXT.review,
                min: 0,
                max: 10000,
                fallback: DEFAULT_REVIEWS,
                get: () => count(REVIEWS, DEFAULT_REVIEWS),
                set: (v) => put(RWKV, REVIEWS, v, false),
            }),
            part(TEXT.spacing[1]),
            value({
                id: "rwkv-repeat-seconds",
                label: TEXT.spacingSeconds,
                unit: TEXT.second,
                min: 0,
                max: 86400,
                fallback: DEFAULT_SECONDS,
                get: () => count(SECONDS, DEFAULT_SECONDS),
                set: (v) => put(RWKV, SECONDS, v, false),
            }),
            part(TEXT.spacing[2]),
        );
        item.append(set);
        for (const title of titles) {
            help(item, title, "spacing");
        }
        return item;
    }

    /** The page's own controls set as a person would set them: the
     * comparison window's "Save Changes to Preset" (SimulatorModal.svelte
     * `saveConfigToPreset`). Returns, for each value, whether it was set. */
    async function setPageValues(values) {
        const words = isObject(init.workload) ? init.workload : {};
        const itemOf = (text) => {
            const title = text && root ? Array.from(root.querySelectorAll(".setting-title")).find((node) => !node.closest(".modal") && !node.closest("#rwkv-section") && node.textContent.trim() === text) : null;
            return title ? title.closest(".item") : null;
        };
        const done = {};
        const spinTo = (key, text, value) => {
            const item = itemOf(text);
            const input = item ? item.querySelector(".spin-box input") : null;
            if (!input || value === undefined) {
                done[key] = false;
                return;
            }
            input.focus();
            input.value = String(value);
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.dispatchEvent(new Event("change", { bubbles: true }));
            input.blur();
            done[key] = true;
        };
        const switchTo = (key, text, value) => {
            const item = itemOf(text);
            const input = item ? item.querySelector("input.form-check-input") : null;
            if (!input || value === undefined) {
                done[key] = false;
                return;
            }
            if (input.checked !== !!value) {
                input.click();
            }
            done[key] = true;
        };
        const chooseIn = async (key, text, label) => {
            // the page's list (Select.svelte): opened, then its option, once it has drawn them
            const item = itemOf(text);
            const opener = item ? item.querySelector(".select-container[role=combobox]") : null;
            if (!opener || !label) {
                done[key] = false;
                return;
            }
            const current = opener.querySelector(".label");
            if (current && current.textContent.trim() === label) {
                done[key] = true;
                return;
            }
            const pause = () => new Promise((resolve) => setTimeout(resolve, 50));
            let option = null;
            for (let tries = 0; tries < 30 && !option; tries++) {
                if (opener.getAttribute("aria-expanded") !== "true" && tries % 10 === 0) {
                    opener.click();
                }
                await pause();
                option = Array.from(document.querySelectorAll("#popover [role=option]")).find((node) => node.textContent.trim() === label && node.getClientRects().length > 0);
            }
            if (option) {
                option.click();
            } else if (opener.getAttribute("aria-expanded") === "true") {
                opener.click(); // (closes the list again)
            }
            await new Promise((resolve) => setTimeout(resolve, 50));
            done[key] = !!current && current.textContent.trim() === label;
        };
        spinTo("newPerDay", words.newLimit, values.newPerDay);
        spinTo("reviewsPerDay", words.reviewLimit, values.reviewsPerDay);
        spinTo("maximumReviewInterval", words.maximumInterval, values.maximumReviewInterval);
        switchTo("newCardsIgnoreReviewLimit", words.newCardsIgnoreReviewLimit, values.newCardsIgnoreReviewLimit);
        const orders = new Map(Array.isArray(words.reviewOrders) ? words.reviewOrders : []);
        spinTo("leechThreshold", words.leechThreshold, values.leechThreshold);
        await chooseIn("reviewOrder", words.reviewSortOrder, orders.get(values.reviewOrder));
        await chooseIn("leechAction", init.leechAction, values.suspendLeeches ? init.leechSuspend : words.leechTagOnly);
        return done;
    }

    // ---- the model: the fork's RwkvModelOptions ---------------------------------------

    const language = document.documentElement.lang || undefined;
    function numberFormat(options) {
        try {
            return new Intl.NumberFormat(language, options);
        } catch (_) {
            return new Intl.NumberFormat(undefined, options);
        }
    }
    const oneDecimal = numberFormat({ maximumFractionDigits: 1 });
    const twoDecimals = numberFormat({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const whole = numberFormat({ maximumFractionDigits: 0 });

    function formatBytes(bytes) {
        if (bytes < 1000) {
            return `${oneDecimal.format(bytes)} B`;
        }
        if (bytes < 1000000) {
            return `${oneDecimal.format(bytes / 1000)} KB`;
        }
        if (bytes < 1000000000) {
            return `${oneDecimal.format(bytes / 1000000)} MB`;
        }
        return `${oneDecimal.format(bytes / 1000000000)} GB`;
    }

    function formatLoss(value) {
        if (value === undefined || value === null) {
            return TEXT.modelNotUsed;
        }
        return value === 0 ? TEXT.modelBaseline : `+${twoDecimals.format(value)}%`;
    }

    function modelSection() {
        const section = el("section", "rwkv-model");
        section.id = "rwkv-model";
        section.setAttribute("aria-label", TEXT.model);
        const heading = el("div", "rwkv-model-heading");
        const layout = el("p");
        layout.id = "rwkv-model-layout";
        const known = Number.isFinite(models.cards) && Number.isFinite(models.notes);
        heading.append(
            el("h3", "", TEXT.modelHeading),
            el("p", "", known ? TEXT.modelSummary(whole.format(models.cards), whole.format(models.notes)) : "Estimated model state"),
            layout,
        );
        const sizes = el("div", "rwkv-model-sizes");
        sizes.setAttribute("role", "radiogroup");
        sizes.setAttribute("aria-label", TEXT.model);

        const radio = (value, label) => {
            const input = el("input");
            input.type = "radio";
            input.name = "rwkv-model-size";
            input.value = value;
            input.setAttribute("aria-labelledby", `rwkv-model-size-${value}-label`);
            input.setAttribute("aria-describedby", `rwkv-model-size-${value}-details`);
            input.addEventListener("change", () => {
                if (input.checked) {
                    putOutside("model", value);
                }
            });
            const name = el("span", "rwkv-size-label", label);
            name.id = `rwkv-model-size-${value}-label`;
            const header = el("span", "rwkv-size-header");
            header.append(input, name);
            return header;
        };

        const card = (estimate) => {
            const size = estimate.size;
            const box = el("label", "rwkv-model-size");
            box.dataset.size = size;
            const header = radio(size, TEXT.modelSizes[size]);
            if (size === "sm72e25") {
                header.append(el("span", "rwkv-default-badge", TEXT.modelDefault));
            }
            const details = el("span", "rwkv-size-details");
            details.id = `rwkv-model-size-${size}-details`;
            const stats = el("span", "rwkv-size-stats");
            const total = estimate.totalStateBytes;
            const row = (name, value) => {
                const line = el("span", "rwkv-loss-row");
                line.append(el("span", "", name), el("span", "", value));
                return line;
            };
            stats.append(
                el("span", "rwkv-state-size", total === undefined || total === null ? TEXT.modelStateUnavailable : `≈ ${formatBytes(total)}`),
                el("span", "rwkv-stat-caption", TEXT.modelStateRamDisk),
                el("span", "rwkv-stat-caption", TEXT.modelLogloss),
                row(TEXT.modelCurve, formatLoss(estimate.curveLoss)),
                row(TEXT.modelInstant, formatLoss(estimate.instantLoss)),
            );
            if (estimate.replaySaving !== undefined && estimate.replaySaving !== null) {
                stats.append(
                    size === "legacy"
                        ? el("span", "rwkv-rebuild-baseline", TEXT.modelRebuildBaseline)
                        : el("span", "rwkv-rebuild-saving", TEXT.modelRebuildSaving(estimate.replaySaving)),
                );
            }
            const perCard = el("span", "rwkv-per-card", TEXT.modelPerCardNote(formatBytes(estimate.perCardAndNote)));
            if (Array.isArray(estimate.perCardAndNoteRange) && estimate.perCardAndNoteRange.length === 2) {
                perCard.title = TEXT.modelPerCardNoteRange(
                    formatBytes(estimate.perCardAndNoteRange[0]),
                    formatBytes(estimate.perCardAndNoteRange[1]),
                );
            }
            details.append(perCard, stats);
            box.append(header, details);
            return box;
        };

        // an explicitly saved SM92 stays selectable until a size is chosen
        const kept = el("label", "rwkv-model-size rwkv-kept-choice");
        kept.dataset.size = "sm92";
        const keptDetails = el("span", "rwkv-per-card", TEXT.modelSm92Description);
        keptDetails.id = "rwkv-model-size-sm92-details";
        kept.append(radio("sm92", TEXT.modelSm92), keptDetails);

        const legend = el("p", "rwkv-model-legend", TEXT.modelLossLegend);
        const about = el("details", "rwkv-model-estimates-help");
        about.id = "rwkv-model-estimates-help";
        about.append(el("summary", "", TEXT.modelEstimatesHelp), ...TEXT.modelEstimates.map((text) => el("p", "", text)));
        const results = el("p");
        const link = (text, url) => {
            const a = el("a", "", text);
            a.href = url;
            return a;
        };
        results.append(
            TEXT.modelResults[0],
            link(TEXT.modelResults[1], TEXT.modelResultsUrls[0]),
            TEXT.modelResults[2],
            link(TEXT.modelResults[3], TEXT.modelResultsUrls[1]),
        );
        about.append(results);

        const sharing = el("div", "rwkv-model-sharing");
        const sharingRow = el("div", "rwkv-model-row");
        const single = el("input", "form-check-input");
        single.type = "checkbox";
        single.id = "rwkv-single-model";
        single.setAttribute("role", "switch");
        single.addEventListener("change", () => putOutside("singleModel", single.checked));
        const singleLabel = el("label", "rwkv-single-model-label", TEXT.singleModel);
        singleLabel.htmlFor = single.id;
        const singleHolder = el("div", "form-check form-switch");
        singleHolder.append(single);
        sharingRow.append(singleLabel, singleHolder);
        sharing.append(sharingRow, el("p", "", TEXT.singleModelExplanation));

        section.append(heading, sizes, legend, about, sharing, el("p", "rwkv-model-profile-scope", TEXT.profileScope));

        let drawn = null;
        controls.push(() => {
            const selected = outside.model;
            const which = outside.singleModel ? 1 : 0;
            // the cards are made again only when their figures change: the
            // fork's depend on "Use one model for RWKV"
            if (drawn !== which) {
                drawn = which;
                const list = Array.isArray(models.estimates) && Array.isArray(models.estimates[which]) ? models.estimates[which] : [];
                sizes.replaceChildren(...list.map(card), kept);
                layout.textContent = TEXT.modelLayouts[(models.layouts || [])[which]] || TEXT.modelLayouts.instant;
            }
            kept.style.display = selected === "sm92" ? "" : "none";
            for (const box of sizes.children) {
                const own = box.dataset.size === selected;
                box.classList.toggle("selected", own);
                box.querySelector("input").checked = own;
            }
            // (the fork: only a size has an Instant model of its own beside the two-head one)
            sharing.style.display = selected in TEXT.modelSizes ? "" : "none";
            single.checked = outside.singleModel;
        });
        return section;
    }

    /** The fork's "Build Cache": the page is saved, then the state is built from history. */
    function buildCacheButton() {
        const holder = el("div", "d-flex flex-wrap gap-2 rwkv-buttons");
        const button = el("button", "btn btn-outline-primary", TEXT.buildCache);
        button.type = "button";
        button.id = "rwkv-build-cache";
        button.title = TEXT.buildCacheTitle;
        button.addEventListener("click", (event) => {
            event.preventDefault();
            const save = document.querySelector(".button-bar button.primary");
            button.disabled = true;
            button.textContent = TEXT.rebuilding;
            if (!save) {
                // no Save button where Anki 26.09 has it: built without saving
                globalThis.pycmd(init.prefix + "build-now");
            } else {
                globalThis.pycmd(init.prefix + JSON.stringify(outside));
                globalThis.pycmd(init.prefix + "build");
                save.click(); // Anki closes the window when it has saved
            }
            // still here: the page did not save (it says why), or was not asked to
            setTimeout(() => {
                if (save) {
                    globalThis.pycmd(init.prefix + "build-cancelled");
                }
                button.disabled = false;
                button.textContent = TEXT.buildCache;
            }, 8000);
        });
        holder.append(button);
        return holder;
    }

    // ---- the settings ----------------------------------------------------------------

    function build() {
        const scheduler = choiceRow({
            id: "rwkv-review-scheduler",
            title: TEXT.scheduler,
            recommended: TEXT.recommended,
            help: "scheduler",
            choices: [
                { value: "fsrs", label: "FSRS" },
                { value: "rwkv-curve", label: "RWKV-Curve" },
                { value: "rwkv-instant", label: "RWKV-Instant" },
            ],
            get: schedulerChoice,
            set: putScheduler,
        });
        // In the fork: FSRS-6, FSRS-7 or RWKV-Curve. Here FSRS is Anki's own.
        const fallback = choiceRow({
            id: "rwkv-due-date-scheduler",
            title: TEXT.fallback,
            help: "fallback",
            choices: [
                { value: "fsrs", label: "FSRS" },
                { value: "rwkv-curve", label: "RWKV-Curve" },
            ],
            get: () => (curve() ? "rwkv-curve" : "fsrs"),
            set: (value) => putCurve(value === "rwkv-curve"),
        });

        const heading = el("div", "rwkv-mode-heading");
        heading.append(el("h2", "", TEXT.instant), el("span", "rwkv-mode-badge", TEXT.badge), el("span", "rwkv-mode-subtitle", TEXT.subtitle));
        const description = el("p", "rwkv-description", TEXT.description);
        let minimumTab = outside.minimumTodayActive ? "today" : outside.minimumDeckOverride !== null ? "deck" : "preset";
        const minimumGet = () => {
            if (minimumTab === "today") {
                return outside.minimumTodayOverride ?? outside.minimumDeckOverride ?? count(MINIMUM, 0);
            }
            if (minimumTab === "deck") {
                return outside.minimumDeckOverride ?? count(MINIMUM, 0);
            }
            return count(MINIMUM, 0);
        };
        const minimumSet = (v) => {
            if (minimumTab === "today") {
                outside.minimumTodayOverride = v;
                putOutside("minimumTodayActive", true);
            } else if (minimumTab === "deck") {
                putOutside("minimumDeckOverride", v);
            } else {
                put(RWKV, MINIMUM, v, v === 0);
            }
        };
        const minimum = spinRow({
            id: "rwkv-minimum-reviews",
            title: TEXT.minimum,
            help: "minimum",
            min: 0,
            max: 9999,
            fallback: 0,
            get: minimumGet,
            set: minimumSet,
        });
        const minTabsBar = el("div", "rwkv-min-tabs");
        minTabsBar.setAttribute("role", "tablist");
        const minTabButtons = {};
        const selectMinTab = (tab) => {
            if (tab === minimumTab) {
                return;
            }
            const prevVal = minimumGet();
            minimumTab = tab;
            if (tab === "preset") {
                outside.minimumDeckOverride = null;
                putOutside("minimumTodayActive", false);
            } else if (tab === "deck") {
                outside.minimumDeckOverride = outside.minimumDeckOverride ?? prevVal;
                putOutside("minimumTodayActive", false);
            } else {
                outside.minimumTodayOverride = outside.minimumTodayOverride ?? prevVal;
                putOutside("minimumTodayActive", true);
            }
        };
        for (const key of ["preset", "deck", "today"]) {
            const btn = el("button", "rwkv-min-tab", TEXT.minimumTabs[key]);
            btn.type = "button";
            btn.setAttribute("role", "tab");
            btn.dataset.rwkvMinTab = key;
            btn.addEventListener("click", () => selectMinTab(key));
            minTabsBar.append(btn);
            minTabButtons[key] = btn;
        }
        const minInputBox = minimum.querySelector(".config-input");
        if (minInputBox) {
            minInputBox.prepend(minTabsBar);
        } else {
            minimum.append(minTabsBar);
        }
        controls.push(() => {
            for (const key of ["preset", "deck", "today"]) {
                const active = minimumTab === key;
                minTabButtons[key].classList.toggle("active", active);
                minTabButtons[key].setAttribute("aria-selected", active ? "true" : "false");
            }
        });
        const subdecks = switchRow({
            id: "rwkv-respect-subdeck-minimums",
            title: TEXT.subdecks,
            help: "subdecks",
            fallback: false,
            get: () => outside.respectSubdecks,
            set: (v) => putOutside("respectSubdecks", v),
        });
        const apply = el("label", "rwkv-check");
        const applyInput = el("input");
        applyInput.type = "checkbox";
        applyInput.id = "rwkv-apply-to-subdecks";
        applyInput.addEventListener("change", () => putOutside("applyToSubdecks", applyInput.checked));
        apply.append(applyInput, TEXT.applyToSubdecks);
        controls.push(() => {
            applyInput.checked = outside.applyToSubdecks;
        });
        subdecks.append(apply);
        // The fork's "Advanced", closed at first: the model's size, and when
        // the queue's scores are made again.
        const advanced = el("details", "rwkv-advanced");
        advanced.id = "rwkv-advanced";
        const instantAdvanced = [
            el("h2", "rwkv-subheading", TEXT.instant),
            switchRow({
                id: "rwkv-precompute-next-card",
                title: TEXT.precompute,
                help: "precompute",
                fallback: true,
                get: () => group(RWKV)[PRECOMPUTE] !== false,
                set: (v) => put(RWKV, PRECOMPUTE, false, v),
            }),
            switchRow({
                id: "rwkv-candidate-refresh",
                title: TEXT.candidates,
                help: "candidates",
                fallback: false,
                get: () => group(RWKV)[CANDIDATES] === true,
                set: (v) => put(RWKV, CANDIDATES, true, !v),
            }),
            spinRow({
                id: "rwkv-refresh-interval",
                title: TEXT.interval,
                help: "interval",
                min: 1,
                max: 10000,
                fallback: 1,
                get: () => Math.min(10000, Math.max(1, count(INTERVAL, 1))),
                set: (v) => put(RWKV, INTERVAL, v, v === 1),
            }),
        ];
        advanced.append(el("summary", "", TEXT.advanced), modelSection(), ...instantAdvanced);
        const instantRows = [heading, description, minimum, subdecks, el("h2", "rwkv-subheading", TEXT.sameDayRepeats), repeatSpacing()];
        onlyWithInstant.push(...instantRows, ...instantAdvanced);
        const body = [
            ...instantRows,
            ...curveRows(),
            el("h2", "rwkv-subheading", TEXT.maintenance),
            buildCacheButton(),
            advanced,
        ];
        const intraday = selectRow({
            id: "rwkv-intraday-learning-mix",
            title: TEXT.intraday,
            help: "intraday",
            choices: TEXT.mixChoices,
            fallback: MIX,
            get: intradayMix,
            set: putIntradayMix,
        });

        const sameDayLimit = switchRow({
            id: "rwkv-same-day-limit",
            title: TEXT.sameDayLimit,
            help: "sameDayLimit",
            fallback: false,
            get: () => !!group(FSRS)[SAME_DAY_LIMIT],
            set: (v) => put(FSRS, SAME_DAY_LIMIT, true, !v),
        });
        const sameDay = switchRow({
            id: "rwkv-allow-same-day",
            title: TEXT.sameDay,
            global: true,
            fallback: true,
            get: () => outside.sameDay,
            set: (v) => putOutside("sameDay", v),
        });
        const skipQueues = switchRow({
            id: "rwkv-skip-queues",
            title: TEXT.skipQueues,
            global: true,
            fallback: false,
            get: () => outside.skipQueues,
            set: (v) => putOutside("skipQueues", v),
        });
        const leechYoungRow = switchRow({
            id: "rwkv-leech-only-if-young",
            title: TEXT.leechYoung,
            help: "leechYoung",
            fallback: false,
            get: leechYoung,
            set: putLeechYoung,
        });
        onlyWhenSuspending.push(leechYoungRow);
        const loadBalancer = switchRow({
            id: "rwkv-load-balancer",
            title: TEXT.loadBalancer,
            help: "loadBalancer",
            global: true,
            fallback: false, // (the fork's arrow: shown while the switch is on)
            get: () => outside.loadBalancer,
            set: (v) => putOutside("loadBalancer", v),
        });
        return { scheduler, fallback, body, sameDayLimit, sameDay, skipQueues, intraday, leechYoung: leechYoungRow, loadBalancer };
    }

    // ---- where they go ---------------------------------------------------------------

    function slot(section) {
        return section ? section.querySelector(".dynamically-slottable") : null;
    }

    function items(holder) {
        return Array.from(holder.children).filter((node) => node.classList.contains("item"));
    }

    /** Where the fork has them. False if the page is not built as expected. */
    function placeAsFork(parts) {
        const column = root ? root.querySelector(".container-columns > div") : null;
        const sections = column ? Array.from(column.children).filter((node) => node.classList.contains("row-columns")) : [];
        // Daily Limits, New Cards, Lapses, Display Order, FSRS
        if (sections.length !== 5) {
            return false;
        }
        const [limits, lapses, order, fsrs] = [slot(sections[0]), slot(sections[2]), slot(sections[3]), slot(sections[4])];
        const box = sections[4].firstElementChild;
        const h1 = box ? box.querySelector("h1") : null;
        // Easy Days: the slot after the page's list of days
        const days = document.getElementById("easy_day_steplist");
        const easy = days && days.parentElement ? days.parentElement.querySelector(".dynamically-slottable") : null;
        if (!limits || !lapses || !order || !fsrs || !h1 || !easy || !items(fsrs).length || items(lapses).length < 2 || items(order).length < 5) {
            return false;
        }
        // Display Order: after "Interday learning/review order", before "Review sort order"
        items(order)[3].after(parts.intraday);
        // Daily Limits: after "Maximum reviews/day" and its warning, before the collection-wide switches
        const firstSwitch = items(limits).find((item) => item.querySelector("input.form-check-input"));
        if (firstSwitch) {
            firstSwitch.before(parts.sameDayLimit);
        } else {
            limits.append(parts.sameDayLimit);
        }
        // Lapses: after "Relearning steps" and its warning; and at the end, after "Leech action"
        items(lapses)[1].after(parts.sameDay, parts.skipQueues);
        lapses.append(parts.leechYoung);
        // Easy Days: first, before the days
        easy.prepend(parts.loadBalancer);
        // FSRS (the fork's "Scheduler"): after the switch that turns FSRS on
        items(fsrs)[0].after(parts.scheduler, parts.fallback);
        // RWKV: a section like the page's own, after it
        const row = el("div", sections[4].className);
        row.id = "rwkv-section";
        const container = el("div", box.className);
        container.setAttribute("style", box.getAttribute("style") || "");
        const head = el("div", "position-relative");
        head.append(el("h1", h1.className, TEXT.section));
        const body = el("div", fsrs.className);
        body.append(...parts.body);
        container.append(head, body);
        row.append(container);
        sections[4].after(row);
        // ("Skip learning/relearning queues" acts on every preset: it is always there)
        onlyWithInstant.push(parts.sameDayLimit, parts.fallback);
        onlyWithRwkv.push(row, parts.sameDay);
        // the fork's help windows
        for (const [section, where, title] of [[sections[0], "limits", TEXT.dailyLimits], [sections[2], "lapses", TEXT.lapses], [sections[3], "order", TEXT.displayOrder], [sections[4], "fsrs", "FSRS"]]) {
            if (!extendHelp(section, where)) {
                ownHelp(null, where, title, "");
            }
        }
        ownHelp(head, "rwkv", TEXT.section, "");
        const easyContainer = easy.closest(".container");
        ownHelp(easyContainer ? easyContainer.querySelector(".position-relative") : null, "easy", TEXT.easyDays, TEXT.manual.fsrs);
        // the question marks of the fork's Scheduler card beside the page's two rows
        const pageRows = [
            [items(fsrs)[0].querySelector(".setting-title"), 0],
            [Array.from(sections[4].querySelectorAll(".setting-title")).find((title) => title.textContent.trim() === ANKI.desiredRetention), 1],
        ];
        for (const [title, index] of pageRows) {
            const where = title ? title.closest("label") || title : null;
            if (where && where.parentElement && sections[4].rwkvOpenPageHelp) {
                where.parentElement.classList.add("rwkv-with-help");
                where.after(helpButton(title.textContent.trim(), () => sections[4].rwkvOpenPageHelp(index)));
            }
        }
        window.rwkvReviewHelp = { windows: helpWindows, open: openHelp };
        return true;
    }

    /** In the page's "Add-ons" section. */
    function placeInAddons(page, parts, done) {
        page.addHtmlAddon('<div id="rwkv-section"></div>', () => {
            const holder = document.getElementById("rwkv-section");
            const rest = el("div");
            rest.append(el("h2", "rwkv-subheading", TEXT.section), ...parts.body);
            const limitsPart = el("div");
            limitsPart.append(el("h2", "rwkv-subheading", TEXT.dailyLimits), parts.sameDayLimit);
            holder.append(
                parts.scheduler,
                parts.fallback,
                rest,
                limitsPart,
                el("h2", "rwkv-subheading", TEXT.lapses),
                parts.sameDay,
                parts.skipQueues,
                parts.leechYoung,
                el("h2", "rwkv-subheading", TEXT.displayOrder),
                parts.intraday,
                el("h2", "rwkv-subheading", TEXT.easyDays),
                parts.loadBalancer,
            );
            onlyWithInstant.push(parts.fallback, limitsPart);
            onlyWithRwkv.push(rest, parts.sameDay);
            ownHelp(null, "*", TEXT.section, "");
            window.rwkvReviewHelp = { windows: helpWindows, open: openHelp };
            done("addons");
        });
    }

    function start(page) {
        const style = el("style");
        style.textContent = STYLE;
        document.head.append(style);
        store = page.auxData();
        const parts = build();
        const done = (placement) => {
            let waiting = false;
            const later = () => {
                // once the page has drawn what belongs to the preset shown
                if (!waiting) {
                    waiting = true;
                    setTimeout(() => {
                        waiting = false;
                        keepForksLeechYoung();
                        refresh();
                    }, 0);
                }
            };
            store.subscribe((value) => {
                data = isObject(value) ? value : {};
                refresh();
                later();
            });
            // the leech action is the page's own control: a change to what it shows is watched
            const action = leechActionLabel();
            const actionItem = action ? action.closest(".item") : null;
            if (actionItem && typeof MutationObserver === "function") {
                new MutationObserver(later).observe(actionItem, { subtree: true, childList: true, characterData: true });
            }
            window.rwkvReviewDeckOptionsPlacement = placement;
            if (typeof rwkvReviewFsrsTools === "function") {
                try {
                    rwkvReviewFsrsTools({
                        init, root, el, report, openModal, closeModal, helpButton,
                        anki: ANKI,
                        store: () => store,
                        data: () => data,
                        outside: () => outside,
                        onRefresh: (sync) => controls.push(sync),
                    });
                } catch (error) {
                    report(error);
                }
            }
            if (typeof rwkvReviewWorkloadTools === "function") {
                try {
                    rwkvReviewWorkloadTools({
                        init, el, report, openModal, closeModal, spinRow, switchRow, refresh, openHelp,
                        anki: ANKI,
                        setPageValues,
                    });
                } catch (error) {
                    report(error);
                }
            }
            // what the page holds that is not in a preset, from the start:
            // the add-on then knows of a save, and writes the model as the fork does
            globalThis.pycmd(init.prefix + JSON.stringify(outside));
            globalThis.pycmd(init.prefix + "placed:" + placement);
        };
        if (init.placement !== "addons" && placeAsFork(parts)) {
            done("fork");
        } else {
            placeInAddons(page, parts, done);
        }
    }

    Promise.resolve(globalThis.$deckOptions)
        .then((page) => {
            if (!page || typeof page.auxData !== "function") {
                throw new Error("this Anki's deck options page has no add-on interface");
            }
            start(page);
        })
        .catch(report);
}
