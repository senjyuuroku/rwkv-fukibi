"""What Search Stats Extended (JSchoreels/Anki-Search-Stats-Extended, commit
115bb21, GPL-3) asks of Anki and of `aqt.rwkv_scheduler`, rebuilt for the tests:
its reads of the stored predictions (`_read_fsrs_calibration_retrievability_cache`,
`_read_rwkv_calibration_retrievability_cache`, `missing_rwkv_validation_reviews`,
`_missing_rwkv_post_optimization_reviews`), its check for the Memorised history
(`_rwkv_memorised_scheduler`) and how it keeps a result (base64 of the values),
its use of the FSRS calls (`fsrs_preset_data`, `_settings` and the request of
`ensure_calibration`). The add-on itself is not installed in the tests: these
are its statements and calls as its source has them, run against stock Anki
with this add-on.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Any

SCHEMA = "retrievability_cache"
FSRS_TABLE = "search_stats_fsrs_review_retrievability"
RWKV_TABLE = "search_stats_rwkv_review_retrievability"


def attached(col: Any) -> bool:
    return SCHEMA in {row[1] for row in col.db.all("PRAGMA database_list")}


def table(name: str) -> str:
    return f"{SCHEMA}.{name}"


def columns(col: Any, name: str) -> set[str]:
    return {row[1] for row in col.db.all(f"PRAGMA {SCHEMA}.table_info({name})")}


def read_fsrs(col: Any, cids: list[int]) -> list[list]:
    if not {"sample_role", "fold_index"} <= columns(col, FSRS_TABLE):
        return []
    cards = ",".join(str(c) for c in cids)
    target = f"cache.revlog_id IN (SELECT id FROM revlog WHERE cid IN ({cards}) AND id > (0))"
    t = table(FSRS_TABLE)
    return col.db.all(f"""
    WITH latest AS (
        SELECT revlog_id, MAX(updated_at) AS updated_at
        FROM {t} cache
        WHERE {target} AND sample_role IN ('final_fit','validation_fold','post_optimization')
        GROUP BY revlog_id
    )
    SELECT cache.revlog_id, cache.prediction, cache.sample_role
    FROM {t} cache
    JOIN latest ON latest.revlog_id = cache.revlog_id AND latest.updated_at = cache.updated_at
    WHERE cache.sample_role IN ('validation_fold','post_optimization')
    ORDER BY cache.revlog_id
    """)


def read_rwkv(col: Any, cids: list[int], fsrs_rows: list[list]) -> list[list] | None:
    if not {"sample_role", "fold_index"} <= columns(col, RWKV_TABLE):
        return None
    post = {row[0] for row in fsrs_rows if row[2] == "post_optimization" and 0 <= row[1] <= 1}
    post_clause = f"cache.revlog_id IN ({','.join(str(r) for r in sorted(post))})" if post else "0"
    t = table(RWKV_TABLE)
    captured = f"""EXISTS (SELECT 1 FROM {t} captured WHERE captured.revlog_id = cache.revlog_id
        AND captured.sample_role = 'post_optimization' AND captured.source = 'rwkv_review' AND captured.prediction BETWEEN 0 AND 1)"""
    recent = f"""{post_clause} AND cache.sample_role = 'final_fit' AND cache.source = 'rwkv_calibration_recompute'
        AND NOT EXISTS (SELECT 1 FROM {t} training WHERE training.revlog_id = cache.revlog_id
            AND training.sample_role = 'final_fit' AND training.source = 'rwkv_calibration_train')"""
    roles = f"""(cache.sample_role IN ('test_fold','post_optimization') OR (cache.sample_role = 'final_fit'
        AND cache.source IN ('rwkv_calibration_train','rwkv_calibration_recompute')
        AND NOT ({post_clause} AND cache.source = 'rwkv_calibration_recompute' AND {captured})))"""
    cards = ",".join(str(c) for c in cids)
    target = f"cache.revlog_id IN (SELECT id FROM revlog WHERE cid IN ({cards}) AND id > (0))"
    return col.db.all(f"""
    WITH latest AS (
        SELECT revlog_id, MAX(updated_at) AS updated_at FROM {t} cache
        WHERE {target} AND {roles} GROUP BY revlog_id
    )
    SELECT cache.revlog_id, cache.prediction,
        CASE WHEN ({recent}) THEN 'post_optimization_replay' ELSE cache.sample_role END
    FROM {t} cache JOIN latest ON latest.revlog_id = cache.revlog_id AND latest.updated_at = cache.updated_at
    WHERE cache.sample_role IN ('test_fold','post_optimization') OR ({recent})
    ORDER BY cache.revlog_id
    """)


def missing_validation(fsrs_rows: list[list], rwkv_rows: list[list] | None) -> set[int]:
    def ids(rows: Any, role: str) -> set[int]:
        return {row[0] for row in rows or [] if row[2] == role and isinstance(row[1], (int, float)) and 0 <= row[1] <= 1}

    return ids(fsrs_rows, "validation_fold") - ids(rwkv_rows, "test_fold")


def missing_post(fsrs_rows: list[list], rwkv_rows: list[list] | None) -> set[int]:
    posts = {row[0] for row in fsrs_rows if row[2] == "post_optimization" and 0 <= row[1] <= 1}
    return posts - {row[0] for row in rwkv_rows or [] if 0 <= row[1] <= 1}


def ensure_own_tables(col: Any) -> None:
    """Search Stats Extended's own statements in the attached database (its
    Memorised cache tables): through col.db, as it sends them."""
    col.db.execute(f"CREATE TABLE IF NOT EXISTS {table('search_stats_rwkv_memorised_meta')} (singleton INTEGER PRIMARY KEY CHECK(singleton = 1), identity TEXT NOT NULL, first_day INTEGER NOT NULL, last_day INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
    col.db.execute(f"CREATE TABLE IF NOT EXISTS {table('search_stats_rwkv_memorised_card')} (card_id INTEGER PRIMARY KEY, note_id INTEGER, start_day INTEGER NOT NULL, predictions BLOB NOT NULL)")


MEMORISED_NAMES = (
    "rwkv_memorised_history_identity",
    "start_rwkv_memorised_history",
    "rwkv_memorised_history_progress",
    "rwkv_memorised_history_result",
    "rwkv_memorised_history_checkpoint",
    "cancel_rwkv_memorised_history",
    "RwkvMemorisedCardSeries",
    "RwkvMemorisedHistoryResult",
)
CALIBRATION_NAMES = ("rwkv_calibration_data_available", "ensure_rwkv_calibration_data", "recompute_rwkv_calibration_data")


def memorised_scheduler() -> Any:
    try:
        from aqt import rwkv_scheduler
    except ImportError:
        return None
    return rwkv_scheduler if all(callable(getattr(rwkv_scheduler, name, None)) for name in MEMORISED_NAMES) else None


def keep_and_load(scheduler: Any, result: Any) -> Any:
    """A result as it keeps it (values as base64 text) and reads it back."""
    rows = [(c.card_id, c.note_id, c.start_day, base64.b64encode(c.values).decode("ascii")) for c in result.cards]
    cards = tuple(scheduler.RwkvMemorisedCardSeries(card_id=a, note_id=b, start_day=s, values=base64.b64decode(v.encode("ascii"))) for a, b, s, v in rows)
    return scheduler.RwkvMemorisedHistoryResult(identity=result.identity, first_day=result.first_day, last_day=result.last_day, cards=cards, completed_through_day=result.completed_through_day, total=result.total, complete=result.complete)


def fsrs_preset_data(col: Any, cids: list[int]) -> dict[str, Any]:
    entries = col.card_memory_metrics(cids, include_retrievability=True)
    metrics = {str(e.card_id): e.fsrs_retrievability for e in entries if e.HasField("fsrs_retrievability")}
    presets = {}
    for cid in cids:
        preset = col.fsrs_preset_for_card(cid)
        presets[cid] = {"id": preset.id, "name": preset.name, "fsrsVersion": preset.fsrs_version, "params": list(preset.params), "desiredRetention": preset.desired_retention, "historicalRetention": preset.historical_retention, "fsrsDynamicDesiredRetentionWeights": list(preset.fsrs_dynamic_desired_retention_weights)}
    return {"retrievability": metrics, "presets": presets}


def calibration_request(col: Any, cid: int) -> Any:
    """`_settings` and the request `ensure_calibration` makes for a card's group."""
    from anki import deck_config_pb2, scheduler_pb2

    preset = col.fsrs_preset_for_card(cid)
    card = col.get_card(cid)
    config = col.decks.config_dict_for_deck_id(card.odid or card.did)
    accumulated = relearning = 0
    for delay in config.get("lapse", {}).get("delays", []):
        accumulated += delay
        if accumulated >= 1440:
            break
        relearning += 1
    cutoff = preset.ignore_revlogs_before_date
    cutoff_ms = int(datetime.strptime(cutoff, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) if cutoff else 0
    name = config["name"]
    search = 'preset:"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"' + f" ({config.get('paramSearch') or '-is:suspended'})"
    return scheduler_pb2.ComputeFsrsReviewRetrievabilityCalibrationRequest(
        params=list(preset.params),
        ignore_revlogs_before_ms=cutoff_ms,
        num_of_relearning_steps=relearning,
        enable_scheduling_penalties=False,
        search=search,
        fsrs_version=deck_config_pb2.DeckConfig.Config.FsrsVersion.Value("FSRS_VERSION_" + preset.fsrs_version.upper()),
        include_validation_folds=True,
    )
