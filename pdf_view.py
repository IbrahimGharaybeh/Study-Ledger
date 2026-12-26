"""The built-in PDF viewer: themed pages, text selection, search, contents, thumbnails and links."""

import re
import threading
import time
from bisect import bisect_right

import numpy as np
from PySide6.QtCore import QEvent, QFile, QIODevice, QModelIndex, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QCursor, QDesktopServices, QGuiApplication, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut,
)
from PySide6.QtPdf import QPdfBookmarkModel, QPdfDocument, QPdfLinkModel
from PySide6.QtWidgets import (
    QAbstractScrollArea, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QSpinBox, QSplitter, QStackedWidget, QToolBar, QToolTip, QTreeView, QVBoxLayout, QWidget,
)

from look import set_icon
from words import t

GAP = 14                    # pixels between pages
MIN_ZOOM, MAX_ZOOM = 0.2, 6
MAX_PIXELS = 12_000_000     # larger pages are drawn at this size and stretched
KEEP_PAGES = 8              # drawn pages kept in memory
THUMBNAIL = QSize(120, 160)
TEXT_STRENGTH = 1.6         # above 1 makes grey and thin text bolder; white stays white


def recolour(image, paper, ink):
    """White becomes the paper colour and black the ink; in dark themes other colours keep their hue."""
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    pixels = np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    pixels = pixels[:, :image.width() * 4].reshape(image.height(), image.width(), 4)
    high = np.array([paper.blue(), paper.green(), paper.red()], np.float32)
    low = np.array([ink.blue(), ink.green(), ink.red()], np.float32)
    steps = (np.arange(256, dtype=np.float32) / 255) ** TEXT_STRENGTH
    if paper.lightness() > ink.lightness():
        for channel in range(3):
            table = (low[channel] + (high[channel] - low[channel]) * steps + 0.5).astype(np.uint8)
            pixels[:, :, channel] = table[pixels[:, :, channel]]
    else:
        # new = low + light * (high - low) + (colour - light): brightness flips, the hue stays
        light = np.array([0.114, 0.587, 0.299], np.float32)
        matrix = np.eye(3, dtype=np.float32) + np.outer(light, (high - low) / 255 - 1)
        for top in range(0, len(pixels), 256):  # in strips, to use little memory
            strip = pixels[top:top + 256, :, :3]
            strip[:] = np.clip((steps * 255)[strip] @ matrix + low + 0.5, 0, 255)
    return image


class Renderer(QObject):
    """Draws pages on a background thread, so scrolling never waits."""

    done = Signal(object, QImage)

    def __init__(self, document):
        super().__init__()
        self.document = document
        self.wanted = []
        self.ready = threading.Condition()
        self.running = True
        self.thread_ = threading.Thread(target=self._run, daemon=True)
        self.thread_.start()

    def want(self, jobs):
        """Replaces the waiting jobs, so pages already scrolled past are skipped."""
        with self.ready:
            self.wanted = list(jobs)
            self.ready.notify()

    def stop(self):
        with self.ready:
            self.running = False
            self.ready.notify()
        self.thread_.join()

    def _run(self):
        while True:
            with self.ready:
                while self.running and not self.wanted:
                    self.ready.wait()
                if not self.running:
                    return
                job = self.wanted.pop(0)
            _, page, size, colours = job
            image = QImage(size, QImage.Format.Format_RGB32)
            image.fill(QColor("white"))
            painter = QPainter(image)
            painter.drawImage(0, 0, self.document.render(page, size))
            painter.end()
            if colours:
                image = recolour(image, *colours)
            self.done.emit(job, image)


class PageView(QAbstractScrollArea):
    """All pages in one continuous column."""

    page_changed = Signal(int)
    zoom_changed = Signal()
    quoted = Signal(str, int)
    selected = Signal()  # some text was selected, or no longer is
    thumbnail = Signal(int, QImage)

    def __init__(self):
        super().__init__()
        self.document = QPdfDocument(self)
        self.file = QFile(self)  # opened by us, so that close() really releases it
        self.links = QPdfLinkModel(self)
        self.links.setDocument(self.document)
        self.renderer = None
        self.sizes, self.tops = [], []
        self.images = {}           # page -> (job, image)
        self.thumbnails_wanted = []
        self.mode, self.zoom = "width", 1.0
        self.scale = 1.0           # pixels per PDF point
        self.current = 0
        self.moving = False        # we are scrolling, not the reader
        self.laying_out = False
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.colours = None
        self.desk = QColor("#888888")
        self.select_colour = QColor(80, 140, 255, 90)
        self.texts = {}
        self.anchor = self.caret = None   # selection ends: (page, character)
        self.matches, self.match = {}, None   # page -> [(first character, length)], (page, first character)
        self.box_cache = {}
        self.press_link = None
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("PDF pages")
        self.viewport().setMouseTracking(True)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)

        self.popup = QFrame(self.viewport())
        self.popup.setObjectName("panel")
        box = QHBoxLayout(self.popup)
        box.setContentsMargins(4, 4, 4, 4)
        for text, action in ((t("Copy"), self.copy), (t("Add to report"), self.quote)):
            widget = QPushButton(text)
            widget.setCursor(Qt.CursorShape.ArrowCursor)
            widget.clicked.connect(lambda _=False, action=action: action())
            box.addWidget(widget)
        self.popup.hide()

    # ---- opening and closing

    def open(self, path):
        self.close_file()
        self.file.setFileName(str(path))
        if not self.file.open(QIODevice.OpenModeFlag.ReadOnly):
            return False
        self.document.load(self.file)
        if self.document.error() != QPdfDocument.Error.None_ or not self.document.pageCount():
            self.close_file()
            return False
        self.sizes = [self.document.pagePointSize(page) for page in range(self.document.pageCount())]
        self.renderer = Renderer(self.document)
        self.renderer.done.connect(self._drawn, Qt.ConnectionType.QueuedConnection)
        self.mode = "width"
        self._lay_out()
        return True

    def close_file(self):
        if self.renderer:
            self.renderer.done.disconnect(self._drawn)
            self.renderer.stop()
            self.renderer = None
        self.sizes, self.tops, self.images, self.texts = [], [], {}, {}
        self.thumbnails_wanted = []
        self.matches, self.match, self.box_cache = {}, None, {}
        self.current = 0
        self.clear_selection()
        self.document.close()
        self.file.close()

    # ---- layout, zoom and position

    def _lay_out(self):
        """Showing or hiding a scroll bar resizes the view, so repeat until the size settles."""
        self.moving, self.laying_out = True, True
        for _ in range(3):
            room = self.viewport().size()
            self._measure(room)
            if room == self.viewport().size():
                break
        self.moving, self.laying_out = False, False
        self.zoom_changed.emit()

    def _measure(self, room):
        if not self.sizes:
            return
        dots = self.logicalDpiX() / 72
        page = self.sizes[self.current]
        if self.mode == "width":
            self.zoom = (room.width() - 2 * GAP) / max(size.width() for size in self.sizes) / dots
        elif self.mode == "page":
            self.zoom = min((room.width() - 2 * GAP) / page.width(), (room.height() - 2 * GAP) / page.height()) / dots
        self.zoom = min(MAX_ZOOM, max(MIN_ZOOM, self.zoom))
        self.scale = self.zoom * dots
        self.tops, top = [], GAP
        for size in self.sizes:
            self.tops.append(top)
            top += round(size.height() * self.scale) + GAP
        width = round(max(size.width() for size in self.sizes) * self.scale) + 2 * GAP
        for bar, total, seen in ((self.verticalScrollBar(), top, room.height()),
                                 (self.horizontalScrollBar(), width, room.width())):
            bar.setRange(0, max(0, total - seen))
            bar.setPageStep(max(1, seen - 40))
            bar.setSingleStep(48)

    def place(self):
        """The current page, and how far the top of the window is down that page (0 to 1)."""
        if not self.sizes:
            return 0, 0.0
        top = self.tops[self.current] - GAP
        return self.current, (self.verticalScrollBar().value() - top) / (self.sizes[self.current].height() * self.scale)

    def go(self, page, down=0.0):
        if not self.sizes:
            return
        self.current = min(max(page, 0), len(self.sizes) - 1)
        self.moving = True
        self.verticalScrollBar().setValue(round(
            self.tops[self.current] - GAP + down * self.sizes[self.current].height() * self.scale))
        self.moving = False
        self.page_changed.emit(self.current)
        self._refresh()

    def go_to_point(self, page, point):
        self.go(page, max(0, point.y() - 12) / self.sizes[page].height())

    def _scrolled(self, value):
        self.popup.hide()
        if self.sizes and not self.moving:
            bar = self.verticalScrollBar()
            if value == bar.maximum():
                page = len(self.sizes) - 1
            else:
                line = value + self.viewport().height() * 0.35 if value else 0
                page = max(0, bisect_right(self.tops, line) - 1)
            if page != self.current:
                self.current = page
                self.page_changed.emit(page)
        self._refresh()

    def _keep(self, change):
        page, down = self.place()
        change()
        self._lay_out()
        self.go(page, down)

    def set_mode(self, mode):
        self._keep(lambda: setattr(self, "mode", mode))
        if mode == "page":
            self.go(self.current)

    def set_zoom(self, zoom, at=None):
        """Zooms around `at`, so the spot under the mouse stays put."""
        if not self.sizes:
            return
        at = at or QPointF(self.viewport().width() / 2, 0)
        page, point = self._locate(at)
        self.mode, self.zoom = "custom", min(MAX_ZOOM, max(MIN_ZOOM, zoom))
        self._lay_out()
        self.moving = True
        rect = self._page_rect(page)
        self.verticalScrollBar().setValue(round(
            self.verticalScrollBar().value() + rect.y() + point.y() * self.scale - at.y()))
        self.horizontalScrollBar().setValue(round(
            self.horizontalScrollBar().value() + rect.x() + point.x() * self.scale - at.x()))
        self.moving = False
        self.popup.hide()
        self._refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.sizes and not self.laying_out:
            self._keep(lambda: None)

    def _page_rect(self, page):
        size = self.sizes[page]
        width = round(size.width() * self.scale)
        left = max(GAP, (self.viewport().width() - width) // 2) - self.horizontalScrollBar().value()
        return QRectF(left, self.tops[page] - self.verticalScrollBar().value(),
                      width, round(size.height() * self.scale))

    def _locate(self, position):
        """The page nearest to a spot in the window, and the point on it in PDF units."""
        page = max(0, bisect_right(self.tops, position.y() + self.verticalScrollBar().value()) - 1)
        rect = self._page_rect(page)
        return page, QPointF((position.x() - rect.x()) / self.scale, (position.y() - rect.y()) / self.scale)

    def visible(self):
        if not self.sizes:
            return range(0)
        top = self.verticalScrollBar().value()
        first = max(0, bisect_right(self.tops, top) - 1)
        last = max(first, bisect_right(self.tops, top + self.viewport().height()) - 1)
        return range(first, last + 1)

    # ---- drawing

    def set_colours(self, colours, desk, select):
        self.colours = colours
        self.desk = QColor(desk)
        self.select_colour = QColor(select)
        self.select_colour.setAlpha(80)
        self._refresh()

    def _job(self, page):
        size = self.sizes[page]
        factor = self.scale * self.devicePixelRatioF()
        pixels = size.width() * size.height() * factor ** 2
        if pixels > MAX_PIXELS:
            factor *= (MAX_PIXELS / pixels) ** 0.5
        return ("page", page, QSize(max(1, round(size.width() * factor)), max(1, round(size.height() * factor))),
                self.colours)

    def _refresh(self):
        """Ask for the pages on screen, then their neighbours, then thumbnails."""
        self.viewport().update()
        if not self.renderer:
            return
        seen = self.visible()
        near = [*seen, seen[-1] + 1, seen[0] - 1]
        jobs = [self._job(page) for page in near if 0 <= page < len(self.sizes)]
        jobs = [job for job in jobs if self.images.get(job[1], (None,))[0] != job]
        for page in self.thumbnails_wanted:
            size = self.sizes[page].scaled(THUMBNAIL * self.devicePixelRatioF(), Qt.AspectRatioMode.KeepAspectRatio)
            jobs.append(("thumbnail", page, size.toSize().expandedTo(QSize(1, 1)), self.colours))
        self.renderer.want(jobs)

    def want_thumbnails(self, pages):
        self.thumbnails_wanted = list(pages)
        self._refresh()

    def _drawn(self, job, image):
        kind, page, _, colours = job
        if page >= len(self.sizes) or colours != self.colours:
            return
        if kind == "thumbnail":
            if page in self.thumbnails_wanted:
                self.thumbnails_wanted.remove(page)
            self.thumbnail.emit(page, image)
            return
        self.images[page] = (job, image)
        while len(self.images) > max(KEEP_PAGES, len(self.visible()) + 2):
            del self.images[max(self.images, key=lambda other: abs(other - self.current))]
        self.viewport().update()

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(event.rect(), self.desk)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        selection = self._selection_pages()
        for page in self.visible():
            rect = self._page_rect(page)
            for spread in (5, 3, 1):  # a soft shadow
                painter.fillRect(rect.adjusted(-spread, 0, spread, spread + 1), QColor(0, 0, 0, 12))
            job, image = self.images.get(page, (None, None))
            if image is not None and job[3] == self.colours:
                painter.drawImage(rect, image)
            else:
                painter.fillRect(rect, self.colours[0] if self.colours else QColor("white"))
            painter.setPen(QColor(0, 0, 0, 45))
            painter.drawRect(rect.adjusted(-1, -1, 0, 0))
            for start, length in self.matches.get(page, ()):
                colour = QColor(255, 130, 0, 150) if (page, start) == self.match else QColor(240, 180, 20, 90)
                for box in self.boxes(page, start, length):
                    painter.fillRect(self._on_screen(rect, box), colour)
            if page in selection:
                start, end = selection[page]
                if end > start:
                    for shape in self.document.getSelectionAtIndex(page, start, end - start).bounds():
                        painter.fillRect(self._on_screen(rect, shape.boundingRect()), self.select_colour)
        painter.end()

    def boxes(self, page, start, length):
        key = page, start, length
        if key not in self.box_cache:
            self.box_cache[key] = [shape.boundingRect()
                                   for shape in self.document.getSelectionAtIndex(page, start, length).bounds()]
        return self.box_cache[key]

    def _on_screen(self, rect, box):
        return QRectF(rect.x() + box.x() * self.scale, rect.y() + box.y() * self.scale,
                      box.width() * self.scale, box.height() * self.scale)

    # ---- selecting text

    # Positions come from the PDF engine, never from Python string lengths: the two disagree on maths symbols
    # such as 𝑥, which the engine counts as two characters.

    def _page_text(self, page):
        """(number of characters on the page, boxes around its lines)"""
        if page not in self.texts:
            found = self.document.getAllText(page)
            self.texts[page] = found.endIndex(), [shape.boundingRect() for shape in found.bounds()]
        return self.texts[page]

    def _character(self, page, point):
        """The text position nearest to a point, also when it is beside or between lines."""
        _, lines = self._page_text(page)
        if not lines:
            return None

        def distance(line):
            across = max(line.left() - point.x(), 0, point.x() - line.right())
            down = max(line.top() - point.y(), 0, point.y() - line.bottom())
            return across + 10 * down

        line = min(lines, key=distance)
        middle = line.center().y()
        start = QPointF(line.left() + 0.5, middle)
        whole = self.document.getSelection(page, start, QPointF(line.right() + 3, middle))
        if point.x() <= line.left() + 1:
            return whole.startIndex() if whole.isValid() else None
        if point.x() >= line.right() - 1:
            return whole.endIndex() if whole.isValid() else None
        part = self.document.getSelection(page, start, QPointF(point.x(), middle))
        return part.endIndex() if part.isValid() else whole.startIndex() if whole.isValid() else None

    def _selection_pages(self):
        """{page: (first character, end character)}"""
        if not self.sizes or self.anchor is None or self.caret is None or self.anchor == self.caret:
            return {}
        (first, start), (last, end) = sorted((self.anchor, self.caret))
        return {page: (start if page == first else 0, end if page == last else self._page_text(page)[0])
                for page in range(first, last + 1)}

    def selected_text(self):
        parts = [self.document.getSelectionAtIndex(page, start, end - start).text()
                 for page, (start, end) in self._selection_pages().items() if end > start]
        return "\n".join(parts).replace("\r\n", "\n").strip()

    def clear_selection(self):
        self.anchor = self.caret = None
        self.popup.hide()
        self.viewport().update()
        self.selected.emit()

    def select_all(self):
        last = len(self.sizes) - 1
        self.anchor, self.caret = (0, 0), (last, self._page_text(last)[0])
        self.viewport().update()
        self.selected.emit()

    def copy(self):
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)
        self.popup.hide()

    def quote(self):
        text = self.selected_text()
        if text:
            page = min(self.anchor, self.caret)[0]
            self.quoted.emit(" ".join(text.split()), page + 1)
        self.clear_selection()

    def _show_popup(self, position):
        self.popup.adjustSize()
        room = self.viewport().size()
        x = min(max(4, position.x() - self.popup.width() / 2), room.width() - self.popup.width() - 4)
        y = position.y() + 16
        if y + self.popup.height() > room.height():
            y = position.y() - self.popup.height() - 16
        self.popup.move(int(x), int(max(4, y)))
        self.popup.show()
        self.popup.raise_()

    # ---- links, mouse and keyboard

    def _link(self, position):
        if not self.sizes:
            return None
        page, point = self._locate(position)
        self.links.setPage(page)
        link = self.links.linkAt(point)
        return link if link.isValid() or not link.url().isEmpty() else None

    def follow(self, link):
        if link.isValid():
            self.go_to_point(link.page(), link.location())
        elif link.url().scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(link.url())

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.sizes:
            return
        self.press_link = self._link(event.position())
        page, point = self._locate(event.position())
        character = self._character(page, point)
        extend = event.modifiers() & Qt.KeyboardModifier.ShiftModifier and self.anchor
        if not extend:
            self.clear_selection()
            self.anchor = None if character is None else (page, character)
        self.caret = None if character is None else (page, character)
        self.viewport().update()

    def mouseMoveEvent(self, event):
        position = event.position()
        if event.buttons() & Qt.MouseButton.LeftButton and self.sizes:
            page, point = self._locate(position)
            character = self._character(page, point)
            if character is not None:
                self.anchor = self.anchor or (page, character)
                self.caret = (page, character)
                self.viewport().update()
            if position.y() < 0 or position.y() > self.viewport().height():
                bar = self.verticalScrollBar()
                bar.setValue(bar.value() + (-30 if position.y() < 0 else 30))
            return
        link = self._link(position)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if link else Qt.CursorShape.IBeamCursor)
        if link and not link.isValid():
            QToolTip.showText(QCursor.pos(), link.url().toString(), self)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.selected_text():
            self._show_popup(event.position())
        elif self.press_link and self._link(event.position()):
            self.follow(self.press_link)
        self.press_link = None
        self.selected.emit()

    def mouseDoubleClickEvent(self, event):
        page, point = self._locate(event.position())
        character = self._character(page, point)
        if character is None:
            return
        count = self._page_text(page)[0]

        def in_word(position):
            text = self.document.getSelectionAtIndex(page, position, 1).text()
            return not text or text.isalnum()  # half of a maths symbol comes back empty

        # `character` is a gap between letters, so the click was on the letter before or after it.
        after = character < count and any(box.left() <= point.x() < box.right()
                                          for box in self.boxes(page, character, 1))
        start = end = min(max(0, character if after else character - 1), count - 1)
        while start > 0 and in_word(start) and in_word(start - 1):
            start -= 1
        while end < count and in_word(end):
            end += 1
        self.anchor, self.caret = (page, start), (page, end)
        self.press_link = None
        self.viewport().update()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom * 1.2 ** (event.angleDelta().y() / 120), event.position())
        else:
            super().wheelEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        chosen = bool(self.selected_text())
        for text, action in ((t("Copy"), self.copy), (t("Add to report"), self.quote)):
            menu.addAction(text, action).setEnabled(chosen)
        menu.exec(event.globalPos())

    def keyPressEvent(self, event):
        bar, key = self.verticalScrollBar(), event.key()
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy()
        elif event.matches(QKeySequence.StandardKey.SelectAll) and self.sizes:
            self.select_all()
        elif key == Qt.Key.Key_Space:
            back = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            bar.setValue(bar.value() + (-1 if back else 1) * bar.pageStep())
        elif key == Qt.Key.Key_Home:
            bar.setValue(0)
        elif key == Qt.Key.Key_End:
            bar.setValue(bar.maximum())
        elif key == Qt.Key.Key_Left and not self.horizontalScrollBar().maximum():
            self.go(self.current - 1)
        elif key == Qt.Key.Key_Right and not self.horizontalScrollBar().maximum():
            self.go(self.current + 1)
        else:
            super().keyPressEvent(event)


class PdfPane(QWidget):
    """The page view with its toolbar, search bar and side panel."""

    quoted = Signal(str, int)

    def __init__(self, store, theme):
        super().__init__()
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # previous is left, like the arrow keys
        self.store = store
        self.theme = theme
        self.view = PageView()
        self.target = None  # place being restored, until the window has its final size
        self.view.quoted.connect(self.quoted)

        # toolbar
        bar = QToolBar()
        bar.setObjectName("top")
        bar.setIconSize(QSize(20, 20))
        self.contents_action = self._toggle(bar, "contents", t("Table of contents"), lambda on: self._side(0, on),
                                            t("Contents"))
        self.pages_action = self._toggle(bar, "pages", t("Small pictures of every page"), lambda on: self._side(1, on),
                                         t("Pages"))
        bar.addSeparator()
        self._tool(bar, "previous", t("Previous page (Left)"), lambda: self.go(self.page() - 1))
        self.number = QSpinBox()
        self.number.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.number.setKeyboardTracking(False)
        self.number.setAccessibleName(t("Page number"))
        self.total = QLabel()
        self.total.setObjectName("muted")
        bar.addWidget(self.number)
        bar.addWidget(self.total)
        self._tool(bar, "next", t("Next page (Right)"), lambda: self.go(self.page() + 1))
        bar.addSeparator()
        self._tool(bar, "minus", t("Zoom out (Ctrl+−, or Ctrl and the mouse wheel)"), lambda: self.zoom(1 / 1.2))
        self._tool(bar, "plus", t("Zoom in (Ctrl++, or Ctrl and the mouse wheel)"), lambda: self.zoom(1.2))
        self.fit = self._tool(bar, "fit_page", t("Fit page (Ctrl+0)"), self._fit)
        bar.addSeparator()
        self.find_action = self._tool(bar, "find", t("Find in this PDF (Ctrl+F)"), self.find, t("Find"))
        self.original = self._toggle(bar, "drop",
                                     t("True colours: show the PDF's own colours, for example for photos"),
                                     self._original, t("True colours"))
        self.original.blockSignals(True)  # set_theme uses it at the end, when everything is there
        self.original.setChecked(store.setting("original_pdf_colours") == "yes")
        self.original.blockSignals(False)
        self.bar = bar

        # search
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Find in this PDF"))
        self.query.setAccessibleName(t("Find in this PDF"))
        self.query.installEventFilter(self)
        self.found = QLabel()
        self.found.setObjectName("muted")
        self.find_bar = QWidget()
        box = QHBoxLayout(self.find_bar)
        box.setContentsMargins(8, 6, 8, 6)
        box.addWidget(self.query, 1)
        box.addWidget(self.found)
        for icon, hint, action in (("up", t("Previous match"), lambda: self.step(-1)),
                                   ("down", t("Next match"), lambda: self.step(1)),
                                   ("close", t("Close search"), self.close_find)):
            widget = QPushButton()
            widget.setObjectName("ghost")
            widget.setToolTip(hint)
            widget.setAccessibleName(hint)
            set_icon(widget, icon)
            widget.clicked.connect(lambda _=False, action=action: action())
            box.addWidget(widget)
        self.find_bar.hide()
        self.type_timer = QTimer(self, singleShot=True, interval=250)
        self.type_timer.timeout.connect(self._search)
        self.query.textChanged.connect(lambda _: self.type_timer.start())
        self.search_timer = QTimer(self, interval=0)
        self.search_timer.timeout.connect(self._search_some)
        self.unsearched, self.pattern = [], None

        # side panel
        self.bookmarks = QPdfBookmarkModel(self)
        self.bookmarks.setDocument(self.view.document)
        self.contents = QTreeView()
        self.contents.setHeaderHidden(True)
        self.contents.setModel(self.bookmarks)
        self.contents.setAccessibleName(t("Contents"))
        self.contents.clicked.connect(self._open_bookmark)
        self.contents.activated.connect(self._open_bookmark)
        self.no_contents = QLabel(t("This PDF has no table of contents. Try Pages or Find."))
        self.no_contents.setObjectName("muted")
        self.no_contents.setWordWrap(True)
        self.no_contents.setMargin(14)
        self.no_contents.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.pages = QListWidget()
        self.pages.setViewMode(QListView.ViewMode.IconMode)
        self.pages.setFlow(QListView.Flow.LeftToRight)
        self.pages.setWrapping(True)
        self.pages.setMovement(QListView.Movement.Static)
        self.pages.setResizeMode(QListView.ResizeMode.Adjust)
        self.pages.setUniformItemSizes(True)
        self.pages.setIconSize(THUMBNAIL)
        self.pages.setGridSize(THUMBNAIL + QSize(24, 36))
        self.pages.setAccessibleName(t("Pages"))
        self.pages.itemClicked.connect(lambda item: self.go(self.pages.row(item) + 1))
        self.pages.itemActivated.connect(lambda item: self.go(self.pages.row(item) + 1))
        self.pages.verticalScrollBar().valueChanged.connect(lambda _: self._want_thumbnails())
        self.pages.verticalScrollBar().rangeChanged.connect(lambda *_: self._want_thumbnails())
        self.have_thumbnails = set()
        self.side = QStackedWidget()
        for widget in (self.contents, self.pages, self.no_contents):
            self.side.addWidget(widget)
        self.side.setMinimumWidth(170)
        self.side.hide()

        split = QSplitter()
        split.setHandleWidth(5)
        split.setChildrenCollapsible(False)
        split.addWidget(self.side)
        split.addWidget(self.view)
        split.setStretchFactor(1, 1)
        split.setSizes([200, 700])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(bar)
        layout.addWidget(self.find_bar)
        layout.addWidget(split, 1)

        self.number.valueChanged.connect(self.go)
        self.view.page_changed.connect(self._show_number)
        self.view.zoom_changed.connect(self._show_fit)
        self.view.thumbnail.connect(self._show_thumbnail)
        for keys, action in (("Ctrl++", lambda: self.zoom(1.2)), ("Ctrl+=", lambda: self.zoom(1.2)),
                             ("Ctrl+-", lambda: self.zoom(1 / 1.2)), ("Ctrl+0", self._fit)):
            QShortcut(QKeySequence(keys), self, action, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.set_theme(theme)

    def _tool(self, bar, icon, hint, handler=None, name=""):
        """A toolbar button; its name is shown beside the icon where there is room (see resizeEvent)."""
        action = bar.addAction(name or hint)
        action.setToolTip(hint)
        set_icon(action, icon)
        if handler:
            action.triggered.connect(lambda _=False: handler())
        return action

    def resizeEvent(self, event):
        """In a narrow window the toolbar shows only its icons."""
        super().resizeEvent(event)
        style = Qt.ToolButtonStyle
        for action in (self.contents_action, self.pages_action, self.find_action, self.original):
            self.bar.widgetForAction(action).setToolButtonStyle(
                style.ToolButtonTextBesideIcon if self.width() >= 720 else style.ToolButtonIconOnly)

    def _toggle(self, bar, icon, hint, handler, name=""):
        action = self._tool(bar, icon, hint, name=name)
        action.setCheckable(True)
        action.toggled.connect(handler)
        return action

    # ---- opening, and coming back to the same place

    def open(self, path, page, down=0.0):
        self.shut()
        if not self.view.open(path):
            return False
        count = self.view.document.pageCount()
        self.target = min(max(page, 1), count), down
        self.number.blockSignals(True)
        self.number.setRange(1, count)
        self.number.blockSignals(False)
        self.total.setText(f" {t('of {count}', count=count)} ")
        self.pages.clear()
        self.have_thumbnails = set()
        for index in range(count):
            self.pages.addItem(QListWidgetItem(self._blank(index), str(index + 1)))
        if self.contents_action.isChecked():
            self._side(0, True)
        self._show_number()
        # The window only has its final size once it is on screen.
        QTimer.singleShot(0, self._restore)
        QTimer.singleShot(150, self._restored)
        return True

    def _restore(self):
        if self.target:
            page, down = self.target
            self.view.go(page - 1, down)

    def _restored(self):
        self._restore()
        self.target = None
        self._show_number()

    def shut(self):
        self.target = None
        self.close_find()
        self.view.close_file()

    def page(self):
        return self.target[0] if self.target else self.view.current + 1

    def position(self):
        page, down = self.target or (self.view.current + 1, self.view.place()[1])
        return {"page": page, "scroll": down}

    def go(self, page):
        if 1 <= page <= len(self.view.sizes):
            self.target = None
            self.view.go(page - 1)

    def _show_number(self, *_):
        page = self.page()
        self.number.blockSignals(True)
        self.number.setValue(page)
        self.number.blockSignals(False)
        if page <= self.pages.count() and self.pages.currentRow() != page - 1:
            self.pages.setCurrentRow(page - 1)

    def zoom(self, factor):
        self.view.set_zoom(self.view.zoom * factor)

    def _show_fit(self):
        whole = self.view.mode == "page"
        hint = t("Fit width (Ctrl+0)") if whole else t("Fit page (Ctrl+0)")
        if self.fit.toolTip() != hint:
            self.fit.setText(hint)
            self.fit.setToolTip(hint)
            set_icon(self.fit, "fit_width" if whole else "fit_page")

    def _fit(self):
        self.view.set_mode("width" if self.view.mode == "page" else "page")

    def page_texts(self, first, last):
        """[(page number, its text)]"""
        return [(page, self.view.document.getAllText(page - 1).text())
                for page in range(max(first, 1), min(last, len(self.view.sizes)) + 1)]

    # ---- colours

    def set_theme(self, theme):
        self.theme = theme
        colours = None if self.original.isChecked() else (QColor(theme["paper"]), QColor(theme["ink"]))
        self.view.set_colours(colours, theme["desk"], theme["accent"])
        self.have_thumbnails = set()
        for index in range(self.pages.count()):
            self.pages.item(index).setIcon(self._blank(index))
        self._want_thumbnails()

    def _original(self, on):
        self.store.save_setting("original_pdf_colours", "yes" if on else "no")
        self.set_theme(self.theme)

    # ---- side panel

    def _side(self, index, on):
        other = self.pages_action if index == 0 else self.contents_action
        if on:
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
            empty = index == 0 and not self.bookmarks.rowCount(QModelIndex())
            self.side.setCurrentIndex(2 if empty else index)
            if index == 0:
                self.contents.expandToDepth(0)
        self.side.setVisible(on)
        if on and index == 1:
            self.pages.scrollToItem(self.pages.currentItem())
            QTimer.singleShot(0, self._want_thumbnails)

    def _open_bookmark(self, index):
        page = index.data(int(QPdfBookmarkModel.Role.Page))
        if page is not None and 0 <= page < len(self.view.sizes):
            self.target = None
            self.view.go_to_point(page, index.data(int(QPdfBookmarkModel.Role.Location)))

    def _blank(self, page):
        if not self.view.sizes:
            return QIcon()
        size = self.view.sizes[page].scaled(THUMBNAIL, Qt.AspectRatioMode.KeepAspectRatio).toSize()
        pixmap = QPixmap(size.expandedTo(QSize(1, 1)))
        pixmap.fill(self.view.colours[0] if self.view.colours else QColor("white"))
        return QIcon(pixmap)

    def _want_thumbnails(self):
        if not self.pages.isVisible() or not self.pages.count():
            return
        grid, room = self.pages.gridSize(), self.pages.viewport().size()
        across = max(1, room.width() // grid.width())
        top = self.pages.verticalScrollBar().value() // grid.height()
        rows = room.height() // grid.height() + 2
        wanted = range(top * across, min(self.pages.count(), (top + rows) * across))
        self.view.want_thumbnails(page for page in wanted if page not in self.have_thumbnails)

    def _show_thumbnail(self, page, image):
        if page < self.pages.count():
            self.have_thumbnails.add(page)
            image.setDevicePixelRatio(self.devicePixelRatioF())
            icon = QIcon()
            for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected):
                icon.addPixmap(QPixmap.fromImage(image), mode)
            self.pages.item(page).setIcon(icon)

    # ---- search

    def find(self):
        self.find_bar.show()
        chosen = self.view.selected_text()
        if chosen and "\n" not in chosen and len(chosen) < 80:
            self.query.setText(chosen)
        self.query.setFocus()
        self.query.selectAll()

    def close_find(self):
        self.query.clear()
        self.type_timer.stop()
        self._search()
        if not self.find_bar.isHidden():
            self.find_bar.hide()
            self.view.setFocus()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
            event.accept()  # closes the search instead of leaving full screen
            return True
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.close_find()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.step(-1 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
                return True
        return super().eventFilter(watched, event)

    def _search(self):
        self.view.matches, self.view.match, self.view.box_cache = {}, None, {}
        words = self.query.text().split()
        self.pattern = re.compile(r"\s+".join(map(re.escape, words)), re.IGNORECASE) if words else None
        now, count = self.view.current, len(self.view.sizes)
        self.unsearched = [*range(now, count), *range(now)] if words else []  # nearest match ahead first
        self.unsearched.reverse()
        self.search_timer.start()
        self._search_some()

    def _search_some(self):
        """Works in short slices, so the window stays responsive in a very long PDF."""
        until = time.perf_counter() + 0.02
        while self.unsearched and time.perf_counter() < until:
            page = self.unsearched.pop()
            text = self.view.document.getAllText(page).text()
            spans = [match.span() for match in self.pattern.finditer(text)]
            if not spans:
                continue
            if not text.isascii():  # the PDF engine counts rare characters, such as 𝑥, as two
                spans = [tuple(len(text[:end].encode("utf-16-le", "surrogatepass")) // 2 for end in span)
                         for span in spans]
            self.view.matches[page] = [(start, end - start) for start, end in spans]
            if self.view.match is None:
                self._show_match(page, spans[0][0])
        if not self.unsearched:
            self.search_timer.stop()
        self._count()
        self.view.viewport().update()

    def _count(self):
        matches, match = self.view.matches, self.view.match
        if self.pattern is None:
            self.found.setText("")
        elif match is None:
            self.found.setText(t("Searching…") if self.unsearched else t("No matches"))
        else:
            before = sum(len(found) for page, found in matches.items() if page < match[0])
            starts = [start for start, _ in matches[match[0]]]
            total = sum(map(len, matches.values()))
            self.found.setText(t("{number} of {total}", number=before + starts.index(match[1]) + 1, total=total)
                               + ("…" if self.unsearched else ""))

    def step(self, by):
        if self.type_timer.isActive():  # Enter pressed straight after typing
            self.type_timer.stop()
            self._search()
            return
        places = [(page, start) for page in sorted(self.view.matches) for start, _ in self.view.matches[page]]
        if places:
            self._show_match(*places[(places.index(self.view.match) + by) % len(places)])
            self._count()

    def _show_match(self, page, start):
        self.view.match = page, start
        length = next(length for first, length in self.view.matches[page] if first == start)
        boxes = self.view.boxes(page, start, length)
        top = boxes[0].y() if boxes else 0
        spot = self.view._page_rect(page).y() + top * self.view.scale
        self.target = None
        if not 0 <= spot <= self.view.viewport().height() - 40:
            self.view.go(page, (top - self.view.viewport().height() * 0.3 / self.view.scale)
                         / self.view.sizes[page].height())
        self.view.viewport().update()
