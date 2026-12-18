"""The fork's RWKV settings, read and written where the fork keeps them.

The JSchoreels fork stores its per-preset RWKV options in the preset under the
key "jschoreels.rwkv" (stock Anki keeps keys it does not know), and its two
collection-wide switches as collection settings. Reading and writing them
there means that a collection used with the fork, with this add-on and with a
phone build of the fork has one set of settings.

They are edited in Anki's deck options screen (deckoptions.py, deckoptions.js).
A preset's values are written there by the page itself, in the form
`rwkv_fields` and `fsrs_fields` give; `write_deck_options` writes what is not
in a preset. `write_preset` and `write_same_day_limit` do in Python what the
page does (scripts and the tests use them).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PRESET_KEY = "jschoreels.rwkv"
PRESET_FSRS_KEY = "jschoreels.fsrs"
# a deck's own switch "Also honor subdeck minimums", kept in the deck
DECK_SUBDECK_MINIMUMS_KEY = "jschoreels.rwkv.respect_subdeck_minimums"
# per-deck and "Today only" RWKV-Instant minimum reviews per day (build 126)
DECK_REVIEW_MINIMUM_KEY = "jschoreels.rwkv.minimum_reviews_per_day"
DECK_REVIEW_MINIMUM_TODAY_KEY = "jschoreels.rwkv.minimum_reviews_today"
# net review-limit increase added by Custom Study today (so it does not inflate the daily minimum)
DECK_REVIEW_LIMIT_EXTENSION_KEY = "jschoreels.rwkv.review_limit_extension"

# The preset's "Intraday learning/review order", kept by the fork's deck
# options page under a key of its own (ts/routes/deck-options/display-order-settings.ts).
PRESET_DISPLAY_KEY = "jschoreels.deckoptions"
INTRADAY_MIX = "intraday_learning_mix"
INTRADAY_LEGACY = "intraday_learning_before_reviews"

# The fork's defaults (rslib/src/deckconfig/mod.rs) for "Same-Day Repeats": what the
# fork and the add-on read where nothing is stored. Both values are also written on
# save so that the fork (and its AnkiDroid build) reads the exact values shown.
FORK_MIN_OTHER_ANSWERS = 5
FORK_MIN_SECONDS = 30
DEFAULT_MIN_OTHER_ANSWERS = FORK_MIN_OTHER_ANSWERS
DEFAULT_MIN_SECONDS = FORK_MIN_SECONDS
DEFAULT_REFRESH_INTERVAL = 1  # "Update the RWKV queue every" N answers
DEFAULT_BATCH_SIZE = 512  # how many cards "faster, approximate queue updates" rechecks (the fork's hidden rwkv_review_batch_size)

# Anki's review orders (deck options, "Review sort order").
ORDER_DUE, ORDER_DUE_THEN_DECK, ORDER_DECK_THEN_DUE = 0, 1, 2
ORDER_INTERVAL_UP, ORDER_INTERVAL_DOWN, ORDER_EASE_UP, ORDER_EASE_DOWN = 3, 4, 5, 6
ORDER_RECALL_UP, ORDER_RANDOM, ORDER_ADDED, ORDER_ADDED_DOWN = 7, 8, 9, 10
ORDER_RECALL_DOWN, ORDER_OVERDUENESS = 11, 12

# Anki's "New/review order" and "Interday learning/review order".
MIX_WITH_REVIEWS, AFTER_REVIEWS, BEFORE_REVIEWS = 0, 1, 2

# Lapses → "Only mark if young again". The fork keeps it in the preset as a
# field of its own (number 66 of the preset's message, which stock Anki does
# not know and leaves out when it saves the preset), and in the preset's older
# form, which is also what a sync carries, as "leechOnlyIfYoung" beside the
# other lapse settings. Stock Anki keeps a key it does not know there, so that
# is where the add-on writes it.
LAPSE = "lapse"
LEECH_ONLY_IF_YOUNG = "leechOnlyIfYoung"
_FORK_FIELD_LEECH_ONLY_IF_YOUNG = 66
YOUNG_LEECH_THRESHOLD_DAYS = 21  # rslib/src/scheduler/states/review.rs

# Collection settings of the fork's that stock Anki does not know, and one of
# Anki's own that the fork puts into the deck options (Easy Days).
SHOW_FUZZ_DELTA = "showFuzzDeltaAboveAnswerButtons"  # Preferences → Review
SAME_DAY = "fsrsShortTermWithStepsEnabled"  # "Allow same day review for (re)learning steps": on unless set
SKIP_QUEUES = "fsrsLearningQueuesDisabled"  # "Skip learning/relearning queues": on unless set (the fork: off)
LOAD_BALANCER = "loadBalancerEnabled"
# The add-on's own (Preferences → Review): the model's recall of the card on the
# question side, on the answer side, and whether capped review counts split into
# `M (/N)` instead of showing the actual due total directly; off unless set.
SHOW_RECALL_QUESTION = "rwkvFukibiShowRecallOnQuestion"
SHOW_RECALL_ANSWER = "rwkvFukibiShowRecallOnAnswer"
SHOW_REVIEW_LIMIT_SPLIT = "rwkvFukibiShowReviewLimitSplit"


@dataclass(frozen=True)
class PresetSettings:
    """What a preset says about RWKV-Instant."""

    enabled: bool  # RWKV-Instant orders the reviews of decks with this preset
    min_other_answers: int  # a card just answered waits for this many other answers
    min_seconds: int  # and for this many seconds
    minimum_per_day: int  # top up the day's reviews to this many, lowest recall first
    review_order: int
    ignore_limit_same_day: bool  # a card already answered today does not count against the review limit
    new_mix: int = 0  # Anki's "New/review order": MIX_WITH_REVIEWS, AFTER_REVIEWS, BEFORE_REVIEWS
    interday_mix: int = 0  # the same for cards in learning steps of a day or more
    # the fork's "Advanced" settings of RWKV-Instant: when predictions are made again
    precompute: bool = True  # "Precompute next card before this card answer"
    refresh_interval: int = DEFAULT_REFRESH_INTERVAL  # "Update the RWKV queue every"
    candidate_refresh: bool = False  # "Use faster, approximate queue updates"
    batch_size: int = DEFAULT_BATCH_SIZE
    intraday_mix: int = 0  # "Intraday learning/review order"; see docs/TECHNICAL.md for where it acts


@dataclass(frozen=True)
class CollectionSettings:
    same_day: bool  # "Allow same day review": a card answered today may come back today
    skip_learning_queues: bool  # "Skip learning/relearning queues": answers leave a card in review
    fsrs: bool
    # Anki's own two, from its deck options ("Daily limits"):
    new_ignore_review_limit: bool = False  # off: new cards studied today use up the review limit too
    limits_from_top: bool = False  # on: the limits of the decks above the selected one apply as well
    load_balancer: bool = True  # Anki's load balancer ("Enable load balancer": on unless turned off)


# Bumped whenever the add-on itself writes collection preferences so callers
# caching `all_config()` (e.g. reviewer.py) see direct writes immediately.
_config_epoch = 0


def collection_settings(col: Any) -> CollectionSettings:
    # One call for the whole configuration: asking for a key that is not
    # there costs Anki some 60 ms each time inside the application (the
    # backend builds an error with a backtrace), and stock collections do
    # not have the fork's keys.
    config = col.all_config()
    same_day = config.get("fsrsShortTermWithStepsEnabled")
    return CollectionSettings(
        same_day=True if same_day is None else bool(same_day),
        skip_learning_queues=config.get(SKIP_QUEUES) is not False,  # (on unless set: the add-on's default)
        fsrs=bool(config.get("fsrs", False)),
        new_ignore_review_limit=bool(config.get("newCardsIgnoreReviewLimit", False)),
        limits_from_top=bool(config.get("applyAllParentLimits", False)),
        load_balancer=config.get(LOAD_BALANCER) is not False,
    )


def show_fuzz_delta(col: Any) -> bool:
    """Preferences → Review → "Show fuzz delta next to answer button
    intervals", where the fork keeps it; off unless set."""
    # (the whole configuration in one call: a single key that is not there is slow to ask for)
    return col.all_config().get(SHOW_FUZZ_DELTA) is True


def write_show_fuzz_delta(col: Any, show: bool, step_before: int | None = None) -> Any:
    """Writes that preference if it differs from what is there (a collection
    that never met the fork gets no key for the default). `step_before`:
    Anki's undo position before the Preferences window saved; if its own save
    made an undo step since, this one joins it, as the fork saves all of them
    in one step. Returns Anki's account of the change, or None."""
    global _config_epoch
    if bool(show) == show_fuzz_delta(col):
        return None
    status = col.undo_status()
    own_step = step_before is None or status.last_step == step_before or not status.undo
    target = col.add_custom_undo_entry(col.tr.preferences_preferences()) if own_step else status.last_step
    col.set_config(SHOW_FUZZ_DELTA, bool(show), undoable=True)
    _config_epoch += 1
    return col.merge_undo_entries(target)


def show_recall(col: Any) -> tuple[bool, bool]:
    """Whether the reviewer shows the model's recall of the card on the
    question side, and on the answer side."""
    config = col.all_config()
    return config.get(SHOW_RECALL_QUESTION) is True, config.get(SHOW_RECALL_ANSWER) is True


def write_show_recall(col: Any, question: bool, answer: bool, step_before: int | None = None) -> Any:
    """Writes those two where they differ from what is there, in the undo
    step of the Preferences window's own save as `write_show_fuzz_delta`
    does. Returns Anki's account of the change, or None."""
    global _config_epoch
    now = show_recall(col)
    if (bool(question), bool(answer)) == now:
        return None
    status = col.undo_status()
    own_step = step_before is None or status.last_step == step_before or not status.undo
    target = col.add_custom_undo_entry(col.tr.preferences_preferences()) if own_step else status.last_step
    for key, value, before in ((SHOW_RECALL_QUESTION, question, now[0]), (SHOW_RECALL_ANSWER, answer, now[1])):
        if bool(value) != before:
            col.set_config(key, bool(value), undoable=True)
    _config_epoch += 1
    return col.merge_undo_entries(target)


def show_review_limit_split(col: Any) -> bool:
    """Whether review counts capped by daily limits show the fork's `M (/N)`
    split format instead of showing the actual due count `N` directly; off
    unless set."""
    return col.all_config().get(SHOW_REVIEW_LIMIT_SPLIT) is True


def write_show_review_limit_split(col: Any, show: bool, step_before: int | None = None) -> Any:
    """Writes `SHOW_REVIEW_LIMIT_SPLIT` where it differs, joining the
    Preferences window's undo step when present."""
    global _config_epoch
    if bool(show) == show_review_limit_split(col):
        return None
    status = col.undo_status()
    own_step = step_before is None or status.last_step == step_before or not status.undo
    target = col.add_custom_undo_entry(col.tr.preferences_preferences()) if own_step else status.last_step
    col.set_config(SHOW_REVIEW_LIMIT_SPLIT, bool(show), undoable=True)
    _config_epoch += 1
    return col.merge_undo_entries(target)


def load_balancer_enabled(col: Any) -> bool:
    """Anki's load balancer, which the fork's deck options show under Easy
    Days as "Enable load balancer" (on unless turned off)."""
    return col.all_config().get(LOAD_BALANCER) is not False


def _varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, at
        shift += 7


def _message_bool(data: bytes, number: int) -> bool:
    """Whether a message has a true value in the field `number`, read from
    its bytes (for a field the installed Anki does not know)."""
    at, found = 0, False
    try:
        while at < len(data):
            tag, at = _varint(data, at)
            kind = tag & 7
            if kind == 0:
                value, at = _varint(data, at)
                if tag >> 3 == number:
                    found = value != 0
            elif kind == 1:
                at += 8
            elif kind == 2:
                size, at = _varint(data, at)
                at += size
            elif kind == 5:
                at += 4
            else:
                return False
    except IndexError:
        return False
    return found


def fork_leech_only_if_young(col: Any, conf_id: int) -> bool:
    """Whether the preset, as it is stored, has the fork's own field for
    "Only mark if young again" set: a preset the fork saved and stock Anki
    has not saved since. (Read with `select`; nothing is written.)"""
    stored = col.db.scalar("select config from deck_config where id = ?", int(conf_id))
    if not stored:
        return False
    return _message_bool(bytes(stored), _FORK_FIELD_LEECH_ONLY_IF_YOUNG)


def leech_only_if_young(col: Any, conf: dict[str, Any]) -> bool:
    """A preset's "Only mark if young again": the value in the form stock
    Anki keeps (`conf["lapse"]["leechOnlyIfYoung"]`), else the fork's own
    field while the preset is still stored as the fork saved it."""
    lapse = conf.get(LAPSE)
    if isinstance(lapse, dict) and LEECH_ONLY_IF_YOUNG in lapse:
        return lapse[LEECH_ONLY_IF_YOUNG] is True
    return fork_leech_only_if_young(col, int(conf.get("id") or 0))


def presets_with_the_forks_field(col: Any) -> dict[int, str]:
    """The presets (id and name) whose "Only mark if young again" is on by
    the fork's own field alone: stock Anki would drop it at its next save of
    the preset. The deck options page is told their names: it shows the
    switch as on for them and puts the value among what the page saves."""
    out: dict[int, str] = {}
    for conf in col.decks.all_config():
        lapse = conf.get(LAPSE)
        if isinstance(lapse, dict) and LEECH_ONLY_IF_YOUNG in lapse:
            continue
        if fork_leech_only_if_young(col, int(conf["id"])):
            out[int(conf["id"])] = str(conf.get("name", ""))
    return out


def write_leech_only_if_young(col: Any, conf_id: int, only_if_young: bool) -> None:
    """A preset's "Only mark if young again", as the deck options page
    stores it: on as `true`; off left out, as the fork leaves its default
    out, unless the fork's own field would then still say on."""
    conf = col.decks.get_config(conf_id)
    lapse = conf.setdefault(LAPSE, {})
    if only_if_young:
        lapse[LEECH_ONLY_IF_YOUNG] = True
    elif fork_leech_only_if_young(col, conf_id):
        lapse[LEECH_ONLY_IF_YOUNG] = False  # (Anki's save then leaves the fork's field out as well)
    else:
        lapse.pop(LEECH_ONLY_IF_YOUNG, None)
    col.decks.update_config(conf)


def _update_preset(col: Any, conf: dict[str, Any]) -> None:
    """Saves a preset the add-on has changed. Stock Anki leaves the fork's
    own field for "Only mark if young again" out of what it saves: a value
    that is on by that field alone is written in the form Anki keeps first."""
    lapse = conf.setdefault(LAPSE, {})
    if LEECH_ONLY_IF_YOUNG not in lapse and conf.get("id") and fork_leech_only_if_young(col, int(conf["id"])):
        lapse[LEECH_ONLY_IF_YOUNG] = True
    col.decks.update_config(conf)


def _int_or(value: Any, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def preset_settings(conf: dict[str, Any], enabled_by_default: bool) -> PresetSettings:
    """`conf`: a preset as `col.decks.get_config` gives it."""
    raw_stored = conf.get(PRESET_KEY)
    stored = raw_stored if isinstance(raw_stored, dict) else {}
    enabled = instant_enabled(stored, enabled_by_default)
    raw_fsrs = conf.get(PRESET_FSRS_KEY)
    fsrs_extra = raw_fsrs if isinstance(raw_fsrs, dict) else {}
    return PresetSettings(
        enabled=enabled,
        min_other_answers=max(0, _int_or(stored.get("rwkv_review_min_intervening_reviews"), DEFAULT_MIN_OTHER_ANSWERS)),
        min_seconds=max(0, _int_or(stored.get("rwkv_review_min_elapsed_secs"), DEFAULT_MIN_SECONDS)),
        minimum_per_day=max(0, _int_or(stored.get("rwkv_review_minimum_reviews_per_day"), 0)),
        review_order=_int_or(conf.get("reviewOrder"), ORDER_DUE),
        ignore_limit_same_day=bool(fsrs_extra.get("same_day_reviews_ignore_review_limit", False)),
        new_mix=_int_or(conf.get("newMix"), MIX_WITH_REVIEWS),
        interday_mix=_int_or(conf.get("interdayLearningMix"), MIX_WITH_REVIEWS),
        precompute=stored.get("rwkv_review_precompute_next_card") is not False,
        refresh_interval=_whole(stored.get("rwkv_review_refresh_interval"), 1, 10_000, DEFAULT_REFRESH_INTERVAL),
        candidate_refresh=stored.get("rwkv_review_candidate_refresh_enabled") is True,
        batch_size=_whole(stored.get("rwkv_review_batch_size"), 64, 8192, DEFAULT_BATCH_SIZE),
        intraday_mix=intraday_mix(conf),
    )


def _whole(value: Any, low: int, high: int, default: int) -> int:
    """A whole number within the fork's bounds, else its default (as the fork reads it)."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return default
    return value


def intraday_mix(conf: dict[str, Any]) -> int:
    """A preset's "Intraday learning/review order" as the fork reads it
    (rslib/src/deckconfig/mod.rs, `intraday_learning_mix`): the stored
    number, else the older switch "before reviews", else mixed."""
    stored = conf.get(PRESET_DISPLAY_KEY)
    if not isinstance(stored, dict):
        return MIX_WITH_REVIEWS
    if INTRADAY_MIX in stored:
        value = stored[INTRADAY_MIX]
        return value if value in (MIX_WITH_REVIEWS, AFTER_REVIEWS, BEFORE_REVIEWS) and not isinstance(value, bool) else MIX_WITH_REVIEWS
    return BEFORE_REVIEWS if stored.get(INTRADAY_LEGACY) is True else MIX_WITH_REVIEWS


def display_fields(stored: dict[str, Any] | None, *, intraday_mix: int) -> dict[str, Any] | None:
    """What goes under "jschoreels.deckoptions" for this "Intraday
    learning/review order", as the fork's page writes it: nothing new if the
    value is the one already read from there; else the number, in place of
    the older switch. None: leave the preset as it is."""
    data = dict(stored) if isinstance(stored, dict) else {}
    now = globals()["intraday_mix"]({PRESET_DISPLAY_KEY: data})
    if now == intraday_mix and INTRADAY_LEGACY not in data:
        return None
    data.pop(INTRADAY_LEGACY, None)
    data[INTRADAY_MIX] = int(intraday_mix)
    return data


CURVE = "rwkv_review_enabled"  # RWKV-Curve: the preset's scheduler, or RWKV-Instant's fallback
ENFORCE_GRADE_ORDER = "rwkv_review_enforce_grade_order"  # stored only when off


def instant_enabled(stored: dict[str, Any], enabled_by_default: bool) -> bool:
    """Whether RWKV-Instant orders the reviews of a preset, from what is
    stored under "jschoreels.rwkv". A stored choice for RWKV-Instant decides
    (the fork writes only `true`; the add-on writes `false` where it would
    otherwise read on). A preset without one is FSRS or RWKV-Curve, as the
    fork reads it, unless the add-on's `presets_without_a_choice_use_rwkv` is
    on (`enabled_by_default`) and the preset has no RWKV-Curve either."""
    if "rwkv_review_instant_order_enabled" in stored:
        return bool(stored["rwkv_review_instant_order_enabled"])
    if stored.get(CURVE) is True:
        return False  # the fork saved it with RWKV-Curve as its scheduler
    return enabled_by_default  # a preset the fork never saw


def curve_enabled(conf: dict[str, Any]) -> bool:
    """Whether a preset (as `col.decks.get_config` gives it) uses RWKV-Curve
    for its answers' intervals: as its review scheduler, or as RWKV-Instant's
    fallback (the fork's `rwkv_review_enabled`, stored only when true)."""
    stored = conf.get(PRESET_KEY)
    return isinstance(stored, dict) and stored.get(CURVE) is True


def enforce_grade_order(conf: dict[str, Any]) -> bool:
    """RWKV-Curve's "Enforce Again ≤ Hard ≤ Good ≤ Easy intervals": on
    unless stored as off (the fork's default, rslib/src/deckconfig/mod.rs)."""
    stored = conf.get(PRESET_KEY)
    return not (isinstance(stored, dict) and stored.get(ENFORCE_GRADE_ORDER) is False)


def in_use(configs: Any, enabled_by_default: bool) -> bool:
    """Whether any preset uses RWKV-Instant or RWKV-Curve (`configs`: as
    `col.decks.all_config()` gives them). The fork loads its model only then,
    and so does the add-on."""
    for conf in configs:
        stored = conf.get(PRESET_KEY) or {}
        if isinstance(stored, dict) and (instant_enabled(stored, enabled_by_default) or stored.get(CURVE) is True):
            return True
    return False


def rwkv_fields(
    stored: dict[str, Any] | None,
    *,
    enabled: bool,
    min_other_answers: int,
    min_seconds: int,
    minimum_per_day: int,
    precompute: bool | None = None,
    refresh_interval: int | None = None,
    candidate_refresh: bool | None = None,
    enabled_by_default: bool = False,
    curve: bool | None = None,
    enforce_grade_order: bool | None = None,
) -> dict[str, Any]:
    """What goes under "jschoreels.rwkv" for these values, in the fork's form
    (rslib/src/deckconfig/fork_fields.rs): a value equal to the fork's
    default is left out, and whatever else the fork keeps there stays. The
    two minimums of "Same-Day Repeats" are always written: the add-on's
    default (none) is not the fork's (5 reviews, 30 seconds).

    RWKV-Instant off is the fork's default and is left out as well, except
    where the add-on would then read the preset as on: with
    `presets_without_a_choice_use_rwkv` (`enabled_by_default`) and no
    RWKV-Curve. There it is written as `false`, which the fork reads as off.
    `curve`: RWKV-Curve (stored only when on); `enforce_grade_order`: its
    "Enforce Again ≤ Hard ≤ Good ≤ Easy intervals" (stored only when off).
    None: as stored."""
    out = dict(stored or {})
    if curve is not None:
        if curve:
            out[CURVE] = True
        else:
            out.pop(CURVE, None)
    if enforce_grade_order is not None:
        if enforce_grade_order:
            out.pop(ENFORCE_GRADE_ORDER, None)
        else:
            out[ENFORCE_GRADE_ORDER] = False
    if enabled:
        out["rwkv_review_instant_order_enabled"] = True
    elif enabled_by_default and out.get(CURVE) is not True:
        out["rwkv_review_instant_order_enabled"] = False
    else:
        out.pop("rwkv_review_instant_order_enabled", None)
    out["rwkv_review_min_intervening_reviews"] = int(min_other_answers)
    out["rwkv_review_min_elapsed_secs"] = int(min_seconds)
    if int(minimum_per_day) == 0:
        out.pop("rwkv_review_minimum_reviews_per_day", None)
    else:
        out["rwkv_review_minimum_reviews_per_day"] = int(minimum_per_day)
    # The "Advanced" three (None: as stored). The fork writes "Precompute"
    # only when it is off, "faster, approximate" only when it is on, and the
    # number of answers only when it is not 1.
    if precompute is not None:
        if precompute:
            out.pop("rwkv_review_precompute_next_card", None)
        else:
            out["rwkv_review_precompute_next_card"] = False
    if candidate_refresh is not None:
        if candidate_refresh:
            out["rwkv_review_candidate_refresh_enabled"] = True
        else:
            out.pop("rwkv_review_candidate_refresh_enabled", None)
    if refresh_interval is not None:
        if int(refresh_interval) == DEFAULT_REFRESH_INTERVAL:
            out.pop("rwkv_review_refresh_interval", None)
        else:
            out["rwkv_review_refresh_interval"] = int(refresh_interval)
    return out


def fsrs_fields(stored: dict[str, Any] | None, *, ignore_limit_same_day: bool) -> dict[str, Any]:
    """What goes under "jschoreels.fsrs": the fork writes "Same-day reviews
    ignore review limit" only when it is on. Empty: the key is removed."""
    out = dict(stored or {})
    if ignore_limit_same_day:
        out["same_day_reviews_ignore_review_limit"] = True
    else:
        out.pop("same_day_reviews_ignore_review_limit", None)
    return out


def write_preset(col: Any, conf_id: int, *, enabled: bool, min_other_answers: int, min_seconds: int, minimum_per_day: int, **advanced: Any) -> None:
    """Saves a preset's RWKV options where the fork reads them.
    `advanced`: `precompute`, `refresh_interval`, `candidate_refresh`,
    `curve`, `enforce_grade_order`, and `enabled_by_default` (see
    `rwkv_fields`)."""
    conf = col.decks.get_config(conf_id)
    fields = rwkv_fields(conf.get(PRESET_KEY), enabled=enabled, min_other_answers=min_other_answers, min_seconds=min_seconds, minimum_per_day=minimum_per_day, **advanced)
    if fields:
        conf[PRESET_KEY] = fields
    else:
        conf.pop(PRESET_KEY, None)  # nothing but defaults: the fork keeps no key then
    _update_preset(col, conf)


def write_intraday_mix(col: Any, conf_id: int, mix: int) -> None:
    """A preset's "Intraday learning/review order"."""
    conf = col.decks.get_config(conf_id)
    stored = display_fields(conf.get(PRESET_DISPLAY_KEY), intraday_mix=mix)
    if stored is not None:
        conf[PRESET_DISPLAY_KEY] = stored
        _update_preset(col, conf)


def write_collection(col: Any, *, same_day: bool, skip_learning_queues: bool, undoable: bool = False) -> bool:
    """The two collection-wide switches. Writes what differs from what is
    there (a collection that never met the fork keeps no key for "Allow same
    day review", on for both); "Skip learning/relearning queues" is written
    also where it is not set, as the add-on reads that as on and the fork as
    off. Says whether anything was written."""
    now = collection_settings(col)
    changed = False
    if bool(same_day) != now.same_day:
        col.set_config(SAME_DAY, bool(same_day), undoable=undoable)
        changed = True
    if bool(skip_learning_queues) != now.skip_learning_queues or SKIP_QUEUES not in col.all_config():
        col.set_config(SKIP_QUEUES, bool(skip_learning_queues), undoable=undoable)
        changed = True
    return changed


# ---- recommended for RWKV: no steps, ascending retrievability -----------------------

def steps_or_order_to_change(col: Any, enabled_by_default: bool) -> list[dict[str, Any]]:
    """The presets of decks that use RWKV (RWKV-Instant or RWKV-Curve) and have
    learning or relearning steps, or (when FSRS is enabled) another review order
    than ascending retrievability: what the add-on's first start asks to change.
    Each: the preset's id and name, and what is to change ("steps", "relearning
    steps", "order")."""
    out = []
    fsrs_on = collection_settings(col).fsrs
    used = {int(deck.get("conf", 1)) for deck in col.decks.all() if not deck.get("dyn")}
    for conf in col.decks.all_config():
        stored = conf.get(PRESET_KEY) or {}
        if int(conf["id"]) not in used or not isinstance(stored, dict) or not (instant_enabled(stored, enabled_by_default) or stored.get(CURVE) is True):
            continue
        what = []
        if (conf.get("new") or {}).get("delays"):
            what.append("steps")
        if (conf.get(LAPSE) or {}).get("delays"):
            what.append("relearning steps")
        if fsrs_on and int(conf.get("reviewOrder", ORDER_DUE)) != ORDER_RECALL_UP:
            what.append("order")
        if what:
            out.append({"id": int(conf["id"]), "name": str(conf.get("name", "")), "change": what})
    return out


def snapshot_steps_and_order(col: Any, conf_ids: list[int]) -> dict[str, dict[str, Any]]:
    """Captures learning steps, relearning steps, and review sort order for
    each existing preset in `conf_ids`, in a JSON-safe form suitable for
    storing in the profile and passing to `restore_steps_and_order`."""
    snapshot: dict[str, dict[str, Any]] = {}
    for conf_id in conf_ids:
        target_id = int(conf_id)
        conf = col.decks.get_config(target_id)
        if not conf or int(conf.get("id", -1)) != target_id:
            continue
        snapshot[str(target_id)] = {
            "name": str(conf.get("name", "")),
            "new_delays": list((conf.get("new") or {}).get("delays") or []),
            "lapse_delays": list((conf.get(LAPSE) or {}).get("delays") or []),
            "review_order": _int_or(conf.get("reviewOrder"), ORDER_DUE),
        }
    return snapshot


def restore_steps_and_order(col: Any, snapshot: dict[str, dict[str, Any]]) -> int:
    """Restores learning steps, relearning steps, and review sort order from a
    snapshot captured by `snapshot_steps_and_order`. Skips presets that no
    longer exist. Returns how many presets were restored."""
    restored = 0
    for key, saved in snapshot.items():
        if not isinstance(saved, dict):
            continue
        try:
            conf_id = int(key)
        except (TypeError, ValueError):
            continue
        conf = col.decks.get_config(conf_id)
        if not conf or int(conf.get("id", -1)) != conf_id:
            continue
        conf.setdefault("new", {})["delays"] = list(saved.get("new_delays") or [])
        conf.setdefault(LAPSE, {})["delays"] = list(saved.get("lapse_delays") or [])
        conf["reviewOrder"] = _int_or(saved.get("review_order"), ORDER_DUE)
        _update_preset(col, conf)
        restored += 1
    return restored


def remove_steps_and_order_by_recall(col: Any, conf_ids: list[int]) -> int:
    """For these presets: no learning steps, no relearning steps, and (when FSRS
    is enabled) "Review sort order" ascending retrievability. Returns how many
    presets were changed."""
    fsrs_on = collection_settings(col).fsrs
    changed = 0
    for conf_id in conf_ids:
        target_id = int(conf_id)
        conf = col.decks.get_config(target_id)
        if not conf or int(conf.get("id", -1)) != target_id:
            continue
        conf.setdefault("new", {})["delays"] = []
        conf.setdefault(LAPSE, {})["delays"] = []
        if fsrs_on:
            conf["reviewOrder"] = ORDER_RECALL_UP
        _update_preset(col, conf)
        changed += 1
    return changed


def write_same_day_limit(col: Any, conf_id: int, ignore: bool) -> None:
    """A preset's "Same-day reviews ignore review limit"."""
    conf = col.decks.get_config(conf_id)
    stored = fsrs_fields(conf.get(PRESET_FSRS_KEY), ignore_limit_same_day=ignore)
    if stored:
        conf[PRESET_FSRS_KEY] = stored
    else:
        conf.pop(PRESET_FSRS_KEY, None)
    _update_preset(col, conf)


def deck_review_minimum(deck: Any) -> int | None:
    """Per-deck override for RWKV-Instant minimum reviews per day (`0..=9999`),
    or None if the deck inherits its preset's minimum."""
    if not isinstance(deck, dict):
        return None
    raw = deck.get(DECK_REVIEW_MINIMUM_KEY)
    if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= 9999:
        return raw
    return None


def deck_review_minimum_today(deck: Any) -> tuple[int, int] | None:
    """Stored `Today only` RWKV-Instant minimum `(limit, day)`, or None."""
    if not isinstance(deck, dict):
        return None
    raw = deck.get(DECK_REVIEW_MINIMUM_TODAY_KEY)
    if not isinstance(raw, dict):
        return None
    limit, day = raw.get("limit"), raw.get("today")
    if (
        isinstance(limit, int)
        and not isinstance(limit, bool)
        and 0 <= limit <= 9999
        and isinstance(day, int)
        and not isinstance(day, bool)
        and day >= 0
    ):
        return limit, day
    return None


def effective_review_minimum(deck: Any, preset: PresetSettings, today: int) -> int:
    """Effective RWKV-Instant minimum reviews per day for `deck` on `today`:
    Today only > This deck > Preset (0 if RWKV-Instant is off)."""
    if not preset.enabled:
        return 0
    for_today = deck_review_minimum_today(deck)
    if for_today is not None and for_today[1] == today:
        return for_today[0]
    own = deck_review_minimum(deck)
    if own is not None:
        return own
    return preset.minimum_per_day


def review_limit_extension(deck: Any, today: int) -> int:
    """Net review-limit delta added via Custom Study on `today` (0 if none)."""
    if not isinstance(deck, dict):
        return 0
    raw = deck.get(DECK_REVIEW_LIMIT_EXTENSION_KEY)
    if not isinstance(raw, dict):
        return 0
    day, reviews = raw.get("day"), raw.get("reviews")
    if (
        isinstance(day, int)
        and not isinstance(day, bool)
        and day == today
        and isinstance(reviews, int)
        and not isinstance(reviews, bool)
    ):
        return reviews
    return 0


def record_review_limit_extension(col: Any, deck_id: int, delta: int) -> bool:
    """Records a Custom Study review-limit delta on `deck_id` (and ancestors
    when `applyAllParentLimits` is set) so RWKV-Instant's daily minimum still
    counts the reviews already done today."""
    if not delta:
        return False
    today = int(col.sched.today)
    ids = [int(deck_id)]
    if collection_settings(col).limits_from_top:
        ids.extend(int(p["id"]) for p in col.decks.parents(deck_id))
    changed = False
    for did in ids:
        deck = col.decks.get(did, default=False)
        if not deck or deck.get("dyn"):
            continue
        prev = review_limit_extension(deck, today)
        deck[DECK_REVIEW_LIMIT_EXTENSION_KEY] = {"day": today, "reviews": prev + int(delta)}
        col.decks.save(deck)
        changed = True
    return changed


def write_deck_review_minimum(
    col: Any,
    deck_id: int,
    *,
    deck_override: int | None,
    today_override: int | None,
    today_active: bool,
) -> bool:
    """Writes per-deck and `Today only` RWKV-Instant review minimums on `deck_id`,
    matching upstream `update_day_limit` semantics. Returns True if changed."""
    deck = col.decks.get(int(deck_id), default=False)
    if not deck or deck.get("dyn"):
        return False
    today = int(col.sched.today)
    before_deck = deck.get(DECK_REVIEW_MINIMUM_KEY)
    before_today = deck.get(DECK_REVIEW_MINIMUM_TODAY_KEY)
    changed = False

    if deck_override is None:
        if DECK_REVIEW_MINIMUM_KEY in deck:
            deck.pop(DECK_REVIEW_MINIMUM_KEY, None)
            changed = True
    else:
        val = max(0, min(9999, int(deck_override)))
        if before_deck != val:
            deck[DECK_REVIEW_MINIMUM_KEY] = val
            changed = True

    if today_active and today_override is not None:
        new_today: dict[str, int] | None = {"limit": max(0, min(9999, int(today_override))), "today": today}
    else:
        stored = deck_review_minimum_today(deck)
        if stored is not None:
            stored_limit, stored_day = stored
            if today == 0 or stored_day > today:
                new_today = None
            else:
                new_today = {"limit": stored_limit, "today": min(stored_day, today - 1)}
        else:
            new_today = None

    if new_today is None:
        if DECK_REVIEW_MINIMUM_TODAY_KEY in deck:
            deck.pop(DECK_REVIEW_MINIMUM_TODAY_KEY, None)
            changed = True
    elif before_today != new_today:
        deck[DECK_REVIEW_MINIMUM_TODAY_KEY] = new_today
        changed = True

    if changed:
        col.decks.save(deck)
    return changed


def write_subdeck_minimums(col: Any, deck_id: int, respect: bool, subdecks: bool = False) -> int:
    """A deck's "Also honor subdeck minimums"; with `subdecks` the same for
    every deck below it ("Apply this setting to all subdecks on save").
    Returns how many decks were changed."""
    ids = [int(did) for did in col.decks.deck_and_child_ids(deck_id)] if subdecks else [int(deck_id)]
    changed = 0
    for did in ids:
        deck = col.decks.get(did, default=False)
        if not deck or deck.get("dyn") or bool(deck.get(DECK_SUBDECK_MINIMUMS_KEY, False)) == bool(respect):
            continue
        if respect:
            deck[DECK_SUBDECK_MINIMUMS_KEY] = True
        else:
            deck.pop(DECK_SUBDECK_MINIMUMS_KEY, None)
        col.decks.save(deck)
        changed += 1
    return changed


def deck_options_differ(
    col: Any,
    deck_id: int,
    *,
    same_day: bool,
    skip_learning_queues: bool,
    respect_subdeck_minimums: bool,
    apply_to_subdecks: bool = False,
    load_balancer: bool | None = None,
    review_minimum_deck: int | None = None,
    review_minimum_today: int | None = None,
    review_minimum_today_active: bool | None = None,
) -> bool:
    """Whether `write_deck_options` would write anything."""
    now = collection_settings(col)
    if (bool(same_day), bool(skip_learning_queues)) != (now.same_day, now.skip_learning_queues):
        return True
    if SKIP_QUEUES not in col.all_config():
        return True  # (written where it is not set: the fork reads that as off)
    if load_balancer is not None and bool(load_balancer) != load_balancer_enabled(col):
        return True
    if review_minimum_today_active is not None:
        deck = col.decks.get(int(deck_id), default=False)
        if deck and not deck.get("dyn"):
            today = int(col.sched.today)
            want_deck = None if review_minimum_deck is None else max(0, min(9999, int(review_minimum_deck)))
            if deck_review_minimum(deck) != want_deck:
                return True
            cur_today = deck_review_minimum_today(deck)
            cur_active = cur_today is not None and cur_today[1] == today
            if bool(review_minimum_today_active) != cur_active:
                return True
            if cur_active and review_minimum_today is not None and cur_today is not None:
                if cur_today[0] != max(0, min(9999, int(review_minimum_today))):
                    return True
    ids = col.decks.deck_and_child_ids(deck_id) if apply_to_subdecks else [deck_id]
    for did in ids:
        deck = col.decks.get(did, default=False)
        if deck and not deck.get("dyn") and bool(deck.get(DECK_SUBDECK_MINIMUMS_KEY, False)) != bool(respect_subdeck_minimums):
            return True
    return False


def write_deck_options(
    col: Any,
    deck_id: int,
    *,
    same_day: bool,
    skip_learning_queues: bool,
    respect_subdeck_minimums: bool,
    apply_to_subdecks: bool = False,
    load_balancer: bool | None = None,
    review_minimum_deck: int | None = None,
    review_minimum_today: int | None = None,
    review_minimum_today_active: bool | None = None,
    step_before: int | None = None,
) -> Any:
    """What the deck options screen shows of the fork's settings that is not
    in a preset: the two collection-wide switches, Anki's load balancer
    ("Enable load balancer" under Easy Days; None: as it is), per-deck/today
    RWKV-Instant review minimums, and the deck's "Also honor subdeck minimums".
    Called when the screen has saved.

    `step_before`: Anki's undo position when the screen was opened. If the
    screen's own save made an undo step since, these changes join it, so that
    one undo takes back everything the screen saved; otherwise they make a
    step of their own. Returns Anki's account of what changed."""
    status = col.undo_status()
    own_step = step_before is None or status.last_step == step_before or not status.undo
    target = col.add_custom_undo_entry("RWKV options") if own_step else status.last_step
    write_collection(col, same_day=same_day, skip_learning_queues=skip_learning_queues, undoable=True)
    if load_balancer is not None and bool(load_balancer) != load_balancer_enabled(col):
        # Anki's own call for it: the study queue is built again with or without the balancer
        col._backend.set_load_balancer_enabled(bool(load_balancer))
    if review_minimum_today_active is not None:
        write_deck_review_minimum(
            col,
            deck_id,
            deck_override=review_minimum_deck,
            today_override=review_minimum_today,
            today_active=bool(review_minimum_today_active),
        )
    write_subdeck_minimums(col, deck_id, respect_subdeck_minimums, apply_to_subdecks)
    try:
        changes = col.merge_undo_entries(target)
    except Exception:
        from anki.collection import OpChanges

        changes = OpChanges(config=True, deck=True)  # each change stays a step of its own
    changes.study_queues = True  # what is due depends on these
    return changes
