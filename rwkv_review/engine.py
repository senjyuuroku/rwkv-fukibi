"""The RWKV engine as a process beside Anki.

The engine is the fork's own recall code, built as a command-line program
(`rwkv-sim`, in `engine/` of this repository): it reads JSON lines on its
standard input, keeps the model state, and answers queries on its standard
output.
"""

from __future__ import annotations

import json
import os
import platform
import queue
import shutil
import struct
import subprocess
import sys
import threading
from array import array
from typing import Any, Callable, Iterable, Mapping, NamedTuple, Sequence

from .history import KINDS, Review

HERE = os.path.dirname(os.path.abspath(__file__))


def binary_path() -> str | None:
    """The engine built for this machine, if the add-on carries one."""
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine, machine)
    # for the tests: the Intel engine on an Apple Silicon Mac, where Rosetta runs it
    arch = os.environ.get("RWKV_ENGINE_ARCH") or arch
    system = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)
    if system == "ios" and not os.environ.get("RWKV_ENGINE_ARCH"):
        arch = "aarch64"
    name = f"rwkv-sim-{system}-{arch}" + (".exe" if system == "windows" else "")
    path = os.path.join(HERE, "bin", name)
    return path if os.path.exists(path) else None


class EngineError(Exception):
    pass


def _outside_the_addon(path: str, run_dir: str) -> str:
    """A copy of `path` in `run_dir`, made if it is not there yet.

    Windows does not let a running program's file be replaced or deleted, so
    an engine started from the add-on's folder would keep Anki from updating
    or removing the add-on. The copy is what runs there."""
    stat = os.stat(path)
    base, extension = os.path.splitext(os.path.basename(path))
    target_dir = os.path.join(run_dir, "engine")
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, f"{base}-{stat.st_size}-{int(stat.st_mtime)}{extension}")
    if not os.path.exists(target) or os.path.getsize(target) != stat.st_size:
        for name in os.listdir(target_dir):  # copies of older versions
            if name.startswith(base + "-") and name.endswith(extension):
                try:
                    os.remove(os.path.join(target_dir, name))
                except OSError:
                    pass  # still running somewhere
        partial = f"{target}.{os.getpid()}.{threading.get_ident()}.partial"
        try:
            shutil.copyfile(path, partial)
            try:
                os.replace(partial, target)
            except (PermissionError, FileExistsError):
                if not (os.path.exists(target) and os.path.getsize(target) == stat.st_size):
                    raise
        finally:
            try:
                os.remove(partial)
            except OSError:
                pass
    return target


def _command(model: str, precision: str, day0: int, run_dir: str | None = None, instant_model: str | None = None) -> list[str]:
    """How the engine is started. `instant_model`: a second model beside the
    first, for recall and button probabilities (the fork's pair: `model`
    keeps the curve, intervals, S90 and answer times). A model's answer-time
    head is used when the add-on carries it (`models/<model>.time_head.f32.bin`)."""
    binary = binary_path()
    if binary is None:
        raise EngineError(f"no engine for {sys.platform} {platform.machine()} in this add-on")

    def weights_of(name: str, suffix: str = ".bin", needed: bool = True) -> str | None:
        path = os.path.join(HERE, "models", name + suffix)
        if not os.path.exists(path):
            if needed:
                raise EngineError(f"no weights for model {name} in this add-on")
            return None
        return _outside_the_addon(path, run_dir) if os.name == "nt" and run_dir else path

    weights = weights_of(model)
    assert weights is not None
    if os.name == "nt" and run_dir:
        binary = _outside_the_addon(binary, run_dir)
    elif os.name != "nt" and not os.access(binary, os.X_OK):
        os.chmod(binary, 0o755)  # a zip may have dropped the permission
    command = [binary, "run", "--model", weights, "--kind", model, "--precision", precision, "--day0", str(day0)]
    second = weights_of(instant_model) if instant_model else None
    if instant_model and second:
        command += ["--instant-model", second, "--instant-kind", instant_model]
        instant_head = weights_of(instant_model, ".time_head.f32.bin", needed=False)
        if instant_head:
            command += ["--instant-time-head", instant_head]
    head = weights_of(model, ".time_head.f32.bin", needed=False)
    if head:
        command += ["--time-head", head]
    return command


def _review(r: Review, presets: dict[int, int]) -> dict[str, Any]:
    """A review as the requests that carry reviews take it (`_line` is the same as a line of its own)."""
    return {"id": r.id, "card": r.card, "note": r.note, "deck": r.deck, "preset": presets.get(r.deck, 1), "t": r.id, "rating": r.rating, "ms": r.ms, "kind": KINDS[r.kind]}


def _line(r: Review, presets: dict[int, int]) -> str:
    return (
        '{"op":"review","id":%d,"card":%d,"note":%d,"deck":%d,"preset":%d,"t":%d,"rating":%d,"ms":%d,"kind":"%s"}\n'
        % (r.id, r.card, r.note, r.deck, presets.get(r.deck, 1), r.id, r.rating, r.ms, KINDS[r.kind])
    )


def predictions_before_each_review(
    reviews: list[Review],
    presets: dict[int, int],
    model: str,
    precision: str,
    day0: int,
    work_dir: str,
    progress: Callable[[int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[int, float]:
    """What the model predicted for every review before its answer, from the
    reviews before it: a replay of the whole history in an engine of its own.

    `progress` is told how many reviews have been handed over; when
    `cancelled` says so the engine is stopped and InterruptedError raised."""
    path = os.path.join(work_dir, "predictions.csv")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # type: ignore[attr-defined]
    proc = subprocess.Popen(
        _command(model, precision, day0, work_dir) + ["--predictions", path],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    assert proc.stdin is not None

    def stop_if_cancelled() -> None:
        if cancelled is not None and cancelled():
            proc.kill()
            proc.wait()
            try:
                os.remove(path)  # what it had written so far
            except OSError:
                pass
            raise InterruptedError("stopped")

    try:
        # In small parts: a part is taken as fast as the engine works through it,
        # and between two parts the replay can be stopped.
        for index in range(0, len(reviews), 2_000):
            stop_if_cancelled()
            if progress is not None and index % 20_000 == 0:
                progress(index)
            try:
                proc.stdin.write("".join(_line(r, presets) for r in reviews[index : index + 2_000]).encode("utf8"))
            except OSError as err:
                raise EngineError("the engine stopped while replaying the history") from err
        try:
            proc.stdin.close()
        except OSError as err:
            raise EngineError("the engine stopped while replaying the history") from err
        while True:  # it finishes what it was given and writes its predictions
            try:
                code = proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                stop_if_cancelled()
        if code != 0:
            raise EngineError("the engine failed while replaying the history")
        out: dict[int, float] = {}
        with open(path) as file:
            next(file, None)
            for row in file:
                review_id, _card, recall = row.split(",")
                out[int(review_id)] = float(recall)
        return out
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            os.remove(path)
        except OSError:
            pass


class Prediction(NamedTuple):
    """What the model says about a card at a time (the fork's `ReviewPredictionOutput`)."""

    p_recall: float | None  # recall now; of a pair, the second model's
    curve_recall: float | None  # recall now by the forgetting curve; None without a curve
    buttons: tuple[float, float, float, float]  # the chance of Again, Hard, Good, Easy
    interval: int | None  # whole days from the last answer to the target (the third of `targets`)
    s90: float | None  # days from the last answer to 90% recall
    intervals: tuple[float | None, ...]  # days to its target after each answer given now
    s90s: tuple[float | None, ...]  # days to 90% recall after each answer given now


class Current(NamedTuple):
    """A card's curve now: the fields of `Prediction` the question alone gives."""

    curve_recall: float | None
    interval: int | None
    s90: float | None


# An engine that announces it in `hello` answers a `predict` asked for some
# of its values; curve recall, interval and S90 alone it works out from the
# question alone (engine/README.md, `predict`).
PREDICT_FIELDS = "predict_fields"


class AnswerTimes(NamedTuple):
    """How long an answer will take (the fork's `AnswerTimePrediction`)."""

    seconds: tuple[float, float, float, float]  # the median for each answer
    fast: tuple[float, float, float, float]  # the chance of under 3.9 s for each answer
    expected: float  # the median over the answers, weighted by `buttons`
    buttons: tuple[float, float, float, float]


class Answered(NamedTuple):
    ids: list[int]  # the reviews added
    p_recall: list[float | None] | None  # what was recorded for each, if asked for
    frames: int  # how many answers the engine can take back now


class MemorisedHistory(NamedTuple):
    """Every card's recall on every day (the fork's `RwkvMemorisedHistoryResult`)."""

    first_day: int
    last_day: int
    completed_through_day: int | None  # the last day all cards have a value for
    complete: bool
    # card -> (note, the day of its first value, a value a day: recall * 65535, rounded)
    cards: dict[int, tuple[int, int, array]]


def memorised_history(
    reviews: list[Review],
    presets: dict[int, int],
    model: str,
    precision: str,
    day0: int,
    work_dir: str,
    last_day: int,
    skip_through: int | None = None,
    progress: Callable[[int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    told: Callable[[dict[str, Any]], None] | None = None,
) -> MemorisedHistory:
    """The recall of every card at each day from its first review to
    `last_day`, by replaying the history a day at a time in an engine of its
    own (the fork's Memorised history).

    `skip_through`: days up to this one are replayed without values, for a
    run that continues an earlier one. `progress` is told how many reviews
    have been handed over. When `cancelled` says so, what is complete so far
    is returned (`complete` is false). `told` is given the engine's progress
    lines while it asks about the days (`current` of `total` days)."""
    path = os.path.join(work_dir, "memorised.bin")
    engine = Engine(model, precision, day0, run_dir=work_dir)
    try:
        request: dict[str, Any] = {"op": "memorised_begin", "path": path}
        if skip_through is not None:
            request["skip_through"] = skip_through
        engine._ask(request)
        stopped = False
        for index in range(0, len(reviews), 2_000):
            if cancelled is not None and cancelled():
                stopped = True
                engine.cancel()
                break
            if progress is not None and index % 20_000 == 0:
                progress(index)
            engine.add(reviews[index : index + 2_000], presets)
        if cancelled is not None and not stopped:
            watching = threading.Event()

            def watch() -> None:
                while not watching.wait(0.2):
                    if cancelled():
                        try:
                            engine.cancel()
                        except EngineError:
                            pass
                        return

            threading.Thread(target=watch, daemon=True).start()
        try:
            reply = engine._ask({"op": "memorised_end", "last_day": last_day, "stop": stopped}, timeout=7200, progress=told)
        finally:
            if cancelled is not None and not stopped:
                watching.set()
        with open(path, "rb") as file:
            data = file.read()
        os.remove(path)
    finally:
        engine.close(0)
    if data[:8] != b"RWKVMEM1":
        raise EngineError("the engine wrote no memorised history")
    first_day, last, _completed, count = struct.unpack_from("<qqqQ", data, 8)
    at = 40
    cards: dict[int, tuple[int, int, array]] = {}
    for _ in range(count):
        card, note, start, length = struct.unpack_from("<qqqQ", data, at)
        at += 32
        values = array("H")
        values.frombytes(data[at : at + 2 * length])
        if sys.byteorder == "big":
            values.byteswap()
        at += 2 * length
        cards[card] = (note, start, values)
    return MemorisedHistory(first_day, last, reply["completed_through_day"], reply["complete"], cards)


class Engine:
    def __init__(self, model: str, precision: str, day0: int, log_path: str | None = None, run_dir: str | None = None, instant_model: str | None = None):
        command = _command(model, precision, day0, run_dir, instant_model)
        self._log = open(log_path, "ab") if log_path else subprocess.DEVNULL
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # type: ignore[attr-defined]
        try:
            self._proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._log,
                creationflags=flags,
            )
        except Exception:
            if self._log is not subprocess.DEVNULL:
                self._log.close()  # type: ignore[union-attr]
            raise
        # One request at a time; replies are read by a thread of their own so
        # that the engine can never block on a full pipe.
        self._lock = threading.RLock()
        self._out = threading.Lock()  # one writer to the engine's input at a time
        self._needs_marker = False  # True after fire-and-forget writes (`add`, `answer_later`)
        self._replies: queue.Queue[dict[str, Any] | None] = queue.Queue()
        # `answer_later`: the reviews' ids -> what is told the reply
        self._later: dict[tuple[int, ...], Callable[[dict[str, Any]], None]] = {}
        self.errors: list[str] = []
        self._capabilities: frozenset[str] | None = None  # from `hello`, asked once
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            try:
                reply = json.loads(line)
            except ValueError:
                self.errors.append(line.decode("utf8", "replace"))
                continue
            if self._later and reply.get("op") == "answer":
                # (an `answer_later` reply goes to its caller, not to a request that waits)
                told = self._later.pop(tuple(reply.get("ids") or ()), None)
                if told is not None:
                    try:
                        told(reply)
                    except Exception as err:
                        self.errors.append(f"answer_later: {err}")
                    continue
            self._replies.put(reply)
        self._replies.put(None)

    def _send(self, lines: Iterable[str], mark: bool = False) -> None:
        assert self._proc.stdin is not None
        try:
            data = "".join(lines).encode("utf8")
            with self._out:
                if mark:
                    self._needs_marker = True
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
        except (OSError, ValueError) as err:  # a broken pipe, or a pipe closed by close()
            raise EngineError("the engine stopped") from err

    def _ask(self, request: dict[str, Any], timeout: float = 600.0, progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        """Sends one request and returns its reply.

        After fire-and-forget writes (`add`, `answer_later`), a `stats` marker
        is appended so any error lines from those writes are drained cleanly.
        Otherwise a single-reply request waits directly for its own reply or
        error line, avoiding an extra round trip and `/proc/self/statm` read.
        """
        assert self._proc.stdin is not None
        with self._lock:
            before = len(self.errors)
            payload = json.dumps(request, separators=(",", ":")) + "\n"
            try:
                with self._out:
                    needs_drain = self._needs_marker
                    use_marker = needs_drain and request["op"] != "stats"
                    self._needs_marker = False
                    data = (payload + '{"op":"stats"}\n' if use_marker else payload).encode("utf8")
                    self._proc.stdin.write(data)
                    self._proc.stdin.flush()
            except (OSError, ValueError) as err:
                raise EngineError("the engine stopped") from err
            found: dict[str, Any] | None = None
            while True:
                try:
                    reply = self._replies.get(timeout=timeout)
                except queue.Empty as err:
                    # Kill the timed-out engine so a late reply cannot desync future calls.
                    self.close(0)
                    raise EngineError("the engine did not answer") from err
                if reply is None:
                    raise EngineError("the engine stopped")
                if "error" in reply:
                    self.errors.append(reply["error"])
                    if not needs_drain:
                        raise EngineError(reply["error"])
                elif reply.get("op") == request["op"] and found is None:
                    found = reply
                    if not use_marker:
                        if needs_drain and len(self.errors) > before:
                            raise EngineError("; ".join(self.errors[before:]))
                        return found
                elif reply.get("op") == "stats":
                    if found is None:
                        raise EngineError("; ".join(self.errors[before:]) or "no reply")
                    return found
                elif reply.get("op") == "progress" and progress is not None:
                    progress(reply)

    def ask_together(self, requests: Sequence[dict[str, Any]], timeout: float = 60.0) -> list[dict[str, Any] | EngineError]:
        """Sends several requests at once and returns, for each, its reply
        or the EngineError the engine gave for it: one write and one wait for
        all of them (Card Info asks three questions about a card). The engine
        answers each request with one line, in the order of the requests."""
        assert self._proc.stdin is not None
        with self._lock:
            # Drain any pending fire-and-forget writes before pipelining so an
            # earlier error line cannot shift replies off by one.
            with self._out:
                needs_fence = self._needs_marker
            if needs_fence:
                self._ask({"op": "stats"}, timeout=timeout)
            lines = [json.dumps(request, separators=(",", ":")) + "\n" for request in requests]
            lines.append('{"op":"stats"}\n')
            try:
                data = "".join(lines).encode("utf8")
                with self._out:
                    self._needs_marker = False
                    self._proc.stdin.write(data)
                    self._proc.stdin.flush()
            except (OSError, ValueError) as err:
                raise EngineError("the engine stopped") from err
            out: list[dict[str, Any] | EngineError] = []
            while True:
                try:
                    reply = self._replies.get(timeout=timeout)
                except queue.Empty as err:
                    self.close(0)
                    raise EngineError("the engine did not answer") from err
                if reply is None:
                    raise EngineError("the engine stopped")
                if reply.get("op") == "progress":
                    continue
                if len(out) < len(requests):
                    if "error" in reply:
                        self.errors.append(reply["error"])
                        out.append(EngineError(reply["error"]))
                    else:
                        out.append(reply)
                elif reply.get("op") == "stats":
                    return out
                elif "error" in reply:
                    self.errors.append(reply["error"])

    def add(self, reviews: Iterable[Review], presets: dict[int, int]) -> int:
        """Adds answers to the model state. Reviews must be in time order.

        Does not wait for a request that is being answered: the engine reads
        its input line by line and takes the reviews in after it (an answer
        in the reviewer is not held up by a query in the background). A
        request made after this call finds them in the state."""
        count = 0
        chunk: list[str] = []
        for r in reviews:
            chunk.append(_line(r, presets))
            count += 1
            if len(chunk) >= 20_000:
                self._send(chunk, mark=True)
                chunk = []
        if chunk:
            self._send(chunk, mark=True)
        return count

    def query(self, cards: list[int], now_ms: int, timeout: float = 60.0) -> dict[int, float]:
        """The recall predicted now for cards that have a review."""
        if not cards:
            return {}
        reply = self._ask({"op": "query", "cards": cards, "t": now_ms}, timeout)
        return {cid: p for cid, p in zip(reply["cards"], reply["p_recall"]) if p is not None}

    def stats(self, timeout: float = 600.0) -> dict[str, Any]:
        return self._ask({"op": "stats"}, timeout)

    def save(self, path: str) -> None:
        self._ask({"op": "save", "path": path})

    def load(self, path: str) -> None:
        self._ask({"op": "load", "path": path})

    def reset(self) -> None:
        self._ask({"op": "reset"})

    # --- the second protocol (engine/README.md) ---------------------------------
    #
    # Cards are given as ids, or as dictionaries with "card" and what replaces
    # the engine's own inputs for it: "note", "deck", "preset", "state",
    # "created", "day", "elapsed_days", "elapsed_seconds", "target",
    # "targets", "enforce_grade_order". A card without a review needs "note"
    # and "deck". Recall and intervals are the model's single-precision
    # numbers, widened.

    def hello(self, timeout: float = 60.0) -> dict[str, Any] | None:
        """What the engine is: "protocol", "operations", "model", and whether
        it has a curve ("curve"), a second model ("paired") and an answer-time
        head ("answer_times"). None from an engine of the first protocol."""
        try:
            return self._ask({"op": "hello"}, timeout)
        except EngineError:
            if not self.alive():
                raise
            return None

    def predict(
        self,
        cards: Sequence[int | Mapping[str, Any]],
        now_ms: int,
        target: float | None = None,
        targets: Sequence[float | None] | None = None,
        enforce_grade_order: bool = True,
        timeout: float = 600.0,
    ) -> dict[int, Prediction]:
        """All the model says about cards now (the fork's `predict_many`).

        `target`: the desired retention the intervals are for; `targets`:
        one for each answer (Again, Hard, Good, Easy). Cards the engine
        cannot place are left out."""
        if not cards:
            return {}
        request: dict[str, Any] = {"op": "predict", "cards": list(cards), "t": now_ms, "enforce_grade_order": enforce_grade_order}
        if targets is not None:
            request["targets"] = list(targets)
        elif target is not None:
            request["target"] = target
        reply = self._ask(request, timeout)
        out: dict[int, Prediction] = {}
        for index, card in enumerate(reply["cards"]):
            if reply["buttons"][index] is not None:
                out[card] = Prediction(
                    reply["p_recall"][index],
                    reply["curve_recall"][index],
                    tuple(reply["buttons"][index]),
                    reply["interval"][index],
                    reply["s90"][index],
                    tuple(reply["intervals"][index]),
                    tuple(reply["s90s"][index]),
                )
        return out

    def capabilities(self) -> frozenset[str]:
        """What the engine announces in `hello` beyond its requests (none
        from an engine built before `capabilities`, or of the first
        protocol). Asked once."""
        known = self._capabilities
        if known is None:
            hello = self.hello()
            known = frozenset((hello or {}).get("capabilities") or ())
            self._capabilities = known
        return known

    def current(
        self,
        cards: Sequence[int | Mapping[str, Any]],
        now_ms: int,
        target: float | None = None,
        enforce_grade_order: bool = True,
        timeout: float = 600.0,
    ) -> dict[int, Current]:
        """Curve recall, interval and S90 now: the numbers `predict` gives
        for them. An engine with `predict_fields` works them out from the
        question alone; another is asked the full `predict`. Cards the
        engine cannot place are left out."""
        if not cards:
            return {}
        if PREDICT_FIELDS not in self.capabilities():
            return {card: Current(p.curve_recall, p.interval, p.s90) for card, p in self.predict(cards, now_ms, target=target, enforce_grade_order=enforce_grade_order, timeout=timeout).items()}
        request: dict[str, Any] = {"op": "predict", "cards": list(cards), "t": now_ms, "enforce_grade_order": enforce_grade_order, "fields": list(Current._fields)}
        if target is not None:
            request["target"] = target
        reply = self._ask(request, timeout)
        curve, interval, s90 = reply["curve_recall"], reply["interval"], reply["s90"]
        return {card: Current(curve[index], interval[index], s90[index]) for index, card in enumerate(reply["cards"]) if reply["placed"][index]}

    def recall_after_answers(self, cards: Sequence[int | Mapping[str, Any]], now_ms: int, offsets: Sequence[int] = (0, 600), timeout: float = 600.0) -> dict[int, list[list[float | None]]]:
        """A card's recall after each answer given now, `offsets` seconds
        later: for each card four rows (Again, Hard, Good, Easy) with a value
        for each offset. The state is not changed."""
        if not cards:
            return {}
        reply = self._ask({"op": "after", "cards": list(cards), "t": now_ms, "offsets": list(offsets)}, timeout)
        return {card: rows for card, rows in zip(reply["cards"], reply["p_recall"]) if rows is not None}

    def answer_times(self, cards: Sequence[int | Mapping[str, Any]], now_ms: int, timeout: float = 600.0) -> dict[int, AnswerTimes]:
        """How long the answer to a card will take (the fork's
        `predict_answer_times`; a model with an answer-time head only). No
        entry for a card last answered today, as in the fork."""
        if not cards:
            return {}
        reply = self._ask({"op": "answer_times", "cards": list(cards), "t": now_ms}, timeout)
        out: dict[int, AnswerTimes] = {}
        for index, card in enumerate(reply["cards"]):
            if reply["seconds"][index] is not None:
                out[card] = AnswerTimes(tuple(reply["seconds"][index]), tuple(reply["fast"][index]), reply["expected"][index], tuple(reply["buttons"][index]))
        return out

    def answer_time_features(self, cards: Sequence[int], timeout: float = 600.0) -> dict[int, list[float]]:
        """The 26 numbers the answer-time head reads of the history, for each
        card (the fork's `rwkv_answer_time_history_features`)."""
        reply = self._ask({"op": "answer_time_features", "cards": list(cards)}, timeout)
        return dict(zip(reply["cards"], reply["features"]))

    def set_answer_history(self, history: Iterable[tuple[int, int, int]], timeout: float = 600.0) -> None:
        """Card, rating and milliseconds of every review the engine has, in
        order: for a state read from a file that did not hold them
        (`stats()["times_complete"]` is false then)."""
        self._ask({"op": "answer_history", "history": [list(row) for row in history]}, timeout)

    def answer(
        self,
        reviews: Iterable[Review],
        presets: dict[int, int],
        undo: bool = True,
        record: str = "none",
        queries: Sequence[Mapping[str, int | None]] | None = None,
        timeout: float = 600.0,
    ) -> Answered:
        """Adds answers and waits until they are in the state.

        With `undo` each can be taken back with `undo()`. `record`: "before"
        (what the model predicted for each review before its answer, as a
        replay of the history records it), "after" (right after it), or
        "query_before" / "query_after" with `queries`: for each review the
        "day", "elapsed_days" and "elapsed_seconds" of a question about its
        card, asked before or after the answer."""
        rows = [_review(r, presets) for r in reviews]
        if queries is not None:
            for row, query in zip(rows, queries):
                row["query"] = dict(query)
        reply = self._ask({"op": "answer", "reviews": rows, "undo": undo, "record": record}, timeout)
        return Answered(reply["ids"], reply.get("p_recall"), reply["frames"])

    def answer_later(self, reviews: Sequence[Review], presets: dict[int, int], told: Callable[[Answered], None], record: str = "before") -> None:
        """`answer` without waiting for it: the reviews are added as `add`
        adds them (up to 8 one by one, kept for `undo`), and `told` is given
        the reply on the thread that reads the engine's replies. Requests
        made after this call find the reviews in the state. The reply is
        known by its review ids, which must not be given again meanwhile."""
        rows = [_review(r, presets) for r in reviews]
        key = tuple(int(r.id) for r in reviews)
        self._later[key] = lambda reply: told(Answered(reply["ids"], reply.get("p_recall"), reply["frames"]))
        try:
            self._send([json.dumps({"op": "answer", "reviews": rows, "undo": True, "record": record}, separators=(",", ":")) + "\n"], mark=True)
        except EngineError:
            self._later.pop(key, None)
            raise

    def undo(self, ids: Sequence[int] | None = None, count: int | None = None, timeout: float = 60.0) -> list[int]:
        """Takes back the last answers: those with the review ids `ids`, or
        the last `count`. EngineError, and nothing changed, if they are not
        the last ones given or the engine no longer keeps them (a replay, a
        state read from a file, more answers since than it keeps)."""
        request: dict[str, Any] = {"op": "undo"}
        if ids is not None:
            request["ids"] = list(ids)
        elif count is not None:
            request["count"] = count
        return self._ask(request, timeout)["undone"]

    def checkpoint(self, path: str, full: bool | None = None, durable: bool = True, timeout: float = 600.0) -> dict[str, Any]:
        """Writes the state to `path`: all of it the first time, afterwards
        what changed since the last checkpoint there (`full`: all of it
        now). A file of another model or start of day is replaced."""
        request: dict[str, Any] = {"op": "checkpoint", "path": path, "durable": durable}
        if full is not None:
            request["full"] = full
        return self._ask(request, timeout)

    def restore(self, path: str, timeout: float = 600.0) -> dict[str, Any]:
        """Reads the state `checkpoint` wrote. EngineError if the file is not
        there, is of another model or start of day, or was not written to the
        end: the state is then to be built from the history."""
        return self._ask({"op": "restore", "path": path}, timeout)

    def cancel(self) -> None:
        """Stops the long request another thread is waiting for (a workload,
        `history_predictions`): it ends with an EngineError there."""
        self._send(['{"op":"cancel"}\n'])

    def history_predictions(self, reviews: Iterable[Review], presets: dict[int, int], progress: Callable[[dict[str, Any]], None] | None = None, timeout: float = 600.0) -> dict[int, float]:
        """What the model predicts before each of `reviews`, replayed from
        nothing beside the state held, which stays as it is (the fork's
        `forecast_history_predictions`)."""
        reply = self._ask({"op": "history_predictions", "reviews": [_review(r, presets) for r in reviews]}, timeout, progress)
        return {review_id: p for review_id, p in zip(reply["ids"], reply["p_recall"]) if p is not None}

    def _workload(self, op: str, cards: Sequence[int | Mapping[str, Any]], now_ms: int, settings: dict[str, Any], progress: Callable[[dict[str, Any]], None] | None, timeout: float) -> dict[str, Any]:
        return self._ask({"op": op, "cards": list(cards), "t": now_ms, **settings}, timeout, progress)

    def simulate_workload(self, cards: Sequence[int | Mapping[str, Any]], now_ms: int, progress: Callable[[dict[str, Any]], None] | None = None, timeout: float = 600.0, **settings: Any) -> dict[str, Any]:
        """The fork's desired-retention simulation (`simulate_workload_from_warm_up`).

        Cards carry "ivl", "factor", "reps", "lapses". Settings: min_dr,
        max_dr, step, days, review_limit, new_limit,
        new_cards_ignore_review_limit, max_interval, review_order,
        suspend_after_lapses, state_update_interval, grade_seconds,
        bucket_probabilities. The reply has "points": for each retention
        (percent) memorized, weighted memorized, cost and reviews."""
        return self._workload("simulate_workload", cards, now_ms, settings, progress, timeout)

    def compare_workloads(self, cards: Sequence[int | Mapping[str, Any]], now_ms: int, progress: Callable[[dict[str, Any]], None] | None = None, timeout: float = 600.0, **settings: Any) -> dict[str, Any]:
        """The fork's comparison of RWKV-Curve with FSRS on a simulated
        learner (`compare_workloads_from_warm_up`). Cards also carry
        "due_day", "fsrs_memory", "fsrs_parameters", "historical_retention";
        settings as `simulate_workload` without state_update_interval, and
        learner, scenario, repetitions, output_scale, background."""
        return self._workload("compare_workloads", cards, now_ms, settings, progress, timeout)

    def forecast_workload(self, cards: Sequence[int | Mapping[str, Any]], now_ms: int, progress: Callable[[dict[str, Any]], None] | None = None, timeout: float = 600.0, **settings: Any) -> dict[str, Any]:
        """The fork's forecast of the coming days (`forecast_workload_from_warm_up`).
        Cards also carry "due_day", "group", "desired_retention",
        "scheduler"; settings: days, paths, seed, groups,
        default_review_limit, default_new_limit, and those of
        `simulate_workload` that are not about retention."""
        return self._workload("forecast_workload", cards, now_ms, settings, progress, timeout)

    def forecast_instant_workload(self, cards: Sequence[int | Mapping[str, Any]], now_ms: int, progress: Callable[[dict[str, Any]], None] | None = None, timeout: float = 600.0, **settings: Any) -> dict[str, Any]:
        """The fork's forecast for RWKV-Instant (`forecast_instant_workload_from_warm_up`);
        its settings are listed in engine/README.md."""
        return self._workload("forecast_instant_workload", cards, now_ms, settings, progress, timeout)

    def alive(self) -> bool:
        return self._proc.poll() is None

    def close(self, wait: float = 5.0) -> None:
        """Stops the engine. `wait`: how long it may take to finish by
        itself (0: stop it now, whatever it is doing)."""
        try:
            if wait <= 0:
                self._proc.kill()
            with self._out:
                if self._proc.stdin:
                    self._proc.stdin.close()
            self._proc.wait(timeout=max(wait, 5.0))
        except Exception:
            self._proc.kill()
            try:
                self._proc.wait(timeout=5.0)
            except Exception:
                pass
        if self._log is not subprocess.DEVNULL:
            self._log.close()  # type: ignore[union-attr]
