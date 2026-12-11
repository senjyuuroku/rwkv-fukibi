"""The review history as the fork's RWKV model sees it, read from a stock Anki collection.

Mirrors the fork's history walk (`rwkv_historical_review_rows_filtered` and
`retain_rwkv_rows_from_latest_learning_start` in its rslib): which rows of the
review log count, where a card's history starts, and the state each answer is
given in. Needs only `col.db`, so it runs in stock Anki.
"""

from __future__ import annotations

import json
from typing import Any, NamedTuple

# The state a card is answered in: 0 for the first answer of a learning
# sequence, otherwise the review log's type + 1.
KINDS = ["new", "learning", "review", "relearning", "filtered", "manual", "rescheduled"]

# Reviews at or before a per-card reset the fork may have recorded are not history.
# Read once per history call from the few matching rows instead of running a
# correlated config subquery and json_extract on every revlog row (1.44M+ rows).
def _reset_after_map(col: Any, card_ids: set[int] | None = None) -> dict[int, int]:
    """Per-card reset timestamps from the fork's config keys and card data,
    matching the fork's `coalesce(config_after, card_data_after)` rule."""
    out: dict[int, int] = {}
    if card_ids is not None:
        if not card_ids:
            return out
        if len(card_ids) <= 1000:
            ids = ",".join(str(int(c)) for c in card_ids)
            card_rows = col.db.all(f"""select id, data from cards where id in ({ids}) and data like '%"rwkv_reset_after"%'""")
            keys = ",".join(f"'rwkvHistoryReset_{int(c)}'" for c in card_ids)
            cfg_rows = col.db.all(f"select key, cast(val as text) from config where key in ({keys})")
        else:
            # Large incremental syncs can have tens of thousands of cards; avoid SQLITE_MAX_SQL_LENGTH.
            card_rows = [
                row
                for row in col.db.all("""select id, data from cards where data like '%"rwkv_reset_after"%'""")
                if int(row[0]) in card_ids
            ]
            cfg_rows = [
                row
                for row in col.db.all("select key, cast(val as text) from config where key like 'rwkvHistoryReset_%'")
                if row[0][17:].isdigit() and int(row[0][17:]) in card_ids
            ]
    else:
        card_rows = col.db.all("""select id, data from cards where data like '%"rwkv_reset_after"%'""")
        cfg_rows = col.db.all("select key, cast(val as text) from config where key like 'rwkvHistoryReset_%'")
    for cid, data in card_rows:
        if not data:
            continue
        try:
            parsed = json.loads(data)
        except ValueError:
            continue
        val = parsed.get("rwkv_reset_after") if isinstance(parsed, dict) else None
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            out[int(cid)] = val
    for key, val in cfg_rows:
        suffix = key[17:]
        if not suffix.isdigit():
            continue
        try:
            parsed = json.loads(val)
        except (ValueError, TypeError):
            continue
        after = parsed.get("after") if isinstance(parsed, dict) else None
        if isinstance(after, int) and not isinstance(after, bool):
            out[int(suffix)] = max(after, 0)
    return out


# Every statement here starts with "select": Anki takes anything else sent
# through col.db (a "with …" too) for a change to the collection, and drops
# its undo history and study queue.
_HISTORY_SQL = """
select r.id, r.cid, c.nid, case when c.odid != 0 then c.odid else c.did end,
       r.ease, r.time, r.type
from revlog r
join cards c on c.id = r.cid
left join (
  select cid, max(id) as reset_id from revlog
  where type = 4 and ease = 0 and factor = 0 group by cid
) resets on resets.cid = r.cid
where r.ease between 1 and 4
  and r.type in (0, 1, 2, 3, 4, 5)
  and not (r.type = 3 and r.factor = 0)
  and c.type != 0
  and r.id > coalesce(resets.reset_id, 0)
  and r.id > ?
order by r.id
"""


# The same rows for a few recent reviews: per-card lookups instead of a pass
# over the whole log.
_RECENT_SQL = """
select r.id, r.cid, c.nid, case when c.odid != 0 then c.odid else c.did end,
       r.ease, r.time, r.type
from revlog r
join cards c on c.id = r.cid
where r.id > ?
  and r.ease between 1 and 4
  and r.type in (0, 1, 2, 3, 4, 5)
  and not (r.type = 3 and r.factor = 0)
  and c.type != 0
  and r.id > coalesce((select max(id) from revlog
                       where cid = r.cid and type = 4 and ease = 0 and factor = 0), 0)
order by r.id
"""


class Review(NamedTuple):
    id: int  # the review log id: the time of the answer in milliseconds
    card: int
    note: int
    deck: int
    rating: int
    ms: int
    kind: int
    log: int = 1  # the row's type in the review log (0 learning, 1 review, 2 relearning, 3 filtered, …)


# What is known of a card's latest review: (id, rating, type as fed, made up).
Previous = tuple  # (int, int, int, bool)


def fed_type(log_type: int, review_id: int, previous: Any, day0: int) -> tuple[int, bool]:
    """The type a review is given to the model as, and whether that is not
    the review log's.

    The fork gives a review card's second and later answers of a day to the
    model, and writes them to its review log, as Relearning or Filtered
    (qt/aqt/rwkv_scheduler.py, `_rwkv_review_state_for_live_context`): by the
    card's answer before, if that was on the same day. After a Review:
    Relearning if it was failed, else Filtered. After a Relearning:
    Relearning if it was Again or Hard, else Filtered. After a Learning:
    Filtered. After a Filtered that was itself such a repeat: Filtered.
    Stock Anki writes Review for all of them (an answer cannot name its
    type), so the rule is applied to the log as it is read: the model gets
    what the fork's model gets for the same answers."""
    if log_type != 1 or previous is None:
        return log_type, False
    before, rating, kind, made_up = previous
    if (before // 1000 - day0) // 86_400 != (review_id // 1000 - day0) // 86_400:
        return log_type, False
    if kind == 1:
        return (2 if rating == 1 else 3), True
    if kind == 2:
        return (2 if rating in (1, 2) else 3), True
    if kind == 0 or (kind == 3 and made_up):
        return 3, True
    return log_type, False


def deck_presets(col: Any) -> dict[int, int]:
    """The options preset of every deck (filtered decks have none)."""
    presets: dict[int, int] = {}
    for deck in col.decks.all():
        if not deck.get("dyn"):
            presets[int(deck["id"])] = int(deck.get("conf", 1))
    return presets


def day0(col: Any) -> int:
    """When day 0 of the collection starts, in seconds since the epoch."""
    timing = col._backend.sched_timing_today()
    return timing.next_day_at - (timing.days_elapsed + 1) * 86_400


LATEST_ANSWERS_SQL = "select cid, max(id) from revlog where ease between 1 and 4 group by cid"


def latest_answers(col: Any) -> dict[int, int]:
    """Each card's latest answer in the review log (a row with a rating):
    what LATEST_ANSWERS_SQL gives, without reading every row. That query
    reads each row for its rating (1.44 million on a large collection);
    here Anki's index on the card gives each card's latest row of any kind,
    and only where that one has no rating (a reschedule, a Forget) is the
    row before it looked up, through the same index, until one has."""
    out: dict[int, int] = {}
    pending = col.db.all("select cid, max(id) from revlog group by cid")
    while pending:
        rows = col.db.all(
            "select r.cid, r.id, r.ease between 1 and 4 from json_each(?) j join revlog r on r.id = j.value",
            json.dumps([row[1] for row in pending]),
        )
        before = []
        for cid, rid, answered in rows:
            if answered:
                out[cid] = rid
            else:
                before.append([cid, rid])
        if not before:
            break
        pending = [
            row
            for row in col.db.all(
                "select json_extract(j.value, '$[0]'), (select max(id) from revlog "
                "where cid = json_extract(j.value, '$[0]') and id < json_extract(j.value, '$[1]')) from json_each(?) j",
                json.dumps(before),
            )
            if row[1] is not None
        ]
    return out


def reviews(col: Any, after: int = 0, upto: int | None = None, latest: dict[int, Any] | None = None, start_of_day0: int | None = None) -> list[Review]:
    """Every review the model sees, oldest first.

    `after`: only reviews with a later id. A card's start (below) and what
    its answers of one day are fed as are then judged from those rows alone,
    so use it only for rows newer than everything already replayed, and work
    both out again from what is known of the cards (session.py does).
    `upto`: no review with a later id. `latest`: filled with what `fed_type`
    needs to know of each card's latest review.
    """
    rows = col.db.all(_RECENT_SQL if after else _HISTORY_SQL, after)
    if upto is not None:
        rows = [row for row in rows if row[0] <= upto]
    if rows:
        reset_after = _reset_after_map(col, {row[1] for row in rows} if after else None)
        if reset_after:
            rows = [row for row in rows if row[0] > reset_after.get(row[1], 0)]
    zero = day0(col) if start_of_day0 is None else start_of_day0
    # A review card's repeats within a day, as the fork feeds them.
    seen: dict[int, Any] = {} if latest is None else latest
    fed: list[int] = []
    for rid, cid, _nid, _did, ease, _time, kind in rows:
        as_fed, made_up = fed_type(kind, rid, seen.get(cid), zero)
        seen[cid] = (rid, ease, as_fed, made_up and as_fed == 3)
        fed.append(as_fed)
    # A card's history starts at its latest learning sequence: a learning
    # answer that follows an answer of another type starts it afresh.
    previous_kind: dict[int, int] = {}
    start: dict[int, int | None] = {}
    first: dict[int, int] = {}
    for rid, cid, _nid, _did, _ease, _time, kind in rows:
        if cid not in previous_kind:
            start[cid] = rid if kind == 0 else None
            first[cid] = rid
        elif kind == 0 and previous_kind[cid] != 0:
            start[cid] = rid
        previous_kind[cid] = kind
    out: list[Review] = []
    for (rid, cid, nid, did, ease, time, kind), as_fed in zip(rows, fed):
        learning_start = start[cid]
        if rid < (learning_start if learning_start is not None else first[cid]):
            continue
        out.append(Review(rid, cid, nid, did, ease, time, 0 if rid == learning_start else as_fed + 1, kind))
    return out
