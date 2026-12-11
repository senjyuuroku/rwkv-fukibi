"""The fork's questions about the model's state, and how far a build is.

The fork asks before it builds the state from the whole review history: at
the start, when RWKV is on and there is no saved state to use, and after
another model has been saved in the deck options (qt/aqt/rwkv_scheduler.py,
`_show_rwkv_state_cache_prompt`, `rwkv_profile_models_did_change`). Texts,
buttons, the button chosen by Enter and the window title are the fork's.

While it builds, the fork shows a progress window that holds Anki until it
is done. Here the build runs beside Anki (docs/TECHNICAL.md), so the window
with the fork's title and progress line does not block anything, and closing
it does not stop the build.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from aqt import mw
from aqt.qt import QDialog, QLabel, QMessageBox, QProgressBar, Qt, QTimer, QVBoxLayout
from aqt.utils import ask_user_dialog

TITLE = "RWKV State Cache"
BUTTONS = ["Build State Only", "Build State + Calibration Data"]
START = (
    "RWKV review is enabled, but the local RWKV state cache is not ready.\n\n"
    "Build the state cache only to start reviewing sooner. Build with "
    "calibration data if you also want historical RWKV predictions prepared "
    "for calibration/stat features."
)
MODEL_CHANGED = (
    "The RWKV model has changed. Build its state from review history now?\n\n"
    "If you cancel, RWKV state will be unavailable until "
    "you build it, for example with Build Cache in Deck Options."
)
# what the fork's progress window and its tooltips say
LOADING = "Loading RWKV state cache..."
BUILDING = "Building RWKV state cache..."
RECOVERING = "Recovering RWKV state..."
REPLAYING = "Building RWKV state cache"
READY = "RWKV state cache ready."
RECOVERED = "RWKV review state recovered."
NOT_BUILT = "RWKV state cache could not be built."
NOT_RECOVERED = "RWKV state recovery failed."

BUILD_ONLY, BUILD_AND_CALIBRATE, CANCEL = 0, 1, 2


def _ask(text: str, default_button: int, callback: Callable[[int], None]) -> Any:
    """One of the two questions. `callback` is told once: the button's
    number, or CANCEL when the window is closed in any other way."""
    told = False

    def once(choice: int) -> None:
        nonlocal told
        if not told:
            told = True
            callback(choice if choice in (BUILD_ONLY, BUILD_AND_CALIBRATE) else CANCEL)

    dialog = ask_user_dialog(
        text,
        callback=once,
        buttons=[*BUTTONS, QMessageBox.StandardButton.Cancel],
        default_button=default_button,
        parent=mw.app.activeModalWidget() or mw,
        title=TITLE,
    )
    dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
    # (a button's own signal can come after `finished`: the fallback waits a turn)
    dialog.finished.connect(lambda _result: QTimer.singleShot(0, lambda: once(CANCEL)))
    return dialog


def ask_at_start(callback: Callable[[int], None]) -> Any:
    """RWKV is on and there is no saved state. Enter chooses the second button, as in the fork."""
    return _ask(START, BUILD_AND_CALIBRATE, callback)


def ask_after_model_change(callback: Callable[[int], None]) -> Any:
    """Another model was saved. Enter chooses the first button, as in the fork."""
    return _ask(MODEL_CHANGED, BUILD_ONLY, callback)


def _time(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def progress_line(done: int, total: int, elapsed: float) -> str:
    """The fork's progress line for a replay (`_rwkv_replay_progress_label`)."""
    total = max(total, 0)
    done = min(max(done, 0), total)
    parts = [f"{REPLAYING}: {done:,}/{total:,} reviews", f"elapsed: {_time(elapsed)}"]
    if done > 0:
        parts.append(f"remaining: {_time(0 if done >= total else elapsed * (total - done) / done)}")
    return " | ".join(parts)


class BuildProgress(QDialog):
    """How far a build is. Not modal: Anki stays in use beside it."""

    def __init__(self, label: str) -> None:
        super().__init__(mw)
        self.setWindowTitle(TITLE)
        self.setWindowModality(Qt.WindowModality.NonModal)
        # (it must not take the keyboard from a review that is going on)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        self.label = QLabel(label)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 0)  # how far is not known yet
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        self.started = time.monotonic()
        self.show()

    def told(self, done: int, total: int) -> None:
        self.label.setText(progress_line(done, total, time.monotonic() - self.started))
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(min(done, total))
