"""The fork's extra `Collection` methods for other add-ons (A1, A2), on stock Anki.

The fork adds to `anki.collection.Collection` (pylib/anki/collection.py) calls of
its backend: `card_memory_metrics`, `card_details` (rslib/src/stats/memory.rs,
details.rs), `fsrs_current_retrievability`, `fsrs_next_interval`,
`fsrs_interval_at_retrievability` and its batch forms,
`fsrs_desired_retention_for_intervals_batch`, `fsrs_preset_for_card`
(rslib/src/scheduler/fsrs/memory_state.rs, service/mod.rs). Here they are worked
out in Python with the same signatures and results: the card read through
Anki's own `get_card`, the preset of its home deck, FSRS-6 as fsrs-rs computes
it in single precision (fsrs_tools.py). The results that are messages in the
fork (`stats_pb2.CardMemoryMetrics`, `CardDetails`, `SelectedNoteFields`) are
the fork's messages, made at run time from its field numbers and names, so that
`HasField` and the rest behave as there.

Also, for Search Stats Extended's FSRS calibration, the fork's backend call
`compute_fsrs_review_retrievability_calibration` and its request message: FSRS's
predictions for the reviews of a search, with the given parameters and held
out, written to the stored predictions (retrievability_cache.py).

What differs: FSRS-7 is not there (`fsrs_version` is "six" for every preset,
FSRS-7 parameters are not read), nor the fork's preset overlays for single
cards (`fsrsPresetOverlay`): a card's preset is its home deck's. Nothing here
writes to the collection.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from . import fsrs, fsrs_tools, history
from .retrievability_cache import FSRS_RECOMPUTE, Store, current_retrievability, fsrs_rows, preset_parameters

_messages: dict[str, Any] = {}


def messages() -> dict[str, Any]:
    """The fork's messages that stock Anki has not, made once and added to
    Anki's message modules under the fork's names (where they are missing)."""
    if _messages:
        return _messages
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

    from anki import cards_pb2, scheduler_pb2, stats_pb2

    F = descriptor_pb2.FieldDescriptorProto
    pool = descriptor_pool.Default()

    def add(file: Any, name: str, fields: list[tuple]) -> Any:
        message = file.message_type.add(name=name)
        for number, field_name, kind, *more in fields:
            options = more[0] if more else {}
            item = message.field.add(name=field_name, number=number, type=kind, label=F.LABEL_REPEATED if options.get("repeated") else F.LABEL_OPTIONAL)
            if "type_name" in options:
                item.type_name = options["type_name"]
            if options.get("optional"):
                item.proto3_optional = True
                item.oneof_index = len(message.oneof_decl)
                message.oneof_decl.add(name="_" + field_name)
        return message

    stats_file = descriptor_pb2.FileDescriptorProto(name="rwkv_fukibi/stats_fork.proto", package="anki.stats", syntax="proto3", dependency=[cards_pb2.DESCRIPTOR.name])
    add(stats_file, "CardMemoryMetrics", [(1, "card_id", F.TYPE_INT64), (2, "memory_state", F.TYPE_MESSAGE, {"type_name": ".anki.cards.FsrsMemoryState", "optional": True}), (3, "desired_retention", F.TYPE_FLOAT, {"optional": True}), (4, "fsrs_retrievability", F.TYPE_FLOAT, {"optional": True})])
    add(stats_file, "NoteFieldSelection", [(1, "names", F.TYPE_STRING, {"repeated": True})])
    selected = add(stats_file, "SelectedNoteFields", [(1, "fields", F.TYPE_MESSAGE, {"repeated": True, "type_name": ".anki.stats.SelectedNoteFields.Field"})])
    inner = selected.nested_type.add(name="Field")
    for number, name, kind in ((1, "name", F.TYPE_STRING), (2, "value", F.TYPE_STRING), (3, "order", F.TYPE_UINT32)):
        inner.field.add(name=name, number=number, type=kind, label=F.LABEL_OPTIONAL)
    add(
        stats_file,
        "CardDetails",
        [
            (1, "card_id", F.TYPE_INT64),
            (2, "ctype", F.TYPE_UINT32),
            (3, "queue", F.TYPE_SINT32),
            (4, "due", F.TYPE_SINT32),
            (5, "interval", F.TYPE_UINT32),
            (6, "reps", F.TYPE_UINT32),
            (7, "metrics", F.TYPE_MESSAGE, {"type_name": ".anki.stats.CardMemoryMetrics", "optional": True}),
            (8, "note_fields", F.TYPE_MESSAGE, {"type_name": ".anki.stats.SelectedNoteFields", "optional": True}),
        ],
    )
    scheduler_file = descriptor_pb2.FileDescriptorProto(name="rwkv_fukibi/scheduler_fork.proto", package="anki.scheduler", syntax="proto3")
    add(
        scheduler_file,
        "ComputeFsrsReviewRetrievabilityCalibrationRequest",
        [
            (1, "search", F.TYPE_STRING),
            (2, "params", F.TYPE_FLOAT, {"repeated": True}),
            (3, "ignore_revlogs_before_ms", F.TYPE_INT64),
            (4, "num_of_relearning_steps", F.TYPE_UINT32),
            (5, "include_same_day_reviews", F.TYPE_BOOL, {"optional": True}),
            (6, "fsrs_version", F.TYPE_INT32, {"optional": True}),  # the fork's enum DeckConfig.Config.FsrsVersion
            (7, "include_validation_folds", F.TYPE_BOOL),
            (8, "enable_scheduling_penalties", F.TYPE_BOOL, {"optional": True}),
        ],
    )
    for file, module in ((stats_file, stats_pb2), (scheduler_file, scheduler_pb2)):
        try:
            pool.Add(file)
        except TypeError:
            pass  # added before (the add-on loaded again)
        for message in file.message_type:
            cls = message_factory.GetMessageClass(pool.FindMessageTypeByName(f"{file.package}.{message.name}"))
            _messages[message.name] = cls
            if not hasattr(module, message.name):
                setattr(module, message.name, cls)
    return _messages


class FsrsVersion:
    """The fork's `DeckConfig.Config.FsrsVersion` (an enum stock Anki has not)."""

    FSRS_VERSION_SEVEN, FSRS_VERSION_SIX, FSRS_VERSION_FIVE, FSRS_VERSION_FOUR = 0, 1, 2, 3
    _names = ("FSRS_VERSION_SEVEN", "FSRS_VERSION_SIX", "FSRS_VERSION_FIVE", "FSRS_VERSION_FOUR")

    @classmethod
    def Value(cls, name: str) -> int:  # noqa: N802 (protobuf's names)
        return cls._names.index(name)

    @classmethod
    def Name(cls, number: int) -> str:  # noqa: N802
        return cls._names[number]

    @classmethod
    def keys(cls) -> list[str]:
        return list(cls._names)

    @classmethod
    def values(cls) -> list[int]:
        return list(range(len(cls._names)))


@dataclass
class ResolvedFsrsPreset:
    """As the fork's `anki.collection.ResolvedFsrsPreset`."""

    id: str
    name: str
    fsrs_version: str
    params: Sequence[float]
    desired_retention: float
    historical_retention: float
    ignore_revlogs_before_date: str = ""
    fsrs_dynamic_desired_retention_enabled: bool = False
    fsrs_dynamic_desired_retention_params: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_weights: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_avg_drs: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_fsrs_eq_weights: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_fsrs_eq_drs: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_fixed_target_weights: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_fixed_target_drs: Sequence[float] = field(default_factory=list)
    fsrs_dynamic_desired_retention_min: float = 0.0
    fsrs_dynamic_desired_retention_max: float = 0.0
    fsrs_dynamic_desired_retention_clamp: bool = False


@dataclass
class FsrsDesiredRetentionForInterval:
    interval_target_desired_retention: float
    dynamic_desired_retention_enabled: bool = False
    dynamic_desired_retentions: Sequence[float] = field(default_factory=list)


# ---- the card and its preset ------------------------------------------------------------


def _card(col: Any, card_id: int) -> Any | None:
    """The stored card (Anki's message), None if there is none."""
    try:
        return col._backend.get_card(int(card_id))
    except Exception:
        return None


def _home(card: Any) -> int:
    return int(card.original_deck_id or card.deck_id)


class _Presets:
    """The preset of each home deck, read once per call."""

    def __init__(self, col: Any):
        self.col = col
        self._by_deck: dict[int, dict[str, Any]] = {}
        self._params: dict[int, list[float]] = {}

    def conf(self, deck_id: int) -> dict[str, Any]:
        if deck_id not in self._by_deck:
            self._by_deck[deck_id] = self.col.decks.config_dict_for_deck_id(deck_id)
        return self._by_deck[deck_id]

    def params(self, deck_id: int) -> list[float]:
        conf = self.conf(deck_id)
        key = int(conf.get("id", 1))
        if key not in self._params:
            self._params[key] = preset_parameters(conf)
        return self._params[key]

    def desired_retention(self, deck_id: int) -> float:
        """`Deck::effective_desired_retention`: the deck's own, else the preset's."""
        deck = self.col.decks.get(deck_id, default=False) or {}
        own = deck.get("desiredRetention")
        if isinstance(own, (int, float)) and not isinstance(own, bool) and own > 0:
            # a deck's own value is kept as a percentage, a preset's as a fraction (session.py)
            return fsrs_tools.f32(float(own) / 100 if float(own) > 1 else float(own))
        return fsrs_tools.f32(float(self.conf(deck_id).get("desiredRetention", 0.9)))


def _last_review_secs_batch(col: Any, cards: list[Any]) -> dict[int, int]:
    """Batched last-review timestamp (seconds) for cards missing `last_review_time_secs`."""
    out: dict[int, int] = {}
    missing: list[int] = []
    for card in cards:
        if card.HasField("last_review_time_secs"):
            out[int(card.id)] = int(card.last_review_time_secs)
        else:
            missing.append(int(card.id))
    for index in range(0, len(missing), 20_000):
        part = ",".join(str(cid) for cid in missing[index : index + 20_000])
        for cid, last in col.db.all(
            f"select cid, max(id) from revlog where cid in ({part}) and ease between 1 and 4 and (type != 3 or factor != 0) group by cid"
        ):
            if last:
                out[int(cid)] = int(last) // 1000
    return out


def _metrics(col: Any, cards: list[Any], include_retrievability: bool, presets: _Presets) -> list[Any]:
    import time

    cls = messages()["CardMemoryMetrics"]
    now = int(time.time())
    last_secs = _last_review_secs_batch(col, [c for c in cards if c.HasField("memory_state")]) if include_retrievability else {}
    out = []
    for card in cards:
        entry = cls(card_id=int(card.id))
        if card.HasField("memory_state"):
            entry.memory_state.CopyFrom(card.memory_state)
        if card.HasField("desired_retention"):
            entry.desired_retention = card.desired_retention
        if include_retrievability and card.HasField("memory_state"):
            lrt = last_secs.get(int(card.id))
            if lrt is not None:
                elapsed = fsrs_tools.f32(max(0, now - lrt) / 86_400)
                r = current_retrievability(presets.params(_home(card)), card.memory_state.stability, elapsed)
                if math.isfinite(r):
                    entry.fsrs_retrievability = r
        out.append(entry)
    return out


def card_memory_metrics(col: Any, card_ids: Sequence[int], *, include_retrievability: bool = True) -> list[Any]:
    """The fork's `card_memory_metrics`: the stored memory state, desired
    retention and FSRS's recall now (seconds since the last review, as a
    fraction of days), without working out a missing state. Missing cards
    are left out; order and repeats kept."""
    cards = [card for card in (_card(col, cid) for cid in card_ids) if card is not None]
    return _metrics(col, cards, include_retrievability, _Presets(col))


def card_details(col: Any, card_ids: Sequence[int], *, include_memory_state: bool = False, include_retrievability: bool = False, note_fields: Sequence[str] | None = None) -> list[Any]:
    """The fork's `card_details`: scheduling fields, chosen note fields (raw,
    in the note type's order) and, if asked, the metrics."""
    built = messages()
    cards = [card for card in (_card(col, cid) for cid in card_ids) if card is not None]
    presets = _Presets(col)
    metrics = _metrics(col, cards, include_retrievability, presets) if include_memory_state or include_retrievability else []
    wanted = set(note_fields) if note_fields is not None else None
    notes: dict[int, Any] = {}
    by_type: dict[int, list[tuple[int, str]]] = {}
    raw_notes: dict[int, tuple[int, str]] = {}
    if wanted is not None and cards:
        nids = list(dict.fromkeys(int(card.note_id) for card in cards))
        for index in range(0, len(nids), 20_000):
            part = ",".join(str(nid) for nid in nids[index : index + 20_000])
            for nid, mid, flds in col.db.all(f"select id, mid, flds from notes where id in ({part})"):
                raw_notes[int(nid)] = (int(mid), flds)
    out = []
    for index, card in enumerate(cards):
        entry = built["CardDetails"](card_id=int(card.id), ctype=int(card.ctype), queue=int(card.queue), due=int(card.due), interval=int(card.interval), reps=int(card.reps))
        if metrics:
            entry.metrics.CopyFrom(metrics[index])
        if wanted is not None:
            nid = int(card.note_id)
            if nid not in notes:
                notes[nid] = _selected_fields(col, raw_notes.get(nid), wanted, by_type, built["SelectedNoteFields"])
            if notes[nid] is not None:
                entry.note_fields.CopyFrom(notes[nid])
        out.append(entry)
    return out


def _selected_fields(col: Any, row: tuple[int, str] | None, wanted: set[str], by_type: dict[int, list[tuple[int, str]]], cls: Any) -> Any | None:
    if row is None:
        return None
    mid, flds = row
    if mid not in by_type:
        model = col.models.get(mid)
        if model is None:
            return None
        by_type[mid] = [(i, f["name"]) for i, f in enumerate(model["flds"]) if f["name"] in wanted]
    values = flds.split("\x1f")
    out = cls()
    for i, name in by_type[mid]:
        if i >= len(values):
            return None
        out.fields.add(name=name, value=values[i], order=i)
    return out


def _s90_state(w: list[float], stability: float) -> float:
    """`memory_state_from_sm2_with_params(…, 2.5, stability, 0.9)`: the
    stability of the curve that reaches 90% after `stability` days."""
    f32, pow_ = fsrs_tools.f32, fsrs_tools._pow
    decay = f32(-w[20])
    factor = f32(pow_(0.9, f32(1.0 / decay)) - 1.0)
    return f32(f32(max(f32(stability), fsrs_tools.S_MIN) * factor) / f32(pow_(0.9, f32(1.0 / decay)) - 1.0))


def _params_for_card(col: Any, card_id: int, presets: _Presets | None = None) -> list[float]:
    card = _card(col, card_id)
    if card is None:
        raise KeyError(f"no card {card_id}")
    return (presets or _Presets(col)).params(_home(card))


def fsrs_current_retrievability(col: Any, card_id: int, stability: float, elapsed_days: float) -> float:
    return current_retrievability(_params_for_card(col, card_id), stability, elapsed_days)


def fsrs_next_interval(col: Any, card_id: int, stability: float, desired_retention: float) -> float:
    """The interval, unrounded, for a displayed stability (S90) and a retention."""
    w = _params_for_card(col, card_id)
    return fsrs_tools.next_interval(w, _s90_state(w, stability), desired_retention)


def fsrs_interval_at_retrievability(col: Any, card_id: int, stability: float, target_retrievability: float) -> float:
    return fsrs_tools.next_interval(_params_for_card(col, card_id), stability, target_retrievability)


def fsrs_interval_at_retrievability_batch(col: Any, items: Sequence[tuple[int, float]], target_retrievability: float) -> dict[int, float]:
    presets = _Presets(col)
    return {int(cid): fsrs_tools.next_interval(_params_for_card(col, cid, presets), s, target_retrievability) for cid, s in items}


def fsrs_interval_at_retrievability_variable_batch(col: Any, items: Sequence[tuple[int, float, float]]) -> list[float]:
    presets = _Presets(col)
    return [fsrs_tools.next_interval(_params_for_card(col, cid, presets), s, target) for cid, s, target in items]


def fsrs_interval_at_retrievability_by_config_batch(col: Any, items: Sequence[tuple[int, float]], target_retrievability: float) -> list[float]:
    params_by_config: dict[int, list[float]] = {}
    out = []
    for config_id, s in items:
        cid = int(config_id)
        params = params_by_config.get(cid)
        if params is None:
            conf = col.decks.get_config(cid)
            if conf is None:
                raise KeyError(f"no preset {config_id}")
            params = params_by_config[cid] = preset_parameters(conf)
        out.append(fsrs_tools.next_interval(params, s, target_retrievability))
    return out


def fsrs_desired_retention_for_intervals_batch(col: Any, items: Sequence[tuple[int, float]]) -> list[FsrsDesiredRetentionForInterval]:
    """Without the fork's Dynamic DR (FSRS-7), every target is the one given."""
    cids = list(dict.fromkeys(int(cid) for cid, _dr in items))
    existing: set[int] = set()
    for index in range(0, len(cids), 20_000):
        part = ",".join(str(cid) for cid in cids[index : index + 20_000])
        existing.update(col.db.list(f"select id from cards where id in ({part})"))
    for cid, _dr in items:
        if int(cid) not in existing:
            raise KeyError(f"no card {cid}")
    return [FsrsDesiredRetentionForInterval(interval_target_desired_retention=fsrs_tools.f32(float(dr))) for _cid, dr in items]


def fsrs_preset_for_card(col: Any, card_id: int) -> ResolvedFsrsPreset:
    """The FSRS preset of the card's home deck (`FsrsPreset::from_deck_config`)."""
    card = _card(col, card_id)
    if card is None:
        raise KeyError(f"no card {card_id}")
    presets = _Presets(col)
    home = _home(card)
    conf = presets.conf(home)
    return ResolvedFsrsPreset(
        id=str(int(conf.get("id", 1))),
        name=conf.get("name", ""),
        fsrs_version="six",
        params=fsrs_tools.selected_parameters(conf.get("fsrsParams6") or (), conf.get("fsrsParams5") or (), conf.get("fsrsWeights") or ()),
        desired_retention=presets.desired_retention(home),
        historical_retention=fsrs_tools.f32(float(conf.get("historicalRetention", 0.9) or 0.9)),
        ignore_revlogs_before_date=conf.get("ignoreRevlogsBeforeDate", "") or "",
    )


# ---- Search Stats Extended's FSRS calibration ----------------------------------------------


def compute_calibration(col: Any, store: Store, request: Any, cancelled: Callable[[], bool] = lambda: False) -> int:
    """The fork's backend call `compute_fsrs_review_retrievability_calibration`:
    FSRS's predictions for the reviews of the cards the search finds, with
    the given parameters (`final_fit`) and, with `include_validation_folds`,
    held out (`validation_fold`), written to the stored predictions. Returns
    how many rows. What differs: the held-out parameters come from Anki's
    optimiser at its own settings (`compute_fsrs_params_from_items`), as in
    the add-on's calibration (docs/TECHNICAL.md); FSRS-7 is not there."""
    wanted = set(col.find_cards(request.search))
    known = fsrs.presets(col)
    cards = [card for card in fsrs.histories(col, history.deck_presets(col), known) if card.card in wanted]
    if request.ignore_revlogs_before_ms:
        cards = [card for card in cards if card.ids[0] >= request.ignore_revlogs_before_ms]
    given = fsrs.filled(list(request.params)) if list(request.params) else None
    w = given or list(fsrs.DEFAULT_PARAMETERS)  # (no parameters: FSRS's own, as `FSRS::new` takes none)
    params = lambda _preset: w  # noqa: E731
    # the request is one group of cards: one set of folds over all of them
    group = [card._replace(preset=0) for card in cards]
    if request.include_validation_folds:
        rows, _held = fsrs_rows(col, group, params, cancelled=cancelled)
    else:
        rows = [(rid, p, "final_fit", -1) for rid, p in fsrs.predictions(group, params).items()]
    if cancelled():
        raise InterruptedError("cancelled")
    return store.set_fsrs(rows, FSRS_RECOMPUTE)


def install(get_store: Callable[[Any], Store | None]) -> None:
    """The methods on `anki.collection.Collection`, where the Anki in use has
    not got them (the fork itself has). `get_store(col)`: the stored
    predictions of a collection, for the calibration call."""
    from anki import collection as collection_module
    from anki import deck_config_pb2
    from anki.collection import Collection

    messages()
    for name in ("ResolvedFsrsPreset", "FsrsDesiredRetentionForInterval"):
        if not hasattr(collection_module, name):
            setattr(collection_module, name, globals()[name])
    if not hasattr(deck_config_pb2.DeckConfig.Config, "FsrsVersion"):
        deck_config_pb2.DeckConfig.Config.FsrsVersion = FsrsVersion  # type: ignore[attr-defined]
    methods = {
        "card_memory_metrics": card_memory_metrics,
        "card_details": card_details,
        "fsrs_current_retrievability": fsrs_current_retrievability,
        "fsrs_next_interval": fsrs_next_interval,
        "fsrs_interval_at_retrievability": fsrs_interval_at_retrievability,
        "fsrs_interval_at_retrievability_batch": fsrs_interval_at_retrievability_batch,
        "fsrs_interval_at_retrievability_variable_batch": fsrs_interval_at_retrievability_variable_batch,
        "fsrs_interval_at_retrievability_by_config_batch": fsrs_interval_at_retrievability_by_config_batch,
        "fsrs_desired_retention_for_intervals_batch": fsrs_desired_retention_for_intervals_batch,
        "fsrs_preset_for_card": fsrs_preset_for_card,
    }
    for name, function in methods.items():
        if not hasattr(Collection, name):
            setattr(Collection, name, function)
    install.get_store = get_store  # type: ignore[attr-defined]


@dataclass(frozen=True)
class FsrsPresetIdForCard:
    """As the fork's `get_fsrs_preset_ids_for_cards` item."""

    card_id: int
    preset_id: str


def fsrs_preset_ids_for_cards(col: Any, card_ids: Sequence[int]) -> list[FsrsPresetIdForCard]:
    """Batch preset ID lookup by home deck, matching `fsrs_preset_for_card`."""
    cids = [int(cid) for cid in card_ids]
    if not cids:
        return []
    conf_of = {int(deck["id"]): str(int(deck.get("conf", 1))) for deck in col.decks.all() if not deck.get("dyn")}
    home_by_card: dict[int, int] = {}
    unique = list(dict.fromkeys(cids))
    for index in range(0, len(unique), 20_000):
        part = ",".join(str(cid) for cid in unique[index : index + 20_000])
        for cid, did, odid in col.db.all(f"select id, did, odid from cards where id in ({part})"):
            home_by_card[int(cid)] = int(odid or did)
    return [FsrsPresetIdForCard(card_id=cid, preset_id=conf_of.get(home_by_card[cid], "1")) for cid in cids if cid in home_by_card]


def install_backend(col: Any) -> None:
    """`compute_fsrs_review_retrievability_calibration` and
    `get_fsrs_preset_ids_for_cards` on the collection's backend, as Search
    Stats Extended looks for them."""
    backend = col._backend
    if not (hasattr(type(backend), "compute_fsrs_review_retrievability_calibration") or "compute_fsrs_review_retrievability_calibration" in vars(backend)):
        from anki import generic_pb2

        def compute(request: Any) -> Any:
            import aqt

            target = aqt.mw.col if getattr(aqt, "mw", None) is not None and aqt.mw.col is not None else col
            store = install.get_store(target)  # type: ignore[attr-defined]
            if store is None:
                raise RuntimeError("the stored predictions are not open")
            return generic_pb2.UInt32(val=compute_calibration(target, store, request))

        backend.compute_fsrs_review_retrievability_calibration = compute
    if not (hasattr(type(backend), "get_fsrs_preset_ids_for_cards") or "get_fsrs_preset_ids_for_cards" in vars(backend)):

        def preset_ids(card_ids: Sequence[int]) -> list[FsrsPresetIdForCard]:
            import aqt

            target = aqt.mw.col if getattr(aqt, "mw", None) is not None and aqt.mw.col is not None else col
            return fsrs_preset_ids_for_cards(target, card_ids)

        backend.get_fsrs_preset_ids_for_cards = preset_ids
