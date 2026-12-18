"""RWKV state health evaluator and status monitor (`qt/aqt/rwkv_status.py`).

Pure helpers (`required_files`, `state_files`, `state_status`) have no Qt
dependency so they can be unit-tested headlessly. `RwkvStatusMonitor` runs on
the Qt thread, coalesces background notifications, and re-checks state files
once a second while RWKV is enabled.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable

# Exact strings from upstream `ftl/core/statistics.ftl` (build 126/127)
MSG_DISABLED = "RWKV is disabled in all presets."
MSG_LOADING = "Preparing RWKV state\u2026"
MSG_FAILED = "RWKV state could not be built."
MSG_DECLINED = "The state build was postponed."
MSG_WRITE_FAILED = "The context is loaded, but the state could not be saved."
MSG_MISSING = "State files are missing or unreadable."
MSG_COLD = "The RWKV context is not loaded."
MSG_READY = "Context loaded"

STATE_FILE = "model.state"
META_FILE = "model.json"


def required_files(_folder: Path | str | None = None) -> list[str]:
    """Files that must exist and be non-empty for a healthy saved state."""
    return [STATE_FILE, META_FILE]


def state_files(folder: Path | str, cache_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Lists required state files, any extra files in `folder`, and optionally
    the retrievability cache database beside the collection."""
    base = Path(folder)
    files: list[dict[str, Any]] = []
    names = required_files(base)
    try:
        names.extend(
            sorted(p.name for p in base.iterdir() if p.name not in names and p.is_file())
        )
    except OSError:
        pass
    for name in names:
        try:
            info = (base / name).stat()
        except OSError:
            files.append({"name": name, "size": None, "modified": None})
        else:
            files.append(
                {
                    "name": name,
                    "size": info.st_size,
                    "modified": int(info.st_mtime * 1000),
                }
            )
    if cache_path:
        cp = Path(cache_path)
        if cp.name not in names:
            try:
                info = cp.stat()
            except OSError:
                pass
            else:
                files.append(
                    {
                        "name": cp.name,
                        "size": info.st_size,
                        "modified": int(info.st_mtime * 1000),
                    }
                )
    return files


def _engine_alive(session: Any) -> bool:
    if session is None or not getattr(session, "ready", False):
        return False
    eng = getattr(session, "engine", None)
    if eng is None:
        return False
    alive = getattr(eng, "alive", None)
    return bool(alive()) if callable(alive) else True


def state_status(
    folder: Path | str,
    *,
    enabled: bool,
    loading: bool,
    failed: bool,
    declined: bool,
    session: Any,
    write_error: str | None = None,
) -> tuple[str, str]:
    """Only cheap resident flags and file stat checks, never a replay or DB query."""
    if not enabled:
        return "disabled", MSG_DISABLED
    if loading:
        return "loading", MSG_LOADING
    if failed:
        return "error", MSG_FAILED
    if declined:
        return "error", MSG_DECLINED
    if write_error:
        return "error", MSG_WRITE_FAILED
    base = Path(folder)
    try:
        missing = any(not (base / name).stat().st_size for name in required_files(base))
    except OSError:
        missing = True
    if missing:
        return "error", MSG_MISSING
    if not _engine_alive(session):
        return "error", MSG_COLD
    return "ready", MSG_READY


def make_monitor(
    mw: Any,
    *,
    get_folder: Callable[[], str | None],
    is_enabled: Callable[[], bool],
    is_loading: Callable[[], bool],
    is_failed: Callable[[], bool],
    is_declined: Callable[[], bool],
    get_session: Callable[[], Any],
    get_write_error: Callable[[], str | None] = lambda: None,
) -> Any:
    """Constructs the Qt `RwkvStatusMonitor` bound to `mw`."""
    from aqt import gui_hooks
    from aqt.qt import QObject, Qt, QTimer, pyqtSignal, qconnect

    class RwkvStatusMonitor(QObject):
        """Publish one current status per profile, always on the Qt thread."""

        _check_requested = pyqtSignal(object)

        def __init__(self) -> None:
            super().__init__(mw)
            self.mw = mw
            self.folder: Path | None = None
            self.enabled = False
            self.current: tuple[str, str] | None = None
            self._pending_lock = threading.Lock()
            self._pending: object | None = None
            self._listeners: list[Callable[[str, str], None]] = []
            self._check_requested.connect(  # type: ignore[call-arg]
                self._check_on_main, Qt.ConnectionType.QueuedConnection
            )
            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.setInterval(1000)
            qconnect(self.timer.timeout, self.refresh)
            gui_hooks.profile_did_open.append(self._profile_opened)
            gui_hooks.profile_will_close.append(self._profile_closed)
            gui_hooks.operation_did_execute.append(self._changed)
            gui_hooks.sync_did_finish.append(self.refresh_config)

        def subscribe(self, fn: Callable[[str, str], None]) -> None:
            if fn not in self._listeners:
                self._listeners.append(fn)

        def request_refresh(self) -> None:
            """Coalesce scheduler notifications without carrying stale state across threads."""
            with self._pending_lock:
                col = self.mw.col
                if self.folder is None or col is None or self._pending is col:
                    return
                self._pending = col
                self._check_requested.emit(col)

        def _check_on_main(self, col: object) -> None:
            with self._pending_lock:
                if col is not self._pending:
                    return
                if col is not self.mw.col:
                    self._pending = None
                    return
            self.refresh()

        def _profile_opened(self) -> None:
            path = get_folder()
            self.folder = Path(path) if path else None
            self.refresh_config()

        def _profile_closed(self) -> None:
            self.timer.stop()
            with self._pending_lock:
                self.folder = None
                self._pending = None
            self.enabled = False
            self.current = None

        def _changed(self, changes: Any, _initiator: object | None) -> None:
            if getattr(changes, "deck_config", False) or getattr(changes, "deck", False):
                self.refresh_config()

        def refresh_config(self) -> None:
            path = get_folder()
            if path:
                self.folder = Path(path)
            if self.folder and self.mw.col:
                self.enabled = bool(is_enabled())
                self.refresh()

        def on_progress(self, _label: str, _value: int | None, _maximum: int | None) -> None:
            if self.enabled and (not self.current or self.current[0] != "loading"):
                self.request_refresh()

        def refresh(self) -> None:
            with self._pending_lock:
                self._pending = None
            if not self.folder:
                path = get_folder()
                if not path:
                    return
                self.folder = Path(path)
            if self.enabled:
                self.timer.start()
            else:
                self.timer.stop()
            if not self.mw.col:
                return
            session = get_session()
            write_err = get_write_error()
            if not write_err and session is not None:
                le = str(getattr(session, "last_error", "") or "")
                if "save" in le.lower() and "state" in le.lower():
                    write_err = le
            current = state_status(
                self.folder,
                enabled=self.enabled,
                loading=bool(is_loading()),
                failed=bool(is_failed()),
                declined=bool(is_declined()),
                session=session,
                write_error=write_err,
            )
            with self._pending_lock:
                if self._pending is not None or self.current == current:
                    return
                self.current = current
            for fn in list(self._listeners):
                try:
                    fn(*current)
                except Exception:
                    pass

    return RwkvStatusMonitor()
