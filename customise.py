"""The boxes for making a course and the home page look the way you like."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QColorDialog, QDialog, QGridLayout, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout,
)

import look
from words import t
from ui import button, column, label, row

# What the home page can show, in the order of the list of choices.
SECTIONS = {
    "next": "Continue: the course to go on with",
    "plan": "Today's plan",
    "week": "Last 7 days",
    "due": "Reports to write",
    "cards": "Course cards",
}
OVERVIEW = ("next", "plan", "week", "due")
CARDS = ("week", "cards")


def home_sections(store):
    """The parts of the home page to show, in order."""
    wanted = [name for name in store.setting("home").split(",") if name in SECTIONS]
    return tuple(dict.fromkeys(wanted)) or OVERVIEW


class CourseSettings(QDialog):
    """Name, icon, colour and letter of one course."""

    COLUMNS = 8

    def __init__(self, store, course, parent=None):
        super().__init__(parent)
        self.store, self.course_id = store, course["id"]
        # What is shown now. An empty colour or letter means the automatic one.
        self.course = {name: course[name] for name in ("id", "name", "colour", "letter", "shape")}
        self.setWindowTitle(t("Course settings"))
        self.preview = look.Cover(74)
        self.name = QLineEdit(course["name"])
        self.name.setAccessibleName(t("Course name"))
        self.name.textChanged.connect(lambda text: self._change(name=text))
        self.letter = QLineEdit()
        self.letter.setMaxLength(2)
        self.letter.setFixedWidth(70)
        self.letter.setAccessibleName(t("Letter"))
        self.letter.textEdited.connect(lambda text: self._change(letter=text.strip()))
        self.letter_note = label("", "muted")

        self.shapes, self.shape_group = {}, QButtonGroup(self)
        shapes = QGridLayout()
        shapes.setSpacing(6)
        for number, (shape, hint) in enumerate(look.SHAPES.items()):
            choice = self._choice(t(hint), lambda _=False, shape=shape: self._change(shape=shape))
            choice.setIconSize(QSize(28, 28))
            self.shapes[shape] = choice
            self.shape_group.addButton(choice)
            shapes.addWidget(choice, number // self.COLUMNS, number % self.COLUMNS)
        self.colours, self.colour_group = {}, QButtonGroup(self)
        colours = QGridLayout()
        colours.setSpacing(6)
        for number, (colour, hint) in enumerate(look.COLOURS.items()):
            choice = self._choice(t(hint), lambda _=False, colour=colour: self._change(colour=colour))
            choice.setIcon(look.swatch(colour))
            choice.setIconSize(QSize(20, 20))
            self.colours[colour] = choice
            self.colour_group.addButton(choice)
            colours.addWidget(choice, number // self.COLUMNS, number % self.COLUMNS)
        self.other = button(t("Other colour…"), self._other_colour, icon="palette")

        save = button(t("Save"), self._save, primary=True)
        save.setDefault(True)
        self.save_button = save
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(10)
        top = row(self.preview, column(label(t("Name")), self.name, None, spacing=6), spacing=18)
        top.setStretch(1, 1)
        for item in (label(t("Course settings"), "section"), top, label(t("Icon")), shapes, label(t("Colour")), colours,
                     row(self.other, None), label(t("Letter")), row(self.letter, self.letter_note, None, spacing=12)):
            layout.addWidget(item) if not hasattr(item, "addLayout") and not isinstance(item, QGridLayout) \
                else layout.addLayout(item)
        layout.addSpacing(8)
        layout.addLayout(row(button(t("Reset icon"), self._reset, icon="undo"), None,
                             button(t("Cancel"), self.reject), save))
        self._show()

    def _choice(self, hint, action):
        choice = QPushButton()
        choice.setObjectName("choice")
        choice.setCheckable(True)
        choice.setProperty("picture", True)
        choice.setToolTip(hint)
        choice.setAccessibleName(hint)
        choice.setAutoDefault(False)
        choice.clicked.connect(action)
        return choice

    def _change(self, **new):
        self.course |= new
        self._show()

    def _reset(self):
        self._change(colour="", letter="", shape="book")

    def _other_colour(self):
        colour = QColorDialog.getColor(look.course_colour(self.course), self, t("Course colour"))
        if colour.isValid():
            self._change(colour=colour.name())

    def _show(self):
        self.preview.set_course(self.course)
        shape = self.course["shape"]
        for name, choice in self.shapes.items():
            choice.setIcon(look.course_icon(self.course | {"shape": name}, 28))
            choice.setChecked(name == shape)
        now = look.course_colour(self.course).name()
        self.colour_group.setExclusive(False)  # a colour of your own is none of these
        for colour, choice in self.colours.items():
            choice.setChecked(QColor(colour).name() == now)
        self.colour_group.setExclusive(True)
        lettered = shape in look.WITH_LETTER
        self.letter.setEnabled(lettered)
        self.letter.setPlaceholderText(self.course["name"].strip()[:1].upper())
        if self.letter.text().strip() != self.course["letter"]:
            self.letter.setText(self.course["letter"])
        self.letter_note.setText(t("One or two characters. Empty means the first letter of the name.") if lettered else
                                 t("Only the book and the letter icon show a letter."))
        self.save_button.setEnabled(bool(self.course["name"].strip()))

    def _save(self):
        course = self.course
        self.store.change_course(self.course_id, course["name"].strip(), course["colour"], course["letter"],
                                 course["shape"])
        self.accept()


class HomeDialog(QDialog):
    """Which parts the home page shows, and in which order."""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle(t("Customise home page"))
        self.setMinimumWidth(480)
        self.list = QListWidget()
        self.list.setObjectName("sections")
        self.list.setAccessibleName(t("Parts of the home page"))
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setFixedHeight(204)
        self.styles = {}
        for name, sections in ((t("Overview"), OVERVIEW), (t("Course cards"), CARDS)):
            choice = QPushButton(name)
            choice.setObjectName("choice")
            choice.setCheckable(True)
            choice.setAutoDefault(False)
            choice.setMinimumWidth(max(120, choice.sizeHint().width() + 14))  # bold when chosen
            choice.clicked.connect(lambda _=False, sections=sections: self.fill(sections))
            self.styles[sections] = choice
        self.save_button = button(t("Save"), self._save, primary=True)
        self.save_button.setDefault(True)
        self.fill(home_sections(store))
        self.list.itemChanged.connect(lambda _: self._show())
        self.list.model().rowsMoved.connect(lambda *_: self._show())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(10)
        layout.addWidget(label(t("Customise home page"), "section"))
        layout.addWidget(label(t("Start from a style")))
        layout.addLayout(row(*self.styles.values(), None, spacing=8))
        layout.addWidget(label(t("Tick what to show, and drag to change the order")))
        layout.addWidget(self.list)
        layout.addLayout(row(button(t("Move up"), lambda: self.move_row(-1), icon="up"),
                             button(t("Move down"), lambda: self.move_row(1), icon="down"), None))
        layout.addSpacing(8)
        layout.addLayout(row(None, button(t("Cancel"), self.reject), self.save_button))

    def fill(self, sections):
        self.list.blockSignals(True)
        self.list.clear()
        for name in (*sections, *(one for one in SECTIONS if one not in sections)):
            item = QListWidgetItem(t(SECTIONS[name]))
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
                          | Qt.ItemFlag.ItemIsDragEnabled)
            item.setCheckState(Qt.CheckState.Checked if name in sections else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self._show()

    def chosen(self):
        items = [self.list.item(number) for number in range(self.list.count())]
        return tuple(item.data(Qt.ItemDataRole.UserRole) for item in items
                     if item.checkState() == Qt.CheckState.Checked)

    def move_row(self, step):
        number = self.list.currentRow()
        if 0 <= number + step < self.list.count():
            item = self.list.takeItem(number)
            self.list.insertItem(number + step, item)
            self.list.setCurrentItem(item)
            self._show()

    def _show(self):
        chosen = self.chosen()
        for sections, choice in self.styles.items():
            choice.setChecked(sections == chosen)
        self.save_button.setEnabled(bool(chosen))

    def _save(self):
        self.store.save_setting("home", ",".join(self.chosen()))
        self.accept()
