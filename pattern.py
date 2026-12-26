"""The geometric pattern behind the app, made the way old tilework was: polygons that touch, with lines crossing at
the middle of every edge. Where the lines meet they form stars and straps."""

from math import cos, pi, radians, sin, sqrt

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

import look

OCTAGON, HEXAGON, TWELVE = (1 + sqrt(2)) / 2, sqrt(3) / 2, 1 + sqrt(3) / 2  # from the centre to an edge of length 1
THIRD = sqrt(3) / 6

# A tiling is the width and height of the part that repeats, and its polygons, the largest first: how many edges, the
# distance to an edge, the direction of the first edge in degrees, and the centres.
EIGHTS = (2 * OCTAGON, 2 * OCTAGON, ((8, OCTAGON, 0, ((0, 0),)), (4, 0.5, 45, ((OCTAGON, OCTAGON),))))
SIXES = (2 * HEXAGON, 3, ((6, HEXAGON, 0, ((0, 0), (HEXAGON, 1.5))),))
_up, _side = TWELVE / sqrt(3), TWELVE * sqrt(3)
TWELVES = (2 * TWELVE, 2 * _side, (
    (12, TWELVE, 0, ((0, 0), (TWELVE, _side))),
    (3, THIRD, 90, ((TWELVE, _up), (0, _side + _up))),
    (3, THIRD, 30, ((0, 2 * _up), (TWELVE, _side + 2 * _up)))))

# Each pattern: its name, its tiling, and the angle between the lines and the edges they cross.
PATTERNS = {
    "stars": ("Eight-pointed stars", EIGHTS, 45),
    "interlace": ("Interlace", EIGHTS, 67.5),
    "hexagons": ("Six-pointed stars", SIXES, 60),
    "twelve": ("Twelve-pointed stars", TWELVES, 67.5),
}
OF_THEME = {"Forest": "interlace", "Ocean": "hexagons", "Rose": "stars", "Paper": "twelve", "Dark": "stars",
            "Midnight": "twelve"}
SIZES = {"small": ("Small", 64), "medium": ("Medium", 96), "large": ("Large", 144)}  # across the largest star
STRENGTHS = {"faint": ("Faint", 0.10), "medium": ("Medium", 0.17), "strong": ("Strong", 0.26)}


def _star(edges, distance, first, centre, angle):
    """The figure that the crossing lines form in one polygon: its points are in the middle of the edges."""
    angle, half = radians(angle), pi / edges
    inner = distance * cos(angle) / cos(angle - half)
    return QPolygonF([QPointF(centre[0] + (inner if number % 2 else distance) * cos(radians(first) + number * half),
                              centre[1] + (inner if number % 2 else distance) * sin(radians(first) + number * half))
                      for number in range(2 * edges)])


def tile(name, size, colour):
    """The part that repeats, with its largest star `size` pixels wide."""
    _, (width, height, polygons), angle = PATTERNS[name]
    scale = size / (2 * polygons[0][1])
    pixmap = QPixmap(max(1, round(width * scale)), max(1, round(height * scale)))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(pixmap.width() / width, pixmap.height() / height)
    stars = [(kind == 0, _star(edges, distance, first, (x + right * width, y + down * height), angle))
             for kind, (edges, distance, first, centres) in enumerate(polygons) for x, y in centres
             for right in (-1, 0, 1) for down in (-1, 0, 1)]

    def shade(strength):
        shaded = QColor(colour)
        shaded.setAlphaF(strength)
        return shaded
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(shade(0.22))
    for largest, star in stars:
        if largest:
            painter.drawPolygon(star)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    strap = size / scale * 0.055
    for wide, strength in ((strap, 1), (strap - 2 * max(1.0, size / 90) / scale, 0.38)):  # two lines and what is between
        if wide > 0:
            painter.setPen(QPen(shade(strength), wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
                                Qt.PenJoinStyle.MiterJoin))
            for _, star in stars:
                painter.drawPolygon(star)
    painter.end()
    return pixmap


def chosen(store):
    """The pattern to show now, or nothing, with its size and strength."""
    name = store.setting("pattern", "theme")
    if name == "theme":
        name = OF_THEME[look.theme_name()]
    size, strength = store.setting("pattern_size", "medium"), store.setting("pattern_strength", "medium")
    return (name if name in PATTERNS else "", SIZES.get(size, SIZES["medium"])[1],
            STRENGTHS.get(strength, STRENGTHS["medium"])[1])


def swatch(name):
    """A small sample for a button."""
    pixmap = QPixmap(88, 56)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(QColor(look.current["window"]))
    if name in PATTERNS:
        painter = QPainter(pixmap)
        painter.scale(0.5, 0.5)
        painter.drawTiledPixmap(QRectF(0, 0, 88, 56), tile(name, 52, look.current["accent"]), QPointF(-44 % 52, 0))
        painter.end()
    return QIcon(pixmap)


class Backdrop(QWidget):
    """Lies behind all screens. Panels and pages cover it, so text to read is never on the pattern."""

    FADE = 150  # it is weaker at the top, where the titles are

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.made = None, None

    def paintEvent(self, event):
        painter = QPainter(self)
        window = QColor(look.current["window"])
        painter.fillRect(event.rect(), window)
        name, size, strength = chosen(self.store)
        if not name:
            return
        ratio = self.devicePixelRatioF()
        key = name, round(size * ratio), look.current["accent"]
        if self.made[0] != key:
            self.made = key, tile(*key)
        painter.save()
        painter.setOpacity(strength)
        painter.scale(1 / ratio, 1 / ratio)
        painter.drawTiledPixmap(QRectF(0, 0, self.width() * ratio, self.height() * ratio), self.made[1], QPointF())
        painter.restore()
        fade = QLinearGradient(0, 0, 0, self.FADE)
        for at, cover in ((0, 0.7), (0.6, 0.6), (1, 0)):
            window.setAlphaF(cover)
            fade.setColorAt(at, window)
        painter.fillRect(QRectF(0, 0, self.width(), self.FADE), fade)
