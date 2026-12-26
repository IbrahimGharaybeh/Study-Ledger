"""The list of a YouTube playlist's videos, with their pictures."""

import json

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPixmap, QTextLayout, QTextOption
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkRequest
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget

import look
import words
import youtube
from ui import button, label, row
from words import t


class Finder(QObject):
    """Asks YouTube what is in a playlist. Titles and pictures are only fetched for videos that are on screen."""

    listed = Signal(int)   # course id: its videos are known now
    failed = Signal(int)
    changed = Signal()     # a title or picture arrived
    PATIENCE_MS = 30000

    def __init__(self, store, profile, parent):
        super().__init__(parent)
        self.store = store
        self.profile = profile  # a function, because the browser is only started when it is needed
        self.network = QNetworkAccessManager(self)
        cache = QNetworkDiskCache(self.network)
        cache.setCacheDirectory(str(store.folder / "web-cache" / "pictures"))
        self.network.setCache(cache)
        self.pictures = {}
        self.asked = set()
        self.page = None
        self.course_id = None
        self.asking = QTimer(self, interval=500)
        self.asking.timeout.connect(self._ask)
        self.patience = QTimer(self, interval=self.PATIENCE_MS, singleShot=True)
        self.patience.timeout.connect(self._give_up)

    def find(self, course):
        """Only YouTube's player tells what is in a playlist, so load it out of sight."""
        from PySide6.QtWebEngineCore import QWebEnginePage
        if self.course_id == course["id"]:
            return
        self.stop()
        self.course_id = course["id"]
        self.page = QWebEnginePage(self.profile(), self)
        self.page.setAudioMuted(True)
        self.page.setHtml(youtube.player(youtube.playlist_id(course["url"])), QUrl(youtube.APP))
        self.asking.start()
        self.patience.start()

    def stop(self):
        self.asking.stop()
        self.patience.stop()
        self.course_id = None
        if self.page:
            self.page.deleteLater()
            self.page = None

    def _ask(self):
        page = self.page
        page.runJavaScript("typeof where === 'function' ? where() : null", lambda answer: self._answered(page, answer))

    def _answered(self, page, answer):
        if answer and page is self.page:
            course_id = self.course_id
            self.stop()
            self.store.set_videos(course_id, json.loads(answer)["videos"])
            self.listed.emit(course_id)

    def _give_up(self):
        course_id = self.course_id
        self.stop()
        self.failed.emit(course_id)

    def picture(self, video):
        """The video's picture, or nothing if it isn't here yet."""
        if video not in self.pictures:
            self._fetch(youtube.picture(video), lambda data: self._pictured(video, data))
        return self.pictures.get(video)

    def _pictured(self, video, data):
        picture = QPixmap()
        if picture.loadFromData(data):
            self.pictures[video] = picture.scaled(VideoDelegate.PICTURE * 2, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)

    def ask_title(self, video):
        self._fetch(youtube.about(youtube.video_address(video)), lambda data: self._titled(video, data))

    def _titled(self, video, data):
        try:
            self.store.name_video(video, json.loads(data)["title"])
        except (ValueError, KeyError, TypeError):
            pass  # private or removed: it stays a number

    def _fetch(self, address, use):
        """Once per run: what fails is tried again next time the program is opened."""
        if address in self.asked:
            return
        self.asked.add(address)
        request = QNetworkRequest(QUrl(address))
        request.setTransferTimeout(20000)
        request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                             QNetworkRequest.CacheLoadControl.PreferCache)
        reply = self.network.get(request)

        def done():
            use(bytes(reply.readAll()))
            reply.deleteLater()
            self.changed.emit()
        reply.finished.connect(done)


class VideoDelegate(QStyledItemDelegate):
    """Draws one video: its picture, its title, and its number with the time you stopped at."""

    PICTURE = QSize(112, 63)
    VIDEO, NUMBER, TITLE, SECONDS, CHOSEN = (Qt.ItemDataRole.UserRole + number for number in range(5))

    def __init__(self, finder, parent):
        super().__init__(parent)
        self.finder = finder

    def sizeHint(self, option, index):
        """As tall as the whole title needs."""
        wide = option.widget.viewport().width() - self.PICTURE.width() - 12 - 30
        lines, metrics = self._title(index, option.font, wide)
        return QSize(200, max(self.PICTURE.height(), len(lines) * metrics.height() + metrics.height() + 8) + 16)

    @staticmethod
    def _title(index, font, wide):
        """The title's lines, and the measures of the letters."""
        role = VideoDelegate
        text = index.data(role.TITLE) or t("Video {number}", number=index.data(role.NUMBER))
        font = QFont(font)
        font.setWeight(QFont.Weight.DemiBold)
        layout, lines = QTextLayout(text, font), []
        layout.setTextOption(QTextOption(wrapMode=QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere))
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(wide, 40))
            lines.append(text[line.textStart():line.textStart() + line.textLength()].strip())
        layout.endLayout()
        return lines, QFontMetrics(font)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        box, chosen = QRectF(option.rect).adjusted(6, 2, -6, -2), index.data(self.CHOSEN)
        over = option.state & QStyle.StateFlag.State_MouseOver
        focused = option.state & QStyle.StateFlag.State_Selected and option.state & QStyle.StateFlag.State_HasFocus
        if chosen or over or focused:
            painter.setBrush(QColor(look.current["selected" if chosen else "hover"]))
            painter.drawRoundedRect(box, 7, 7)
        right = words.right_to_left()
        wide, tall = self.PICTURE.width(), self.PICTURE.height()
        place = QRectF(box.right() - wide - 6 if right else box.left() + 6, box.center().y() - tall / 2, wide, tall)
        shape = QPainterPath()
        shape.addRoundedRect(place, 5, 5)
        painter.setClipPath(shape)
        painter.fillRect(place, QColor(look.current["border"]))
        picture = self.finder.picture(index.data(self.VIDEO))
        if picture:
            painter.drawPixmap(place, picture, QRectF(picture.rect()))
        painter.setClipping(False)

        text = box.adjusted(12 if right else wide + 18, 5, -wide - 18 if right else -12, -5)
        if not index.data(self.TITLE):
            self.finder.ask_title(index.data(self.VIDEO))
        lines, metrics = self._title(index, option.font, text.width())
        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(look.current["text"]))
        for number, line in enumerate(lines):
            painter.drawText(QRectF(text.x(), text.y() + number * metrics.height(), text.width(), metrics.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextSingleLine, line)
        font = QFont(option.font)
        font.setPointSizeF(9.5)
        painter.setFont(font)
        painter.setPen(QColor(look.current["muted"]))
        painter.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, self.facts(index))
        painter.restore()

    def facts(self, index):
        number, seconds = index.data(self.NUMBER), index.data(self.SECONDS)
        return " · ".join([str(number)] + ([t("stopped at {time}", time=youtube.time_text(seconds))]
                                           if seconds >= 1 else []))


class VideoList(QWidget):
    """The videos of one course. Click one to choose it."""

    picked = Signal(object)  # the video's row in the store

    def __init__(self, store, finder):
        super().__init__()
        self.store = store
        self.finder = finder
        self.course = None
        self.list = QListWidget()
        self.list.setItemDelegate(VideoDelegate(finder, self.list))
        self.list.setMouseTracking(True)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setAccessibleName(t("Videos"))
        self.list.itemClicked.connect(self._pick)
        self.list.itemActivated.connect(self._pick)  # Enter
        self.message = label("", "muted", wrap=True)
        self.again = button(t("Try again"), self._find, icon="reload")
        self.waiting = QWidget()
        box = QVBoxLayout(self.waiting)
        box.setContentsMargins(16, 10, 16, 0)
        box.addWidget(self.message)
        box.addLayout(row(self.again, None))
        box.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.waiting, 1)
        finder.changed.connect(self._refresh)
        finder.failed.connect(self._failed)

    def open(self, course, find=True):
        """Show a course's videos, with the one to continue with marked."""
        same = self.course is not None and self.course["id"] == course["id"]
        self.course = course
        videos = self.store.videos(course["id"])
        chosen = youtube.video_id(course["last_url"]) or (videos[0]["video"] if videos else "")
        if not same or [one["video"] for one in videos] != [one["video"] for one in self.shown()]:
            self.list.clear()
            for _ in videos:
                self.list.addItem(QListWidgetItem())
            same = False
        for number, one in enumerate(videos):
            self._fill(self.list.item(number), one, one["video"] == chosen)
        self.list.setVisible(bool(videos))
        self.waiting.setVisible(not videos)
        if not same:
            self.show_chosen()
        if not videos and find:
            self._find()

    def shown(self):
        return [{"video": self.list.item(number).data(VideoDelegate.VIDEO)} for number in range(self.list.count())]

    def _fill(self, item, one, chosen):
        role = VideoDelegate
        for name, value in ((role.VIDEO, one["video"]), (role.NUMBER, one["number"]), (role.TITLE, one["title"]),
                            (role.SECONDS, one["seconds"]), (role.CHOSEN, chosen),
                            (Qt.ItemDataRole.ToolTipRole, one["title"]),
                            (Qt.ItemDataRole.AccessibleTextRole, f"{one['number']}, {one['title']}")):
            if item.data(name) != value:
                item.setData(name, value)
                if name == role.TITLE:
                    self.list.scheduleDelayedItemsLayout()  # it may need more lines

    def show_chosen(self):
        """Scroll to the marked video, once the list has its size."""
        def scroll():
            for number in range(self.list.count()):
                if self.list.item(number).data(VideoDelegate.CHOSEN):
                    self.list.setCurrentRow(number)
                    self.list.scrollToItem(self.list.item(number), QListWidget.ScrollHint.PositionAtCenter)
        QTimer.singleShot(0, self, scroll)

    def _refresh(self):
        if self.course is None or not self.isVisible():
            return
        for number, one in enumerate(self.store.videos(self.course["id"])):
            if number < self.list.count() and self.list.item(number).data(VideoDelegate.VIDEO) == one["video"]:
                self._fill(self.list.item(number), one, self.list.item(number).data(VideoDelegate.CHOSEN))
        self.list.viewport().update()

    def _find(self):
        self.message.setText(t("Getting the list of videos from YouTube…"))
        self.again.hide()
        self.finder.find(self.course)

    def _failed(self, course_id):
        if self.course is not None and self.course["id"] == course_id:
            self.message.setText(t("YouTube didn't give the list of videos. Check your internet connection. "
                                   "The list also appears once a video has opened in a session."))
            self.again.show()

    def _pick(self, item):
        video = item.data(VideoDelegate.VIDEO)
        self.picked.emit(next(one for one in self.store.videos(self.course["id"]) if one["video"] == video))
