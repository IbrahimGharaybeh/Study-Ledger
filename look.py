"""How Study Ledger looks: themes, the style sheet, icons and a few small painted widgets."""

import weakref
from pathlib import Path
from string import Template

import shiboken6
from PySide6.QtCore import QByteArray, QEvent, QPointF, QRectF, QSize, Qt, QTemporaryDir
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QToolTip, QWidget

import words
from words import t

ASSETS = Path(__file__).resolve().parent / "assets"

STYLE = """
QWidget { font-family: 'Segoe UI'; font-size: 10.5pt; color: $text; }
QMainWindow, QDialog { background: $window; }
#page { background: transparent; }
#title { font-size: 20pt; font-weight: 600; }
#section { font-size: 14pt; font-weight: 600; }
#heading { font-size: 11.5pt; font-weight: 600; }
#muted { color: $muted; }
#small { color: $muted; font-size: 9.5pt; }
#caps { color: $muted; font-size: 9pt; font-weight: 600; }
#due { color: $due; font-weight: 600; }
#stat { font-size: 17pt; font-weight: 600; }
#panel { background: $panel; border: 1px solid $border; border-radius: 10px; }
#hero { background: $selected; border-radius: 10px; }
#notice { background: $selected; border-radius: 8px; }
#line { background: $border; }
#sidebar { background: $panel; border-right: 1px solid $border; }
#sidebar QScrollArea, #courses { background: $panel; }
#brand { font-size: 12.5pt; font-weight: 600; }
QPushButton { background: $panel; border: 1px solid $edge; border-radius: 8px; padding: 7px 14px; }
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $selected; }
QPushButton:focus { border: 2px solid $accent; padding: 6px 13px; }
QPushButton:disabled { color: $disabled; background: $bar; }
QPushButton::menu-indicator { image: none; width: 0; }
QPushButton#primary { background: $accent; color: $on_accent; border-color: $accent; font-weight: 600; }
QPushButton#primary:hover { background: $accent_hover; }
QPushButton#primary:focus { border-color: $text; }
QPushButton#primary:disabled { background: $hover; color: $disabled; border-color: $border; }
QPushButton#danger { background: $panel; color: $due; border-color: $due; font-weight: 600; }
QPushButton#danger:hover { background: $hover; }
QPushButton#danger:disabled { color: $disabled; border-color: $border; background: $bar; }
QPushButton#ghost, QPushButton#quiet { background: transparent; border: 1px solid transparent; padding: 7px; }
QPushButton#quiet { color: $text; padding: 7px 10px; }
QPushButton#ghost:hover, QPushButton#quiet:hover { background: $hover; }
QPushButton#ghost:focus { border: 2px solid $accent; padding: 6px; }
QPushButton#quiet:focus { border: 2px solid $accent; padding: 6px 9px; }
QPushButton#window, QPushButton#windowClose { background: transparent; border: none; border-radius: 0; padding: 0; }
QPushButton#window:hover, QPushButton#window[hover="true"] { background: $hover; }
QPushButton#window:pressed { background: $selected; }
QPushButton#windowClose:hover { background: #c42b1c; }
QPushButton#windowClose:pressed { background: #a32417; }
QPushButton#nav { background: transparent; border: 1px solid transparent; padding: 8px 10px; text-align: left; }
QPushButton#nav:hover { background: $hover; }
QPushButton#nav:checked { background: $selected; font-weight: 600; }
QPushButton#nav:focus { border: 1px solid $accent; }
QPushButton#tab { background: transparent; border: none; border-bottom: 3px solid transparent; border-radius: 0;
                  padding: 9px 12px 6px 12px; color: $muted; font-weight: 600; }
QPushButton#tab:hover { color: $text; background: $hover; }
QPushButton#tab:checked { color: $text; border-bottom-color: $accent; }
QPushButton#tab:focus { color: $text; background: $hover; }
QPushButton#choice { background: $bar; border: 1px solid $border; padding: 9px 12px; text-align: left; }
QPushButton#choice[picture="true"] { text-align: center; }
QPushButton#choice:hover { border-color: $accent; background: $hover; }
QPushButton#choice:focus { border: 1px solid $accent; }
QPushButton#choice:checked { background: $selected; border: 2px solid $accent; padding: 8px 11px; font-weight: 600; }
QLineEdit, QSpinBox, QComboBox, QTimeEdit { background: $panel; border: 1px solid $edge; border-radius: 8px;
                                            padding: 7px; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTimeEdit:focus { border-color: $accent; }
QLineEdit:disabled, QComboBox:disabled { color: $disabled; background: $bar; }
QTimeEdit:disabled { color: $disabled; background: $bar; border-color: $border; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator, QListWidget::indicator { width: 16px; height: 16px;
                                              border: 1px solid $muted; border-radius: 4px; background: $panel; }
QCheckBox::indicator:checked, QListWidget::indicator:checked { background: $accent;
                                                              border-color: $accent; image: url($tick); }
QCheckBox::indicator:focus { border-color: $accent; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url($arrow); width: 16px; height: 16px; }
QComboBox QAbstractItemView { background: $panel; border: 1px solid $edge; selection-background-color: $selected;
                              selection-color: $text; }
#compact { padding: 4px; border-radius: 6px; }
QToolBar QSpinBox { padding: 4px; border-radius: 6px; }
QLineEdit#reportTitle { border: none; border-radius: 0; background: transparent;
                        padding: 10px 12px 8px 12px; font-size: 14pt; font-weight: 600; }
QTextEdit { background: $panel; border: none; padding: 10px; font-size: 11.5pt; }
QTextBrowser#chat { font-size: 10.5pt; padding: 6px 10px; }
QLineEdit, QTextEdit { placeholder-text-color: $muted; }
QTreeView, QListWidget { background: $panel; border: none; border-radius: 9px; outline: none; }
QTreeView::item { padding: 6px 2px; }
QListWidget#sections { border: 1px solid $edge; border-radius: 8px; padding: 4px; }
QListWidget#sections::item { padding: 7px 6px; border-radius: 6px; }
QTreeView::item:selected, QListWidget::item:selected { background: $selected; color: $text; }
QMenu { background: $panel; border: 1px solid $edge; padding: 5px; }
QMenu::item { padding: 8px 28px 8px 12px; border-radius: 6px; }
QMenu::item:selected { background: $selected; }
QMenu::item:disabled { color: $disabled; }
QMenu::icon { padding-left: 8px; }
QToolTip { background: $panel; color: $text; border: 1px solid $edge; padding: 5px; }
QToolBar { background: $bar; border: none; border-top: 1px solid $border; border-bottom: 1px solid $border;
           spacing: 2px; padding: 4px 6px; }
QToolBar#top { border-top: none; border-top-left-radius: 9px; border-top-right-radius: 9px; }
QToolBar QToolButton { padding: 5px; border-radius: 6px; font-size: 10pt; }
QToolBar QToolButton:hover { background: $hover; }
QToolBar QToolButton:checked { background: $selected; }
PdfPane QToolBar QToolButton:checked { background: transparent; }
PdfPane QToolBar QToolButton:hover { background: $hover; }
QToolBar::separator { background: $border; width: 1px; margin: 6px 5px; }
QScrollArea { border: none; background: transparent; }
QSplitter::handle { background: transparent; }
QScrollBar { background: transparent; border: none; }
PageView QScrollBar { background: $desk; }
QScrollBar:vertical { width: 13px; }
QScrollBar:horizontal { height: 13px; }
QScrollBar::handle { background: $edge; border-radius: 4px; margin: 2px; }
QScrollBar::handle:vertical { min-height: 36px; }
QScrollBar::handle:horizontal { min-width: 36px; }
QScrollBar::handle:hover { background: $muted; }
PageView QScrollBar::handle { background: $muted; }
PageView QScrollBar::handle:hover { background: $text; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""

# The last three colours are for PDF pages and the space around them.
THEME_COLOURS = ("window", "panel", "bar", "hover", "selected", "border", "edge",
                 "text", "muted", "disabled", "due", "accent", "accent_hover", "on_accent",
                 "paper", "ink", "desk")
THEMES = {name: dict(zip(THEME_COLOURS, colours.split())) for name, colours in {
    "Forest": "#eef2f0 #ffffff #f5f8f7 #e3ebe8 #d5e8e3 #d3dcd9 #b9c6c2 "
              "#0f1b1a #41504d #8b9996 #9a4a00 #0f6b5c #0b5549 #ffffff "
              "#f4f9f6 #06140f #c3d3cb",
    "Ocean": "#eaf1f7 #ffffff #f3f7fb #dde9f3 #cfe2f3 #cfdbe6 #aebfce "
             "#0a1726 #3a4c5e #8696a5 #9a4a00 #14609e #0f4c7e #ffffff "
             "#f3f7fc #041221 #c0d1e2",
    "Rose": "#f8eef0 #ffffff #fcf6f7 #f4e2e6 #f3d6dd #e8d3d8 #d0b3ba "
            "#230f15 #5c3f49 #a48d94 #8a4b00 #a8324f #86263e #ffffff "
            "#fdf4f6 #22060e #e2c8ce",
    "Paper": "#efe5d0 #faf4e6 #f4ecd9 #e8dcc2 #e2d2ae #d9cbae #bfae8c "
             "#261b0e #52432e #9c8c74 #9a3d00 #7a4a1c #5f3913 #ffffff "
             "#faf4e5 #1c1103 #d8c8a5",
    "Dark": "#1b1f1e #262b2a #2d3332 #353d3b #223d38 #3b4442 #586461 "
            "#f4f8f7 #c3cecb #75817e #f7b878 #5cc4ae #7ad4c1 #0d211d "
            "#202726 #f7fffc #111615",
    "Midnight": "#10152a #1a2140 #212a4d #2c3760 #293868 #2f3a63 #4d5b8c "
                "#f5f7ff #c3cbe6 #717ba0 #f5b265 #8fa8ff #abbeff #10152a "
                "#1a1f35 #f8faff #0b0e19",
}.items()}
DARK_THEMES = ("Dark", "Midnight")
DEFAULT_THEME = "Forest"
current = THEMES[DEFAULT_THEME]  # the colours in use


def theme_name():
    return next(name for name, colours in THEMES.items() if colours is current)


def apply_theme(app, name):
    global current
    if name not in THEMES:
        name = DEFAULT_THEME
    current = THEMES[name]
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if name in DARK_THEMES else Qt.ColorScheme.Light)
    palette = QPalette()
    role = QPalette.ColorRole
    for key, roles in {
        "window": (role.Window,),
        "panel": (role.Base, role.Button, role.ToolTipBase),
        "bar": (role.AlternateBase, role.Light),
        "border": (role.Mid, role.Dark),
        "text": (role.WindowText, role.Text, role.ButtonText, role.ToolTipText, role.BrightText),
        "muted": (role.PlaceholderText,),
        "accent": (role.Highlight, role.Link, role.Accent),
        "on_accent": (role.HighlightedText,),
    }.items():
        for one in roles:
            palette.setColor(one, QColor(current[key]))
    for one in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, one, QColor(current["disabled"]))
    app.setPalette(palette)
    app.setStyleSheet(Template(STYLE).substitute(current, arrow=_picture(name, "down", "text"),
                                                  tick=_picture(name, "check", "on_accent")))
    _refresh_icons()


# ---------------------------------------------------------------- icons

# Line drawings on a 24 x 24 grid.
ICONS = {
    "atom": "M5.5 8.250a7.500 3.200 30 1 0 13 7.500a7.500 3.200 30 1 0-13-7.500M18.500 8.250a7.500 3.200-30 1 0-13 7.500"
            "a7.500 3.200-30 1 0 13-7.500M12 3.500a3.200 8.500 0 1 0 0 17a3.200 8.500 0 1 0 0-17M12 12h.1",
    "bars": "M3.500 20h17M6 20v-7M12 20V4.500M18 20V9.500",
    "bulb": "M9 17h6M10 20.500h4M9 17c0-3-3-3.500-3-7.500a6 6 0 0 1 12 0c0 4-3 4.500-3 7.500",
    "clock": "M12 3.500a8.500 8.500 0 1 0 0 17a8.500 8.500 0 1 0 0-17M12 7.500V12l3 2",
    "copy": "M9 9h11v11H9zM15 9V4H4v11h5",
    "paste": "M8 5H5v15h14V5h-3M8.500 3.500h7v3.500h-7zM12 10.500v6M9.500 14l2.500 2.500 2.500-2.500",
    "code": "M8 7l-5 5 5 5M16 7l5 5-5 5M13.500 5l-3 14",
    "columns": "M3.500 9L12 4l8.500 5zM5.500 9v8.500M10 9v8.500M14 9v8.500M18.500 9v8.500M3.500 20h17",
    "flask": "M9.500 3.500h5M10.500 3.500V9.500L5 20h14L13.500 9.500V3.500M7.600 15h8.800",
    "globe": "M12 3.500a8.500 8.500 0 1 0 0 17a8.500 8.500 0 1 0 0-17M3.500 12h17M12 3.500c-5 5-5 12 0 17M12 3.500c5 5 5 12 0 17",
    "heart": "M12 20C5.500 15.500 3.500 12.500 3.500 9a4.500 4.500 0 0 1 8.500-2a4.500 4.500 0 0 1 8.500 2c0 3.500-2 6.500-8.500 11z",
    "music": "M9 17.500V6l10-2v11.500M9 17.500a2.500 2.500 0 1 1-5 0a2.500 2.500 0 1 1 5 0M19 15.500a2.500 2.500 0 1 1-5 0"
             "a2.500 2.500 0 1 1 5 0",
    "scales": "M12 4v16M8 20h8M5 7h14M5 7l-2.500 7h5zM19 7l-2.500 7h5z",
    "star": "M12 3.500l2.600 5.500 6 .8-4.400 4.200 1.100 6-5.300-2.900-5.300 2.900 1.100-6-4.400-4.200 6-.8z",
    "sum": "M17.500 7.500V4.500H6.500L13 12l-6.500 7.500h11v-3",
    "back": "M19 12H5M11 6l-6 6 6 6",
    "bold": "M7 5h6a3.5 3.5 0 0 1 0 7H7zM7 12h7a3.5 3.5 0 0 1 0 7H7z",
    "bullets": "M9.5 6H20M9.5 12H20M9.5 18H20M4.5 6h.2M4.5 12h.2M4.5 18h.2",
    "calendar": "M4 6h16v14H4zM4 10.500h16M8 3.500V7M16 3.500V7",
    "chat": "M4 5h16v11H11l-4.500 4v-4H4z",
    "check": "M5 12.500l4.5 4.500L19 7.5",
    "close": "M6 6l12 12M18 6L6 18",
    "contents": "M4 6h16M9 12h11M9 18h11M4.5 12h.2M4.5 18h.2",
    "down": "M5 9l7 7 7-7",
    "drop": "M12 3.500C12 3.5 6 9.7 6 14a6 6 0 0 0 12 0C18 9.7 12 3.5 12 3.500z",
    "edit": "M4 20l1-4.500L16 4.500l3.5 3.500L8.5 19z",
    "expand": "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
    "find": "M10.5 4a6.5 6.5 0 1 0 0 13a6.5 6.5 0 1 0 0-13M15.5 15.500L20 20",
    "fit_page": "M6 3h12v18H6zM12 7v10M9.5 9.500L12 7l2.5 2.500M9.5 14.500L12 17l2.5-2.5",
    "fit_width": "M4 5v14M20 5v14M7.5 12h9M10 9.500L7.5 12l2.5 2.500M14 9.500l2.5 2.5-2.5 2.5",
    "heading": "M6 5v14M18 5v14M6 12h12",
    "highlight": "M14 4l6 6-8 8H8l-2-2v-4zM4 21h10",
    "home": "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
    "insert": "M6 3h8l4 4v14H6zM12 10v7M8.5 13.500h7",
    "italic": "M10 5h7M7 19h7M14 5l-4 14",
    "key": "M8 11a4 4 0 1 0 0 8a4 4 0 1 0 0-8M11 12.500L19 4.500M15.500 8l2.500 2.500",
    "minus": "M5 12h14",
    "more": "M5.500 12h.2M12 12h.2M18.500 12h.2",
    "next": "M9 5l7 7-7 7",
    "numbers": "M10.5 6H20M10.5 12H20M10.5 18H20M4 5l1.5-1v5M3.8 14.500h2.700l-2.7 4h2.9",
    "pages": "M4 4h6v7H4zM14 4h6v7h-6zM4 14h6v6H4zM14 14h6v6h-6z",
    "palette": "M12 3a9 9 0 1 0 0 18c1.4 0 2-1 1.7-2.100C13.3 17.4 14.2 16.3 15.7 16.300H18a3 3 0 0 0 3-3"
               "C21 7.6 17 3 12 3zM7.3 12h.2M9.5 7.800h.2M14.5 7.500h.2",
    "panel": "M4 5h16v14H4zM14 5v14",
    "play": "M8 5l11 7-11 7z",
    "plus": "M5 12h14M12 5v14",
    "previous": "M15 5l-7 7 7 7",
    "redo": "M16 5l4 4-4 4M20 9H10a5.5 5.5 0 0 0 0 11h3",
    "question": "M12 3.500a8.500 8.500 0 1 0 0 17a8.500 8.500 0 1 0 0-17M9.500 9.700a2.600 2.600 0 1 1 3.700 2.300"
                "c-.8.4-1.200.9-1.200 1.800M12 16.700v.1",
    "reload": "M19 12a7 7 0 1 1-2-5M19 4v4h-4",
    "remove": "M12 3.500a8.500 8.500 0 1 0 0 17a8.500 8.500 0 1 0 0-17M8 12h8",
    "send": "M4 12L20 4l-5 16-3.500-6.500z",
    "settings": "M4 7h8M16 7h4M4 17h4M12 17h8M14 5v4M10 15v4",
    "shrink": "M9 4v5H4M15 4v5h5M15 20v-5h5M9 20v-5H4",
    "stop": "M5 5h14v14H5z",
    "underline": "M7 4v7a5 5 0 0 0 10 0V4M6 20h12",
    "window_maximise": "M5 5h14v14H5z",
    "window_minimise": "M5 12h14",
    "window_restore": "M4.500 8.500h11v11h-11zM8.500 8.500v-4h11v11h-4",
    "undo": "M8 5L4 9l4 4M4 9h10a5.5 5.5 0 0 1 0 11h-3",
    "up": "M5 15l7-7 7 7",
}
_icon_users = {}  # id -> (weak reference, icon name, colour key), so icons follow the theme


def _draw(name, colour, size):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{ICONS[name]}" fill="none" '
           f'stroke="{colour}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    if words.right_to_left() and name in ("back", "play", "send"):  # forward is to the left there
        painter.translate(size, 0)
        painter.scale(-1, 1)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return pixmap


def _picture(theme, icon_name, colour):
    """Style sheets only take pictures from files, so each theme's arrow and tick are kept in temporary ones."""
    global _pictures
    if _pictures is None:
        _pictures = QTemporaryDir()
    path = f"{_pictures.path()}/{theme}-{icon_name}.png"
    _draw(icon_name, current[colour], 32).save(path)
    return path


_pictures = None


def icon(name, colour="text"):
    made = QIcon()
    for size in (20, 25, 30, 40):  # for screens at 100, 125, 150 and 200 %
        made.addPixmap(_draw(name, current[colour], size))
        made.addPixmap(_draw(name, current["disabled"], size), QIcon.Mode.Disabled)
    return made


def set_icon(target, name, colour="text"):
    """Give a button or action an icon that is redrawn whenever the theme changes."""
    _icon_users[id(target)] = weakref.ref(target), name, colour
    target.setIcon(icon(name, colour))


def _refresh_icons():
    for key, (reference, name, colour) in list(_icon_users.items()):
        target = reference()
        if target is None or not shiboken6.isValid(target):
            del _icon_users[key]
        else:
            target.setIcon(icon(name, colour))


def app_icon():
    return QIcon(str(ASSETS / "icon.ico"))


def theme_swatch(name):
    colours = THEMES[name]
    pixmap = QPixmap(40, 40)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(colours["edge"]))
    painter.setBrush(QColor(colours["paper"]))
    painter.drawEllipse(QRectF(1.5, 1.5, 17, 17))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colours["accent"]))
    painter.drawPie(QRectF(2, 2, 16, 16), 270 * 16, 180 * 16)
    painter.end()
    return QIcon(pixmap)


# ---------------------------------------------------------------- painted widgets

COVERS = ("#2f7566", "#3a639f", "#a5485d", "#93622a", "#62519e", "#3d7389")  # given to new courses in turn
COLOURS = dict(zip((*COVERS, "#4d7a2f", "#b4532a", "#b03f7c", "#8a6d1a", "#7d2f2f", "#4b515c"), (
    "Green", "Blue", "Red", "Brown", "Purple", "Teal", "Leaf", "Orange", "Pink", "Mustard", "Maroon", "Graphite")))
# The pictures a course can have. All but the first two are icons from the list above.
SHAPES = {
    "book": "Book", "letter": "Letter", "flask": "Science", "atom": "Physics", "sum": "Maths", "code": "Programming",
    "globe": "Geography", "chat": "Languages", "bars": "Economics", "music": "Music", "palette": "Art",
    "heart": "Health", "scales": "Law", "bulb": "Ideas", "columns": "History", "star": "Star",
}
WITH_LETTER = ("book", "letter")


def course_colour(course):
    """A course's own colour, or else one of the usual ones. Also takes a study time, which belongs to a course."""
    course_id = course["course_id" if "course_id" in course.keys() else "id"]
    return QColor(course["colour"] or COVERS[course_id % len(COVERS)])


def on_colour(colour):
    """White, or near black where white would be hard to read."""
    parts = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in colour.getRgbF()[:3]]
    light = 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    return QColor("#ffffff" if 1.05 / (light + 0.05) >= 3 else "#14181c")


def _picture_of(size, paint):
    """An icon of this many pixels, painted by paint(painter), once for each usual scale so it is never resized."""
    made = QIcon()
    for ratio in (1, 1.25, 1.5, 1.75, 2, 2.5, 3):
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(pixmap.width() / size, pixmap.height() / size)
        painter.setPen(Qt.PenStyle.NoPen)
        paint(painter)
        painter.end()
        made.addPixmap(pixmap)
    return made


def swatch(colour):
    def paint(painter):
        painter.setBrush(QColor(colour))
        painter.drawEllipse(QRectF(1, 1, 18, 18))
    return _picture_of(20, paint)


def course_icon(course, size=20):
    """A small version of the course's cover, for lists."""
    def paint(painter):
        ratio = painter.transform().m11()

        def whole_pixels(*box):  # sharp edges
            return QRectF(*(round(one * ratio) / ratio for one in box))
        if _has_book(course):
            wide = (size - 1) / 1.28
            _paint_book(painter, whole_pixels((size - wide) / 2, 0.5, wide, size - 1), course, whole_pixels)
        else:
            _paint_tile(painter, whole_pixels(1, 1, size - 2, size - 2), course, ratio)
    return _picture_of(size, paint)


def _has_book(course):
    return course["shape"] not in SHAPES or course["shape"] == "book"


def _course_letter(course):
    return course["letter"] or course["name"].strip()[:1].upper()


def _paint_book(painter, book, course, fit=QRectF):
    """A ledger in the course's colour, with its letter on the label. Small ones get a larger label."""
    colour, letter = course_colour(course), _course_letter(course)
    small = book.width() < 26
    corner = min(6, book.width() * 0.14)
    shape = QPainterPath()
    shape.addRoundedRect(book, corner, corner)
    spine = fit(book.x(), book.y(), book.width() * 0.16, book.height())
    back = QPainterPath()
    back.addRect(spine)
    painter.fillPath(shape, colour)
    painter.fillPath(shape.intersected(back), colour.darker(150))
    left, top, wide, high = (0.24, 0.13, 0.68, 0.56) if small else (0.30, 0.18, 0.56, 0.46)
    label = fit(book.x() + book.width() * left, book.y() + book.height() * top,
                book.width() * wide, book.height() * high)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#fff8ea"))
    painter.drawRoundedRect(label, corner / 2, corner / 2)
    font = QFont("Georgia")
    font.setBold(small)
    font.setPixelSize(max(6, round(label.height() * ((0.84 if small else 0.72) if len(letter) == 1 else 0.5))))
    painter.setFont(font)
    painter.setPen(QColor("#2a2118") if colour.lightnessF() > 0.7 else colour.darker(170))
    painter.drawText(label, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip, letter)


def _paint_tile(painter, box, course, ratio):
    """A rounded square in the course's colour, with its picture or its letter."""
    colour, side = course_colour(course), box.width()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(colour)
    painter.drawRoundedRect(box, side * 0.2, side * 0.2)
    if course["shape"] == "letter":
        text = _course_letter(course)
        font = QFont("Segoe UI")
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(max(6, round(side * (0.62 if len(text) == 1 else 0.46))))
        painter.setFont(font)
        painter.setPen(on_colour(colour))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        return
    inside = box.adjusted(side * 0.17, side * 0.17, -side * 0.17, -side * 0.17)
    picture = _draw(course["shape"], on_colour(colour).name(), round(inside.width() * ratio))
    painter.drawPixmap(inside, picture, QRectF(picture.rect()))


class Cover(QWidget):
    """A course's picture: a small ledger with a letter on its label, or a tile with another picture."""

    def __init__(self, width=54):
        super().__init__()
        self.course = None
        self.setFixedSize(width, round(width * 1.28))

    def set_course(self, course):
        self.course = {name: course[name] for name in ("id", "name", "colour", "letter", "shape")}
        self.update()

    def paintEvent(self, _):
        if self.course is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if _has_book(self.course):
            _paint_book(painter, QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.course)
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        side = self.width() - 1
        _paint_tile(painter, QRectF(0.5, (self.height() - side) / 2, side, side), self.course,
                    self.devicePixelRatioF())


class Progress(QWidget):
    """A thin bar showing how far into the material you are."""

    def __init__(self):
        super().__init__()
        self.share = 0.0
        self.setFixedHeight(6)

    def set_share(self, share):
        self.share = min(1.0, max(0.0, share))
        self.setAccessibleName(t("{share} of the material", share=f"{self.share:.0%}"))
        self.setToolTip(self.accessibleName())
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(current["edge"]))
        painter.drawRoundedRect(self.rect(), 3, 3)
        painter.setBrush(QColor(current["accent"]))
        if self.share:
            wide = max(6, self.width() * self.share)
            painter.drawRoundedRect(QRectF(self.width() - wide if words.right_to_left() else 0, 0, wide, 6), 3, 3)


class WeekChart(QWidget):
    """Time studied on each of the last seven days. Hover for the exact figure."""

    LABELS = 20  # height of the row of day names

    def __init__(self, describe):
        super().__init__()
        self.describe = describe  # turns seconds into words
        self.days = []            # [(date, seconds)], oldest first
        self.setMinimumSize(250, 104)
        self.setMouseTracking(True)

    def set_days(self, days):
        self.days = days
        self.setAccessibleName(t("Last 7 days"))
        self.setAccessibleDescription(", ".join(f"{t(f'{day:%A}')}: {self.describe(seconds)}" for day, seconds in days))
        self.update()

    def _column(self, index):
        width = self.width() / len(self.days)
        if words.right_to_left():
            index = len(self.days) - 1 - index
        return QRectF(index * width, 0, width, self.height())

    def paintEvent(self, _):
        if not self.days:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        floor = self.height() - self.LABELS
        most = max(max(seconds for _, seconds in self.days), 1)
        for index, (day, seconds) in enumerate(self.days):
            column, today = self._column(index), index == len(self.days) - 1
            if seconds:
                wide = min(22, column.width() - 6)
                tall = max(3, (floor - 4) * seconds / most)
                bar = QRectF(column.center().x() - wide / 2, floor - tall, wide, tall)
                painter.save()
                painter.setClipRect(bar)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(current["accent"]))
                painter.drawRoundedRect(bar.adjusted(0, 0, 0, 4), 4, 4)  # rounded top, flat foot
                painter.restore()
            font = QFont(self.font())
            font.setPointSizeF(8.5)
            font.setBold(today)
            painter.setFont(font)
            painter.setPen(QColor(current["text" if today else "muted"]))
            name = t("Today") if today else t(f"{day:%a}")
            if painter.fontMetrics().horizontalAdvance(name) > column.width():
                name = t(f"{day:%a}")
            painter.drawText(QRectF(column.x(), floor + 3, column.width(), self.LABELS - 3),
                             Qt.AlignmentFlag.AlignCenter, name)
        painter.setPen(QColor(current["edge"]))
        painter.drawLine(QPointF(0, floor + 0.5), QPointF(self.width(), floor + 0.5))

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and self.days:
            index = next((number for number in range(len(self.days))
                          if self._column(number).contains(QPointF(event.pos()))), 0)
            day, seconds = self.days[index]
            text = self.describe(seconds) if seconds else t("No sessions")
            QToolTip.showText(event.globalPos(), f"{t(f'{day:%A}')}: {text}", self, self._column(index).toRect())
            return True
        return super().event(event)


def draw_tick(painter, centre, ticked):
    """A round tick box."""
    painter.setPen(QPen(QColor(current["accent" if ticked else "muted"]), 1.5))
    painter.setBrush(QColor(current["accent" if ticked else "panel"]))
    painter.drawEllipse(centre, 8, 8)
    if ticked:
        painter.setPen(QPen(QColor(current["on_accent"]), 2))
        painter.drawPolyline([centre + QPointF(-3.5, 0), centre + QPointF(-1, 3), centre + QPointF(4, -3)])


class SessionDelegate(QStyledItemDelegate):
    """Draws one past session: its title, when it was, and whether the report is done."""

    HEIGHT = 58
    picking = False  # while several can be ticked, each has a tick box
    TITLE, FACTS, DUE = (Qt.ItemDataRole.UserRole + number for number in (1, 2, 3))

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(option.rect).adjusted(6, 3, -6, -3)
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            chosen = option.state & QStyle.StateFlag.State_Selected
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(current["selected" if chosen else "hover"]))
            painter.drawRoundedRect(box, 7, 7)
        due = index.data(self.DUE)
        status = t("To write") if due else t("Done")
        small, bold = QFont(option.font), QFont(option.font)
        small.setPointSizeF(9.5)
        bold.setWeight(QFont.Weight.DemiBold)
        inside = box.adjusted(12, 6, -12, -6)
        if self.picking:
            right = words.right_to_left()
            draw_tick(painter, QPointF(inside.right() - 8 if right else inside.left() + 8, box.center().y()),
                      bool(option.state & QStyle.StateFlag.State_Selected))
            inside.adjust(0 if right else 28, 0, -28 if right else 0, 0)
        painter.setFont(small)
        wide = painter.fontMetrics().horizontalAdvance(status) + 4
        painter.setPen(QColor(current["due" if due else "muted"]))
        painter.drawText(inside, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, status)
        painter.setPen(QColor(current["muted"]))
        facts = painter.fontMetrics().elidedText(index.data(self.FACTS), Qt.TextElideMode.ElideRight,
                                                 int(inside.width()))
        painter.drawText(inside, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, facts)
        painter.setFont(bold)
        painter.setPen(QColor(current["text"]))
        title = painter.fontMetrics().elidedText(index.data(self.TITLE), Qt.TextElideMode.ElideRight,
                                                 int(inside.width() - wide - 10))
        painter.drawText(inside, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, title)
        painter.restore()
