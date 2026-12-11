"""Which model runs, and where the choice is kept: as in the fork.

The fork offers three model sizes in its deck options (Big, Small, Tiny) and
keeps the choice in the profile, not in the collection: the keys `rwkvModel`,
`rwkvSingleModel` and `rwkvStatePrecision` of the profile's own settings,
which are not synced (qt/aqt/rwkv_model.py, rwkv_precision.py). Stock Anki
saves whatever is in a profile with it, so the add-on reads and writes the
same keys: a profile used with the fork and with this add-on has one choice.

Each size has two models. Which of them gives RWKV-Instant its predictions is
the fork's rule (`runtime_models`), rebuilt here. What a size costs, as the
deck options show it, is the fork's table (ts/routes/deck-options/
rwkv-model-estimates.ts). Nothing here needs Anki's windows.
"""

from __future__ import annotations

from typing import Any, Mapping, NamedTuple

# The profile's values for the three sizes (the keys earlier builds of the
# fork stored, which is why Big is "legacy" and Small "sm72e25").
BIG, SMALL, TINY = "legacy", "sm72e25", "tiny"
SIZES = (BIG, SMALL, TINY)
# Small models of earlier builds of the fork. The fork still runs them until
# its deck options are saved, which stores Small instead; its page shows
# Small for them. Their weights are not in this add-on: Small runs.
OLDER_SMALL = ("sm40", "sm36", "sm55", "sm56", "sm72", "sm72e20", "sm63")
SM92 = "sm92"  # kept from an earlier version: one model for both schedulers
VALUES = (BIG, *OLDER_SMALL, SMALL, SM92, TINY)  # every value the fork accepts

MODEL_KEY = "rwkvModel"
SINGLE_KEY = "rwkvSingleModel"
PRECISION_KEY = "rwkvStatePrecision"
OLD_SPECIALIZED_KEY = "rwkvSpecializedInstantModel"  # the fork drops it at a save
PRECISIONS = ("f32", "int8", "compact_lowrank", "compact_cards_int4")
DEFAULT_PRECISION = "compact_lowrank"


class SizeModels(NamedTuple):
    two_head: str  # curve, intervals, S90, instant recall and buttons
    instant: str  # instant recall and buttons only


# The models are named as the engine knows them (`--kind`), which is also the
# name of the weights file in the add-on's `models` folder.
SIZE_MODELS = {
    BIG: SizeModels("legacy", "sm99"),  # SM91s2 and SM99
    SMALL: SizeModels("sm118", "sm113"),
    TINY: SizeModels("sm130th", "sm130io"),
}
ALIASES = {"sm63": "sm72e25"}  # values whose model has another name
ENGINE_KINDS = ("sm113", "sm130io", "sm99", "sm118", "sm130th", "legacy", "sm92")  # what the add-on carries weights for
# Answer-time heads (the fork's qt/aqt/rwkv_inference/<model>/time_head.f32.bin), in models/
# beside the weights; the engine is given them where the package has them (engine.py).
TIME_HEADS = {
    "legacy": "legacy.time_head.f32.bin",
    "sm99": "sm99.time_head.f32.bin",
    "sm118": "sm118.time_head.f32.bin",
    "sm113": "sm113.time_head.f32.bin",
    "sm130th": "sm130th.time_head.f32.bin",
    "sm130io": "sm130io.time_head.f32.bin",
    "sm92": "sm92.time_head.f32.bin",
}
# The names older versions of the add-on kept in its own configuration.
_OLD_NAMES = {
    "small": SMALL, "sm98": SMALL, "sm113": SMALL, "sm118": SMALL,
    "tiny": TINY, "sm101": TINY, "sm106": TINY, "sm130io": TINY, "sm130th": TINY,
    "sm92": SM92,
    "big": BIG, "sm99": BIG, "legacy": BIG,
}
# What a session may be given instead of an engine kind.
_KIND_NAMES = {"small": "sm113", "tiny": "sm130io", "big": "sm99"}


def kind(name: Any) -> str:
    """The engine's kind for what a session was given: a kind, or one of the
    names "small", "tiny", "big". Anything else is the fork's default."""
    name = str(name).lower()
    name = _KIND_NAMES.get(name, name)
    return name if name in ENGINE_KINDS else "sm113"


def model_for_profile(profile: Mapping[str, Any] | None, config: Mapping[str, Any] | None = None) -> str:
    """The profile's model choice, as the fork reads it: a value of `VALUES`,
    else Small. `config`: the add-on's own configuration, where versions
    before this one kept the choice; it counts while the profile has none."""
    value = profile.get(MODEL_KEY) if profile else None
    if isinstance(value, str) and value in VALUES:
        return value
    if (profile is None or MODEL_KEY not in profile) and config:
        old = _OLD_NAMES.get(str(config.get("model", "")).lower())
        if old is not None:
            return old
    return SMALL


def single_model_for_profile(profile: Mapping[str, Any] | None) -> bool:
    return (profile.get(SINGLE_KEY) if profile else None) is True


def precision_for_profile(profile: Mapping[str, Any] | None, config: Mapping[str, Any] | None = None) -> str:
    value = profile.get(PRECISION_KEY) if profile else None
    if isinstance(value, str) and value in PRECISIONS:
        return value
    if (profile is None or PRECISION_KEY not in profile) and config:
        old = config.get("precision")
        if isinstance(old, str) and old in PRECISIONS:
            return old
    return DEFAULT_PRECISION


def shown_choice(value: str) -> str:
    """What the deck options show as chosen, and what a save stores: an
    older small model becomes Small (the fork's page does the same)."""
    return SMALL if value in OLDER_SMALL else value


class RuntimeModels(NamedTuple):
    """The fork's `RwkvRuntimeModels`: its main model and, for a pair, the
    model beside it that gives RWKV-Instant its predictions."""

    model: str
    instant_model: str | None = None

    @property
    def instant_scheduler_model(self) -> str:
        """The model whose state serves RWKV-Instant."""
        return self.instant_model or self.model


def runtime_models(value: str, *, instant_used: bool, curve_used: bool, single_model: bool) -> RuntimeModels:
    """The fork's rule (qt/aqt/rwkv_model.py, `runtime_models`). A size runs
    only its own two models: with RWKV-Instant alone its Instant model; with
    RWKV-Curve in some preset as well, both, or with "Use one model for RWKV"
    the two-head model for both; without RWKV-Instant the two-head model.
    Any other value names one model that runs alone."""
    size = SIZE_MODELS.get(value)
    if size is None:
        return RuntimeModels(ALIASES.get(value, value))
    if not instant_used:
        return RuntimeModels(size.two_head)
    if not curve_used:
        return RuntimeModels(size.instant)
    if single_model:
        return RuntimeModels(size.two_head)
    return RuntimeModels(size.two_head, size.instant)


def instant_model(value: str, *, curve_used: bool, single_model: bool) -> str:
    """The model the add-on runs: the one that gives RWKV-Instant its
    predictions in the fork for the same choice and the same presets."""
    return runtime_models(shown_choice(value), instant_used=True, curve_used=curve_used, single_model=single_model).instant_scheduler_model


def usage(configs: Any, enabled_by_default: bool) -> tuple[bool, bool]:
    """(RWKV-Instant is used, RWKV-Curve is stored) over all presets, as
    `col.decks.all_config()` gives them. RWKV-Instant as the add-on reads a
    preset (settings.py); RWKV-Curve as the fork stores it, as a preset's
    scheduler or as RWKV-Instant's fallback."""
    from . import settings

    instant = curve = False
    for conf in configs:
        stored = conf.get(settings.PRESET_KEY) or {}
        if not isinstance(stored, dict):
            continue
        instant = instant or settings.instant_enabled(stored, enabled_by_default)
        curve = curve or stored.get("rwkv_review_enabled") is True
    return instant, curve


def for_session(col: Any, profile: Mapping[str, Any] | None, config: Mapping[str, Any] | None) -> tuple[str, str, str | None]:
    """(engine kind, state precision, the kind beside it or None) for this
    collection and profile: the fork's `runtime_models`. With RWKV-Instant
    alone, the size's Instant model; with RWKV-Curve in some preset, its
    two-head model, which gives the curve, and beside it the Instant model,
    which gives RWKV-Instant its predictions, unless "Use one model for
    RWKV" is on."""
    enabled_by_default = bool((config or {}).get("presets_without_a_choice_use_rwkv", False))
    instant, curve = usage(col.decks.all_config(), enabled_by_default)
    value = shown_choice(model_for_profile(profile, config))
    chosen = runtime_models(value, instant_used=instant or not curve, curve_used=curve, single_model=single_model_for_profile(profile))
    return chosen.model, precision_for_profile(profile, config), chosen.instant_model


def write_profile(profile: dict[str, Any], *, model: str, single_model: bool, precision: str) -> bool:
    """Stores the choice as the fork's deck options do after a save: all
    three keys, an older small model as Small, the key of an earlier build
    removed. Returns whether another model or pairing was chosen. Raises
    ValueError for a value the fork would refuse."""
    if model not in VALUES:
        raise ValueError("Unsupported RWKV prediction model")
    if precision not in PRECISIONS:
        raise ValueError("Unsupported RWKV storage precision")
    model = shown_choice(model)
    changed = model_for_profile(profile) != model or single_model_for_profile(profile) != bool(single_model)
    profile[MODEL_KEY] = model
    profile[PRECISION_KEY] = precision
    profile[SINGLE_KEY] = bool(single_model)
    profile.pop(OLD_SPECIALIZED_KEY, None)
    return changed


# ---- what a size costs, as the fork's deck options show it -----------------------
# (ts/routes/deck-options/rwkv-model-estimates.ts, unchanged)

# Bytes of one card's and one note's stored state.
STATE_SIZES = {
    BIG: {
        "f32": (52_278, 34_858),
        "int8": (15_415, 10_283),
        "cards_int4_notes_int8": (9_271, 10_283),
        "compact_cards_int8": (13_891, 9_267),
        "compact_cards_int4": (7_747, 9_267),
        "compact_lowrank_int8": (2_524, 1_720),
        "compact_lowrank": (2_128, 1_449),
    },
    SMALL: {
        "f32": (9_002, 4_638),
        "int8": (2_987, 1_567),
        "cards_int4_notes_int8": (1_963, 1_567),
        "compact_cards_int8": (2_545, 1_315),
        "compact_cards_int4": (1_521, 1_315),
        "compact_lowrank_int8": (839, 470),
        "compact_lowrank": (707, 402),
    },
    TINY: {
        "f32": (4_638, 4_638),
        "int8": (1_567, 1_567),
        "cards_int4_notes_int8": (1_055, 1_567),
        "compact_cards_int8": (1_315, 1_315),
        "compact_cards_int4": (803, 1_315),
        "compact_lowrank_int8": (462, 470),
        "compact_lowrank": (462, 470),
    },
}
# Low-rank card and note bytes at rank 1 (1 answer) and rank 4 (16+ answers).
LOWRANK_RANGES = {
    "compact_lowrank_int8": {
        BIG: ((1_657, 4_105), (1_111, 2_743)),
        SMALL: ((533, 1_397), (309, 741)),
        TINY: ((309, 741), (309, 741)),
    },
    "compact_lowrank": {
        BIG: ((1_465, 3_337), (983, 2_231)),
        SMALL: ((469, 1_141), (277, 613)),
        TINY: ((309, 741), (309, 741)),
    },
}
# LogLoss relative to Big's matching model, in percent:
# (Curve, Instant alone, Instant paired, Instant with one shared model).
LOSSES = {
    BIG: (0, 0, 0, 0),
    SMALL: (0.20, 0.01, 0.01, 0.15),
    TINY: (0.67, 0.58, 0.53, 0.68),
}
# Percent less replay time than Big, by which models run (at default compact_lowrank precision).
REPLAY_SAVINGS = {
    "paired": {BIG: 0, SMALL: 72, TINY: 84},
    "shared": {BIG: 0, SMALL: 70, TINY: 84},
    "curve": {BIG: 0, SMALL: 70, TINY: 84},
    "instant": {BIG: 0, SMALL: 70, TINY: 83},
}


def layout(curve: bool, instant: bool, single_model: bool) -> str:
    """The fork's `rwkvModelLayout`."""
    if curve and instant:
        return "shared" if single_model else "paired"
    return "instant" if instant else "curve"


def estimates(curve: bool, instant: bool, single_model: bool, precision: str, counts: tuple[int, int] | None) -> list[dict[str, Any]]:
    """The fork's `rwkvModelEstimates`: for Big, Small and Tiny, the bytes of
    state per card and note, the total for `counts` (cards, notes), the
    relative LogLoss of each scheduler in use, and the replay time saved.
    A value that does not apply is None."""
    how = layout(curve, instant, single_model)
    precision = precision if precision in STATE_SIZES[BIG] else DEFAULT_PRECISION
    out = []
    for size in SIZES:
        stored = (lambda b: b * 2 + 19) if how == "paired" else (lambda b: b)
        card, note = (stored(v) for v in STATE_SIZES[size][precision])
        ranges = LOWRANK_RANGES.get(precision, {}).get(size)
        per_range = [stored(ranges[0][0]) + stored(ranges[1][0]), stored(ranges[0][1]) + stored(ranges[1][1])] if ranges else None
        curve_loss, instant_loss, paired_instant, shared_instant = LOSSES[size]
        shown_instant = shared_instant if how == "shared" else (paired_instant if how == "paired" else instant_loss)
        out.append(
            {
                "size": size,
                "perCardAndNote": card + note,
                "perCardAndNoteRange": per_range,
                "totalStateBytes": card * counts[0] + note * counts[1] if counts is not None else None,
                "curveLoss": curve_loss if curve else None,
                "instantLoss": shown_instant if instant else None,
                "replaySaving": REPLAY_SAVINGS[how][size] if precision == DEFAULT_PRECISION else None,
            }
        )
    return out


def page_data(col: Any, profile: Mapping[str, Any] | None, config: Mapping[str, Any] | None) -> dict[str, Any]:
    """What the deck options page shows under "Model size".

    The figures are for what runs, by the presets as they are stored, as in
    the fork: the size's Instant model ("Instant only"), its two-head model
    for RWKV-Curve alone ("Curve only"), both side by side ("Both schedulers
    · separate models"), or with "Use one model for RWKV" the two-head model
    for both ("Both schedulers · one shared model")."""
    enabled_by_default = bool((config or {}).get("presets_without_a_choice_use_rwkv", False))
    instant, curve = usage(col.decks.all_config(), enabled_by_default)
    instant = instant or not curve  # (nothing in use yet: the figures of RWKV-Instant, the recommended one)
    precision = precision_for_profile(profile, config)
    counts = (int(col.card_count()), int(col.note_count()))
    return {
        "model": shown_choice(model_for_profile(profile, config)),
        "singleModel": single_model_for_profile(profile),
        "precision": precision,
        "cards": counts[0],
        "notes": counts[1],
        # with "Use one model for RWKV" off and on
        "layouts": [layout(curve, instant, False), layout(curve, instant, True)],
        "estimates": [estimates(curve, instant, False, precision, counts), estimates(curve, instant, True, precision, counts)],
    }
