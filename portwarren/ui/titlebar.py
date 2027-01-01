"""Our own title bar, so the logo and menus share a row with the window buttons.

The system still does the moving and resizing (startSystemMove/Resize), which
keeps edge tiling and snapping working.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QApplication, QFrame, QHBoxLayout, QMenuBar, QSizePolicy, QWidget

from . import theme

HEIGHT = 38
EDGE, CORNER = 5, 12


class WindowButton(QAbstractButton):
    """Minimise, maximise/restore or close, drawn so they look alike everywhere."""

    def __init__(self, kind: str, name: str, on_click):
        super().__init__()
        self.kind = kind
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.clicked.connect(lambda _=False: on_click())

    def sizeHint(self) -> QSize:
        return QSize(40, HEIGHT - 1)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        hover = self.underMouse()
        if hover:
            painter.fillRect(self.rect(), QColor("#c42b1c" if self.kind == "close" else "#d5d9e1"))
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("white" if hover and self.kind == "close" else theme.INK), 1.4))
        x, y = self.width() / 2, self.height() / 2
        if self.kind == "minimise":
            painter.drawLine(QPointF(x - 5, y), QPointF(x + 5, y))
        elif self.kind == "maximise":
            painter.drawRect(QRectF(x - 5, y - 5, 10, 10))
        elif self.kind == "restore":
            painter.drawRect(QRectF(x - 5, y - 2, 8, 8))
            painter.drawPolyline([QPointF(x - 2, y - 2), QPointF(x - 2, y - 5), QPointF(x + 6, y - 5),
                                  QPointF(x + 6, y + 3), QPointF(x + 3, y + 3)])
        else:
            painter.drawLine(QPointF(x - 5, y - 5), QPointF(x + 5, y + 5))
            painter.drawLine(QPointF(x - 5, y + 5), QPointF(x + 5, y - 5))


class TitleBar(QFrame):
    """[logo] File Help ……… PortWarren ……… [– □ ✕]"""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.host, self._pressed = window, None
        self.setObjectName("titlebar")
        self.setFixedHeight(HEIGHT)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.logo = theme.label()
        self.logo.setPixmap(theme.app_icon().pixmap(QSize(20, 20), self.devicePixelRatioF()))
        self.logo.setContentsMargins(10, 0, 6, 0)
        self.logo.setAccessibleName("PortWarren logo")
        self.logo.setAttribute(Qt.WA_TransparentForMouseEvents)  # drag from the logo too
        layout.addWidget(self.logo)

        self.menu_bar = QMenuBar()
        self.menu_bar.setNativeMenuBar(False)
        self.menu_bar.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum)
        layout.addWidget(self.menu_bar, 0, Qt.AlignVCenter)

        self.title = theme.ElidedLabel(window.windowTitle())
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setStyleSheet("font-weight:600;")
        self.title.setToolTip("")
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout.addWidget(self.title, 1)

        self.minimise_button = WindowButton("minimise", "Minimise", window.showMinimized)
        self.maximise_button = WindowButton("maximise", "Maximise", self.toggle_maximised)
        self.close_button = WindowButton("close", "Close", window.close)
        for button in (self.minimise_button, self.maximise_button, self.close_button):
            layout.addWidget(button, 0, Qt.AlignTop)

    def fit_menus(self) -> None:
        """Call after adding menus, so a narrow window never folds them away."""
        self.menu_bar.setMinimumWidth(self.menu_bar.sizeHint().width())

    def toggle_maximised(self) -> None:
        self.host.showNormal() if self.host.isMaximized() else self.host.showMaximized()

    def state_changed(self) -> None:
        maximised = self.host.isMaximized()
        self.maximise_button.kind = "restore" if maximised else "maximise"
        name = "Restore" if maximised else "Maximise"
        self.maximise_button.setAccessibleName(name)
        self.maximise_button.setToolTip(name)
        self.maximise_button.update()

    # Start the move only once the mouse has travelled, so double-click still works.
    def mousePressEvent(self, event) -> None:
        self._pressed = event.position() if event.button() == Qt.LeftButton else None

    def mouseMoveEvent(self, event) -> None:
        if self._pressed is None or (event.position() - self._pressed).manhattanLength() < QApplication.startDragDistance():
            return
        self._pressed = None
        if self.host.windowHandle():
            self.host.windowHandle().startSystemMove()

    def mouseReleaseEvent(self, _event) -> None:
        self._pressed = None

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.toggle_maximised()


class Grip(QWidget):
    """An invisible strip along one edge or corner that resizes the window."""

    def __init__(self, window: QWidget, edges: Qt.Edge):
        super().__init__(window)
        self.host, self.edges = window, edges
        horizontal = edges & (Qt.LeftEdge | Qt.RightEdge)
        vertical = edges & (Qt.TopEdge | Qt.BottomEdge)
        if horizontal and vertical:
            falling = edges in (Qt.TopEdge | Qt.LeftEdge, Qt.BottomEdge | Qt.RightEdge)
            self.setCursor(Qt.SizeFDiagCursor if falling else Qt.SizeBDiagCursor)
        else:
            self.setCursor(Qt.SizeHorCursor if horizontal else Qt.SizeVerCursor)

    def place(self, width: int, height: int) -> None:
        left, right = bool(self.edges & Qt.LeftEdge), bool(self.edges & Qt.RightEdge)
        top, bottom = bool(self.edges & Qt.TopEdge), bool(self.edges & Qt.BottomEdge)
        if (left or right) and (top or bottom):
            # Small at the top right so the close button stays easy to hit.
            size = EDGE if top and right else CORNER
            self.setGeometry(width - size if right else 0, height - size if bottom else 0, size, size)
        elif left or right:  # meet the corners exactly, so the outline has no gaps
            start = EDGE if right else CORNER
            self.setGeometry(width - EDGE if right else 0, start, EDGE, height - start - CORNER)
        else:
            end = EDGE if top else CORNER
            self.setGeometry(CORNER, height - EDGE if bottom else 0, width - CORNER - end, EDGE)
        self.raise_()

    def paintEvent(self, _event) -> None:
        # A one-pixel outline, since a frameless window has no border of its own.
        painter = QPainter(self)
        colour = QColor("#b4bbc8")
        if self.edges & Qt.LeftEdge:
            painter.fillRect(0, 0, 1, self.height(), colour)
        if self.edges & Qt.RightEdge:
            painter.fillRect(self.width() - 1, 0, 1, self.height(), colour)
        if self.edges & Qt.TopEdge:
            painter.fillRect(0, 0, self.width(), 1, colour)
        if self.edges & Qt.BottomEdge:
            painter.fillRect(0, self.height() - 1, self.width(), 1, colour)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.host.windowHandle():
            self.host.windowHandle().startSystemResize(self.edges)


class ResizeGrips:
    def __init__(self, window: QWidget):
        self.window = window
        self.grips = [Grip(window, edges) for edges in (
            Qt.LeftEdge, Qt.RightEdge, Qt.TopEdge, Qt.BottomEdge,
            Qt.TopEdge | Qt.LeftEdge, Qt.TopEdge | Qt.RightEdge,
            Qt.BottomEdge | Qt.LeftEdge, Qt.BottomEdge | Qt.RightEdge)]

    def update(self) -> None:
        full = self.window.isMaximized() or self.window.isFullScreen()
        for grip in self.grips:
            grip.setVisible(not full)
            if not full:
                grip.place(self.window.width(), self.window.height())
