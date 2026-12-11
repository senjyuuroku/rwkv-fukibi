"""How well the model's predictions match what was answered, and how FSRS
does on the same reviews.

A replay of the whole history: for every review the recall the current model
predicts just before the answer, from the reviews before it. It shows what
this model would have said, not what was on screen at the time.

The comparison with FSRS (fsrs.py) is made on the reviews both predict, in two
ways: FSRS held out (parameters fitted by Anki's optimiser on earlier reviews
only), which is like for like, and FSRS with the parameters in the deck
options, which were fitted on the very reviews being scored.
"""

from __future__ import annotations

import html
import math
import time
from typing import Any, Callable

from . import fsrs, history
from .engine import predictions_before_each_review

UM_PLUS_BINS_PER_UNIT = 20  # as Search Stats Extended has it

# Rows of the review log (or cards) per query when a calibration reads them all.
PART = 40_000


# history._HISTORY_SQL's join with the cards' resets, and its condition on them
_RESETS_JOIN = """left join (
  select cid, max(id) as reset_id from revlog
  where type = 4 and ease = 0 and factor = 0 group by cid
) resets on resets.cid = r.cid
"""
_AFTER_RESET = "  and r.id > coalesce(resets.reset_id, 0)\n"
_RESETS = "select cid, max(id) from revlog where type = 4 and ease = 0 and factor = 0"
_BY_ID = "select id from revlog where id > ? order by id limit 1 offset ?"


class _PartsDb:
    """`col.db` for a calibration: the three queries that read the whole
    review log or every card (history.reviews, fsrs.histories) made in parts
    of `PART` rows, one after the other, and put together; anything else as
    it is. A query of a million rows holds the collection, and Anki's window
    with it, for seconds; a part for a moment. The rows are the same and in
    the same order: each query's rows are picked row by row, so a range of
    ids (of cards, for the log in card order) gives the rows of the whole
    query that fall in it. If the log or the cards changed while the parts
    were read, they are read again, so that what comes back is the
    collection at one moment, as a single query reads it. Should a query's
    text not be the expected one (another version of history.py or
    fsrs.py), it is made in one go, as before."""

    def __init__(self, db: Any, part: int = PART):
        self._db = db
        self._part = part
        self.parts = 0  # queries made in parts, for the tests

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)

    def all(self, sql: str, *args: Any) -> list[Any]:
        if sql == history._HISTORY_SQL and args == (0,):
            # The cards reset by Anki ("Forget"): a scan of the whole log in
            # every part, unless it is taken out of the query and found once,
            # in parts too; the rows are then kept as the query keeps them.
            unjoined = sql.replace(_RESETS_JOIN, "").replace(_AFTER_RESET, "")
            if _RESETS_JOIN in sql and _AFTER_RESET in sql and unjoined.count("?") == 1:
                return self._in_parts(sql, args, unjoined + " limit ?", 0, resets=True)
            return self._in_parts(sql, args, sql + " limit ?", 0)
        elif sql == fsrs._ALL_REVLOG_SQL and not args:
            low = self._db.scalar("select min(cid) from revlog")
            if low is not None:
                return self._in_parts_pair(
                    sql,
                    args,
                    "select id, cid, ease, factor, type from revlog where (cid, id) > (?, ?) order by cid, id limit ?",
                    int(low) - 1,
                    0,
                )
        elif sql == fsrs._CARD_DECKS_SQL and not args:
            low = self._db.scalar("select min(id) from cards")
            if low is not None:
                return self._in_parts(sql, args, sql + " where id > ? order by id limit ?", int(low) - 1)
        return self._db.all(sql, *args)

    def _mark(self) -> Any:
        """What changes when the log or the cards do (an answer, an undo, a card reset, moved or removed)."""
        return (
            self._db.first("select count(), coalesce(max(id), 0) from revlog"),
            self._db.first("select count(), coalesce(max(mod), 0) from cards"),
        )

    def _in_parts(self, whole: str, args: tuple[Any, ...], chunked: str, low: Any, resets: bool = False) -> list[Any]:
        """The rows of `whole` fetched in single-pass keyset chunks (`where key > ?
        order by key limit ?`), avoiding the `limit 1 offset` double walk."""
        for _attempt in range(3):
            before = self._mark()
            at = low
            parts: list[tuple[Any, Any]] = []
            rows: list[Any] = []
            while True:
                batch = self._db.all(chunked, at, self._part)
                if not batch:
                    parts.append((at, None))
                    break
                rows.extend(batch)
                if len(batch) < self._part:
                    parts.append((at, None))
                    break
                high = batch[-1][0]
                parts.append((at, high))
                at = high
            if resets:
                reset_at: dict[int, int] = {}
                for after, upto in parts:
                    found = self._db.all(_RESETS + " and id > ?" + (" and id <= ? group by cid" if upto is not None else " group by cid"), after, *(() if upto is None else (upto,)))
                    for cid, rid in found:
                        if rid > reset_at.get(cid, 0):
                            reset_at[cid] = rid
                # (as the query: `r.id > coalesce(resets.reset_id, 0)`)
                rows = [row for row in rows if row[0] > (reset_at.get(row[1]) or 0)]
            if self._mark() == before:
                self.parts += 1
                return rows
        return self._db.all(whole, *args)  # (changed under every attempt: in one go)

    def _in_parts_pair(self, whole: str, args: tuple[Any, ...], chunked: str, low_cid: int, low_id: int) -> list[Any]:
        """Single-pass keyset chunks ordered by `(cid, id)` (each row is `(id, cid, ...)`)."""
        for _attempt in range(3):
            before = self._mark()
            at_cid, at_id = low_cid, low_id
            rows: list[Any] = []
            while True:
                batch = self._db.all(chunked, at_cid, at_id, self._part)
                if not batch:
                    break
                rows.extend(batch)
                if len(batch) < self._part:
                    break
                at_id, at_cid = batch[-1][0], batch[-1][1]
            if self._mark() == before:
                self.parts += 1
                return rows
        return self._db.all(whole, *args)


class InParts:
    """The collection, with `db` as `_PartsDb` makes it."""

    def __init__(self, col: Any, part: int = PART):
        self._col = col
        self.db = _PartsDb(col.db, part)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._col, name)


def summary(predicted: list[float], hits: list[bool], bins: int = 20) -> dict[str, Any]:
    """Predictions against answers: averages, log loss, the calibration curve
    in `bins` equal steps of predicted recall, the root mean square gap
    between predicted and recalled over those steps, and the AUC."""
    counts = [0] * bins
    sum_p = [0.0] * bins
    recalled = [0] * bins
    total = len(predicted)
    good = 0
    loss = 0.0
    for p, hit in zip(predicted, hits):
        if not math.isfinite(p):
            continue
        clamped = min(max(p, 0.0), 1.0)
        index = min(bins - 1, max(0, int(clamped * bins)))
        counts[index] += 1
        sum_p[index] += clamped
        recalled[index] += hit
        good += hit
        q = min(max(clamped, 1e-6), 1 - 1e-6)
        loss -= math.log(q) if hit else math.log(1 - q)
    total = sum(counts)
    rows = [
        {"from": index / bins, "to": (index + 1) / bins, "reviews": counts[index], "predicted": sum_p[index] / counts[index], "recalled": recalled[index] / counts[index]}
        for index in range(bins)
        if counts[index]
    ]
    # the usual summary: the gap between predicted and recalled, weighted by reviews
    rmse = math.sqrt(sum(row["reviews"] * (row["predicted"] - row["recalled"]) ** 2 for row in rows) / total) if total else 0.0
    return {
        "reviews": total,
        "recalled": good / total if total else 0.0,
        "predicted": sum(sum_p) / total if total else 0.0,
        "log_loss": loss / total if total else 0.0,
        "rmse_bins": rmse,
        "auc": auc(predicted, hits),
        "bins": rows,
    }


def auc(predicted: list[float], hits: list[bool]) -> float | None:
    """The chance that a recalled review was given a higher prediction than a
    forgotten one (ties count half). None when all answers are alike."""
    pairs = sorted(zip(predicted, hits))
    total = len(pairs)
    positives = sum(1 for _p, hit in pairs if hit)
    negatives = total - positives
    if not positives or not negatives:
        return None
    rank_sum = 0.0
    index = 0
    while index < total:
        end = index
        value = pairs[index][0]
        tied_hits = 0
        while end < total and pairs[end][0] == value:
            tied_hits += pairs[end][1]
            end += 1
        rank_sum += tied_hits * (index + end + 1) / 2.0  # the average of ranks index+1 … end
        index = end
    return (rank_sum - positives * (positives + 1) / 2.0) / (positives * negatives)


def um_plus(first: list[float], second: list[float], hits: list[bool]) -> dict[str, Any]:
    """UM+ as Search Stats Extended defines it (`umPlusData.ts`; the fork's
    `qt/tools/rwkv_um_plus.py` is the same): the reviews are grouped by how far
    the two predictions are apart (first minus second, in steps of 0.05), each
    model's mean error (predicted minus answered) is taken in every group, and
    a model's score is the root mean square of those over the groups, weighted
    by reviews. It shows which model is right where the two disagree; lower is
    better."""
    size = 2 * UM_PLUS_BINS_PER_UNIT + 1
    counts = [0] * size
    apart = [0.0] * size
    error_first = [0.0] * size
    error_second = [0.0] * size
    for a, b, hit in zip(first, second, hits):
        # halves go up, as JavaScript's Math.round does there
        index = max(0, min(size - 1, math.floor((a - b) * UM_PLUS_BINS_PER_UNIT + 0.5) + UM_PLUS_BINS_PER_UNIT))
        counts[index] += 1
        apart[index] += a - b
        error_first[index] += a - hit
        error_second[index] += b - hit
    total = sum(counts)
    rows = [
        {"index": index, "reviews": n, "apart": apart[index] / n, "first_error": error_first[index] / n, "second_error": error_second[index] / n}
        for index, n in enumerate(counts)
        if n
    ]
    return {
        "reviews": total,
        "first": math.sqrt(sum(row["reviews"] * row["first_error"] ** 2 for row in rows) / total) if total else 0.0,
        "second": math.sqrt(sum(row["reviews"] * row["second_error"] ** 2 for row in rows) / total) if total else 0.0,
        "bins": rows,
    }


def _side_by_side(rows: list[tuple[float, float, bool]], bins: int) -> dict[str, Any]:
    """RWKV and FSRS on the same reviews: `rows` holds (RWKV's recall, FSRS's
    recall, recalled) for each."""
    rwkv = [row[0] for row in rows]
    other = [row[1] for row in rows]
    hits = [row[2] for row in rows]
    pair = um_plus(other, rwkv, hits)
    return {
        "reviews": len(rows),
        "rwkv": summary(rwkv, hits, bins),
        "fsrs": summary(other, hits, bins),
        "um_plus": {"fsrs": pair["first"], "rwkv": pair["second"], "bins": pair["bins"]},
    }


def fsrs_comparison(
    col: Any,
    reviews: list[history.Review],
    predicted: dict[int, float],
    bins: int = 20,
    since_ms: int = 0,
    progress: Callable[[str], None] = lambda _text: None,
    cancelled: Callable[[], bool] = lambda: False,
    keep: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """FSRS beside the model on the reviews both predict. `reviews` and
    `predicted` are what the model's own calibration is made from. `keep`
    is given FSRS's predictions (`current`, `held`)."""
    started = time.time()
    progress("FSRS: reading the review log")
    known = fsrs.presets(col)
    cards = fsrs.histories(col, history.deck_presets(col), known)
    preset_of: dict[int, int] = {}
    for card in cards:
        for rid in card.ids:
            preset_of[rid] = card.preset
    if cancelled():
        raise InterruptedError("stopped")
    progress("FSRS: predicting with the parameters in the deck options")
    current = fsrs.predictions(cards, lambda preset: known[preset].parameters)
    held = fsrs.held_out(col, cards, progress, cancelled, {preset.id: preset.name for preset in known.values()})
    if keep is not None:
        keep.update(current=current, held=held)
    progress("FSRS: scoring both on the same reviews")

    with_current: list[tuple[float, float, bool]] = []
    with_held: list[tuple[float, float, bool]] = []
    per_preset: dict[int, list[int]] = {}  # preset -> [reviews with current parameters, reviews held out]
    same_day = no_history = fitted_on_these = scored = 0
    for r in reviews:
        p = predicted.get(r.id)
        if p is None or r.id < since_ms:
            continue
        scored += 1
        theirs = current.get(r.id)
        if theirs is None:
            if r.id in preset_of:
                same_day += 1
            else:
                no_history += 1
            continue
        hit = r.rating > 1
        preset = preset_of[r.id]
        counts = per_preset.setdefault(preset, [0, 0])
        counts[0] += 1
        fitted_on_these += known[preset].optimised
        with_current.append((p, theirs, hit))
        earlier = held.recall.get(r.id)
        if earlier is not None:
            counts[1] += 1
            with_held.append((p, earlier, hit))
    sides = {"current": _side_by_side(with_current, bins), "held_out": _side_by_side(with_held, bins) if with_held else None}
    return {
        "seconds": time.time() - started,
        "parts": fsrs.FOLDS + 1,
        "model_reviews": scored,
        "same_day_or_first": same_day,
        "no_fsrs_history": no_history,
        "fitted_on_these": fitted_on_these,
        "presets": [
            {
                "name": known[preset].name,
                "optimised": known[preset].optimised,
                "reviews": counts[0],
                "held_out": counts[1],
                "parts_fitted": held.folds.get(preset, 0),
                "problem": held.failed.get(preset, ""),
            }
            for preset, counts in sorted(per_preset.items(), key=lambda item: known[item[0]].name.lower())
        ],
        **sides,
    }


def compute(
    col: Any,
    model: str,
    precision: str,
    work_dir: str,
    bins: int = 20,
    since_ms: int = 0,
    progress: Callable[[str], None] = lambda _text: None,
    cancelled: Callable[[], bool] = lambda: False,
    with_fsrs: bool = True,
    store: Any = None,
    state_dir: str | None = None,
) -> dict[str, Any]:
    """The model's calibration over the history and FSRS beside it. With
    `store` (retrievability_cache.Store) and `state_dir`, the predictions are
    also stored as the fork's "Prepare Calibration Data" stores them (FSRS's,
    then RWKV's in FSRS's folds); the figures are the same either way."""
    # (it runs beside Anki's window: the whole log is read in parts)
    own = col._col if isinstance(col, InParts) else col
    col = col if isinstance(col, InParts) else InParts(col)
    progress("Reading the review log")
    reviews = history.reviews(col)

    def replayed(done: int) -> None:
        progress(f"RWKV: {done:,} of {len(reviews):,} reviews replayed")

    predicted = predictions_before_each_review(reviews, history.deck_presets(col), model, precision, history.day0(col), work_dir, replayed, cancelled)
    scored = [(predicted[r.id], r.rating > 1) for r in reviews if r.id in predicted and r.id >= since_ms]
    result = summary([p for p, _hit in scored], [hit for _p, hit in scored], bins)
    kept: dict[str, Any] = {}
    if with_fsrs:
        try:
            result["fsrs"] = fsrs_comparison(col, reviews, predicted, bins, since_ms, progress, cancelled, kept)
        except InterruptedError:
            raise
        except Exception as err:  # the model's own calibration is still worth showing
            result["fsrs"] = {"error": f"{type(err).__name__}: {err}"}
    if store is not None and state_dir is not None:
        from . import retrievability_cache as cache

        try:
            if "held" in kept:
                rows = [(rid, p, cache.FINAL_FIT, -1) for rid, p in kept["current"].items()]
                rows += [(rid, p, cache.VALIDATION_FOLD, kept["held"].fold_of.get(rid, 0)) for rid, p in kept["held"].recall.items()]
                result["stored_fsrs"] = store.set_fsrs(rows, cache.FSRS_RECOMPUTE)
            result["stored_rwkv"] = cache.recompute(own, store, state_dir, model, precision, work_dir, reviews=reviews, predicted=predicted)["rwkv_rows"]
        except Exception as err:  # the figures are shown all the same
            result["stored_error"] = f"{type(err).__name__}: {err}"
    return result


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def _curve_table(result: dict[str, Any]) -> str:
    rows = "".join(
        f"<tr><td>{row['from']:.2f}–{row['to']:.2f}</td><td align=right>{row['reviews']:,}</td>"
        f"<td align=right>{_percent(row['predicted'])}</td><td align=right>{_percent(row['recalled'])}</td></tr>"
        for row in result["bins"]
    )
    return f"<table cellpadding=4><tr><th align=left>Predicted recall</th><th>Reviews</th><th>Predicted</th><th>Recalled</th></tr>{rows}</table>"


def _two_curves_table(side: dict[str, Any]) -> str:
    """Both calibration curves, step by step of predicted recall."""
    rwkv = {row["from"]: row for row in side["rwkv"]["bins"]}
    other = {row["from"]: row for row in side["fsrs"]["bins"]}
    rows = ""
    for start in sorted(set(rwkv) | set(other)):
        cells = ""
        for row in (rwkv.get(start), other.get(start)):
            cells += (
                f"<td align=right>{row['reviews']:,}</td><td align=right>{_percent(row['predicted'])}</td><td align=right>{_percent(row['recalled'])}</td>"
                if row
                else "<td></td><td></td><td></td>"
            )
        end = (rwkv.get(start) or other[start])["to"]
        rows += f"<tr><td>{start:.2f}–{end:.2f}</td>{cells}</tr>"
    return (
        "<table cellpadding=4><tr><th></th><th colspan=3>RWKV</th><th colspan=3>FSRS</th></tr>"
        "<tr><th align=left>Predicted recall</th><th>Reviews</th><th>Predicted</th><th>Recalled</th><th>Reviews</th><th>Predicted</th><th>Recalled</th></tr>"
        f"{rows}</table>"
    )


def _scores_table(side: dict[str, Any], other: str) -> str:
    def row(label: str, a: str, b: str) -> str:
        return f"<tr><td>{label}</td><td align=right>{a}</td><td align=right>{b}</td></tr>"

    def area(value: float | None) -> str:
        return "–" if value is None else f"{value:.4f}"

    rwkv, theirs = side["rwkv"], side["fsrs"]
    return (
        f"<table cellpadding=4><tr><th></th><th>RWKV</th><th>{other}</th></tr>"
        + row("Log loss", f"{rwkv['log_loss']:.4f}", f"{theirs['log_loss']:.4f}")
        + row("RMSE (bins)", f"{rwkv['rmse_bins'] * 100:.2f}%", f"{theirs['rmse_bins'] * 100:.2f}%")
        + row("AUC", area(rwkv["auc"]), area(theirs["auc"]))
        + row("UM+", f"{side['um_plus']['rwkv']:.4f}", f"{side['um_plus']['fsrs']:.4f}")
        + row("Predicted on average", _percent(rwkv["predicted"]), _percent(theirs["predicted"]))
        + row("Recalled", _percent(rwkv["recalled"]), _percent(theirs["recalled"]))
        + "</table>"
    )


def fsrs_html(comparison: dict[str, Any]) -> str:
    if "error" in comparison:
        return f"<h3>Next to FSRS</h3><p>The comparison with FSRS could not be made: {html.escape(str(comparison['error']))}</p>"
    current, held = comparison["current"], comparison["held_out"]
    out = (
        "<h3>Next to FSRS</h3>"
        f"<p>Both are scored on the same <b>{current['reviews']:,}</b> reviews: a card's first answer of a day, its very first answer left out. "
        f"FSRS counts in whole days and has no prediction for the other {comparison['same_day_or_first']:,} "
        "(a first answer, or one on the same day as the one before: learning steps, a second try)"
        + (
            f", nor for {comparison['no_fsrs_history']:,} reviews of cards whose log does not begin with a first learning answer or begins before the preset's “ignore cards reviewed before” date"
            if comparison["no_fsrs_history"]
            else ""
        )
        + ". Log loss, RMSE and UM+: lower is better. AUC: higher is better.</p>"
    )
    if held:
        out += (
            f"<p><b>FSRS held out</b>, {held['reviews']:,} reviews. The like-for-like comparison: each preset's reviews are put in time order and cut into "
            f"{comparison['parts']} parts, and a part is predicted with parameters that Anki's optimiser fitted on the parts before it, "
            "as RWKV predicts every answer from the answers before it. The first part has no such prediction and is not counted here.</p>"
            + _scores_table(held, "FSRS, held out")
        )
    else:
        out += "<p><b>FSRS held out</b>: there are too few reviews to fit FSRS on one part of the history and predict another.</p>"
    fitted, total = comparison["fitted_on_these"], current["reviews"]
    if fitted:
        share = "all of them" if fitted == total else f"{fitted:,} of them"
        meaning = (
            f"Not like for like: these parameters were fitted on the reviews scored here ({share}), "
            "so FSRS is graded on answers it has already seen, while RWKV predicts each answer before it is given and was not trained on your reviews."
        )
    else:
        meaning = "No preset has parameters of its own, so these are Anki's default parameters, fitted on nobody's reviews here."
    out += f"<p><b>FSRS with the parameters in the deck options</b>, {total:,} reviews. {meaning}</p>" + _scores_table(current, "FSRS, current parameters")
    presets = "".join(
        f"<tr><td>{html.escape(str(preset['name']))}</td><td>{'optimised' if preset['optimised'] else 'Anki’s defaults'}</td><td align=right>{preset['reviews']:,}</td>"
        f"<td align=right>{preset['held_out']:,}</td><td>{html.escape(str(preset['problem']))}</td></tr>"
        for preset in comparison["presets"]
    )
    out += (
        "<p>By preset:</p><table cellpadding=4><tr><th align=left>Preset</th><th align=left>Current parameters</th><th>Reviews</th><th>Held out</th><th></th></tr>"
        f"{presets}</table>"
    )
    out += f"<p><small>FSRS took {comparison['seconds']:.1f} s.</small></p>"
    return out


def fsrs_curves_html(comparison: dict[str, Any]) -> str:
    """The calibration curves of both, step by step, and what the scores mean."""
    if "error" in comparison:
        return ""
    held, current = comparison["held_out"], comparison["current"]
    out = ""
    if held:
        out += f"<p><b>RWKV and FSRS held out</b>, the same {held['reviews']:,} reviews:</p>" + _two_curves_table(held)
    out += f"<p><b>RWKV and FSRS with the parameters in the deck options</b>, the same {current['reviews']:,} reviews:</p>" + _two_curves_table(current)
    return out + (
        "<p>UM+ (from the Search Stats Extended add-on): the reviews are grouped by how far apart the two predictions are, "
        "and each model's average error is taken within every group; the score is the root mean square of those, weighted by reviews. "
        "RMSE (bins) is the same kind of average over the steps of predicted recall in these tables; it is not the RMSE that Anki's deck options show, "
        "and Anki's own log loss weights recent reviews more.</p>"
    )


def as_html(result: dict[str, Any], model: str) -> str:
    area = f", AUC {result['auc']:.4f}" if result.get("auc") is not None else ""
    comparison = result.get("fsrs")
    return (
        f"<p><b>{result['reviews']:,}</b> reviews, model {html.escape(str(model))}. Predicted on average {result['predicted'] * 100:.1f}%, "
        f"recalled {result['recalled'] * 100:.1f}%. Log loss {result['log_loss']:.4f}, RMSE (bins) {result['rmse_bins'] * 100:.2f}%{area}.</p>"
        "<p>A replay: what this model predicts for each past review from the reviews before it, "
        "not what was predicted on the day.</p>"
        + (fsrs_html(comparison) if comparison else "")
        + "<h3>Calibration, step by step of predicted recall</h3>"
        + f"<p><b>RWKV</b>, all {result['reviews']:,} reviews:</p>"
        + _curve_table(result)
        + (fsrs_curves_html(comparison) if comparison else "")
    )
