"""Study Ledger: a desktop app that keeps your place, your sessions and your notes for every course."""

import ctypes
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QByteArray, QEvent, QItemSelection, QItemSelectionModel, QLockFile, QModelIndex, QPersistentModelIndex, QSize, Qt,
    QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QDesktopServices, QFont, QKeySequence, QShortcut, QTextBlockFormat,
    QTextCharFormat, QTextCursor, QTextDocument, QTextDocumentFragment, QTextFormat, QTextListFormat,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QRadioButton,
    QSizePolicy, QSplitter, QStackedWidget, QSystemTrayIcon, QTextEdit, QToolBar, QVBoxLayout, QWidget,
)

import look
import words
import youtube
from ai import COPY, SERVICES, AiPanel, Client, Settings, good_default
from blocker import Blocker
from customise import CourseSettings, HomeDialog, home_sections
from files import IMAGES, READABLE, Converter, in_order
from frame import FramelessWindow, TopEdge
from pattern import OF_THEME, PATTERNS, SIZES, STRENGTHS, Backdrop, swatch
from pdf_view import PdfPane
from schedule import ScheduleScreen
from store import Store
from videos import Finder, VideoList
from words import LANGUAGES, t
from ui import (
    ShortLabel, button, clear, clock_text, column, count_text, date_text, duration_text, label, minutes_text, panel,
    row, scrolling,
)

APP_NAME = "Study Ledger"
# The packaged program keeps its data beside the exe; from source, beside this file.
ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
SAVE_EVERY_MS = 5000
SLEEP_GAP_SECONDS = 120  # no tick for this long means the computer was asleep


def open_pdf(path):
    """Returns (page count, error message)."""
    document = QPdfDocument()
    error = document.load(str(path))
    pages = document.pageCount()
    document.close()
    if error == QPdfDocument.Error.IncorrectPassword:
        return 0, t("This PDF is password-protected. Save an unlocked copy and choose that one.")
    if error != QPdfDocument.Error.None_ or pages < 1:
        return 0, t("This file could not be opened as a PDF.")
    return pages, ""


# ---------------------------------------------------------------- text editor

HIGHLIGHT = QColor(240, 180, 20, 110)  # see-through, so text stays readable in every theme
OLD_HIGHLIGHT = "#ffe58a"


def use_theme_colours(document, keep_highlight):
    """Drop fixed text colours (such as black from a web page) that could vanish in a dark theme."""
    pieces = []
    block = document.begin()
    while block.isValid():
        for item in block:
            piece = item.fragment()
            pieces.append((piece.position(), piece.length(), piece.charFormat()))
        block = block.next()
    cursor = QTextCursor(document)
    for start, length, style in pieces:
        old = style.background().color().name() == OLD_HIGHLIGHT
        style.clearProperty(QTextFormat.Property.ForegroundBrush)
        if old and keep_highlight:
            style.setBackground(HIGHLIGHT)
        elif not keep_highlight:
            style.clearProperty(QTextFormat.Property.BackgroundBrush)
        cursor.setPosition(start)
        cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.setCharFormat(style)


class TextArea(QTextEdit):
    def insertFromMimeData(self, source):
        if source.hasHtml():
            document = QTextDocument()
            document.setHtml(source.html())
            use_theme_colours(document, keep_highlight=False)
            self.textCursor().insertFragment(QTextDocumentFragment(document))
            self.ensureCursorVisible()
        else:
            super().insertFromMimeData(source)


class ReportEditor(QWidget):
    """The built-in text editor. Saves by itself shortly after each change."""

    changed = Signal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.session_id = None
        self.dirty = False
        self.current_page = None  # set by the study screen, for "Insert page"

        self.title = QLineEdit()
        self.title.setObjectName("reportTitle")
        self.title.setPlaceholderText(t("Report title"))
        self.title.setAccessibleName(t("Report title"))
        self.title.setMaxLength(200)
        self.text = TextArea()
        self.text.setAcceptRichText(True)
        self.text.setTabChangesFocus(False)
        self.text.setPlaceholderText(t("What did you cover? What was hard?"))
        self.status = label("", "muted")

        bar = QToolBar()
        bar.setIconSize(QSize(20, 20))
        self.bold = self._action(bar, "Bold", self._bold, "Ctrl+B", True)
        self.italic = self._action(bar, "Italic", self.text.setFontItalic, "Ctrl+I", True)
        self.underline = self._action(bar, "Underline", self.text.setFontUnderline, "Ctrl+U", True)
        self.highlight = self._action(bar, "Highlight", self._highlight, "Ctrl+H", True)
        bar.addSeparator()
        self.heading = self._action(bar, "Heading", self._heading, "Ctrl+1", True)
        self._action(bar, "Bullets", lambda: self._list(QTextListFormat.Style.ListDisc), "Ctrl+Shift+8")
        self._action(bar, "Numbers", lambda: self._list(QTextListFormat.Style.ListDecimal), "Ctrl+Shift+7")
        bar.addSeparator()
        self._action(bar, "Undo", self.text.undo)
        self._action(bar, "Redo", self.text.redo)
        self.page_action = self._action(bar, "Insert page number", self._insert_page, "Ctrl+P", icon="insert")
        self.page_action.setVisible(False)
        self.bar = bar

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.title)
        layout.addWidget(bar)
        layout.addWidget(self.text, 1)

        self.save_timer = QTimer(self, singleShot=True, interval=700)
        self.save_timer.timeout.connect(self.flush)
        self.text.textChanged.connect(self._edited)
        self.title.textEdited.connect(self._edited)
        self.title.returnPressed.connect(self.text.setFocus)
        self.text.cursorPositionChanged.connect(self._sync_buttons)
        self.text.currentCharFormatChanged.connect(lambda _: self._sync_buttons())

    def _action(self, bar, text, handler, shortcut=None, checkable=False, icon=""):
        action = QAction(t(text), self)
        look.set_icon(action, icon or text.lower())
        action.setCheckable(checkable)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            action.setToolTip(f"{t(text)} ({shortcut})")
        action.triggered.connect((lambda on: handler(on)) if checkable else (lambda: handler()))
        bar.addAction(action)
        self.addAction(action)
        return action

    def _bold(self, on):
        self.text.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)

    def _highlight(self, on):
        style = QTextCharFormat()
        style.setBackground(HIGHLIGHT if on else QColor(Qt.GlobalColor.transparent))
        self.text.mergeCurrentCharFormat(style)

    def _heading(self, on):
        cursor = self.text.textCursor()
        cursor.beginEditBlock()
        block = QTextBlockFormat()
        block.setHeadingLevel(2 if on else 0)
        cursor.mergeBlockFormat(block)
        style = QTextCharFormat()
        style.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)
        style.setFontPointSize(16 if on else 11.5)
        line = QTextCursor(cursor)
        if not line.hasSelection():
            line.select(QTextCursor.SelectionType.BlockUnderCursor)
        line.mergeCharFormat(style)
        cursor.mergeBlockCharFormat(style)
        cursor.endEditBlock()
        self.text.mergeCurrentCharFormat(style)

    def _list(self, style):
        cursor = self.text.textCursor()
        existing = cursor.currentList()
        if existing and existing.format().style() == style:
            block = cursor.block()
            existing.remove(block)
            plain = cursor.blockFormat()
            plain.setIndent(0)
            cursor.setBlockFormat(plain)
        else:
            cursor.createList(style)
        self.text.setFocus()

    def insert_quote(self, text, page):
        cursor = self.text.textCursor()
        cursor.clearSelection()
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        if cursor.block().text().strip():
            cursor.insertBlock(QTextBlockFormat())
        cursor.insertText(f"“{text}” [{t('page {page}', page=page)}]", QTextCharFormat())
        cursor.insertBlock(QTextBlockFormat())
        self.text.setTextCursor(cursor)
        self.text.setFocus()

    def add_text(self, text):
        """Put a longer text, such as an answer from Ask, at the end."""
        cursor = self.text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.is_empty():
            cursor.insertBlock(QTextBlockFormat())
        cursor.insertText(text, QTextCharFormat())
        self.text.setTextCursor(cursor)
        self.text.setFocus()

    def _insert_page(self):
        if self.current_page:
            self.text.insertPlainText(f"[{t('page {page}', page=self.current_page())}] ")
            self.text.setFocus()

    def _sync_buttons(self):
        style = self.text.currentCharFormat()
        self.bold.setChecked(style.fontWeight() >= QFont.Weight.Bold)
        self.italic.setChecked(style.fontItalic())
        self.underline.setChecked(style.fontUnderline())
        brush = style.background()
        self.highlight.setChecked(brush.style() != Qt.BrushStyle.NoBrush and brush.color().alpha() > 0)
        self.heading.setChecked(self.text.textCursor().blockFormat().headingLevel() > 0)

    def _edited(self, *_):
        if self.session_id is None:
            return
        self.dirty = True
        self.status.setText(t("Saving…"))
        self.save_timer.start()
        self.changed.emit()

    def open(self, session_id):
        self.flush()
        self.session_id = None  # loading is not an edit
        session = self.store.session(session_id) if session_id else None
        self.text.setHtml(session["report"]) if session and session["report"] else self.text.clear()
        use_theme_colours(self.text.document(), keep_highlight=True)
        self.title.setText(session["title"] if session else "")
        self.title.setVisible(session is not None)
        if not (session and session["report"]):
            self.text.setCurrentCharFormat(QTextCharFormat())
        self.text.document().clearUndoRedoStacks()
        self.text.setEnabled(session is not None)
        self.session_id = session_id
        self.status.setText("")

    def flush(self):
        self.save_timer.stop()
        if self.dirty and self.session_id is not None:
            self.store.save_report(self.session_id, self.title.text().strip(),
                                   "" if self.is_empty() else self.text.toHtml())
            self.status.setText(t("Saved"))
        self.dirty = False

    def focus(self):
        (self.text if self.title.text().strip() else self.title).setFocus()

    def is_empty(self):
        return not self.text.toPlainText().strip()


# ---------------------------------------------------------------- material viewers

class WebPane(QWidget):
    """Shows a course link inside the program and remembers where you were.

    For a YouTube playlist that is YouTube's own player, and the place is the video and the time in it.
    """

    moved = Signal()  # another video is showing, or the playlist has changed

    def __init__(self, profile):
        super().__init__()
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView

        class View(QWebEngineView):
            def createWindow(view, _kind):
                return None if self.playlist else view  # links that want a new window open in this one

            def closeEvent(view, event):
                if view.isWindow():  # a video in full screen: only leave that
                    event.ignore()
                    self.leave_full_screen()

        self.view = View()
        self.web_page = QWebEnginePage(profile, self.view)
        self.web_page.newWindowRequested.connect(self._new_window)
        self.view.setPage(self.web_page)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        self.web_page.fullScreenRequested.connect(self._full_screen)
        self.escape = QShortcut(QKeySequence("Esc"), self.view, self.leave_full_screen, enabled=False)
        self.start_url = self.home_url = self.playlist = ""
        self.ready = False   # the player has told where it is
        self.load = 0        # counts the pages with a player
        self.videos = []     # the ids in the playlist
        self.video_id, self.seconds = "", 0
        self.scroll = None
        self.watching = QTimer(self, interval=1000)
        self.watching.timeout.connect(self._ask_player)

        bar = QToolBar()
        bar.setObjectName("top")
        bar.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # so that Back points left, as in the page
        back, forward = bar.addAction(t("Back"), self.view.back), bar.addAction(t("Forward"), self.view.forward)
        reload = bar.addAction(t("Reload"), self._reload)
        home = bar.addAction(t("Course start page"), lambda: self.view.setUrl(QUrl(self.home_url)))
        for action, name in ((back, "previous"), (forward, "next"), (reload, "reload"), (home, "home")):
            look.set_icon(action, name)
        self.for_websites = back, forward, home
        self.address = ShortLabel("", "muted")
        self.address.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.address.setContentsMargins(8, 0, 8, 0)
        bar.addWidget(self.address)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(bar)
        layout.addWidget(self.view, 1)
        self.view.loadFinished.connect(self._loaded)
        self.view.urlChanged.connect(lambda url: self.playlist or self.address.setText(url.host()))

    def open(self, course):
        self.start_url, self.scroll = course["last_url"] or course["url"], course["scroll"]
        self.home_url = course["url"]
        self.playlist = youtube.playlist_id(self.home_url)
        for action in self.for_websites:
            action.setVisible(not self.playlist)
        self.videos = []
        if self.playlist:
            self.video = {"url": self.start_url, "page": course["page"]}
            self.video_id, self.seconds = youtube.video_id(self.start_url), youtube.seconds(self.start_url)
            self.address.setText("")
            self._play()
            self.watching.start()
        else:
            self.view.setUrl(QUrl(self.start_url))

    def _play(self):
        self.ready = False
        self.load += 1
        self.web_page.setHtml(youtube.player(
            self.playlist, self.video_id, self.seconds, language=words.current, load=self.load,
            offline=t("YouTube could not be reached. Check your internet connection.")), QUrl(youtube.APP))

    def _reload(self):
        if self.playlist:
            self._play()
        else:
            self.view.reload()

    def choose(self, video):
        """Go to another video of the playlist, at the time you stopped in it."""
        self.video_id, self.seconds = video["video"], video["seconds"]
        self.video = {"url": youtube.address(self.playlist, self.video_id, self.seconds), "page": video["number"],
                      "count": self.video.get("count", 0), "place": video["title"]}
        self.address.setText(video["title"])
        if self.ready:
            self.web_page.runJavaScript(f"go({json.dumps(self.video_id)}, {int(self.seconds)})")
        else:
            self._play()

    def _ask_player(self):
        self.web_page.runJavaScript("typeof where === 'function' ? where() : null", self._player_said)

    def _player_said(self, answer):
        if not answer or not self.watching.isActive():
            return  # still loading: keep the old place
        found = json.loads(answer)
        if found["load"] != self.load:
            return  # the page before this one, on its way out
        news = not self.ready or (found["video"], found["videos"]) != (self.video_id, self.videos)
        self.ready = True
        self.video_id, self.seconds, self.videos = found["video"], found["seconds"], found["videos"]
        self.video = {"url": youtube.address(self.playlist, self.video_id, self.seconds), "page": found["number"],
                      "count": len(self.videos), "place": found["title"]}
        self.address.setText(found["title"])
        if news:
            self.moved.emit()

    def _new_window(self, request):
        """“Watch on YouTube” and the like open in the browser, so that the player stays."""
        if self.playlist and request.requestedUrl().scheme() in ("http", "https"):
            QDesktopServices.openUrl(request.requestedUrl())

    def _full_screen(self, request):
        """The full screen button of a video: the view becomes a window of its own for a while."""
        request.accept()
        on = request.toggleOn()
        if on == self.view.isWindow():
            return
        self.escape.setEnabled(on)
        if on:
            screen = self.screen()
            self.view.setParent(None)
            self.view.setGeometry(screen.geometry())
            self.view.showFullScreen()
        else:
            self.view.setWindowState(Qt.WindowState.WindowNoState)
            self.layout().addWidget(self.view, 1)
        self.view.setFocus()

    def leave_full_screen(self):
        self.web_page.triggerAction(self.web_page.WebAction.ExitFullScreen)

    def _loaded(self, ok):
        if ok and self.scroll:
            self.web_page.runJavaScript(f"window.scrollTo(0, {float(self.scroll)})")
        if ok:
            self.scroll = None

    def position(self):
        if self.playlist:
            return self.video
        url = self.view.url().toString()
        if self.scroll is not None or not url.startswith(("http://", "https://")):
            # Still loading or offline: keep the old place.
            return {"url": self.start_url, "scroll": self.scroll or 0, "place": self.view.title()}
        return {"url": url, "scroll": self.web_page.scrollPosition().y() / self.view.zoomFactor(),
                "place": self.view.title() or url}

    def shut(self):
        self.watching.stop()
        if self.view.isWindow():
            self.leave_full_screen()
        self.view.stop()
        self.scroll = None
        self.view.setUrl(QUrl("about:blank"))  # stops any video or sound


# ---------------------------------------------------------------- new course

class CourseDialog(QDialog):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.course_id = None
        self.reply = None
        self.part = None
        self.converter = self.output = None
        self.setWindowTitle(t("New course"))
        self.setMinimumWidth(520)

        self.name = QLineEdit()
        self.name.setPlaceholderText(t("For example: Linear Algebra"))
        self.use_pdf = QRadioButton(t("File"))
        self.use_link = QRadioButton(t("Link"))
        self.use_playlist = QRadioButton(t("YouTube playlist"))
        self.use_pdf.setChecked(True)
        self.file = QLineEdit()
        self.file.setPlaceholderText(t("Choose the course file"))
        self.browse = button(t("Browse…"), self._browse)
        self.link = QLineEdit()
        self.message = label("", "muted", wrap=True)
        self.create_button = button(t("Create course"), self._create, primary=True)
        self.create_button.setDefault(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(10)
        layout.addWidget(label(t("New course"), "section"))
        layout.addSpacing(4)
        layout.addWidget(label(t("Course name")))
        layout.addWidget(self.name)
        layout.addSpacing(6)
        layout.addWidget(label(t("Course material")))
        layout.addLayout(row(self.use_pdf, self.use_link, self.use_playlist, None))
        layout.addLayout(row(self.file, self.browse))
        layout.addWidget(self.link)
        layout.addWidget(self.message)
        layout.addLayout(row(*([parent.theme_button("quiet")] if parent else []), None,
                             button(t("Cancel"), self.reject), self.create_button))
        for choice in (self.use_pdf, self.use_link, self.use_playlist):
            choice.toggled.connect(self._switch)
        self._switch()

    def _switch(self):
        pdf = self.use_pdf.isChecked()
        self.file.setVisible(pdf)
        self.browse.setVisible(pdf)
        self.link.setVisible(not pdf)
        playlist = self.use_playlist.isChecked()
        self.link.setPlaceholderText("https://www.youtube.com/playlist?list=…" if playlist else "https://…")
        self.name.setPlaceholderText(t("Leave empty to use the playlist's name") if playlist else
                                     t("For example: Linear Algebra"))
        self.message.setText(t("PDF, Word, PowerPoint, Excel, e-books, pictures, text and code. A copy is kept with "
                             "the program, turned into a PDF where needed so that your page is remembered.") if pdf else
                             t("Paste the playlist's link. It must be public or unlisted. The video and the time you "
                               "stopped at are remembered.") if playlist else
                             t("A link straight to a PDF is downloaded, so its pages can be tracked."))

    def _browse(self):
        kinds = " ".join("*" + kind for kind in READABLE)
        paths, _ = QFileDialog.getOpenFileNames(self, t("Choose the course file"), "",
                                                f"{t('Course files')} ({kinds});;{t('All files')} (*)")
        if paths:
            self.file.setText(" | ".join(in_order(paths)))  # that sign can't be part of a file name
            if not self.name.text().strip():
                self.name.setText(Path(in_order(paths)[0]).stem)

    def _create(self):
        name = self.name.text().strip()
        if not name and not self.use_playlist.isChecked():
            self.message.setText(t("Enter a course name."))
            self.name.setFocus()
        elif self.use_pdf.isChecked():
            paths = [Path(one.strip().strip('"')) for one in self.file.text().split("|")]
            path = paths[0]
            if not all(one.is_file() for one in paths):
                self.message.setText(t("Choose a file that exists."))
                return
            if any(one.suffix.lower() not in READABLE for one in paths):
                self.message.setText(t("This kind of file can't be used. Try saving it as a PDF first."))
                return
            if len(paths) > 1 and any(one.suffix.lower() not in IMAGES for one in paths):
                self.message.setText(t("Only pictures can be combined into one course. Choose one file."))
                return
            if path.suffix.lower() != ".pdf":
                self._convert(name, paths)
                return
            pages, error = open_pdf(path)
            if error:
                self.message.setText(error)
                return
            try:
                self.course_id = self.store.add_pdf(name, path, pages)
            except OSError as problem:
                self.message.setText(t("The file could not be copied: {problem}", problem=problem))
                return
            self.accept()
        else:
            url = QUrl.fromUserInput(self.link.text().strip())
            if youtube.playlist_id(url.toString()):
                self._check_playlist(url.toString())
                return
            if self.use_playlist.isChecked():
                self.message.setText(t("This isn't the link of a YouTube playlist. Open the playlist on YouTube and "
                                       "copy the address from there."))
                return
            if url.scheme() not in ("http", "https") or not url.host():
                self.message.setText(t("Enter a web link, such as https://example.com/course."))
                return
            self._check_link(url)

    def _convert(self, name, paths):
        """Turn the file into a PDF in the background."""
        self._wait_for_file(True)
        self.message.setText(t("Turning the file into pages… This can take a minute."))
        self.part = self.store.new_material_path()
        self.converter = Converter(paths, self.part, self)
        self.converter.done.connect(lambda trouble: self._converted(name, trouble))
        self.converter.start()

    def _wait_for_file(self, on):
        for widget in (self.name, self.file, self.browse, self.use_pdf, self.use_link, self.create_button):
            widget.setEnabled(not on)

    def _converted(self, name, trouble):
        if self.converter is None:
            return  # cancelled
        self.converter.wait()
        self.converter = None
        pages, error = (0, trouble) if trouble else open_pdf(self.part)
        if not error:
            self.course_id = self.store.add_pdf(name, self.part, pages)
            self.part = None
            self.accept()
            return
        self._drop_part()
        self._wait_for_file(False)
        self.message.setText(error)

    def _check_playlist(self, url):
        self.create_button.setEnabled(False)
        self.message.setText(t("Checking the link…"))
        self.url = url
        self.network = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl(youtube.about(youtube.address(youtube.playlist_id(url)))))
        request.setTransferTimeout(15000)
        self.reply = self.network.get(request)
        self.reply.finished.connect(self._playlist_checked)

    def _playlist_checked(self):
        reply, self.reply = self.reply, None
        if reply is None:
            return  # cancelled
        try:
            title = json.loads(bytes(reply.readAll()))["title"]
        except (ValueError, KeyError, TypeError):
            self.create_button.setEnabled(True)
            answered = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            self.message.setText(t("YouTube doesn't show this playlist. It may be private or deleted.") if answered else
                                 t("YouTube could not be reached. Check your internet connection."))
            return
        playlist, video = youtube.playlist_id(self.url), youtube.video_id(self.url)
        start = youtube.address(playlist, video, youtube.seconds(self.url)) if video else ""
        self.course_id = self.store.add_link(self.name.text().strip() or title, youtube.address(playlist), start)
        self.accept()

    def _check_link(self, url):
        """Download the link if it is a PDF; otherwise keep it as a website."""
        self.create_button.setEnabled(False)
        self.message.setText(t("Checking the link…"))
        self.url = url.toString()
        self.is_pdf = None
        self.network = QNetworkAccessManager(self)
        request = QNetworkRequest(url)
        request.setTransferTimeout(15000)
        self.reply = self.network.get(request)
        self.reply.readyRead.connect(self._received)
        self.reply.finished.connect(self._finished)

    def _received(self):
        if self.is_pdf is None:
            if self.reply.bytesAvailable() < 5:
                return
            self.is_pdf = bytes(self.reply.peek(1024)).lstrip().startswith(b"%PDF-")
            if not self.is_pdf:
                self.reply.abort()
                return
            self.part = self.store.new_material_path()
            self.output = open(self.part, "wb")
        if self.is_pdf:
            self.output.write(bytes(self.reply.readAll()))
            self.message.setText(t("Downloading the PDF… {size} MB", size=f"{self.output.tell() / 1e6:.1f}"))

    def _finished(self):
        reply, self.reply = self.reply, None
        if reply is None:
            return  # cancelled
        name = self.name.text().strip() or self.url
        if self.part:
            self.output.close()
            pages, error = open_pdf(self.part)
            if reply.error() == QNetworkReply.NetworkError.NoError and not error:
                self.course_id = self.store.add_pdf(name, self.part, pages, self.url)
                self.part = None
                self.accept()
                return
            self._drop_part()
            self.create_button.setEnabled(True)
            self.message.setText(error or t("The PDF download was interrupted. Try again."))
            return
        self.course_id = self.store.add_link(name, self.url)
        self.accept()

    def _drop_part(self):
        if self.part:
            if self.output:
                self.output.close()
                self.output = None
            self.part.unlink(missing_ok=True)
            self.part = None

    def reject(self):
        reply, self.reply = self.reply, None
        if reply:
            reply.abort()
        converter, self.converter = self.converter, None
        if converter:
            converter.cancel()
            self.part = None  # the converter removes it
        self._drop_part()
        super().reject()


# ---------------------------------------------------------------- screens

class ConfirmByName(QDialog):
    """Deleting a course takes typing its name, so it can't happen with a stray click."""

    def __init__(self, course, parent=None):
        super().__init__(parent)
        self.wanted = course["name"]
        self.setWindowTitle(t("Delete course"))
        self.setMinimumWidth(500)
        self.name = QLineEdit()
        self.name.setAccessibleName(t("Course name"))
        self.name.textChanged.connect(self._check)
        self.delete = button(t("Delete the whole course"), self.accept, name="danger")
        self.delete.setEnabled(False)
        self.delete.setAutoDefault(False)
        cancel = button(t("Keep it"), self.reject, primary=True)
        cancel.setDefault(True)
        sessions = count_text(course["session_count"], "session")
        contents = (t("This removes the whole course: {sessions}, their reports and the course file.",
                      sessions=sessions)
                    if course["kind"] == "pdf" else
                    t("This removes the whole course: {sessions} and their reports.", sessions=sessions))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(12)
        layout.addWidget(label(t("Delete “{name}”?", name=self.wanted), "section", wrap=True))
        layout.addWidget(label(contents + " " + t("To delete one report, close this and use “Delete this report” "
                                                  "under it."), wrap=True))
        layout.addWidget(label(t("You can get it back in Settings, under Recently deleted."), "muted", wrap=True))
        layout.addWidget(label(t("Type the course name to confirm:")))
        layout.addWidget(self.name)
        layout.addLayout(row(self.delete, None, cancel))

    def _check(self, text):
        self.delete.setEnabled(" ".join(text.split()).casefold() == " ".join(self.wanted.split()).casefold())


class HomeScreen(QWidget):
    """Today: what to continue with, what is planned, and how the week is going."""

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.store = window.store
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.day = label("", "muted")

        # what to do next
        self.hero = QFrame()
        self.hero.setObjectName("hero")
        self.cover = look.Cover(58)
        self.why = label("", "caps")
        self.name = label("", "section", wrap=True)
        self.place = label("", "muted")
        self.progress = look.Progress()
        self.go = button(t("Continue"), lambda: window.study(self.next_course), primary=True, icon="play")
        hero = row(self.cover, column(self.why, self.name, self.place, self.progress, spacing=4), self.go, spacing=18)
        hero.setStretch(1, 1)
        hero.setContentsMargins(20, 16, 22, 18)
        hero.setAlignment(self.cover, Qt.AlignmentFlag.AlignTop)
        self.hero.setLayout(hero)

        # today's plan and the last seven days
        self.plan = QVBoxLayout()
        self.plan.setSpacing(8)
        self.plan_panel = panel(label(t("Today's plan"), "heading"), self.plan, None)
        self.week_total, self.streak = label("", "stat"), label("", "muted")
        self.chart = look.WeekChart(duration_text)
        self.week_panel = panel(label(t("Last 7 days"), "heading"), row(self.week_total, None, self.streak), self.chart)
        for box in (self.plan_panel, self.week_panel):
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.due = QVBoxLayout()
        self.due.setSpacing(6)
        self.due_panel = panel(label(t("Reports to write"), "heading"), self.due)
        self.cards = QGridLayout()
        self.cards.setSpacing(14)
        self.cards_box = QWidget()
        self.cards_box.setLayout(column(label(t("Courses"), "section"), self.cards, spacing=10))
        self.cards_box.layout().setContentsMargins(0, 0, 0, 0)
        for grid in (self.cards, sections := QGridLayout()):
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
        self.parts = {"next": self.hero, "plan": self.plan_panel, "week": self.week_panel, "due": self.due_panel,
                      "cards": self.cards_box}
        sections.setSpacing(16)
        self.sections = sections
        self.content = scrolling(column(sections, None, spacing=0))

        self.empty = QWidget()
        picture = QLabel()
        picture.setPixmap(look.app_icon().pixmap(QSize(112, 112)))
        empty = QVBoxLayout(self.empty)
        empty.setSpacing(10)
        empty.addStretch(2)
        for item in (picture, label(t("Add your first course"), "title"),
                     label(t("Choose a file or a link. It opens where you left off, every time."), "muted"),
                     button(t("Add a course"), window.new_course, primary=True, icon="plus")):
            empty.addWidget(item, 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch(3)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 2, 32, 12)
        layout.setSpacing(16)
        self.customise = button(t("Customise"), self._customise, icon="settings")
        self.customise.setToolTip(t("Choose what this page shows"))
        layout.addLayout(row(column(label(t("Today"), "title"), self.day, spacing=2), None, self.customise))
        layout.addWidget(self.content, 1)
        layout.addWidget(self.empty, 1)

    def _customise(self):
        if HomeDialog(self.store, self.window_).exec():
            self.refresh()

    def _arrange(self, shown):
        """Put the chosen parts in order. Today's plan and the last 7 days share a line when they are neighbours."""
        while self.sections.count():
            self.sections.takeAt(0)
        line, pair, previous = 0, {"plan", "week"}, None
        for number, name in enumerate(shown):
            if previous and {previous, name} == pair:
                self.sections.addWidget(self.parts[name], line - 1, 1)
                previous = None
                continue
            beside = name in pair and set(shown[number:number + 2]) == pair
            self.sections.addWidget(self.parts[name], line, 0, 1, 1 if beside else 2)
            previous = name if beside else None
            line += 1
        for name, part in self.parts.items():
            part.setVisible(name in shown)
        self.wide_week = "week" in shown and "plan" not in shown

    def refresh(self):
        now = datetime.now()
        self.day.setText(t("{weekday}, {day} {month}", weekday=t(f"{now:%A}"), day=now.day, month=t(f"{now:%B}")))
        courses = self.store.courses()
        self.content.setVisible(bool(courses))
        self.empty.setVisible(not courses)
        self.customise.setVisible(bool(courses))
        if not courses:
            return
        shown = home_sections(self.store)
        self._arrange(shown)
        slots, studied = self.store.slots(now.weekday()), self.store.studied_on(now.date())
        self._show_next(courses, slots, studied)
        self._show_plan(slots, studied)
        week, streak = self.store.week(), self.store.streak()
        self.chart.set_days(week)
        self.week_total.setText(duration_text(sum(seconds for _, seconds in week)))
        facts = [t("{days} in a row", days=count_text(streak, "day"))] if streak else []
        if self.wide_week:  # there is room for more
            facts += [count_text(sum(course["session_count"] for course in courses), "session"),
                      t("{time} in total", time=duration_text(sum(course["total_seconds"] for course in courses)))]
        self.streak.setText(" · ".join(facts))
        self._show_due("due" in shown)
        clear(self.cards)
        if "cards" in shown:
            for number, course in enumerate(courses):
                self.cards.addWidget(self._card(course), number // 2, number % 2)

    def _card(self, course):
        cover = look.Cover(62)
        cover.set_course(course)
        started, course_id = course["session_count"] > 0, course["id"]
        facts = [count_text(course["session_count"], "session"), duration_text(course["total_seconds"]),
                 date_text(course["last_studied"])] if course["last_studied"] else [t("Not started yet")]
        text = column(ShortLabel(course["name"], "heading"), ShortLabel(" · ".join(facts), "muted"), spacing=5)
        if course["page_count"]:
            progress = look.Progress()
            progress.set_share(progress_share(course))
            text.addWidget(progress)
        waiting = count_text(course["reports_due"], "report")
        due = [label(t("{reports} to write", reports=waiting), "due")] if course["reports_due"] else []
        place = row(ShortLabel(place_text(course), "muted"), *due)
        place.setStretch(0, 1)
        text.addLayout(place)
        text.addStretch()
        text.addLayout(row(None, button(t("Open"), lambda: self.window_.show_course(course_id)),
                           button(t("Continue") if started else t("Start"), lambda: self.window_.study(course_id),
                                  primary=True, icon="play"), spacing=8))
        inside = row(cover, text, spacing=16)
        inside.setStretch(1, 1)
        inside.setAlignment(cover, Qt.AlignmentFlag.AlignTop)
        inside.setContentsMargins(18, 16, 16, 14)
        card = QFrame()
        card.setObjectName("panel")
        card.setLayout(inside)
        return card

    def _show_next(self, courses, slots, studied):
        planned = next((slot for slot in slots if slot["course_id"] not in studied), None)
        course = next((one for one in courses if planned and one["id"] == planned["course_id"]), courses[0])
        self.next_course = course["id"]
        started = course["session_count"] > 0
        self.why.setText(t("PLANNED FOR {time}", time=minutes_text(planned["start"])) if planned else
                         t("CONTINUE WHERE YOU LEFT OFF") if started else t("READY TO START"))
        self.cover.set_course(course)
        self.name.setText(course["name"])
        self.place.setText(place_text(course))
        self.progress.setVisible(course["page_count"] > 0)
        self.progress.set_share(progress_share(course))
        self.go.setText(t("Continue") if started else t("Start"))

    def _show_plan(self, slots, studied):
        clear(self.plan)
        for slot in slots:
            time = label(minutes_text(slot["start"]), "heading")
            time.setFixedWidth(52)
            name = ShortLabel(slot["name"])
            line = row(time, name, label(duration_text(slot["minutes"] * 60), "muted"), spacing=10)
            line.setStretch(1, 1)
            if slot["course_id"] in studied:
                line.addWidget(label(t("Done"), "muted"))
            else:
                line.addWidget(button(t("Start"), lambda course=slot["course_id"]: self.window_.study(course),
                                      icon="play"))
            holder = QWidget()
            line.setContentsMargins(0, 0, 0, 0)
            holder.setLayout(line)
            self.plan.addWidget(holder)
        if not slots:
            self.plan.addWidget(label(t("Nothing planned for today.") if self.store.slots() else
                                      t("Plan which days and times you study, and they show up here."), "muted",
                                      wrap=True))
            if not self.store.slots():
                self.plan.addWidget(button(t("Plan my week"), self.window_.show_schedule, icon="calendar"), 0,
                                    Qt.AlignmentFlag.AlignLeft)

    def _show_due(self, shown):
        clear(self.due)
        waiting = self.store.reports_to_write()
        self.due_panel.setVisible(shown and bool(waiting))
        for session in waiting[:4]:
            name = ShortLabel(session["name"])
            line = row(name, label(session_facts(session), "muted"),
                       button(t("Write report"),
                              lambda one=session: self.window_.show_course(one["course_id"], one["id"]),
                              icon="edit"), spacing=12)
            line.setStretch(0, 1)
            line.setContentsMargins(0, 0, 0, 0)
            holder = QWidget()
            holder.setLayout(line)
            self.due.addWidget(holder)
        if len(waiting) > 4:
            self.due.addWidget(label(t("and {number} more, in their courses", number=len(waiting) - 4), "muted"))


def place_text(course):
    if course["kind"] == "pdf":
        return t("Page {page} of {count}", page=course["page"], count=course["page_count"])
    if youtube.playlist_id(course["url"]):
        if not course["page_count"]:
            return t("YouTube playlist")
        video = t("Video {number} of {count}", number=course["page"], count=course["page_count"])
        at = youtube.seconds(course["last_url"])
        return f"{video} · {youtube.time_text(at)}" if at else video
    return QUrl(course["last_url"]).host()


def progress_share(course):
    return course["page"] / max(course["page_count"], 1) if course["session_count"] else 0


def session_facts(session):
    """For example: Fri 25 Dec, 17:40 · 25 min · pages 21 to 24"""
    facts = [f"{date_text(session['started_at'])}{t(',')} {clock_text(session['started_at'])}",
             duration_text(session["ended_at"] - session["started_at"])]
    first, last = sorted((session["start_page"], session["end_page"]))
    if session["end_page"] and youtube.playlist_id(session["end_url"]):
        facts.append(t("video {number}", number=last) if first == last else
                     t("videos {first} to {last}", first=first, last=last))
    elif session["end_page"]:
        facts.append(t("page {page}", page=last) if first == last else
                     t("pages {first} to {last}", first=first, last=last))
    elif session["end_place"]:
        facts.append(session["end_place"])
    return " · ".join(facts)


def has_words(report):
    document = QTextDocument()
    document.setHtml(report or "")
    return bool(document.toPlainText().strip())


class SessionList(QListWidget):
    """Selecting only ever adds: going back the other way, with the mouse or Shift, keeps what was selected.

    Dragging from a ticked session unticks the ones it passes.
    """

    def __init__(self):
        super().__init__()
        self.adding = True
        self.start = QPersistentModelIndex()  # where a selection with Shift begins

    def choose(self, item):
        """Select this one and no other."""
        self.start = QPersistentModelIndex(self.indexFromItem(item))
        self.setCurrentItem(item, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def selectionCommand(self, index, event=None):
        flag = QItemSelectionModel.SelectionFlag
        kind = event.type() if event else None
        keys = event.modifiers() if event and event.isInputEvent() else Qt.KeyboardModifier.NoModifier
        several = self.selectionMode() == QListWidget.SelectionMode.MultiSelection
        if kind == QEvent.Type.MouseMove:
            return flag.Select if self.adding else flag.Deselect
        if kind == QEvent.Type.MouseButtonPress:
            ticking = several or bool(keys & Qt.KeyboardModifier.ControlModifier)
            self.adding = not (ticking and self.selectionModel().isSelected(index))
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
            if keys & Qt.KeyboardModifier.ShiftModifier and self.start.isValid() and index.isValid():
                self.adding = True
                self.selectionModel().select(QItemSelection(*sorted((QModelIndex(self.start), index))), flag.Select)
                return flag.Select
            self.start = QPersistentModelIndex(index)
        return super().selectionCommand(index, event)


class CourseScreen(QWidget):
    """One course: its past sessions on the left, the chosen one's report on the right."""

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.store = window.store
        self.course_id = None
        self.undo = ()
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.cover = look.Cover(44)
        self.title = ShortLabel("", "title")
        self.facts = ShortLabel("", "muted")
        self.progress = look.Progress()
        self.start = button(t("Start"), lambda: window.study(self.course_id), primary=True, icon="play")
        self.more = button(t("More"), lambda: None, icon="more", hint=t("Settings, study times and deleting"))
        menu = QMenu(self.more)
        for text, icon, action in ((t("Course settings…"), "settings", self._settings),
                                   (t("Plan study times…"), "calendar", self._plan)):
            look.set_icon(menu.addAction(text, action), icon)
        menu.addSeparator()
        look.set_icon(menu.addAction(t("Delete the whole course…"), self._delete), "remove")
        self.more.setMenu(menu)
        header = row(self.cover, column(self.title, self.facts, self.progress, spacing=3), self.more, self.start,
                     spacing=14)
        header.setStretch(1, 1)

        self.notice_text = label("")
        self.notice = QFrame()
        self.notice.setObjectName("notice")
        notice = row(self.notice_text, None, button(t("Undo"), self._undo, icon="undo", name="quiet"))
        notice.setContentsMargins(14, 4, 8, 4)
        self.notice.setLayout(notice)

        self.list = SessionList()
        self.list.setItemDelegate(look.SessionDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setAccessibleName(t("Past sessions"))
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)  # Ctrl or Shift and a click
        self.list.itemSelectionChanged.connect(self._selected)
        self.no_sessions = label(t("Your study sessions will be listed here."), "muted", wrap=True)
        self.no_sessions.setContentsMargins(16, 4, 16, 0)
        self.pick = button(t("Select"), self._toggle_picking, name="quiet",
                           hint=t("Choose several reports to delete or change together"))
        self.heading = label(t("Past sessions"), "heading")
        self.heading.setContentsMargins(8, 0, 0, 0)
        self.sessions_tab = button(t("Past sessions"), lambda: self.show_videos(False), name="tab")
        self.videos_tab = button(t("Videos"), lambda: self.show_videos(True), name="tab")
        for tab in (self.sessions_tab, self.videos_tab):
            tab.setCheckable(True)
        self.videos = VideoList(self.store, window.finder)
        self.videos.picked.connect(self._choose_video)
        window.finder.listed.connect(self._listed)
        heading = row(self.heading, self.sessions_tab, self.videos_tab, None, self.pick, spacing=2)
        heading.setContentsMargins(8, 0, 8, 0)
        left = panel(heading, self.no_sessions, self.list, self.videos, spacing=6, margins=(1, 6, 1, 6))
        left.layout().setStretch(2, 1)
        left.layout().setStretch(3, 1)
        left.layout().setAlignment(self.no_sessions, Qt.AlignmentFlag.AlignTop)

        self.editor = ReportEditor(self.store)
        self.editor.changed.connect(self._sync_submit)
        self.editor.title.textEdited.connect(self._show_title)
        self.report_title = label("", "small")
        self.submit = button(t("Mark as done"), self._submit, primary=True, icon="check")
        self.done = label(t("Report done"), "muted")
        self.remove = button(t("Delete this report"), self._delete_sessions, icon="remove", name="quiet")
        top = row(self.report_title, None, self.editor.status)
        top.setContentsMargins(14, 0, 14, 0)
        bottom = row(self.remove, None, self.done, self.submit)
        bottom.setContentsMargins(8, 0, 14, 0)
        self.report = panel(top, self.editor, bottom, spacing=4, margins=(1, 12, 1, 10))
        self.report.layout().setStretch(1, 1)
        self.no_report = panel(None, label(t("Nothing here yet"), "heading"),
                               label(t("Study once, and your report for that session appears here."), "muted",
                                     wrap=True),
                               None)
        self.many_title = label("", "section")
        self.many_note = label("", "muted", wrap=True)
        self.many_done = button(t("Mark as done"), lambda: self._mark_many(True), icon="check")
        self.many_due = button(t("Mark as to write"), lambda: self._mark_many(False), icon="edit")
        self.many_delete = button(t("Delete selected"), self._delete_sessions, icon="remove", name="danger")
        self.many = panel(row(self.many_title, None, button(t("Select all"), self.list.selectAll, name="quiet")),
                          self.many_note, row(self.many_done, self.many_due, None),
                          row(self.many_delete, None), None, spacing=14)
        right = QWidget()
        box = QVBoxLayout(right)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.report)
        box.addWidget(self.no_report)
        box.addWidget(self.many)

        split = QSplitter()
        split.setHandleWidth(14)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([330, 600])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 2, 32, 24)
        layout.setSpacing(16)
        layout.addLayout(header)
        layout.addWidget(self.notice)
        layout.addWidget(split, 1)

    def open(self, course_id, session_id=None, undo=()):
        """`undo` holds the ids of sessions that were just deleted."""
        self.editor.flush()
        self._set_picking(False)
        new = course_id != self.course_id
        self.course_id = course_id
        self.undo = undo
        self.notice.setVisible(bool(undo))
        course = self.store.course(course_id)
        self.title.setText(course["name"])
        self.cover.set_course(course)
        facts = [place_text(course)]
        if course["session_count"]:
            facts += [count_text(course["session_count"], "session"), duration_text(course["total_seconds"])]
        self.facts.setText(" · ".join(facts))
        self.progress.setVisible(course["page_count"] > 0)
        self.progress.set_share(progress_share(course))
        self.start.setText(t("Continue studying") if course["session_count"] else t("Start studying"))
        sessions = self.store.sessions(course_id)
        self.list.blockSignals(True)
        self.list.clear()
        for session in sessions:
            item = QListWidgetItem()
            title = session["title"] or t("Session {number}", number=session["number"])
            for role, value in ((Qt.ItemDataRole.UserRole, session["id"]), (look.SessionDelegate.TITLE, title),
                                (look.SessionDelegate.FACTS, session_facts(session)),
                                (look.SessionDelegate.DUE, not session["submitted"]),
                                (Qt.ItemDataRole.ToolTipRole, f"{title}\n{session_facts(session)}"),
                                (Qt.ItemDataRole.AccessibleTextRole, f"{title}, {session_facts(session)}")):
                item.setData(role, value)
            self.list.addItem(item)
            if session["id"] == session_id or self.list.count() == 1:
                self.list.choose(item)
        self.list.blockSignals(False)
        self.no_report.setVisible(not sessions)
        playlist = bool(youtube.playlist_id(course["url"]))
        if playlist:
            self.window_.blocker.refresh()
        self.heading.setVisible(not playlist)
        self.sessions_tab.setVisible(playlist)
        self.videos_tab.setVisible(playlist)
        self.show_videos(playlist and (not sessions if new else self.videos_tab.isChecked()))
        self._selected()

    # ---- the videos of a playlist

    def show_videos(self, on):
        """The left side shows the past sessions or, for a playlist, its videos."""
        self.sessions_tab.setChecked(not on)
        self.videos_tab.setChecked(on)
        if on and self.picking():
            self._toggle_picking()
        count = self.list.count()
        for widget, show in ((self.videos, on), (self.list, count and not on), (self.pick, count > 1 and not on),
                             (self.no_sessions, not count and not on)):
            widget.setVisible(bool(show))
        if on:
            self.videos.open(self.store.course(self.course_id))

    def _choose_video(self, video):
        """The next session starts here."""
        course = self.store.course(self.course_id)
        self.store.choose_video(self.course_id, video["number"], youtube.address(
            youtube.playlist_id(course["url"]), video["video"], video["seconds"]))
        self.open(self.course_id, self._session_id())

    def _listed(self, course_id):
        """The videos of a course are known: a course made from the link of one of them starts at its number."""
        course = self.store.course(course_id)
        if course is None:
            return
        chosen = youtube.video_id(course["last_url"])
        for video in self.store.videos(course_id):
            if video["video"] == chosen and not course["session_count"]:
                self.store.choose_video(course_id, video["number"], course["last_url"])
        if course_id == self.course_id and self.window_.stack.currentWidget() is self:
            self.editor.flush()
            self.open(course_id, self._session_id(), self.undo)

    def _session_ids(self):
        return [item.data(Qt.ItemDataRole.UserRole) for item in self.list.selectedItems()]

    def _session_id(self):
        """The one session whose report is shown, if it is just one."""
        chosen = self._session_ids()
        return chosen[0] if len(chosen) == 1 and not self.picking() else None

    # ---- several at once

    def picking(self):
        return self.list.itemDelegate().picking

    def _set_picking(self, on):
        self.list.itemDelegate().picking = on
        mode = QListWidget.SelectionMode
        self.list.setSelectionMode(mode.MultiSelection if on else mode.ExtendedSelection)
        self.pick.setText(t("Cancel") if on else t("Select"))
        self.list.viewport().update()

    def _toggle_picking(self):
        """Tick boxes: every click adds or removes one."""
        on = not self.picking()
        item = self.list.currentItem()
        self.list.blockSignals(True)
        self._set_picking(on)
        self.list.clearSelection()
        if not on:
            self.list.choose(item or self.list.item(0))
        self.list.blockSignals(False)
        self._selected()

    def _show_many(self, chosen):
        self.many_title.setText(t("{things} selected", things=count_text(len(chosen), "report")) if chosen else
                                t("Select reports"))
        sessions = [self.store.session(one) for one in chosen]
        self.ready = [one["id"] for one in sessions if not one["submitted"] and has_words(one["report"])]
        finished = [one for one in sessions if one["submitted"]]
        empty = len([one for one in sessions if not has_words(one["report"])])
        self.many_note.setText(t("Click the ones you want in the list.") if not chosen else
                               t("Still empty: {number}", number=empty) if empty else "")
        self.many_note.setVisible(bool(self.many_note.text()))
        self.many_done.setEnabled(bool(self.ready))
        self.many_done.setToolTip(t("Empty reports stay marked “To write”"))
        self.many_due.setEnabled(bool(finished))
        self.many_delete.setEnabled(bool(chosen))

    def _mark_many(self, done):
        for session_id in self.ready if done else self._session_ids():
            self.store.submit_report(session_id, done)
        self.open(self.course_id, self._session_ids()[0])

    def _selected(self):
        chosen = self._session_ids()
        if not chosen and not self.picking() and self.list.currentItem():
            self.list.currentItem().setSelected(True)  # Ctrl and a click took the last one away
            return
        many = self.picking() or len(chosen) > 1
        self.many.setVisible(many)
        self.report.setVisible(not many and bool(chosen))
        if many:
            self.editor.open(None)
            self._show_many(chosen)
            return
        session_id = self._session_id()
        self.editor.open(session_id)
        if session_id:
            self.report_title.setText(self.list.selectedItems()[0].data(look.SessionDelegate.FACTS))
        self._sync_submit()

    def _show_title(self, text):
        for item in self.list.selectedItems():
            item.setData(look.SessionDelegate.TITLE, text.strip() or t("Untitled"))

    def _sync_submit(self):
        session_id = self._session_id()
        due = session_id is not None and not self.store.session(session_id)["submitted"]
        self.submit.setVisible(due)
        self.done.setVisible(session_id is not None and not due)
        self.submit.setEnabled(not self.editor.is_empty())

    def _submit(self):
        self.editor.flush()
        session_id = self._session_id()
        self.store.submit_report(session_id)
        self.open(self.course_id, session_id)

    def _delete_sessions(self):
        """No question first: it can be undone right here, or later from Settings."""
        chosen = self._session_ids()
        name = self.list.selectedItems()[0].data(look.SessionDelegate.TITLE)
        self.editor.open(None)
        for session_id in chosen:
            self.store.delete_session(session_id)
        self.notice_text.setText(
            t("Deleted {things} and their sessions.", things=count_text(len(chosen), "report")) if len(chosen) > 1 else
            t("Deleted “{name}” and its session.", name=name if len(name) < 60 else name[:57] + "…"))
        self.open(self.course_id, undo=chosen)

    def _undo(self):
        for session_id in self.undo:
            self.store.restore_session(session_id)
        self.open(self.course_id, self.undo[0])

    def _plan(self):
        self.window_.show_schedule()
        self.window_.schedule.edit(weekday=datetime.now().weekday(), course_id=self.course_id)

    def _settings(self):
        """Name, icon, colour and letter."""
        self.editor.flush()
        if CourseSettings(self.store, self.store.course(self.course_id), self.window_).exec():
            self.window_.sidebar.refresh()
            self.open(self.course_id, self._session_id())

    def _delete(self):
        self.editor.flush()
        if ConfirmByName(self.store.course(self.course_id), self.window_).exec():
            self.editor.open(None)
            self.store.delete_course(self.course_id)
            self.window_.show_home()


class StudyScreen(QWidget):
    """Material on the left; the report and Ask on the right. Times are logged silently."""

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.store = window.store
        self.session_id = None  # the session on screen
        self.running = False
        self.pane = None
        self.web = None
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        self.cover = look.Cover(26)
        self.title = ShortLabel("", "section")
        self.notice = label("", "muted")
        self.end = button(t("End session"), self.finish, primary=True, icon="stop")
        self.later = button(t("Write it later"), self.leave)
        self.submit = button(t("Mark report as done"), self._submit, primary=True, icon="check")
        self.toggle_report = button(t("Hide notes"), lambda: self.show_report(self.report_panel.isHidden()),
                                    icon="panel", name="quiet")
        self.toggle_report.setToolTip(t("Show or hide the side panel (F9)"))
        self.pdf = PdfPane(self.store, look.current)
        self.pdf.quoted.connect(self._quote)
        QShortcut(QKeySequence("Ctrl+F"), self, lambda: self.pane is self.pdf and self.pdf.find(),
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.viewer = QStackedWidget()
        self.viewer.addWidget(self.pdf)
        left = panel(self.viewer, margins=(1, 1, 1, 1))

        self.editor = ReportEditor(self.store)
        self.editor.changed.connect(self._sync)
        self.helper = AiPanel(window.ai)
        self.helper.report = lambda: self.editor.text.toPlainText()
        self.helper.passage = self._passage
        self.pdf.view.selected.connect(self.helper.show_selection)
        self.helper.add_to_report.connect(self._add_answer)
        self.helper.open_settings.connect(window.show_ai_settings)
        self.pdf.view.page_changed.connect(lambda *_: self.pane is self.pdf and self.helper.show_page(self.pdf.page()))
        self.report_tab = button(t("Report"), lambda: self.show_tab(self.editor), name="tab")
        self.helper_tab = button(t("Ask"), lambda: self.show_tab(self.helper), name="tab")
        self.videos = VideoList(self.store, window.finder)
        self.videos.picked.connect(self._choose_video)
        self.videos_tab = button(t("Videos"), lambda: self.show_tab(self.videos), name="tab")
        for tab in (self.report_tab, self.videos_tab, self.helper_tab):
            tab.setCheckable(True)
        tabs = row(self.report_tab, self.videos_tab, self.helper_tab, None, self.editor.status, spacing=2)
        tabs.setContentsMargins(8, 0, 14, 0)
        line = QFrame()
        line.setObjectName("line")
        line.setFixedHeight(1)
        self.side = QStackedWidget()
        self.side.addWidget(self.editor)
        self.side.addWidget(self.helper)
        self.side.addWidget(self.videos)
        self.report_panel = panel(tabs, line, self.side, spacing=0, margins=(1, 3, 1, 1))
        self.report_panel.layout().setStretch(2, 1)
        split = QSplitter()
        split.setHandleWidth(10)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(self.report_panel)
        split.setStretchFactor(0, 1)
        split.setSizes([800, 400])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 14)
        header = row(self.cover, self.title, self.notice, self.toggle_report, window.theme_button("quiet"),
                     window.full_screen_button("quiet"), self.later, self.submit, self.end, spacing=8)
        header.setStretch(1, 1)
        layout.addLayout(header)
        layout.addWidget(split, 1)
        self.show_tab(self.editor)

        self.save_timer = QTimer(self, interval=SAVE_EVERY_MS)
        self.save_timer.timeout.connect(self.tick)

    def show_tab(self, widget):
        self.side.setCurrentWidget(widget)
        self.report_tab.setChecked(widget is self.editor)
        self.helper_tab.setChecked(widget is self.helper)
        self.videos_tab.setChecked(widget is self.videos)
        if widget is self.videos:
            self.videos.show_chosen()
        self.editor.status.setVisible(widget is self.editor)

    def _quote(self, text, page):
        self.show_report(True)
        self.editor.insert_quote(text, page)

    def _add_answer(self, text):
        self.show_report(True)
        self.editor.add_text(text)

    def _passage(self):
        """The text selected in the material."""
        if self.pane is None:
            return ""
        return self.pdf.view.selected_text() if self.pane is self.pdf else self.web.view.selectedText()

    def _material(self, first, last, ready):
        """The text of these pages, for Ask."""
        if self.pane is self.pdf:
            ready(self.pdf.page_texts(first, last))
        elif self.web.playlist:
            ready([(0, self.web.video.get("place", ""))])  # what is said in a video can't be read
        else:
            self.web.web_page.toPlainText(lambda text: ready([(0, text)]))

    def show_report(self, show):
        self.report_panel.setVisible(show)
        self.toggle_report.setText(t("Hide notes") if show else t("Show notes"))
        if show:
            self.show_tab(self.editor)
            self.editor.text.setFocus()

    def begin(self, course_id):
        course = self.store.course(course_id)
        if course["kind"] == "pdf":
            if not self.pdf.open(self.store.pdf_path(course), course["page"], course["scroll"]):
                QMessageBox.warning(self, t("PDF not found"),
                                    t("This course's PDF could not be opened. It may have been removed from "
                                    "the program's data folder."))
                return False
            self.pane = self.pdf
        else:
            if self.web is None:
                self.web = WebPane(self.window_.browser())
                self.viewer.addWidget(self.web)
                self.web.moved.connect(self._video_moved)
                self.web.web_page.selectionChanged.connect(self.helper.show_selection)
            self.window_.finder.stop()  # the player on screen tells the same
            self.web.open(course)
            self.pane = self.web
        self.viewer.setCurrentWidget(self.pane)
        self.course_id = course_id
        playlist = self.pane is self.web and bool(self.web.playlist)
        self.videos_tab.setVisible(playlist)
        self.helper_tab.setVisible(self.store.setting("ask", "yes") == "yes")
        if playlist:
            self.window_.blocker.refresh()
            self.videos.open(course, find=False)
        self.title.setText(course["name"])
        self.cover.set_course(course)
        self.session_id = self.store.start_session(course_id)
        self.last_tick = time.time()
        self.running = True
        self.editor.open(self.session_id)
        self.editor.current_page = self.pdf.page if self.pane is self.pdf else None
        self.editor.page_action.setVisible(self.pane is self.pdf)
        self.helper.open(course["name"], self._material,
                         course["page_count"] if self.pane is self.pdf else 0, course["page"])
        self.show_tab(self.editor)
        self.save_timer.start()
        self.notice.setText("")
        self._sync()
        (self.pdf.view if self.pane is self.pdf else self.pane.view).setFocus()  # so the arrow keys work at once
        return True

    def tick(self):
        """Save the time and place. Returns False if the computer had been asleep."""
        now = max(time.time(), self.last_tick)  # the clock may be set back
        if now - self.last_tick > SLEEP_GAP_SECONDS:
            self._close_session(t("Session ended when the computer went to sleep"))
            return False
        self.last_tick = now
        self.store.save_progress(self.session_id, now=now, **self.pane.position())
        if self.pane is self.web and self.web.playlist:
            self.store.save_video_time(self.course_id, self.web.video_id, self.web.seconds)
        return True

    # ---- the videos of a playlist

    def _choose_video(self, video):
        """Switch without ending the session. Afterwards the time in each video is still known."""
        if self.running:
            self.tick()
        self.web.choose(self.store.video(self.course_id, video["video"]))
        self._show_videos()

    def _video_moved(self):
        """The player went to another video, or told for the first time what is in the playlist."""
        if [one["video"] for one in self.store.videos(self.course_id)] != list(dict.fromkeys(self.web.videos)):
            self.store.set_videos(self.course_id, self.web.videos)
        if self.web.video["place"]:
            self.store.name_video(self.web.video_id, self.web.video["place"])
        self._show_videos()

    def _show_videos(self):
        if self.running:
            self.tick()
        self.videos.open({"id": self.course_id, "url": self.web.home_url, "last_url": self.web.video["url"]}, find=False)

    def finish(self):
        """End the session now; the report can still be written."""
        if self.running and self.tick():
            self._close_session(t("Session ended"))

    def _close_session(self, reason):
        self.running = False
        self.save_timer.stop()
        self.store.end_session(self.session_id)
        session = self.store.session(self.session_id)
        course = self.store.course(self.course_id)
        self.notice.setText(f"{reason} · {t('page {page}', page=session['end_page'])}" if self.pane is self.pdf else
                            f"{reason} · {place_text(course)}" if course["page_count"] else reason)
        self._sync()
        self.show_report(True)
        self.editor.focus()

    def _sync(self):
        self.end.setVisible(self.running)
        self.later.setVisible(not self.running)
        self.submit.setVisible(not self.running)
        self.submit.setEnabled(not self.editor.is_empty())

    def _submit(self):
        self.editor.flush()
        self.store.submit_report(self.session_id)
        self.leave()

    def shut(self):
        self.helper.reset()
        self.finish()
        self.editor.flush()
        if self.pane:
            self.pane.shut()
            self.pane = None

    def leave(self):
        self.shut()
        self.window_.show_course(self.course_id, self.session_id)


class SettingsScreen(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.store = window.store
        self.ai = window.ai
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        self.themes = {}
        themes = QHBoxLayout()
        themes.setSpacing(8)
        for name in look.THEMES:
            choice = QPushButton(look.theme_swatch(name), t(name))
            choice.setObjectName("choice")
            choice.setCheckable(True)
            choice.setIconSize(QSize(20, 20))
            choice.clicked.connect(lambda _=False, name=name: window.change_theme(name))
            self.themes[name] = choice
            themes.addWidget(choice)
        themes.addStretch()

        self.patterns, self.pattern_looks = {}, {}
        patterns = QGridLayout()
        patterns.setSpacing(8)
        names = {"theme": "Match the theme", **{key: name for key, (name, *_) in PATTERNS.items()}, "none": "No pattern"}
        for number, (key, name) in enumerate(names.items()):
            choice = self._choice(t(name), "pattern", key, self.patterns)
            choice.setIconSize(QSize(44, 28))
            choice.setIcon(swatch(key))
            choice.ensurePolished()
            choice.setMinimumWidth(choice.sizeHint().width() + 14)  # bold when chosen
            patterns.addWidget(choice, number // 3, number % 3)
        patterns.setColumnStretch(3, 1)
        details = row(spacing=8)
        for setting, caption, kinds in (("pattern_size", t("Size"), SIZES),
                                        ("pattern_strength", t("Strength"), STRENGTHS)):
            details.addWidget(label(caption, "muted"))
            self.pattern_looks[setting] = {}
            for key, (name, _) in kinds.items():
                details.addWidget(self._choice(t(name), setting, key, self.pattern_looks[setting]))
            details.addSpacing(16)
        details.addStretch()

        self.languages = {}
        languages = QHBoxLayout()
        languages.setSpacing(8)
        for code, name in LANGUAGES.items():
            choice = QPushButton(name)
            choice.setObjectName("choice")
            choice.setCheckable(True)
            choice.setChecked(code == words.current)
            choice.clicked.connect(lambda _=False, code=code: window.change_language(code))
            choice.setMinimumWidth(choice.sizeHint().width() + 10)  # bold when chosen
            self.languages[code] = choice
            languages.addWidget(choice)
        languages.addStretch()

        self.service = QComboBox()
        self.service.setAccessibleName(t("AI service"))
        for key, (name, *_) in SERVICES.items():
            self.service.addItem(t(name), key)
        self.service.currentIndexChanged.connect(self._service_chosen)
        self.service_note = label("", "muted", wrap=True)
        self.address = QLineEdit()
        self.address.setPlaceholderText(t("For example: http://localhost:1234/v1"))
        self.address.editingFinished.connect(
            lambda: self.store.save_setting("ai_address", self.address.text().strip()))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.textEdited.connect(lambda _: self.save_key.setEnabled(True))
        self.key.returnPressed.connect(self._save_key)
        self.save_key = button(t("Save key"), self._save_key, icon="key")
        self.get_key = button(t("Get a key"), self._get_key)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setAccessibleName(t("Model"))
        self.model.lineEdit().setPlaceholderText(t("Press “Find models”"))
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model.currentTextChanged.connect(lambda text: self.ai.save_model(text.strip()))
        self.find = button(t("Find models"), self._find_models, icon="reload")
        self.message = label("", "", wrap=True)
        self.client = Client(self.ai, self)
        self.client.models.connect(self._models_found)
        self.rows = {}
        fields = QGridLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(10)
        for number, (name, items) in enumerate((("Service", [self.service]), ("", [self.service_note]),
                                                ("Address", [self.address]),
                                                ("API key", [self.key, self.save_key, self.get_key]),
                                                ("Model", [self.model, self.find]), (" ", [self.message]))):
            holder = QWidget()
            line = row(*items, spacing=8)
            line.setContentsMargins(0, 0, 0, 0)
            line.setStretch(0, 1)
            holder.setLayout(line)
            caption = label(t(name) if name.strip() else "")
            fields.addWidget(caption, number, 0)
            fields.addWidget(holder, number, 1)
            self.rows[name] = caption, holder
        fields.setColumnStretch(1, 1)
        fields.setContentsMargins(0, 0, 0, 0)
        self.ask_fields = QWidget()
        self.ask_fields.setLayout(fields)
        self.use_ask = QCheckBox(t("Show Ask in study sessions"))
        self.use_ask.toggled.connect(self._switch_ask)
        self.ai_panel = panel(label(t("Ask"), "heading"),
                              label(t("Quizzes you on what you read, checks your report for gaps and explains "
                                      "passages."), "muted", wrap=True), self.use_ask, self.ask_fields)

        self.remind = QCheckBox(t("Remind me when a planned study time starts, while Study Ledger is open"))
        self.remind.toggled.connect(lambda on: self.store.save_setting("remind", "yes" if on else "no"))

        self.blocker = window.blocker
        self.block_ads = QCheckBox(t("Block ads in YouTube playlists"))
        self.block_ads.toggled.connect(self.blocker.switch)
        self.filters = label("", "muted", wrap=True)
        self.blocker.changed.connect(self._show_filters)

        self.deleted = QVBoxLayout()
        self.deleted.setSpacing(6)
        self.content = scrolling(column(
            panel(label(t("Theme"), "heading"), themes),
            panel(label(t("Background pattern"), "heading"),
                  label(t("A faint geometric pattern, like the tilework of old buildings, in the colours of the theme."),
                        "muted", wrap=True), patterns, details),
            panel(label(t("Language"), "heading"), languages),
            self.ai_panel,
            panel(label("YouTube", "heading"), self.block_ads,
                  label(t("Uses the filters of uBlock Origin Lite, which are downloaded from GitHub and kept up to "
                          "date. YouTube doesn't allow ad blockers: if videos stop playing, turn this off."),
                        "muted", wrap=True), self.filters),
            panel(label(t("Schedule"), "heading"), self.remind),
            panel(label(t("Recently deleted"), "heading"),
                  label(t("Deleted courses and reports stay here until you delete them here too."), "muted",
                        wrap=True), self.deleted),
            panel(label(t("Your data"), "heading"),
                  label(t("Everything is saved in one folder on this computer. Copy it to make a backup."), "muted",
                        wrap=True),
                  row(button(t("Open the data folder"), self._open_folder), None)), None, spacing=16))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 2, 32, 12)
        layout.setSpacing(16)
        layout.addWidget(label(t("Settings"), "title"))
        layout.addWidget(self.content, 1)

    def refresh(self):
        self.mark_theme()
        self.remind.setChecked(self.store.setting("remind", "yes") == "yes")
        self.use_ask.setChecked(self.store.setting("ask", "yes") == "yes")
        self.ask_fields.setVisible(self.use_ask.isChecked())
        self.block_ads.blockSignals(True)
        self.block_ads.setChecked(self.blocker.on)
        self.block_ads.blockSignals(False)
        self._show_filters()
        self.service.blockSignals(True)
        self.service.setCurrentIndex(self.service.findData(self.ai.service))
        self.service.blockSignals(False)
        self._show_service()
        self._show_deleted()

    def mark_theme(self):
        for name, choice in self.themes.items():
            choice.setChecked(look.THEMES[name] is look.current)
        self._mark_pattern()

    # ---- background pattern

    def _choice(self, text, setting, key, group):
        """One of several buttons of which one is chosen."""
        choice = QPushButton(text)
        choice.setObjectName("choice")
        choice.setCheckable(True)
        choice.clicked.connect(lambda: self._set_pattern(setting, key))
        group[key] = choice
        return choice

    def _set_pattern(self, setting, key):
        self.store.save_setting(setting, key)
        self._mark_pattern()
        self.window_.backdrop.update()

    def _mark_pattern(self):
        now = self.store.setting("pattern", "theme")
        for key, choice in self.patterns.items():
            choice.setChecked(key == now)
            choice.setIcon(swatch(OF_THEME[look.theme_name()] if key == "theme" else key))
        for setting, normal in (("pattern_size", "medium"), ("pattern_strength", "medium")):
            for key, choice in self.pattern_looks[setting].items():
                choice.setChecked(key == self.store.setting(setting, normal))
                choice.setEnabled(now != "none")

    # ---- Ask

    def _show_filters(self):
        blocker = self.blocker
        self.filters.setVisible(blocker.on)
        self.filters.setText(
            t("Downloading the filters…") if blocker.busy else
            t("The filters could not be downloaded. The next try is when you open a playlist.")
            if blocker.failed and not blocker.version else
            t("Filters: version {version}", version=blocker.version) if blocker.version else
            t("The filters are downloaded when you open a playlist."))

    def _switch_ask(self, on):
        self.store.save_setting("ask", "yes" if on else "no")
        self.ask_fields.setVisible(on)

    def _service_chosen(self):
        self.ai.service = self.service.currentData()
        self._show_service()

    def _show_service(self):
        service = self.ai.service
        self.service_note.setText(t(SERVICES[service][3]))
        for name, show in (("Address", service == "other"), ("API key", service not in (COPY, "ollama")),
                           ("Model", service != COPY)):
            for widget in self.rows[name]:
                widget.setVisible(show)
        self.address.setText(self.store.setting("ai_address"))
        self.key.clear()
        self.key.setPlaceholderText(t("Saved. Paste a new key to replace it.") if self.ai.key() else
                                    t("Paste your key here"))
        self.save_key.setEnabled(False)
        self.get_key.setVisible(bool(SERVICES[service][2]))
        self._fill_models([self.ai.model()] if self.ai.model() else [])
        self._say("")

    def _fill_models(self, names):
        self.model.blockSignals(True)
        chosen = self.ai.model()
        self.model.clear()
        self.model.addItems(names)
        self.model.setCurrentIndex(self.model.findText(chosen))
        self.model.setEditText(chosen)
        self.model.blockSignals(False)

    def _say(self, text):
        self.message.setText(text)
        for widget in self.rows[" "]:
            widget.setVisible(bool(text))

    def _save_key(self):
        self.ai.save_key(self.key.text().strip())
        self._show_service()
        if self.ai.key():
            self._find_models()
        else:
            self._say(t("The key was removed."))

    def _get_key(self):
        QDesktopServices.openUrl(QUrl(SERVICES[self.ai.service][2]))

    def _find_models(self):
        self.store.save_setting("ai_address", self.address.text().strip())
        problem = self.ai.problem()
        if problem and problem != t("Choose a model in Settings."):
            self._say(problem)
            return
        self.find.setEnabled(False)
        self._say(t("Asking the service…"))
        self.asked = self.ai.service
        self.client.list_models()

    def _models_found(self, names, trouble):
        self.find.setEnabled(True)
        if self.asked != self.ai.service:
            return  # another service was chosen in the meantime
        if trouble:
            self._say(trouble)
            return
        if self.ai.model() not in names:
            self.ai.save_model(good_default(self.ai.service, names))
        self._fill_models(names)
        self._say(t("Connected. Open a course and choose the Ask tab.") if self.ai.model() else
                  t("Connected. Now choose a model from the list."))

    # ---- recently deleted

    def _show_deleted(self):
        clear(self.deleted)
        for course in self.store.deleted_courses():
            facts = " · ".join((t("Course"), count_text(course["session_count"], "session"),
                                t("deleted {date}", date=date_text(course["deleted_at"]))))
            self._deleted_row(course["name"], facts, lambda one=course["id"]: self.store.restore_course(one),
                              lambda one=course["id"]: self.store.erase_course(one))
        for session in self.store.deleted_sessions():
            facts = f"{t('Report')} · {session['name']} · {session_facts(session)}"
            self._deleted_row(session["title"] or t("Untitled report"), facts,
                              lambda one=session["id"]: self.store.restore_session(one),
                              lambda one=session["id"]: self.store.erase_session(one))
        if not self.deleted.count():
            self.deleted.addWidget(label(t("Nothing here."), "muted"))

    def _deleted_row(self, name, facts, restore, erase):
        def bring_back():
            restore()
            self.window_.sidebar.refresh()
            self._show_deleted()

        def remove():
            if self.window_.confirm(t("Delete “{name}”?", name=name), t("This can't be undone."), t("Delete")):
                erase()
                self._show_deleted()
        line = row(column(ShortLabel(name), ShortLabel(facts, "small"), spacing=0),
                   button(t("Restore"), bring_back, icon="undo"), button(t("Delete"), remove, name="danger"), spacing=8)
        line.setStretch(0, 1)
        line.setContentsMargins(0, 4, 0, 4)
        holder = QWidget()
        holder.setLayout(line)
        self.deleted.addWidget(holder)

    def _open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder)))


# ---------------------------------------------------------------- main window

class Sidebar(QFrame):
    """Where you can go: today, the schedule, every course, and settings."""

    WIDTH = 216

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(self.WIDTH)
        mark = QLabel()
        mark.setPixmap(look.app_icon().pixmap(QSize(28, 28)))
        brand = row(mark, label(APP_NAME, "brand"), None, spacing=10)
        brand.setContentsMargins(6, 0, 0, 10)
        self.today = self._link(t("Today"), window.show_home, "home")
        self.schedule = self._link(t("Schedule"), window.show_schedule, "calendar")
        self.settings = self._link(t("Settings"), window.show_settings, "settings")
        self.courses = QVBoxLayout()
        self.courses.setSpacing(2)
        self.course_links = {}
        caption = label(t("COURSES"), "caps")
        caption.setContentsMargins(10, 12, 0, 2)
        layout = column(brand, self.today, self.schedule, caption,
                        scrolling(column(self.courses, self._link(t("Add course"), window.new_course, "plus", False),
                                         None, spacing=2)),
                        window.theme_button("nav"), window.language_button("nav"), self.settings, spacing=2)
        layout.setStretch(4, 1)
        layout.setContentsMargins(10, 16, 10, 12)
        self.setLayout(layout)
        self.scroll_page = layout.itemAt(4).widget().widget()
        self.scroll_page.setObjectName("courses")

    def _link(self, text, action, icon="", checkable=True):
        link = button(text, action, icon=icon, name="nav")
        link.setCheckable(checkable)
        if checkable:  # the current screen decides what is marked, not the click
            link.clicked.connect(lambda: self.mark())
        return link

    def refresh(self):
        clear(self.courses)
        self.course_links = {}
        for course in self.window_.store.courses():
            link = self._link("", lambda one=course["id"]: self.window_.show_course(one))
            link.setIcon(look.course_icon(course, 28))
            link.setIconSize(QSize(28, 28))
            link.setText(link.fontMetrics().elidedText(course["name"], Qt.TextElideMode.ElideRight,
                                                       self.WIDTH - 92).replace("&", "&&"))
            link.setToolTip(course["name"])
            link.setAccessibleName(course["name"])
            self.course_links[course["id"]] = link
            self.courses.addWidget(link)
        self.mark()

    def mark(self):
        window = self.window_
        shown = window.stack.currentWidget()
        self.today.setChecked(shown is window.home)
        self.schedule.setChecked(shown is window.schedule)
        self.settings.setChecked(shown is window.settings)
        for course_id, link in self.course_links.items():
            link.setChecked(shown is window.course and window.course.course_id == course_id)


class MainWindow(FramelessWindow):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.ai = Settings(store)
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1080, 600)
        self.full_screen_buttons = []
        QShortcut(QKeySequence("F11"), self, self.toggle_full_screen)
        self.escape = QShortcut(QKeySequence("Esc"), self, self.toggle_full_screen)
        self.escape.setEnabled(False)
        self.profile = None
        self.blocker = Blocker(store, self)
        self.finder = Finder(store, self.browser, self)
        self.stack = QStackedWidget()
        self.home = HomeScreen(self)
        self.schedule = ScheduleScreen(self)
        self.course = CourseScreen(self)
        self.studying = StudyScreen(self)
        self.settings = SettingsScreen(self)
        for screen in (self.home, self.schedule, self.course, self.studying, self.settings):
            self.stack.addWidget(screen)
        self.sidebar = Sidebar(self)
        self.backdrop = middle = Backdrop(store)
        self.top_edge = TopEdge(self)
        layout = row(self.sidebar, column(self.top_edge, self.stack, spacing=0), spacing=0)
        layout.setContentsMargins(0, 0, 0, 0)
        middle.setLayout(layout)
        self.setCentralWidget(middle)
        QShortcut(QKeySequence("F9"), self.studying, self.studying.toggle_report.click,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.reminded = set()
        self.tray = None
        self.clock = QTimer(self, interval=20000)
        self.clock.timeout.connect(self.remind)
        self.clock.start()
        self._restore_place()  # last, because it may switch to full screen, which updates the buttons
        self.show_home()

    def browser(self):
        """Where websites and YouTube keep their sign-ins. Starting it takes a moment, so only when it is needed."""
        if self.profile is None:
            from PySide6.QtWebEngineCore import QWebEngineProfile
            self.profile = QWebEngineProfile("study", self)
            self.profile.setPersistentStoragePath(str(self.store.folder / "web"))
            self.profile.setCachePath(str(self.store.folder / "web-cache"))
            self.blocker.attach(self.profile)
        return self.profile

    # ---- window

    def _restore_place(self):
        """Open where the window was last time, on the same monitor."""
        place = self.store.setting("window")
        if place and self.restoreGeometry(QByteArray.fromBase64(place.encode())):
            return
        room = QApplication.primaryScreen().availableSize()
        self.resize(QSize(1280, 800).boundedTo(room * 0.96))

    def full_screen_button(self, name):
        widget = button(t("Full screen"), self.toggle_full_screen, icon="expand", name=name)
        widget.setToolTip(t("Full screen (F11)"))
        self.full_screen_buttons.append(widget)
        return widget

    def toggle_full_screen(self):
        # Changing only this flag means leaving returns to a maximised or normal window, as before.
        self.setWindowState(self.windowState() ^ Qt.WindowState.WindowFullScreen)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            full = self.isFullScreen()
            self.escape.setEnabled(full)
            for widget in self.full_screen_buttons:
                look.set_icon(widget, "shrink" if full else "expand")
                widget.setText(t("Exit full screen") if full else t("Full screen"))
                widget.setToolTip(t("Exit full screen (Esc)") if full else t("Full screen (F11)"))

    def change_theme(self, name):
        look.apply_theme(QApplication.instance(), name)
        self.store.save_setting("theme", name)
        self.studying.pdf.set_theme(look.current)
        self.settings.mark_theme()

    def change_language(self, code):
        """Every text is set when the window is made, so a new one takes this one's place."""
        for one, choice in self.settings.languages.items():
            choice.setChecked(one == words.current)
        if code == words.current:
            return
        self.course.editor.flush()  # the new window reads the report from the database
        self.store.save_setting("language", code)
        words.use(code)
        self._save_place()
        window = MainWindow(self.store)
        screen = self.stack.currentWidget()
        if screen is self.settings:
            window.show_settings()
        elif screen is self.schedule:
            window.show_schedule()
        elif screen is self.course:
            window.show_course(self.course.course_id)
        window.show()
        QApplication.instance().window = window  # keeps it alive
        self.close()
        self.deleteLater()

    def theme_button(self, name):
        widget = button(t("Theme"), lambda: None, icon="palette", name=name)
        menu = QMenu(widget)
        choices = QActionGroup(menu)
        for theme in look.THEMES:
            choice = choices.addAction(menu.addAction(look.theme_swatch(theme), t(theme)))
            choice.setData(theme)
            choice.setCheckable(True)
            choice.triggered.connect(lambda _=False, theme=theme: self.change_theme(theme))

        def mark():
            for choice in choices.actions():
                choice.setChecked(look.THEMES[choice.data()] is look.current)
        menu.aboutToShow.connect(mark)
        return self._opens(widget, menu)

    def language_button(self, name):
        widget = button(t("Language"), lambda: None, icon="globe", name=name)
        menu = QMenu(widget)
        choices = QActionGroup(menu)
        for code, language in LANGUAGES.items():
            choice = choices.addAction(menu.addAction(language))
            choice.setCheckable(True)
            choice.setChecked(code == words.current)
            # Once the menu has closed, because changing the language replaces this window.
            choice.triggered.connect(lambda _=False, code=code: QTimer.singleShot(
                0, self, lambda: self.change_language(code)))
        return self._opens(widget, menu)

    @staticmethod
    def _opens(widget, menu):
        # Buttons with a built-in menu ignore the left alignment of the sidebar.
        widget.clicked.connect(lambda: menu.exec(widget.mapToGlobal(
            widget.rect().bottomRight() if words.right_to_left() else widget.rect().bottomLeft())))
        widget.choices = menu
        return widget

    # ---- going places

    def _show(self, screen):
        """Every change of screen goes through here, so nothing is left unsaved or running."""
        if self.stack.currentWidget() is self.studying and screen is not self.studying:
            self.studying.shut()
        if screen is not self.course:
            self.course.editor.flush()
            self.finder.stop()
        self.stack.setCurrentWidget(screen)
        self.sidebar.setVisible(screen is not self.studying)
        self.sidebar.refresh()

    def show_home(self):
        self._show(self.home)
        self.home.refresh()
        self.home.setFocus()

    def show_schedule(self):
        self._show(self.schedule)
        self.schedule.refresh()

    def show_settings(self):
        self._show(self.settings)
        self.settings.refresh()

    def show_ai_settings(self):
        self.show_settings()
        QTimer.singleShot(0, lambda: self.settings.content.ensureWidgetVisible(self.settings.ai_panel))

    def refresh_plan(self):
        self.schedule.refresh()
        self.home.refresh()

    def show_course(self, course_id, session_id=None):
        self.course.open(course_id, session_id)
        self._show(self.course)
        self.course.list.setFocus()

    def study(self, course_id):
        self._show(self.studying)
        if not self.studying.begin(course_id):
            self.show_course(course_id)

    def new_course(self):
        dialog = CourseDialog(self.store, self)
        if dialog.exec():
            self.show_course(dialog.course_id)

    # ---- reminders

    def remind(self, now=None):
        """Shows a notification in the minute a planned study time starts. Returns what it announced."""
        now = now or datetime.now()
        if self.store.setting("remind", "yes") != "yes" or self.studying.running:
            return None
        for slot in self.store.slots(now.weekday()):
            key = now.date(), slot["id"], slot["start"]
            if slot["start"] == now.hour * 60 + now.minute and key not in self.reminded:
                self.reminded.add(key)
                self._notify(t("Time for {name}", name=slot["name"]),
                             t("You planned {time} now.", time=duration_text(slot["minutes"] * 60)))
                return slot["name"]
        return None

    def _notify(self, title, text):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self.tray is None:
            self.tray = QSystemTrayIcon(look.app_icon(), self)
            self.tray.setToolTip(APP_NAME)
            for signal in (self.tray.messageClicked, self.tray.activated):
                signal.connect(lambda *_: self._come_forward())
        self.tray.show()
        self.tray.showMessage(title, text, look.app_icon())

    def _come_forward(self):
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def confirm(self, title, text, action):
        box = QMessageBox(QMessageBox.Icon.Warning, title, title, parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText(text)
        yes = box.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(t("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is yes

    def closeEvent(self, event):
        """Closing the window ends the session; its report stays marked "To write"."""
        if self.stack.currentWidget() is self.studying:
            self.studying.shut()
        self.finder.stop()
        self.course.editor.flush()
        self.clock.stop()
        if self.tray:
            self.tray.hide()
        if self.isVisible():
            self._save_place()
        event.accept()

    def _save_place(self):
        self.store.save_setting("window", self.saveGeometry().toBase64().data().decode())


def main():
    if sys.platform == "win32":  # its own taskbar button and icon, not Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StudyLedger.App")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    look.apply_theme(app, look.DEFAULT_THEME)
    app.setWindowIcon(look.app_icon())
    data = ROOT / "data"
    try:
        data.mkdir(exist_ok=True)
        lock = QLockFile(str(data / "running.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(200):
            if lock.error() == QLockFile.LockError.LockFailedError:
                QMessageBox.information(None, APP_NAME, t("Study Ledger is already open."))
                return 0
            raise PermissionError(data)
        store = Store(data)
    except PermissionError:
        QMessageBox.warning(None, APP_NAME, t("Study Ledger can't save in this folder:")
                            + f"\n{ROOT}\n\n" +
                            t("Move it somewhere you can write to, such as Documents, and start it again."))
        return 1
    store.recover()
    look.apply_theme(app, store.setting("theme", look.DEFAULT_THEME))
    words.use(store.setting("language", "en"))
    app.window = MainWindow(store)
    app.window.show()
    code = app.exec()
    for converter in list(Converter.unfinished):
        converter.wait()
        converter.target.unlink(missing_ok=True)
    store.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
