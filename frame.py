"""A window whose top edge belongs to the app: no title bar, and its own minimise, maximise and close buttons.

Windows still sees an ordinary window, so moving, snapping, resizing, the shadow and the menu of Alt+Space all work. On
other systems the window keeps its usual title bar.
"""

import sys

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QMainWindow, QPushButton, QWidget

import look
from words import t

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.IsZoomed.argtypes = user32.GetDpiForWindow.argtypes = (wintypes.HWND,)
    user32.ScreenToClient.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))

SIZE_MESSAGE, HIT_MESSAGE, MOVE_MESSAGE, LEAVE_MESSAGE = 0x83, 0x84, 0xA0, 0x2A2
PRESS_MESSAGE, RELEASE_MESSAGE, DOUBLE_MESSAGE = 0xA1, 0xA2, 0xA3
CAPTION, TOP, TOP_LEFT, TOP_RIGHT, MAXIMISE = 2, 12, 13, 14, 9  # the places Windows knows


class TopEdge(QWidget):
    """The strip above every screen. Its empty part moves the window."""

    HEIGHT, WITHOUT_BUTTONS = 34, 12

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch()
        self.minimise = self._button("window_minimise", t("Minimise"), window.showMinimized)
        self.maximise = self._button("window_maximise", t("Maximise"), self.toggle)
        self.shut = self._button("close", t("Close"), window.close)
        self.shut.setObjectName("windowClose")
        for one in (self.minimise, self.maximise, self.shut):
            layout.addWidget(one)
        self.refresh()

    def _button(self, icon, name, action):
        made = QPushButton()
        made.setObjectName("window")
        made.setFixedSize(46, self.HEIGHT)
        made.setIconSize(QSize(16, 16))
        made.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        made.setAccessibleName(name)
        made.setToolTip(name)
        look.set_icon(made, icon)
        made.clicked.connect(lambda: action())
        return made

    def toggle(self):
        if self.window_.isMaximized():
            self.window_.showNormal()
        else:
            self.window_.showMaximized()

    def refresh(self):
        """After the window became larger or smaller."""
        whole, full = self.window_.isMaximized(), self.window_.isFullScreen()
        look.set_icon(self.maximise, "window_restore" if whole else "window_maximise")
        self.maximise.setAccessibleName(t("Restore") if whole else t("Maximise"))
        self.maximise.setToolTip("")  # Windows shows its snap layouts there
        shown = sys.platform == "win32" and not full
        for one in (self.minimise, self.maximise, self.shut):
            one.setVisible(shown)
        self.setFixedHeight(self.HEIGHT if shown else self.WITHOUT_BUTTONS)

    def light(self, hover=False, down=False):
        """Windows takes the mouse over the maximise button, to offer its layouts, so the button is told here."""
        if (self.maximise.property("hover"), self.maximise.isDown()) != (hover, down):
            self.maximise.setProperty("hover", hover)
            self.maximise.setDown(down)
            self.maximise.style().polish(self.maximise)
            self.maximise.update()


class FramelessWindow(QMainWindow):
    """Give it `top_edge`, a TopEdge. As high as that is, everything but buttons moves the window."""

    top_edge = None

    def nativeEvent(self, kind, message):
        if self.top_edge is not None and sys.platform == "win32" and kind == b"windows_generic_MSG":
            answer = self._answer(wintypes.MSG.from_address(int(message)))
            if answer is not None:
                return True, answer
        return super().nativeEvent(kind, message)

    def _answer(self, message):
        number, place = message.message, message.wParam
        if number == SIZE_MESSAGE and place:
            if user32.GetWindowLongW(message.hWnd, -16) & 0xC00000 != 0xC00000:
                return None  # full screen has no title bar to begin with
            inside = ctypes.cast(message.lParam, ctypes.POINTER(wintypes.RECT)).contents
            top = inside.top
            user32.DefWindowProcW(message.hWnd, number, place, message.lParam)
            # A maximised window reaches a little over the screen's edge.
            inside.top = top + (self._border(message.hWnd) if user32.IsZoomed(message.hWnd) else 0)
            return 0
        if number == HIT_MESSAGE:
            usual = user32.DefWindowProcW(message.hWnd, number, place, message.lParam)
            if usual not in (1, CAPTION, TOP, TOP_LEFT, TOP_RIGHT):
                return None  # the other edges, which Windows still has
            point = wintypes.POINT(ctypes.c_short(message.lParam & 0xFFFF).value,
                                   ctypes.c_short(message.lParam >> 16 & 0xFFFF).value)
            user32.ScreenToClient(message.hWnd, ctypes.byref(point))
            ratio = self.devicePixelRatioF()
            return self.hit(QPoint(int(point.x / ratio), int(point.y / ratio)),
                            max(4, round(self._border(message.hWnd) / ratio)))
        if number in (MOVE_MESSAGE, LEAVE_MESSAGE):
            over = number == MOVE_MESSAGE and place == MAXIMISE
            self.top_edge.light(over, over and self.top_edge.maximise.isDown())
        elif place == MAXIMISE and number in (PRESS_MESSAGE, DOUBLE_MESSAGE):
            self.top_edge.light(True, True)
            return 0
        elif place == MAXIMISE and number == RELEASE_MESSAGE:
            pressed = self.top_edge.maximise.isDown()
            self.top_edge.light()
            if pressed:
                self.top_edge.toggle()
            return 0
        return None

    @staticmethod
    def _border(handle):
        """How wide the edge is that resizes, in the screen's pixels."""
        dpi = user32.GetDpiForWindow(handle)
        return user32.GetSystemMetricsForDpi(33, dpi) + user32.GetSystemMetricsForDpi(92, dpi)

    def hit(self, spot, border):
        """What Windows should take this place for; 1 is an ordinary part of the window."""
        if self.isFullScreen():
            return 1
        if spot.y() < border and not self.isMaximized():
            return TOP_LEFT if spot.x() < 2 * border else TOP_RIGHT if spot.x() >= self.width() - 2 * border else TOP
        maximise = self.top_edge.maximise
        if maximise.isVisible() and maximise.rect().contains(maximise.mapFrom(self, spot)):
            return MAXIMISE
        if isinstance(self.childAt(spot), QAbstractButton):
            return 1
        return CAPTION if 0 <= spot.y() < self.top_edge.HEIGHT else 1

    def changeEvent(self, event):
        super().changeEvent(event)
        if self.top_edge is not None and event.type() == event.Type.WindowStateChange:
            self.top_edge.refresh()
