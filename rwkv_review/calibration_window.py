"""The calibration window: progress while the history is replayed and FSRS is
fitted in the background, then the numbers (calibration.py) and a chart of
both calibration curves.

The work runs on a thread of its own, outside Anki's queue of collection
tasks, so answers given meanwhile are not held up behind it. It only reads.
"""

from __future__ import annotations

import shutil
import tempfile
from typing import Any

from aqt import mw
from aqt.qt import (
    QColor,
    QComboBox,
    QDialog,
    QFontMetrics,
    QLabel,
    QPainter,
    QPen,
    QPointF,
    QRectF,
    QSizePolicy,
    Qt,
    QTextBrowser,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import calibration

# Two hues that stay apart for colour-blind readers, stepped for a light and
# for a dark window. Names are written beside them in the text colour.
RWKV_COLOR = ("#257de0", "#338ced")
FSRS_COLOR = ("#f47230", "#e76624")
MIN_REVIEWS = 30  # steps of predicted recall with fewer reviews are too noisy to draw


def _night() -> bool:
    try:
        from aqt.theme import theme_manager

        return bool(theme_manager.night_mode)
    except Exception:
        return False


class CurveChart(QWidget):
    """Predicted recall against recalled, one line per model, on one scale."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.series: list[tuple[str, str, list[dict[str, Any]]]] = []
        self.low = 0.0
        self.setMouseTracking(True)
        self.setMinimumHeight(270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._marks: list[tuple[QPointF, str]] = []

    def set_side(self, side: dict[str, Any] | None, other: str) -> None:
        """`side`: RWKV and FSRS on the same reviews (calibration.py)."""
        night = _night()
        self.series = []
        if side:
            for name, key, colors in (("RWKV", "rwkv", RWKV_COLOR), (other, "fsrs", FSRS_COLOR)):
                rows = [row for row in side[key]["bins"] if row["reviews"] >= MIN_REVIEWS]
                self.series.append((name, colors[night], rows))
        values = [value for _name, _color, rows in self.series for row in rows for value in (row["predicted"], row["recalled"])]
        # the scale starts at the tenth below the lowest point: most reviews sit near the top
        self.low = min(0.9, int(min(values) * 10) / 10) if values else 0.0
        self.update()

    def _plot(self) -> QRectF:
        metrics = QFontMetrics(self.font())
        left = metrics.horizontalAdvance("100%") + metrics.height() + 14
        bottom = 2 * metrics.height() + 10
        side = max(60.0, min(self.height() - bottom - 10.0, self.width() - left - 10.0))
        return QRectF(left, 8, side, side)

    def _point(self, plot: QRectF, x: float, y: float) -> QPointF:
        span = 1.0 - self.low
        return QPointF(plot.left() + (x - self.low) / span * plot.width(), plot.bottom() - (y - self.low) / span * plot.height())

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        surface = palette.color(self.backgroundRole())
        ink = palette.color(self.foregroundRole())
        faint = QColor(ink)
        faint.setAlphaF(0.16)
        quiet = QColor(ink)
        quiet.setAlphaF(0.7)
        metrics = QFontMetrics(self.font())
        plot = self._plot()
        self._marks = []

        # grid and scale: hairlines that stay behind the data
        steps = round((1.0 - self.low) * 10)
        every = 2 if steps > 6 else 1
        for step in range(0, steps + 1):
            value = self.low + step / 10
            corner = self._point(plot, value, value)
            painter.setPen(QPen(faint, 1))
            painter.drawLine(QPointF(plot.left(), corner.y()), QPointF(plot.right(), corner.y()))
            painter.drawLine(QPointF(corner.x(), plot.top()), QPointF(corner.x(), plot.bottom()))
            if step % every and step != steps:
                continue
            label = f"{value * 100:.0f}%"
            painter.setPen(quiet)
            painter.drawText(QRectF(0, corner.y() - metrics.height() / 2, plot.left() - 6, metrics.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
            painter.drawText(QRectF(corner.x() - 30, plot.bottom() + 4, 60, metrics.height()), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, label)
        painter.setPen(quiet)
        painter.drawText(QRectF(plot.left(), plot.bottom() + metrics.height() + 6, plot.width(), metrics.height()), Qt.AlignmentFlag.AlignCenter, "Predicted recall")
        painter.save()
        painter.translate(metrics.height(), plot.center().y())
        painter.rotate(-90)
        painter.drawText(QRectF(-plot.height() / 2, -metrics.height(), plot.height(), metrics.height()), Qt.AlignmentFlag.AlignCenter, "Recalled")
        painter.restore()

        # where predicted equals recalled
        painter.setPen(QPen(quiet, 1))
        painter.drawLine(self._point(plot, self.low, self.low), self._point(plot, 1.0, 1.0))

        painter.setClipRect(plot.adjusted(-6, -6, 6, 6))
        for name, color, rows in self.series:
            points = [self._point(plot, row["predicted"], row["recalled"]) for row in rows]
            painter.setPen(QPen(QColor(color), 2))
            for a, b in zip(points, points[1:]):
                painter.drawLine(a, b)
            for point, row in zip(points, rows):
                painter.setPen(QPen(surface, 2))  # a ring in the window's colour keeps crossing marks apart
                painter.setBrush(QColor(color))
                painter.drawEllipse(point, 5, 5)
                self._marks.append(
                    (point, f"{name}, predicted {row['from'] * 100:.0f}–{row['to'] * 100:.0f}%\n{row['reviews']:,} reviews\npredicted {row['predicted'] * 100:.1f}%, recalled {row['recalled'] * 100:.1f}%")
                )
        painter.setClipping(False)

        # legend, beside the plot: a mark in the series colour, the name in the text colour
        x = plot.right() + 24
        y = plot.top() + 6
        line = metrics.height() + 8
        for name, color, _rows in self.series:
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(QPointF(x, y + metrics.height() / 2), QPointF(x + 22, y + metrics.height() / 2))
            painter.setPen(QPen(surface, 2))
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(x + 11, y + metrics.height() / 2), 5, 5)
            painter.setPen(ink)
            painter.drawText(QPointF(x + 30, y + metrics.ascent()), name)
            y += line
        painter.setPen(QPen(quiet, 1))
        painter.drawLine(QPointF(x, y + metrics.height() / 2), QPointF(x + 22, y + metrics.height() / 2))
        painter.setPen(ink)
        painter.drawText(QPointF(x + 30, y + metrics.ascent()), "predicted = recalled")
        y += line + 6
        painter.setPen(quiet)
        note = f"A point is one step of predicted recall. Steps with fewer than {MIN_REVIEWS} reviews are in the table only."
        painter.drawText(QRectF(x, y, max(60.0, self.width() - x - 8), plot.bottom() - y), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, note)
        painter.end()

    def mouseMoveEvent(self, event: Any) -> None:
        position = event.position()
        best, text = 14.0**2, ""
        for point, label in self._marks:
            distance = (point.x() - position.x()) ** 2 + (point.y() - position.y()) ** 2
            if distance < best:
                best, text = distance, label
        if text:
            QToolTip.showText(event.globalPosition().toPoint(), text, self)
        else:
            QToolTip.hideText()


class CalibrationWindow(QDialog):
    # Anki may close the window when the profile is closed; closing stops the work.
    silentlyClose = True

    def __init__(self, model: str) -> None:
        super().__init__(mw)
        self.model = model
        self.closed = False
        self.result: dict[str, Any] | None = None
        self.sides: list[tuple[str, str, dict[str, Any]]] = []  # what the chart shows, FSRS's name in it, the scores
        self.setWindowTitle("RWKV calibration")
        self.resize(820, 760)
        layout = QVBoxLayout(self)
        self.status = QLabel("Starting…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.text = QTextBrowser()
        layout.addWidget(self.text, 1)
        self.choice = QComboBox()
        self.choice.currentIndexChanged.connect(self._draw)
        self.choice.hide()
        layout.addWidget(self.choice)
        self.chart = CurveChart()
        self.chart.hide()
        layout.addWidget(self.chart)

    def set_status(self, text: str) -> None:
        if self.result is None and not self.closed:
            self.status.setText(text + "…  Anki can be used meanwhile; closing this window stops it.")

    def set_result(self, result: dict[str, Any]) -> None:
        self.result = result
        self.status.hide()
        self.text.setHtml(calibration.as_html(result, self.model))
        comparison = result.get("fsrs") or {}
        self.sides = []
        if comparison.get("held_out"):
            self.sides.append(("RWKV and FSRS held out, on the same reviews", "FSRS, held out", comparison["held_out"]))
        if comparison.get("current"):
            self.sides.append(("RWKV and FSRS with the parameters in the deck options, on the same reviews", "FSRS, current parameters", comparison["current"]))
        self.choice.clear()
        for label, _name, _side in self.sides:
            self.choice.addItem(label)
        self.choice.setVisible(bool(self.sides))
        self.chart.setVisible(bool(self.sides))
        self._draw()

    def set_failure(self, text: str) -> None:
        self.status.setText(f"Calibration failed: {text}")

    def stop(self, why: str) -> None:
        """Stops the work and says why; the window stays."""
        if self.result is None:
            self.closed = True
            self.status.setText(why)

    def _draw(self, *_args: Any) -> None:
        index = self.choice.currentIndex()
        if 0 <= index < len(self.sides):
            self.chart.set_side(self.sides[index][2], self.sides[index][1])

    def done(self, code: int) -> None:  # closed, by any way
        self.closed = True
        super().done(code)

    def closeEvent(self, event: Any) -> None:
        self.closed = True
        super().closeEvent(event)


def show_calibration(result: dict[str, Any], model: str) -> CalibrationWindow:
    """A window with a result that is already there."""
    window = CalibrationWindow(model)
    window.set_result(result)
    window.show()
    return window


_at_work: list[CalibrationWindow] = []  # windows whose calibration is not finished


def close_all(why: str = "") -> None:
    """Stops the calibrations that are still at work, when the profile or the
    collection is closed under them. Their windows are closed, or with `why`
    stay and say that."""
    for window in list(_at_work):
        try:
            if why:
                window.stop(why)
            else:
                window.close()
        except RuntimeError:
            window.closed = True  # the window itself is gone already
    del _at_work[:]


# () -> (the stored predictions, the add-on's folder of the profile), set by the add-on
storage: Any = None


def start(model: str, precision: str, store: Any = None, state_dir: str | None = None) -> CalibrationWindow:
    """Opens the window and works out the calibration in the background
    (and, with `store`, stores the predictions for other add-ons: I11;
    without, those `storage` gives)."""
    if store is None and storage is not None:
        store, state_dir = storage()
    window = CalibrationWindow(model)
    window.show()
    work = tempfile.mkdtemp(prefix="rwkv-calibration-")
    col = mw.col
    _at_work.append(window)

    def progress(text: str) -> None:
        def update() -> None:
            if window.closed:
                return
            try:
                window.set_status(text)
            except RuntimeError:
                pass

        mw.taskman.run_on_main(update)

    def compute() -> dict[str, Any]:
        try:
            return calibration.compute(col, model, precision, work, progress=progress, cancelled=lambda: window.closed, store=store, state_dir=state_dir)
        finally:
            # here and not when the result is shown: Anki may be gone by then
            shutil.rmtree(work, ignore_errors=True)

    def done(future: Any) -> None:
        if window in _at_work:
            _at_work.remove(window)
        error = future.exception()
        if window.closed:
            return
        if error is not None:
            window.set_failure(str(error) or type(error).__name__)
        else:
            window.set_result(future.result())

    mw.taskman.run_in_background(compute, done, uses_collection=False)
    return window
