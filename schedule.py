"""The weekly plan: a week drawn as a timetable, and the box for adding study times."""

from datetime import date, datetime, timedelta

from PySide6.QtCore import QEvent, QPointF, QRectF, QTime, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QPushButton, QScrollArea, QTimeEdit, QToolTip, QVBoxLayout, QWidget,
)

import look
import words
from words import t
from ui import ShortLabel, button, column, count_text, duration_text, label, minutes_text, panel, row, scrolling

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
LONG_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def side_by_side(slots):
    """Places overlapping slots next to each other. Yields (slot, lane, lanes in its group)."""
    group, ends = [], []
    for slot in sorted(slots, key=lambda slot: slot["start"]):
        if ends and slot["start"] >= max(ends):
            yield from ((one, lane, len(ends)) for one, lane in group)
            group, ends = [], []
        lane = next((number for number, end in enumerate(ends) if end <= slot["start"]), len(ends))
        if lane == len(ends):
            ends.append(0)
        ends[lane] = slot["start"] + slot["minutes"]
        group.append((slot, lane))
    yield from ((one, lane, len(ends)) for one, lane in group)


class DayNames(QWidget):
    """The line above the week. It stays put while the hours scroll."""

    def __init__(self, grid):
        super().__init__()
        self.grid = grid
        self.setFixedHeight(32)

    def paintEvent(self, _):
        painter = QPainter(self)
        wide, today = self.grid._day_width(), date.today().weekday()
        painter.fillRect(QRectF(self.grid._day_x(today), 0, wide, self.height()), QColor(look.current["bar"]))
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        painter.setFont(bold)
        for weekday, name in enumerate(DAYS):
            painter.setPen(QColor(look.current["accent" if weekday == today else "text"]))
            painter.drawText(QRectF(self.grid._day_x(weekday), 0, wide, self.height()),
                             Qt.AlignmentFlag.AlignCenter, t(name))


class WeekGrid(QWidget):
    """Seven columns of study times, from midnight to midnight.

    Click an empty spot to add one, or a time to change it.
    """

    add = Signal(int, int)  # weekday, minutes after midnight
    change = Signal(int)    # slot id
    picked_changed = Signal()
    dragged = Signal(QPointF)
    EDGE = 12  # above the first hour and below the last, so that their labels fit
    HOUR = 44

    def __init__(self):
        super().__init__()
        self.slots, self.done = [], set()
        self.picking, self.picked = False, set()  # while picking, a click ticks a study time
        self.passed = None  # where the mouse was last, while it ticks what it passes
        self.show_times(True)
        self.setMinimumHeight(24 * self.HOUR + 2 * self.EDGE)
        self.setMouseTracking(True)
        self.setAccessibleName(t("Weekly schedule"))

    def set_slots(self, slots, done):
        """`done` holds the ids of slots whose course was studied on that day this week."""
        self.slots, self.done = slots, done
        self.picked &= {slot["id"] for slot in slots}
        self.setAccessibleDescription("; ".join(
            f"{t(LONG_DAYS[slot['weekday']])} {minutes_text(slot['start'])} {slot['name']}" for slot in slots))
        self.update()

    def show_times(self, on):
        self.times, self.left = on, 52 if on else 4
        self.update()

    def pick(self, on, slot_ids=()):
        self.picking, self.picked = on, set(slot_ids)
        self.update()
        self.picked_changed.emit()

    def _day_width(self):
        return (self.width() - self.left - 1) / 7

    def _day_x(self, weekday):
        """The left edge of a day. In Arabic the week starts on the right."""
        if words.right_to_left():
            return self.width() - self.left - (weekday + 1) * self._day_width()
        return self.left + weekday * self._day_width()

    def _day_at(self, x):
        """The weekday at this place, or None beside the days."""
        return next((day for day in range(7) if 0 <= x - self._day_x(day) < self._day_width()), None)

    def _y(self, minutes):
        return self.EDGE + minutes * (self.height() - 2 * self.EDGE) / (24 * 60)

    def boxes(self):
        """[(slot, where it is drawn)]"""
        wide, found = self._day_width(), []
        for weekday in range(7):
            for slot, lane, lanes in side_by_side(slot for slot in self.slots if slot["weekday"] == weekday):
                left = self._day_x(weekday) + 3 + lane * (wide - 6) / lanes
                top = self._y(slot["start"])
                tall = max(20, self._y(slot["start"] + slot["minutes"]) - top - 2)
                found.append((slot, QRectF(left, top + 1, (wide - 6) / lanes - 2, tall)))
        return found

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        wide, today = self._day_width(), date.today().weekday()
        painter.fillRect(QRectF(self._day_x(today), 0, wide, self.height()), QColor(look.current["bar"]))
        small = QFont(self.font())
        small.setPointSizeF(9)
        painter.setFont(small)
        start = min(self._day_x(0), self._day_x(6))
        for hour in range(25):
            y = round(self._y(hour * 60)) + 0.5
            painter.setPen(QColor(look.current["border"]))
            painter.drawLine(QPointF(start, y), QPointF(start + 7 * wide, y))
            if self.times:
                painter.setPen(QColor(look.current["muted"]))
                painter.drawText(QRectF(start + 7 * wide + 8 if words.right_to_left() else 0, y - 9, self.left - 8, 18),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{hour:02d}:00")
        now = datetime.now()  # behind the study times, or it would cross out their names
        y = self._y(now.hour * 60 + now.minute)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(look.current["due"]))
        painter.drawRect(QRectF(self._day_x(today), y - 1, wide, 2))
        for slot, box in self.boxes():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(look.course_colour(slot))
            painter.drawRoundedRect(box, 5, 5)
            inside = box.adjusted(7, 2, -5, -2)
            if self.picking:
                look.draw_tick(painter, QPointF(box.right() - 11, box.top() + 10), slot["id"] in self.picked)
                inside.setRight(box.right() - 22)
            if slot["id"] in self.picked:
                painter.setPen(QPen(QColor(look.current["text"]), 2.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(box, 5, 5)
            painter.setPen(look.on_colour(look.course_colour(slot)))
            painter.setFont(small)
            facts = ["✓"] if slot["id"] in self.done else []
            if self.times:
                facts.append(minutes_text(slot["start"]))
            metrics = painter.fontMetrics()
            if self.times and inside.height() >= 2 * metrics.height():
                painter.drawText(inside, Qt.AlignmentFlag.AlignTop, " ".join(facts))
                inside.setTop(inside.top() + metrics.height())
                text = slot["name"]
            else:
                text = " ".join((*facts, slot["name"]))
            painter.drawText(inside, Qt.AlignmentFlag.AlignTop,
                             metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(inside.width())))

    def _slot_at(self, position):
        return next((slot for slot, box in self.boxes() if box.contains(QPointF(position))), None)

    def mousePressEvent(self, event):
        """Ticks happen on the press, so that dragging can go on from there."""
        slot = self._slot_at(event.position())
        self.passed = None
        if event.button() == Qt.MouseButton.LeftButton and (
                self.picking or slot and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.passed = event.position()
            self.adding = not (slot and slot["id"] in self.picked)
            self._tick({slot["id"]} if slot else set())

    def _tick(self, slot_ids):
        self.pick(True, self.picked | slot_ids if self.adding else self.picked - slot_ids)

    def _tick_passed(self, position):
        """Everything on the way counts, also when the mouse is fast."""
        way = position - self.passed
        steps = max(1, int(way.manhattanLength() / 6))
        boxes = self.boxes()
        found = {slot["id"] for step in range(steps + 1) for slot, box in boxes
                 if box.contains(self.passed + way * step / steps)}
        self.passed = position
        if found:
            self._tick(found)

    def mouseMoveEvent(self, event):
        if self.passed is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._tick_passed(event.position())
            self.dragged.emit(event.position())
        inside = self._day_at(event.position().x()) is not None
        self.setCursor(Qt.CursorShape.PointingHandCursor if inside else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        spot = event.position()
        if self.passed is not None:
            self.passed = None
            return
        if event.button() != Qt.MouseButton.LeftButton or not self.rect().contains(spot.toPoint()):
            return
        slot = self._slot_at(spot)
        if slot:
            self.change.emit(slot["id"])
        elif self._day_at(spot.x()) is not None:
            half_hours = int((spot.y() - self.EDGE) * 48 / (self.height() - 2 * self.EDGE))
            self.add.emit(self._day_at(spot.x()), max(0, min(46, half_hours)) * 30)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            slot = self._slot_at(event.pos())
            if slot:
                end = minutes_text(slot["start"] + slot["minutes"])
                QToolTip.showText(event.globalPos(), f"{slot['name']}: {minutes_text(slot['start'])} – {end}", self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)


def course_box(store, course_id):
    box = QComboBox()
    box.setAccessibleName(t("Course"))
    for course in store.courses():
        box.addItem(look.course_icon(course), course["name"], course["id"])
    box.setCurrentIndex(max(0, box.findData(course_id)))
    return box


def day_buttons(chosen):
    days = []
    for number, name in enumerate(DAYS):
        day = QPushButton(t(name))
        day.setObjectName("choice")
        day.setCheckable(True)
        day.setChecked(number in chosen)
        day.setAccessibleName(t(LONG_DAYS[number]))
        days.append(day)
    return days


def time_box(name, minutes):
    box = QTimeEdit(QTime(minutes // 60, minutes % 60))
    box.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # set first: Qt turns the format around in Arabic
    box.setDisplayFormat("HH:mm")
    box.setAccessibleName(name)
    box.setButtonSymbols(QTimeEdit.ButtonSymbols.NoButtons)
    box.setMinimumWidth(70)
    return box


def minutes_in(box):
    return box.time().hour() * 60 + box.time().minute()


class SlotDialog(QDialog):
    """Add a study time on one or more days, or change one."""

    def __init__(self, store, parent=None, slot=None, weekday=0, start=17 * 60, course_id=None):
        super().__init__(parent)
        self.store, self.slot = store, slot
        self.setWindowTitle(t("Study time"))
        self.setMinimumWidth(500)
        if slot:
            weekday, start, course_id = slot["weekday"], slot["start"], slot["course_id"]
        self.course = course_box(store, course_id)
        self.days = day_buttons({weekday})
        end = min(start + (slot["minutes"] if slot else 60), 24 * 60 - 1)
        self.start, self.end = time_box(t("From"), start), time_box(t("To"), end)
        self.length = label("", "muted")
        self.message = label("", "due", wrap=True)
        self.start.timeChanged.connect(self._show_length)
        self.end.timeChanged.connect(self._show_length)
        save = button(t("Save"), self._save, primary=True)
        save.setDefault(True)
        remove = [button(t("Remove from schedule"), self._remove, icon="remove")] if slot else []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(8)
        for item in (label(t("Change study time") if slot else t("Add study time"), "section"), label(t("Course")),
                     self.course, label(t("Repeats every week on")), row(*self.days, spacing=6), label(t("Time")),
                     row(self.start, label(t("to")), self.end, self.length, None), self.message,
                     row(*remove, None, button(t("Cancel"), self.reject), save)):
            layout.addWidget(item) if isinstance(item, QWidget) else layout.addLayout(item)
        self._show_length()

    def _minutes(self):
        start, end = minutes_in(self.start), minutes_in(self.end)
        return start, end - start

    def _show_length(self, *_):
        _, minutes = self._minutes()
        self.length.setText(duration_text(minutes * 60) if minutes > 0 else "")
        self.message.setText("")

    def _save(self):
        start, minutes = self._minutes()
        days = [number for number, day in enumerate(self.days) if day.isChecked()]
        if not days:
            self.message.setText(t("Choose at least one day."))
        elif minutes < 5:
            self.message.setText(t("The end has to be at least 5 minutes after the start."))
        else:
            course_id = self.course.currentData()
            if self.slot:
                # Keep the slot on its own day if that is still ticked.
                keep = self.slot["weekday"] if self.slot["weekday"] in days else days[0]
                self.store.change_slot(self.slot["id"], course_id, keep, start, minutes)
                days.remove(keep)
            for weekday in days:
                self.store.add_slot(course_id, weekday, start, minutes)
            self.accept()

    def _remove(self):
        self.store.delete_slot(self.slot["id"])
        self.accept()


class ManySlotsDialog(QDialog):
    """Change several study times together. Whatever isn't chosen here stays as it is."""

    def __init__(self, store, slots, parent=None):
        super().__init__(parent)
        self.store, self.slots = store, slots
        self.setWindowTitle(t("Change study times"))
        self.setMinimumWidth(460)
        self.course = course_box(store, None)
        self.course.insertItem(0, t("Keep each course"), None)
        self.course.setCurrentIndex(0)
        self.day = QComboBox()
        self.day.setAccessibleName(t("Day"))
        self.day.addItem(t("Keep each day"), None)
        for number, name in enumerate(LONG_DAYS):
            self.day.addItem(t(name), number)
        self.retime = QCheckBox(t("Same time for all of them"))
        start = min(slot["start"] for slot in slots)
        end = min(start + slots[0]["minutes"], 24 * 60 - 1)
        self.start, self.end = time_box(t("From"), start), time_box(t("To"), end)
        for box in (self.start, self.end):
            box.setEnabled(False)
            self.retime.toggled.connect(box.setEnabled)
        self.message = label("", "due", wrap=True)
        save = button(t("Save"), self._save, primary=True)
        save.setDefault(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(8)
        for item in (label(t("Change {things}", things=count_text(len(slots), "study time")), "section"),
                     label(t("Course")), self.course,
                     label(t("Day")), self.day, self.retime, row(self.start, label(t("to")), self.end, None), self.message,
                     row(None, button(t("Cancel"), self.reject), save)):
            layout.addWidget(item) if isinstance(item, QWidget) else layout.addLayout(item)

    def _save(self):
        start = minutes = None
        if self.retime.isChecked():
            start = minutes_in(self.start)
            minutes = minutes_in(self.end) - start
            if minutes < 5:
                self.message.setText(t("The end has to be at least 5 minutes after the start."))
                return
        self.store.change_slots({slot["id"] for slot in self.slots}, self.course.currentData(),
                                self.day.currentData(), start, minutes)
        self.accept()


class TimetableRow(QWidget):
    """One course at one time, on any number of days."""

    def __init__(self, store, course_id=None, days=(), start=17 * 60, minutes=60):
        super().__init__()
        self.course = course_box(store, course_id)
        self.course.setFixedWidth(270)
        self.days = day_buttons(days)
        end = min(start + minutes, 24 * 60 - 1)
        self.start, self.end = time_box(t("From"), start), time_box(t("To"), end)
        self.remove = button("", self._remove, icon="remove", hint=t("Remove this row"), name="quiet")
        line = row(self.course, *self.days, self.start, label(t("to")), self.end, self.remove, None, spacing=6)
        line.setContentsMargins(0, 0, 0, 0)
        self.setLayout(line)

    def _remove(self):
        self.hide()
        self.setParent(None)
        self.deleteLater()

    def times(self):
        """[(course id, weekday, start, minutes)], or a ValueError that says what is wrong."""
        start, end = minutes_in(self.start), minutes_in(self.end)
        days = [number for number, day in enumerate(self.days) if day.isChecked()]
        name = self.course.currentText()
        if not days:
            raise ValueError(t("Choose at least one day for {name}, or remove that row.", name=name))
        if end - start < 5:
            raise ValueError(t("The end of {name} has to be at least 5 minutes after the start.",
                               name=name))
        return [(self.course.currentData(), day, start, end - start) for day in days]


class TimetableDialog(QDialog):
    """The whole week in one place, one row per course and time."""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle(t("Set timetable"))
        self.rows = QVBoxLayout()
        self.rows.setSpacing(8)
        same = {}  # the days that share a course and time become one row
        for slot in store.slots():
            same.setdefault((slot["course_id"], slot["start"], slot["minutes"]), []).append(slot["weekday"])
        for (course_id, start, minutes), days in sorted(same.items(), key=lambda one: (min(one[1]), one[0][1])):
            self.add(course_id, days, start, minutes)
        if not same:  # a row for every course, ready to fill in
            for course in store.courses():
                self.add(course["id"])
        self.message = label("", "due", wrap=True)
        self.area = scrolling(column(self.rows, None))
        save = button(t("Save timetable"), self._save, primary=True)
        save.setDefault(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(12)
        layout.addWidget(label(t("Set timetable"), "section"))
        layout.addWidget(label(t("Choose the days and times for each course. The same week repeats until you "
                                 "change it."),
                               "muted", wrap=True))
        layout.addWidget(self.area, 1)
        layout.addLayout(row(button(t("Add another time"), self._add_empty, icon="plus"), None))
        layout.addWidget(self.message)
        layout.addLayout(row(None, button(t("Cancel"), self.reject), save))
        self.resize(max(960, self.area.widget().sizeHint().width() + 80), 480)  # Arabic days are wider

    def add(self, *details):
        self.rows.addWidget(TimetableRow(self.store, *details))

    def _add_empty(self):
        self.add()
        QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(self.area.verticalScrollBar().maximum()))

    def lines(self):
        return [self.rows.itemAt(number).widget() for number in range(self.rows.count())]

    def _save(self):
        try:
            wanted = [time for line in self.lines() for time in line.times()]
        except ValueError as problem:
            self.message.setText(str(problem))
            return
        self.store.set_timetable(wanted)
        self.accept()


class ScheduleScreen(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.store = window.store
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.grid = WeekGrid()
        self.grid.add.connect(lambda weekday, start: self.edit(weekday=weekday, start=start))
        self.grid.change.connect(self._change)
        self.grid.picked_changed.connect(self._show_picked)
        self.names = DayNames(self.grid)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)  # keeps the names above their days
        self.area.setWidget(self.grid)
        self.grid.setAutoFillBackground(False)
        self.grid.dragged.connect(lambda spot: self.area.ensureVisible(int(spot.x()), int(spot.y()), 0, 24))
        self.opened = False
        self.undo = []  # study times that were just deleted
        self.pick_text = label("")
        self.pick_all = button(t("Select all"), lambda: self.grid.pick(True, [one["id"] for one in self.grid.slots]),
                               name="quiet")
        self.pick_edit = button(t("Edit"), self._edit_picked, icon="edit")
        self.pick_delete = button(t("Delete"), self._delete_picked, icon="remove", name="danger")
        self.undo_button = button(t("Undo"), self._undo, icon="undo", name="quiet")
        self.bar = QFrame()
        self.bar.setObjectName("notice")
        bar = row(self.pick_text, None, self.pick_all, self.pick_edit, self.pick_delete, self.undo_button, spacing=8)
        bar.setContentsMargins(14, 5, 8, 5)
        self.bar.setLayout(bar)
        self.summary = ShortLabel("", "muted")
        self.select_button = button(t("Select"), lambda: self.grid.pick(not self.grid.picking),
                                    hint=t("Choose several study times to delete or change together"))
        self.times_button = button(t("Hide times"), lambda: self._show_times(not self.grid.times), icon="clock",
                                   hint=t("Show or hide the hours in the schedule"))
        self._show_times(self.store.setting("schedule_times", "1") == "1")
        self.add_button = button(t("Add study time"), lambda: self.edit(weekday=date.today().weekday()), icon="plus")
        self.set_button = button(t("Set timetable"), self.set_timetable, primary=True, icon="calendar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 2, 32, 24)
        layout.setSpacing(16)
        layout.addLayout(row(column(label(t("Weekly schedule"), "title"), self.summary, spacing=2), None,
                             self.times_button, self.select_button, self.add_button, self.set_button))
        layout.addWidget(self.bar)
        week = column(self.names, self.area, spacing=0)
        week.setStretch(1, 1)
        layout.addWidget(panel(week, margins=(8, 6, 4, 6)), 1)

    def _show_times(self, on):
        self.store.save_setting("schedule_times", "1" if on else "0")
        self.grid.show_times(on)
        self.names.update()
        self.times_button.setText(t("Hide times") if on else t("Show times"))

    def showEvent(self, event):
        super().showEvent(event)
        if not self.opened:  # start in the morning, and later stay where it was scrolled to
            self.opened = True
            QTimer.singleShot(0, self, self._to_morning)

    def _to_morning(self):
        first = min([8 * 60] + [slot["start"] for slot in self.grid.slots])
        self.area.verticalScrollBar().setValue(int(self.grid._y(first)) - self.grid.EDGE)

    def refresh(self):
        slots, today = self.store.slots(), date.today()
        monday = today - timedelta(today.weekday())
        studied = [self.store.studied_on(monday + timedelta(number)) for number in range(7)]
        done = {slot["id"] for slot in slots if slot["course_id"] in studied[slot["weekday"]]}
        self.grid.set_slots(slots, done)
        self.undo = []
        self.grid.pick(False)
        self.select_button.setEnabled(bool(slots))
        for one in (self.add_button, self.set_button):
            one.setEnabled(bool(self.store.courses()))
        if not self.store.courses():
            self.summary.setText(t("Add a course first, then plan when to study it."))
        elif not slots:
            self.summary.setText(t("Set your whole timetable at once, or click any time in the week to add one."))
        else:
            planned = sum(slot["minutes"] for slot in slots) * 60
            spent = sum(sum(day.values()) for day in studied)
            self.summary.setText(t("{planned} planned each week · {spent} studied so far this week",
                                   planned=duration_text(planned), spent=duration_text(spent)))

    def edit(self, slot=None, **start):
        before = [tuple(one) for one in self.store.slots()]
        if self.store.courses() and SlotDialog(self.store, self.window_, slot, **start).exec():
            self.window_.refresh_plan()
            for one, box in self.grid.boxes():
                if tuple(one) not in before:  # it may be at an hour that is scrolled away
                    self.area.ensureVisible(int(box.center().x()), int(box.bottom()), 0, 24)
                    self.area.ensureVisible(int(box.center().x()), int(box.top()), 0, 24)

    # ---- several at once

    def _show_picked(self):
        picking, count = self.grid.picking, len(self.grid.picked)
        if picking:
            self.undo = []
        self.select_button.setText(t("Cancel") if picking else t("Select"))
        self.pick_text.setText(t("{things} selected", things=count_text(count, "study time")) if count else
                               t("Click the study times you want.") if picking else
                               t("Deleted {things}.", things=count_text(len(self.undo), "study time")))
        self.bar.setVisible(picking or bool(self.undo))
        for one in (self.pick_all, self.pick_edit, self.pick_delete):
            one.setVisible(picking)
        for one in (self.pick_edit, self.pick_delete):
            one.setEnabled(count > 0)
        self.undo_button.setVisible(bool(self.undo))

    def _picked(self):
        return [slot for slot in self.grid.slots if slot["id"] in self.grid.picked]

    def _edit_picked(self):
        slots = self._picked()
        if len(slots) == 1:
            self.edit(slots[0])
        elif ManySlotsDialog(self.store, slots, self.window_).exec():
            self.window_.refresh_plan()

    def _delete_picked(self):
        slots = self._picked()
        for slot in slots:
            self.store.delete_slot(slot["id"])
        self.window_.refresh_plan()
        self.undo = slots
        self._show_picked()

    def _undo(self):
        for slot in self.undo:
            self.store.add_slot(slot["course_id"], slot["weekday"], slot["start"], slot["minutes"])
        self.window_.refresh_plan()

    def set_timetable(self):
        if TimetableDialog(self.store, self.window_).exec():
            self.window_.refresh_plan()

    def _change(self, slot_id):
        self.edit(next(slot for slot in self.store.slots() if slot["id"] == slot_id))
