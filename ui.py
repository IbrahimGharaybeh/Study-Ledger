"""Small helpers shared by every screen."""

from datetime import datetime

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

import look
import words
from words import t


def duration_text(seconds):
    minutes = int(seconds // 60)
    if minutes < 1:
        return t("{number} sec", number=int(seconds))
    if minutes < 60:
        return t("{number} min", number=minutes)
    hours, rest = divmod(minutes, 60)
    return t("{hours} h {minutes} min", hours=hours, minutes=f"{rest:02d}") if rest else t("{number} h", number=hours)


def clock_text(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%H:%M")


def minutes_text(minutes):
    """Minutes after midnight as a clock time."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def date_text(timestamp):
    moment = datetime.fromtimestamp(timestamp)
    year = "" if moment.year == datetime.now().year else f" {moment.year}"
    return f"{t(f'{moment:%a}')} {moment.day} {t(f'{moment:%b}')}{year}"


def count_text(number, word):
    return words.count(number, word)


def label(text="", name="", wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


class ShortLabel(QLabel):
    """One line that ends in an ellipsis when there isn't room for all of it."""

    def __init__(self, text="", name=""):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName(name)
        self.setMinimumWidth(1)

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        inside = self.contentsRect()  # only this part is painted again when the text changes
        short = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, inside.width())
        painter.drawText(inside, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, short)
        self.setToolTip(self.text() if short != self.text() else "")


def button(text, action, primary=False, icon="", hint="", name=""):
    """A push button. With no text it is a flat icon button, named by its hint."""
    widget = QPushButton(text)
    widget.setObjectName(name or ("primary" if primary else "" if text else "ghost"))
    if icon:
        look.set_icon(widget, icon, "on_accent" if primary else "text")
        widget.setIconSize(QSize(18, 18) if text else QSize(20, 20))
    if hint:
        widget.setToolTip(hint)
        if not text:
            widget.setAccessibleName(hint)
    widget.setSizePolicy(QSizePolicy.Policy.Preferred if name in ("nav", "choice") else QSizePolicy.Policy.Fixed,
                         QSizePolicy.Policy.Fixed)
    widget.clicked.connect(lambda: action())
    return widget


def row(*items, spacing=None):
    """A horizontal layout; None is a stretch."""
    layout = QHBoxLayout()
    if spacing is not None:
        layout.setSpacing(spacing)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def column(*items, spacing=6):
    """A vertical layout; None is a stretch."""
    layout = QVBoxLayout()
    layout.setSpacing(spacing)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def panel(*items, spacing=10, margins=(20, 16, 20, 18)):
    """A white box holding a column of widgets."""
    frame = QFrame()
    frame.setObjectName("panel")
    layout = column(*items, spacing=spacing)
    layout.setContentsMargins(*margins)
    frame.setLayout(layout)
    return frame


def scrolling(layout):
    """A page that scrolls when the window is too small for it."""
    inner = QWidget()
    inner.setObjectName("page")
    layout.setContentsMargins(0, 0, 0, 0)
    inner.setLayout(layout)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(inner)
    return area


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())
