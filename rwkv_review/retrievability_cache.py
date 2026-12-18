"""Stored predictions for calibration, as the fork stores them (I11).

The fork keeps, in a database beside the collection
(`<profile>/rwkv-state-cache/<collection>.retrievability-cache.sqlite`, attached to
the collection's connection as `retrievability_cache`), the recall RWKV and FSRS
predicted for past reviews (rslib/src/storage/sqlite.rs, storage/revlog/mod.rs;
qt/aqt/rwkv_scheduler.py, `_recompute_rwkv_calibration_data`):

- `search_stats_fsrs_review_retrievability`: FSRS's prediction for a review, with
  the parameters in the deck options (`final_fit`, fold -1), from parameters fitted
  on the parts of the history before it (`validation_fold`, the part's number), or
  at the answer itself (`post_optimization`, source `fsrs_review`);
- `search_stats_rwkv_review_retrievability`: RWKV's, from a replay of the history
  (source `rwkv_calibration_recompute`: `test_fold` where FSRS has a held-out
  prediction, with FSRS's part, else `final_fit`), or at the answer (source
  `rwkv_review`, `post_optimization`).

The add-on Search Stats Extended reads these tables (its calibration, UM+ and ROC
graphs) when they are attached under that name. Here the same file is written by
a connection of the add-on's own (Python's sqlite3): a statement through `col.db`
that is not a `select` would make Anki drop its undo history. The file is attached
to Anki's connection once, when the profile opens (and again after Anki has
reopened the collection), for other add-ons to read.

Nothing here writes to the collection itself.
"""

from __future__ import annotations

import json
import math
import os
import queue
import sqlite3
import threading
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import fsrs, history

SCHEMA = "retrievability_cache"
FSRS_TABLE = "search_stats_fsrs_review_retrievability"
RWKV_TABLE = "search_stats_rwkv_review_retrievability"
FINAL_FIT, TEST_FOLD, VALIDATION_FOLD, POST_OPTIMIZATION = "final_fit", "test_fold", "validation_fold", "post_optimization"
RWKV_RECOMPUTE = "rwkv_calibration_recompute"  # the fork's _RWKV_CALIBRATION_RECOMPUTE_SOURCE
RWKV_TRAIN = "rwkv_calibration_train"  # an older source the fork prunes
RWKV_REVIEW = "rwkv_review"  # an answer's prediction, recorded with the answer
FSRS_RECOMPUTE = "fsrs_calibration_recompute"
FSRS_REVIEW = "fsrs_review"
TRAIN_FRACTION = 0.70  # the fork's _RWKV_CALIBRATION_TRAIN_FRACTION, where FSRS has no folds
EPOCH_FILE = "calibration-data.json"  # in the add-on's own folder of the profile

_FSRS_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {FSRS_TABLE} (
    revlog_id INTEGER NOT NULL,
    prediction REAL NOT NULL CHECK(prediction >= 0 AND prediction <= 1),
    source TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    sample_role TEXT NOT NULL DEFAULT 'final_fit'
        CHECK(sample_role IN ('final_fit', 'validation_fold', 'post_optimization')),
    fold_index INTEGER NOT NULL DEFAULT -1,
    PRIMARY KEY (revlog_id, sample_role, fold_index, source)
);
CREATE INDEX IF NOT EXISTS ix_fsrs_review_retrievability_role_revlog
    ON {FSRS_TABLE} (sample_role, revlog_id);
"""
_RWKV_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RWKV_TABLE} (
    revlog_id INTEGER NOT NULL,
    prediction REAL NOT NULL CHECK(prediction >= 0 AND prediction <= 1),
    source TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    sample_role TEXT NOT NULL DEFAULT 'final_fit'
        CHECK(sample_role IN ('final_fit', 'test_fold', 'validation_fold', 'post_optimization')),
    fold_index INTEGER NOT NULL DEFAULT -1,
    PRIMARY KEY (revlog_id, sample_role, fold_index, source)
);
CREATE INDEX IF NOT EXISTS ix_rwkv_review_retrievability_role_revlog
    ON {RWKV_TABLE} (sample_role, revlog_id);
"""
_UPSERT = """
INSERT INTO {table} (revlog_id, prediction, source, updated_at, sample_role, fold_index)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(revlog_id, sample_role, fold_index, source) DO UPDATE SET
    prediction = excluded.prediction,
    updated_at = excluded.updated_at
WHERE {table}.prediction IS NOT excluded.prediction
"""
# the FSRS validation folds visible to the calibration graphs (`_active_fsrs_validation_fold_indices`)
# Window function avoids repeated table scans when SQLite statistics are stale (build 127).
_FSRS_FOLDS = f"""
with predictions as (
  select revlog_id, sample_role, fold_index, updated_at,
         max(updated_at) over (partition by revlog_id) as latest
  from {FSRS_TABLE}
  where revlog_id between 1 and ?
    and sample_role in ('final_fit', 'validation_fold', 'post_optimization')
)
select revlog_id, fold_index
from predictions
where updated_at = latest and sample_role = 'validation_fold' and fold_index >= 0
order by revlog_id
"""
# the RWKV test folds visible to them (`_rwkv_calibration_test_folds_match_fsrs`)
_RWKV_FOLDS = f"""
with predictions as (
  select revlog_id, sample_role, fold_index, updated_at,
         max(updated_at) over (partition by revlog_id) as latest
  from {RWKV_TABLE}
  where revlog_id between 1 and ?
    and (
      sample_role in ('test_fold', 'post_optimization')
      or (
        sample_role = 'final_fit'
        and source in ('rwkv_calibration_train', 'rwkv_calibration_recompute')
      )
    )
)
select revlog_id, fold_index
from predictions
where updated_at = latest and sample_role = 'test_fold' and fold_index >= 0
order by revlog_id
"""


def cache_path(collection_path: str) -> str:
    """Where the fork keeps the file (`retrievability_cache_path`): a folder
    `rwkv-state-cache` beside the collection, the collection's name with the
    extension `.retrievability-cache.sqlite`."""
    folder = os.path.dirname(os.path.abspath(collection_path))
    base = os.path.splitext(os.path.basename(collection_path))[0]
    return os.path.join(folder, "rwkv-state-cache", base + ".retrievability-cache.sqlite")


def _valid(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0.0 <= value <= 1.0


class Store:
    """The database, through a connection of the add-on's own. Safe to use
    from several threads (one statement or transaction at a time)."""

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
        self._db.execute("pragma synchronous = normal")
        self._ensure_schema()
        self._later: queue.Queue[Callable[[], None] | None] | None = None
        self._closed = False
        self.write_errors: list[str] = []

    def _ensure_schema(self) -> None:
        with self._lock:
            for table, script in ((FSRS_TABLE, _FSRS_SCHEMA), (RWKV_TABLE, _RWKV_SCHEMA)):
                columns = {row[1] for row in self._db.execute(f"pragma table_info({table})")}
                # (as the fork: a table of an older form is dropped)
                if columns and not {"revlog_id", "prediction", "source", "updated_at", "sample_role", "fold_index"} <= columns:
                    self._db.execute(f"drop table if exists {table}")
                self._db.executescript(script)

    def close(self) -> None:
        self.flush()
        with self._lock:
            self._closed = True
            later, self._later = self._later, None
        if later is not None:
            later.put(None)
            later.join()
        with self._lock:
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    # ---- writing ---------------------------------------------------------------

    def _transaction(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        with self._lock:
            for attempt in range(50):
                try:
                    self._db.execute("begin immediate")
                    break
                except sqlite3.OperationalError as err:  # another connection writes (Anki's, for another add-on)
                    if "locked" not in str(err) and "busy" not in str(err):
                        raise
                    time.sleep(0.05)
            else:
                raise sqlite3.OperationalError("the retrievability cache stays locked")
            try:
                out = work(self._db)
                self._db.execute("commit")
                return out
            except BaseException:
                if self._db.in_transaction:
                    try:
                        self._db.execute("rollback")
                    except sqlite3.Error:
                        pass
                raise

    def _set(self, table: str, rows: Iterable[tuple[int, float, str, int]], source: str) -> int:
        """Rows of (review id, prediction, role, fold), stored as the fork's
        `set_*_review_retrievability_predictions` stores them: one row per
        (review, role, fold, source), its time changed only with its value."""
        now = int(time.time() * 1000)
        good = [(int(rid), float(p), source, now, role, int(fold)) for rid, p, role, fold in rows if int(rid) > 0 and _valid(p)]
        if not good:
            return 0
        self._transaction(lambda db: db.executemany(_UPSERT.format(table=table), good))
        return len(good)

    def set_rwkv(self, rows: Iterable[tuple[int, float, str, int]], source: str) -> int:
        return self._set(RWKV_TABLE, rows, source)

    def set_rwkv_batches(self, batches: Sequence[tuple[Iterable[tuple[int, float, str, int]], str]]) -> int:
        """Writes multiple (rows, source) batches into RWKV_TABLE in a single transaction."""
        now = int(time.time() * 1000)
        good = [
            (int(rid), float(p), source, now, role, int(fold))
            for rows, source in batches
            for rid, p, role, fold in rows
            if int(rid) > 0 and _valid(p)
        ]
        if not good:
            return 0
        self._transaction(lambda db: db.executemany(_UPSERT.format(table=RWKV_TABLE), good))
        return len(good)

    def set_fsrs(self, rows: Iterable[tuple[int, float, str, int]], source: str) -> int:
        return self._set(FSRS_TABLE, rows, source)

    def prune_rwkv(self, source: str, keep: Iterable[tuple[int, str, int]], superseded: Sequence[str] = (RWKV_TRAIN,)) -> int:
        """`prune_rwkv_review_retrievability_rows`: rows of `source` that the
        run did not write, and every row of the superseded sources."""
        wanted = list(keep)
        if not wanted:
            return 0

        def work(db: sqlite3.Connection) -> int:
            db.execute("create temp table if not exists rwkv_calibration_keep (revlog_id integer not null, sample_role text not null, fold_index integer not null, primary key (revlog_id, sample_role, fold_index)) without rowid")
            db.execute("delete from temp.rwkv_calibration_keep")
            db.executemany("insert or ignore into temp.rwkv_calibration_keep values (?, ?, ?)", wanted)
            deleted = db.execute(
                f"delete from {RWKV_TABLE} where source = ? and not exists (select 1 from temp.rwkv_calibration_keep keep "
                f"where keep.revlog_id = {RWKV_TABLE}.revlog_id and keep.sample_role = {RWKV_TABLE}.sample_role and keep.fold_index = {RWKV_TABLE}.fold_index)",
                (source,),
            ).rowcount
            if superseded:
                deleted += db.execute(f"delete from {RWKV_TABLE} where source in ({','.join('?' * len(superseded))})", tuple(superseded)).rowcount
            db.execute("drop table temp.rwkv_calibration_keep")
            return deleted

        return self._transaction(work)

    def later(self, work: Callable[[], None]) -> None:
        """Runs `work` on a thread of the store's own, in order: for rows an
        answer records, which the answer does not wait for."""
        with self._lock:
            if self._closed:
                return
            if self._later is None:
                self._later = queue.Queue()
                jobs = self._later

                def run() -> None:
                    while True:
                        job = jobs.get()
                        try:
                            if job is None:
                                return
                            job()
                        except Exception as err:  # a missing row only costs a recompute later
                            self.write_errors.append(f"{type(err).__name__}: {err}")
                            del self.write_errors[:-20]
                        finally:
                            jobs.task_done()

                threading.Thread(target=run, daemon=True, name="rwkv-retrievability-cache").start()
            self._later.put(work)

    def flush(self) -> None:
        """Waits for what `later` was given."""
        with self._lock:
            later = self._later
        if later is not None:
            later.join()

    # ---- reading ---------------------------------------------------------------

    def all(self, sql: str, *args: Any) -> list[tuple]:
        with self._lock:
            return list(self._db.execute(sql, args))

    def fsrs_validation_folds(self, last_review_id: int) -> dict[int, int]:
        return {rid: fold for rid, fold in self.all(_FSRS_FOLDS, last_review_id) if isinstance(rid, int) and rid > 0 and isinstance(fold, int) and fold >= 0}

    def rwkv_test_folds_match_fsrs(self, last_review_id: int) -> bool:
        """`_rwkv_calibration_test_folds_match_fsrs`."""
        validation = self.fsrs_validation_folds(last_review_id)
        if not validation:
            return True
        active = {}
        for rid, fold in self.all(_RWKV_FOLDS, last_review_id):
            if not (isinstance(rid, int) and rid > 0 and isinstance(fold, int) and fold >= 0):
                return False
            active[rid] = fold
        return bool(active) and all(validation.get(rid) == fold for rid, fold in active.items())

    def predictions(self, source: str = RWKV_RECOMPUTE) -> dict[int, float]:
        return {rid: p for rid, p in self.all(f"select revlog_id, prediction from {RWKV_TABLE} where source = ? and prediction between 0 and 1", source)}

    def size(self) -> int:
        total = 0
        for suffix in ("", "-wal"):
            try:
                total += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return total


def attach(col: Any, store: Store) -> bool:
    """Attaches the file to Anki's connection as `retrievability_cache`, as the
    fork's backend does when it opens a collection, so that other add-ons
    read it there. The statements are not `select`s: Anki drops its undo
    history and study queue, as when anything else is sent through `col.db`.
    That is why it is done once, when the profile opens or Anki has reopened
    the collection (both empty then).

    The file is in rollback-journal mode when attached, so that Anki's
    connection (in exclusive locking mode) can be told to lock it normally,
    and then in WAL mode: Anki reads while the add-on's connection writes."""
    if getattr(col, "_rwkv_fukibi_attached", None) == store.path:
        return True
    with store._lock:
        try:
            store._db.execute("pragma journal_mode = delete")
        except sqlite3.Error:
            return False
        try:
            col.db.execute(f"attach database ? as {SCHEMA}", store.path)
        except Exception as err:
            if "already in use" not in str(err):
                return False
        mode = col.db.scalar(f"pragma {SCHEMA}.locking_mode = normal")
        col.db.execute(f"pragma {SCHEMA}.journal_mode = wal")
        col._rwkv_fukibi_attached = store.path
        return mode == "normal"


# ---- the calibration data ----------------------------------------------------------


def fold_role_maps(review_ids: Sequence[int], validation: Mapping[int, int]) -> tuple[dict[int, str], dict[int, int]]:
    """`_rwkv_calibration_fold_role_maps`: a review FSRS predicts held out is
    RWKV's `test_fold` in the same part; the others `final_fit`. Without
    FSRS's folds, the last 30% of the reviews are the test fold (0)."""
    if len(review_ids) < 2:
        return {}, {}
    if validation:
        roles = {rid: TEST_FOLD if rid in validation else FINAL_FIT for rid in review_ids}
        return roles, {rid: validation.get(rid, -1) for rid in review_ids}
    train_end = min(max(1, int(len(review_ids) * TRAIN_FRACTION)), len(review_ids) - 1)
    roles = {rid: FINAL_FIT for rid in review_ids[:train_end]}
    folds = {rid: -1 for rid in review_ids[:train_end]}
    roles.update({rid: TEST_FOLD for rid in review_ids[train_end:]})
    folds.update({rid: 0 for rid in review_ids[train_end:]})
    return roles, folds


def history_digest(reviews: Sequence[history.Review]) -> str:
    import hashlib
    from array import array

    return hashlib.blake2b(array("q", [r.id for r in reviews]).tobytes(), digest_size=16).hexdigest()


def _epoch_path(state_dir: str) -> str:
    return os.path.join(state_dir, EPOCH_FILE)


_epoch_version = 0


def write_epoch(state_dir: str, model: str, precision: str, day0: int, reviews: Sequence[history.Review]) -> None:
    """What a complete recompute was made of (the fork's calibration epoch)."""
    global _epoch_version
    os.makedirs(state_dir, exist_ok=True)
    data = {"version": 1, "model": model, "precision": precision, "day0": day0, "count": len(reviews), "digest": history_digest(reviews), "last_id": reviews[-1].id if reviews else 0}
    partial = _epoch_path(state_dir) + ".partial"
    with open(partial, "w") as file:
        json.dump(data, file)
    os.replace(partial, _epoch_path(state_dir))
    _epoch_version += 1


def read_epoch(state_dir: str) -> dict[str, Any] | None:
    try:
        with open(_epoch_path(state_dir)) as file:
            data = json.load(file)
        return data if isinstance(data, dict) and data.get("version") == 1 else None
    except (OSError, ValueError):
        return None


def forget_epoch(state_dir: str) -> None:
    global _epoch_version
    try:
        os.remove(_epoch_path(state_dir))
    except OSError:
        pass
    _epoch_version += 1


def epoch_current(state_dir: str, model: str, precision: str, day0: int, reviews: Sequence[history.Review] | None = None) -> bool:
    """Whether later answers add to the data of the last recompute: the same
    model and start of day, and (with `reviews`) a history that begins as it did."""
    epoch = read_epoch(state_dir)
    if epoch is None or epoch.get("model") != model or epoch.get("precision") != precision or epoch.get("day0") != day0:
        return False
    if reviews is None:
        return True
    count = int(epoch.get("count", -1))
    return 0 <= count <= len(reviews) and history_digest(reviews[:count]) == epoch.get("digest")


def available(col: Any, store: Store, state_dir: str, model: str, precision: str, reviews: Sequence[history.Review] | None = None) -> bool:
    """`rwkv_calibration_data_available`: current, role-aware RWKV predictions
    for every review of the history, and test folds that are FSRS's."""
    if reviews is None:
        reviews = history.reviews(col)
    if not epoch_current(state_dir, model, precision, history.day0(col), reviews):
        return False
    known = store.predictions(RWKV_RECOMPUTE)
    if any(r.id not in known for r in reviews):
        return False
    if len(reviews) < 2:
        return True
    last = reviews[-1].id
    if not store.all(f"select 1 from {RWKV_TABLE} where revlog_id <= ? and prediction between 0 and 1 and sample_role = ? limit 1", last, TEST_FOLD):
        return False
    return store.rwkv_test_folds_match_fsrs(last)


def write_rwkv(
    store: Store,
    reviews: Sequence[history.Review],
    predicted: Mapping[int, float],
    progress: Callable[[str], None] = lambda _t: None,
) -> int:
    """RWKV's replay predictions, in the roles FSRS's folds give them, and
    the rows of earlier runs that these replace pruned (the fork's recompute)."""
    ids = [r.id for r in reviews]
    last = ids[-1] if ids else 0
    progress("Aligning RWKV calibration folds...")
    roles, folds = fold_role_maps(ids, store.fsrs_validation_folds(last))
    progress("Saving RWKV calibration predictions...")
    rows = [(rid, predicted[rid], roles.get(rid, FINAL_FIT), folds.get(rid, -1)) for rid in ids if rid in predicted]
    stored = store.set_rwkv(rows, RWKV_RECOMPUTE)
    store.prune_rwkv(RWKV_RECOMPUTE, [(rid, roles.get(rid, FINAL_FIT), folds.get(rid, -1)) for rid in ids])
    return stored


def realign(col: Any, store: Store, state_dir: str, model: str, precision: str, reviews: Sequence[history.Review]) -> bool:
    """`_realign_rwkv_calibration_data`: where every review already has a
    prediction of the current epoch, only the roles are written anew (FSRS's
    folds changed); a prediction does not depend on its role."""
    if not epoch_current(state_dir, model, precision, history.day0(col), reviews):
        return False
    known = store.predictions(RWKV_RECOMPUTE)
    if any(r.id not in known for r in reviews):
        return False
    write_rwkv(store, reviews, known)
    return available(col, store, state_dir, model, precision, reviews)


def fsrs_rows(col: Any, cards: list[fsrs.CardHistory] | None = None, parameters: Callable[[int], list[float]] | None = None, progress: Callable[[str], None] = lambda _t: None, cancelled: Callable[[], bool] = lambda: False) -> tuple[list[tuple[int, float, str, int]], fsrs.HeldOut]:
    """FSRS's predictions as the fork's calibration stores them
    (`fsrs_review_retrievability_cache_rows`): with the preset's parameters
    (`final_fit`) and held out, each part from parameters fitted on the parts
    before it (`validation_fold`, the part's number)."""
    known = fsrs.presets(col)
    if cards is None:
        cards = fsrs.histories(col, history.deck_presets(col), known)
    current = fsrs.predictions(cards, parameters or (lambda preset: known[preset].parameters))
    held = fsrs.held_out(col, cards, progress, cancelled, {preset.id: preset.name for preset in known.values()})
    rows = [(rid, p, FINAL_FIT, -1) for rid, p in current.items()]
    rows += [(rid, p, VALIDATION_FOLD, held.fold_of.get(rid, 0)) for rid, p in held.recall.items()]
    return rows, held


def prepare(
    col: Any,
    store: Store,
    state_dir: str,
    model: str,
    precision: str,
    work_dir: str,
    with_fsrs: bool = True,
    progress: Callable[[str], None] = lambda _t: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """The fork's "Prepare Calibration Data" (`prepare_rwkv_calibration_data`):
    FSRS's predictions (`with_fsrs`), then RWKV's replay aligned with FSRS's
    folds. Returns how many rows of each were written and how long it took."""
    from .engine import predictions_before_each_review

    started = time.time()
    out: dict[str, Any] = {}
    if with_fsrs:
        progress("FSRS: predicting every review")
        rows, _held = fsrs_rows(col, progress=progress, cancelled=cancelled)
        out["fsrs_rows"] = store.set_fsrs(rows, FSRS_RECOMPUTE)
        out["fsrs_seconds"] = time.time() - started
    out.update(recompute(col, store, state_dir, model, precision, work_dir, progress, cancelled))
    out["seconds"] = time.time() - started
    return out


def recompute(
    col: Any,
    store: Store,
    state_dir: str,
    model: str,
    precision: str,
    work_dir: str,
    progress: Callable[[str], None] = lambda _t: None,
    cancelled: Callable[[], bool] = lambda: False,
    reviews: Sequence[history.Review] | None = None,
    predicted: Mapping[int, float] | None = None,
) -> dict[str, Any]:
    """`recompute_rwkv_calibration_data`: RWKV's prediction for every review,
    replayed in an engine of its own (the running one is left alone), in the
    roles FSRS's folds give them. `predicted`: a replay made already (the
    calibration window's)."""
    from .engine import predictions_before_each_review

    started = time.time()
    if reviews is None:
        progress("Loading RWKV review history...")
        reviews = history.reviews(col)
    day0 = history.day0(col)
    if predicted is None:

        def replayed(done: int) -> None:
            progress(f"Recomputing RWKV calibration data: {done:,} of {len(reviews):,} reviews")

        predicted = predictions_before_each_review(list(reviews), history.deck_presets(col), model, precision, day0, work_dir, replayed, cancelled)
    stored = write_rwkv(store, reviews, predicted, progress=progress)
    write_epoch(state_dir, model, precision, day0, reviews)
    return {"rwkv_rows": stored, "reviews": len(reviews), "rwkv_seconds": time.time() - started}


def ensure(
    col: Any,
    store: Store,
    state_dir: str,
    model: str,
    precision: str,
    work_dir: str,
    progress: Callable[[str], None] = lambda _t: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> bool:
    """`ensure_rwkv_calibration_data`: nothing to do when the data is
    complete; new roles only when FSRS's folds changed; else a recompute."""
    reviews = history.reviews(col)
    if available(col, store, state_dir, model, precision, reviews):
        return True
    if realign(col, store, state_dir, model, precision, reviews):
        return True
    recompute(col, store, state_dir, model, precision, work_dir, progress, cancelled, reviews=reviews)
    return available(col, store, state_dir, model, precision)


# ---- what an answer records ---------------------------------------------------------


def fsrs_recall_at_answer(col: Any, card: Any, next_day_at: int, now: float, w: list[float] | None, answer_id: int | None = None) -> float | None:
    """FSRS's recall of a card at the moment it is answered, as the fork's
    backend records it with the answer (`fsrs_review_retrievability`): from
    the card's memory state before the answer, in whole days since its last
    review (in seconds for a card in a learning step), with its preset's
    parameters. None without FSRS or a memory state."""
    from . import fsrs_tools

    if w is None or card is None or not card.HasField("memory_state"):
        return None
    last = card.last_review_time_secs if card.HasField("last_review_time_secs") else None
    if last is None:
        # (the fork's time_of_last_review, before this answer)
        last = col.db.scalar("select max(id) / 1000 from revlog where cid = ? and id < ? and ease between 1 and 4 and (type != 3 or factor != 0)", int(card.id), int(answer_id or 1 << 62))
    if last is None:
        return None
    in_step = card.queue == 1 and card.ctype in (1, 3)
    days = max(0.0, now - last) / 86_400 if in_step else max(0, next_day_at - last) // 86_400
    r = current_retrievability(w, card.memory_state.stability, days)
    return r if _valid(r) else None


def current_retrievability(w: list[float], stability: float, elapsed_days: float) -> float:
    """fsrs-rs `current_retrievability` for FSRS-6, in single precision."""
    from .fsrs_tools import _pow, f32

    decay = f32(-w[20])
    factor = f32(_pow(0.9, f32(1.0 / decay)) - 1.0)
    s = max(f32(stability), f32(0.0001))
    return _pow(f32(f32(f32(max(elapsed_days, 0.0)) / s) * factor + 1.0), decay)


def preset_parameters(conf: Mapping[str, Any] | None) -> list[float]:
    """The FSRS-6 parameters Anki's FSRS uses for a preset, as `FSRS::new`
    takes them (fsrs_tools: filled and clipped as the fork's fsrs-rs does)."""
    from . import fsrs_tools

    conf = conf or {}
    selected = fsrs_tools.selected_parameters(conf.get("fsrsParams6") or (), conf.get("fsrsParams5") or (), conf.get("fsrsWeights") or ())
    return fsrs_tools.model_parameters(selected)


class Recorder:
    """What the fork's backend stores with each answer: FSRS's recall at the
    answer (`fsrs_review`, `post_optimization`), and the model's prediction
    before it, as `rwkv_review` (`post_optimization`, for a card of a preset
    with RWKV-Instant or RWKV-Curve) and, while the last recompute's data is
    current, as `rwkv_calibration_recompute` (`final_fit`), which keeps that
    data complete. Rows are written on the store's own thread."""

    def __init__(self, store: Store, state_dir: str, rwkv_active: Callable[[Any, int], bool]):
        self.store = store
        self.state_dir = state_dir
        self.rwkv_active = rwkv_active  # (collection, home deck) -> whether its preset uses RWKV
        self.recorded = {"fsrs": 0, "rwkv": 0, "recompute": 0}
        self._fsrs_cache: tuple[int, float, bool] | None = None
        self._params_cache: dict[tuple[int, Any], list[float]] = {}
        self._active_cache: dict[int, tuple[float, bool]] = {}
        self._epoch_cache: tuple[tuple[str, str, str, int, int], bool] | None = None

    def _fsrs_enabled(self, col: Any) -> bool:
        now = time.monotonic()
        cached = self._fsrs_cache
        if cached is None or cached[0] != id(col) or now - cached[1] > 30.0:
            # all_config() avoids the ~60 ms Rust backtrace on missing keys in get_config()
            enabled = col.all_config().get("fsrs") is True
            self._fsrs_cache = (id(col), now, enabled)
            return enabled
        return cached[2]

    def _is_epoch_current(self, model: str, precision: str, day0: int) -> bool:
        key = (self.state_dir, model, precision, day0, _epoch_version)
        cached = self._epoch_cache
        if cached is not None and cached[0] == key:
            return cached[1]
        current = epoch_current(self.state_dir, model, precision, day0)
        self._epoch_cache = (key, current)
        return current

    def answered(self, col: Any, before: Any) -> None:
        """An answer of the scheduler (patch.py's `on_answered`)."""
        home = int(before.original_deck_id or before.deck_id)
        # Keep deck-active cache warm on the caller thread so the background
        # engine-reply thread does not need to touch `col`.
        self._active_cache[home] = (time.monotonic(), self.rwkv_active(col, home))
        if not before.HasField("memory_state") or not self._fsrs_enabled(col):
            return
        conf = col.decks.config_dict_for_deck_id(home)
        conf_key = (int(conf.get("id", 1)), conf.get("mod"))
        w = self._params_cache.get(conf_key)
        if w is None:
            w = preset_parameters(conf)
            if len(self._params_cache) > 256:
                self._params_cache.clear()
            self._params_cache[conf_key] = w
        review = col.db.scalar("select max(id) from revlog where cid = ?", int(before.id))
        recall = fsrs_recall_at_answer(col, before, int(col.sched.day_cutoff), (review or time.time() * 1000) / 1000, w, review)
        if recall is None or not review:
            return
        self.recorded["fsrs"] += 1
        self.store.later(lambda: self.store.set_fsrs([(int(review), recall, POST_OPTIMIZATION, -1)], FSRS_REVIEW))

    def for_session(self, session: Any) -> Callable[[list[history.Review], list[float | None]], None]:
        """The session's `recorder`: the predictions before the answers it takes in."""
        col = session.col
        model, precision = session.recall_model, session.config["precision"]

        def is_active(deck: int) -> bool:
            cached = self._active_cache.get(deck)
            now = time.monotonic()
            if cached is not None and now - cached[0] < 30.0:
                return cached[1]
            active = self.rwkv_active(col, deck)
            self._active_cache[deck] = (now, active)
            return active

        def recorded(reviews: list[history.Review], predictions: list[float | None]) -> None:
            # (told on the thread that reads the engine: the rest is done on the store's)
            def write() -> None:
                current = self._is_epoch_current(model, precision, session.day0)
                live = [(r.id, p, POST_OPTIMIZATION, -1) for r, p in zip(reviews, predictions) if p is not None and is_active(r.deck)]
                replayed = [(r.id, p, FINAL_FIT, -1) for r, p in zip(reviews, predictions) if p is not None] if current else []
                self.recorded["rwkv"] += len(live)
                self.recorded["recompute"] += len(replayed)
                batches = []
                if live:
                    batches.append((live, RWKV_REVIEW))
                if replayed:
                    batches.append((replayed, RWKV_RECOMPUTE))
                if batches:
                    self.store.set_rwkv_batches(batches)

            self.store.later(write)

        return recorded
