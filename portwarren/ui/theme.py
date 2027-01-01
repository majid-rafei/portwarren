"""Colours, stylesheet and the small widgets the screens share."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGridLayout, QLabel, QLayout, QPushButton,
                               QScrollArea, QSizePolicy, QWidget)

CHEVRON = (Path(__file__).resolve().parent.parent / "assets" / "chevron.svg").as_posix()
INK, MUTED, LINE, BG, PANEL, ACCENT = "#1c2430", "#566174", "#dde1e8", "#f4f5f8", "#ffffff", "#1d55c4"
OK, WARN, BAD, TERM_BG = "#1a7340", "#8a5300", "#b3261e", "#1c2430"
STATE_COLOUR = {"up": OK, "connecting": WARN, "waiting": WARN, "failed": BAD, "off": MUTED,
                "listening": OK, "pending": WARN, "busy": BAD, "error": BAD}

STYLE = f"""
QWidget {{ color: {INK}; font-size: 14px; }}
QMainWindow, QDialog, #page {{ background: {BG}; }}
#sidebar {{ background: {PANEL}; border-right: 1px solid {LINE}; }}
#card {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 12px; }}
#alert {{ background: #fdecea; border: 1px solid #e3b4b1; border-radius: 12px; }}
#row {{ border-top: 1px solid {LINE}; }}
QPushButton {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 0 14px; min-height: 34px; }}
QPushButton:hover {{ border-color: #aab3c2; }}
QPushButton:focus {{ border: 1px solid {ACCENT}; }}
QPushButton:disabled {{ color: #99a1ae; }}
QPushButton[kind="primary"] {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton[kind="primary"]:disabled {{ background: #a9bbe3; border-color: #a9bbe3; }}
QPushButton[kind="danger"] {{ color: {BAD}; border-color: #e3b4b1; }}
QPushButton[kind="link"] {{ background: transparent; border: none; color: {ACCENT}; padding: 0 6px; }}
QPushButton[kind="segment"]:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QLineEdit, QSpinBox, QComboBox {{ background: {PANEL}; border: 1px solid #c3c9d4; border-radius: 8px; padding: 0 8px; min-height: 34px; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {ACCENT}; }}
QListWidget {{ background: {PANEL}; border: none; outline: none; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none; }}
QComboBox::down-arrow {{ image: url("{CHEVRON}"); width: 12px; height: 12px; }}
#titlebar {{ background: #e7e9ee; border-bottom: 1px solid {LINE}; }}
QMenuBar {{ background: transparent; border: none; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: #d5d9e1; }}
QMenu {{ background: {PANEL}; border: 1px solid {LINE}; padding: 4px 0; }}
QMenu::item {{ padding: 7px 28px; }}
QMenu::item:selected {{ background: #e4ecfb; color: {INK}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 0; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {LINE}; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; border: none; border-bottom: 3px solid transparent; padding: 8px 4px; margin-right: 18px; color: {MUTED}; }}
QTabBar::tab:selected {{ color: {INK}; border-bottom-color: {ACCENT}; font-weight: 600; }}
QTabBar#shells::tab {{ padding: 8px 12px; margin-right: 4px; background: #e7e9ee; border: none; border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QTabBar#shells::tab:selected {{ background: {TERM_BG}; color: white; }}
QPushButton[kind="close"] {{ background: transparent; border: none; color: #8a93a3; padding: 0; min-width: 18px; max-width: 18px; min-height: 18px; }}
QPushButton[kind="close"]:hover {{ color: {ACCENT}; }}
QPlainTextEdit#log {{ background: {TERM_BG}; color: #e6e9ef; border: none; border-radius: 12px; padding: 10px; }}
QLabel#chip {{ border: 1px solid {LINE}; border-radius: 6px; font-size: 12px; font-weight: 700; }}
QLabel#preview {{ background: {BG}; border-radius: 8px; padding: 8px 12px; }}
QScrollBar:vertical {{ background: transparent; border: none; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #c3c9d4; border-radius: 4px; min-height: 32px; margin: 1px 2px; }}
QScrollBar::handle:vertical:hover {{ background: #99a1ae; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; border: none; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QToolTip {{ background: {INK}; color: white; border: none; padding: 4px; }}
"""


def palette() -> QPalette:
    """A fixed light palette, so a dark desktop theme doesn't mix colours."""
    result = QPalette()
    for role, colour in (
        (QPalette.Window, BG), (QPalette.WindowText, INK), (QPalette.Base, PANEL), (QPalette.AlternateBase, BG),
        (QPalette.Text, INK), (QPalette.Button, PANEL), (QPalette.ButtonText, INK), (QPalette.Highlight, ACCENT),
        (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, INK), (QPalette.ToolTipText, "#ffffff"),
        (QPalette.PlaceholderText, "#7b8495"),
    ):
        result.setColor(role, QColor(colour))
    return result


def mono(size: int = 0) -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    if size:
        font.setPixelSize(size)
    return font


def app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(ACCENT))
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setPen(QPen(QColor("white"), 6, Qt.SolidLine, Qt.RoundCap))
    painter.setBrush(Qt.NoBrush)
    for inset, top in ((12, 16), (22, 28)):  # two nested burrow arches
        painter.drawArc(QRect(inset, top, 64 - 2 * inset, 2 * (52 - top)), 0, 180 * 16)
    painter.end()
    return QIcon(pixmap)


def button(text: str, kind: str = "", on_click=None, tip: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setAutoDefault(False)
    if kind:
        widget.setProperty("kind", kind)
    if on_click:
        widget.clicked.connect(lambda _checked=False: on_click())
    if tip:
        widget.setToolTip(tip)
        widget.setAccessibleName(tip)
    return widget


def label(text: str = "", colour: str = "", bold: bool = False, size: int = 0, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)  # names come from files and servers
    style = (f"color:{colour};" if colour else "") + ("font-weight:600;" if bold else "") + (f"font-size:{size}px;" if size else "")
    if style:
        widget.setStyleSheet(style)
    widget.setWordWrap(wrap)
    return widget


class ElidedLabel(QLabel):
    """A label that shortens with … instead of forcing the window wider."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(20)
        self.setText(text)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), int(self.alignment()), text)


class Toggle(QAbstractButton):
    def __init__(self, name: str, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(name)
        self.setToolTip(name)

    def sizeHint(self) -> QSize:
        return QSize(44, 28)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(INK), 1) if self.hasFocus() else Qt.NoPen)
        painter.setBrush(QColor(ACCENT if self.isChecked() else "#8a93a3"))
        painter.drawRoundedRect(QRectF(2, 3, 40, 22), 11, 11)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("white"))
        painter.drawEllipse(QRectF(23 if self.isChecked() else 5, 6, 16, 16))


def draw_dot(painter: QPainter, state: str, x: int, y: int) -> None:
    """Shape and colour both tell the state: circle up, square busy, ring off."""
    painter.setRenderHint(QPainter.Antialiasing)
    colour = QColor(STATE_COLOUR.get(state, MUTED))
    if state == "off":
        painter.setPen(QPen(colour, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(x + 1, y + 1, 8, 8)
    else:
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        if state == "up":
            painter.drawEllipse(x, y, 10, 10)
        elif state == "failed":
            painter.drawPolygon([QPoint(x + 5, y), QPoint(x + 10, y + 10), QPoint(x, y + 10)])
        else:
            painter.drawRoundedRect(x, y, 10, 10, 2, 2)


class Dot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "off"
        self.setFixedSize(12, 12)

    def set_state(self, state: str) -> None:
        self.state = state
        self.update()

    def paintEvent(self, _event) -> None:
        draw_dot(QPainter(self), self.state, 1, 1)


class FlowLayout(QLayout):
    """Lays widgets left to right and wraps them onto new lines."""

    def __init__(self, parent=None, spacing: int = 8, right: bool = False):
        super().__init__(parent)
        self._items, self._right = [], right
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        shown = [i for i in self._items if not i.isEmpty()]
        width = sum(i.sizeHint().width() for i in shown) + self.spacing() * max(0, len(shown) - 1)
        return QSize(width, max((i.sizeHint().height() for i in shown), default=0))

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect: QRect, apply: bool) -> int:
        rows, row, used = [], [], 0
        for item in self._items:
            if item.isEmpty():
                continue
            width = item.sizeHint().width()
            if row and used + self.spacing() + width > rect.width():
                rows.append((row, used))
                row, used = [], 0
            used += (self.spacing() if row else 0) + width
            row.append(item)
        if row:
            rows.append((row, used))
        y = rect.y()
        for items, total in rows:
            height = max(i.sizeHint().height() for i in items)
            x = rect.x() + (rect.width() - total if self._right else 0)
            for item in items:
                size = item.sizeHint()
                if apply:
                    item.setGeometry(QRect(x, y + (height - size.height()) // 2, size.width(), size.height()))
                x += size.width() + self.spacing()
            y += height + self.spacing()
        return max(0, y - rect.y() - self.spacing())


class Columns(QWidget):
    """A form grid that drops from several columns to one when narrow."""

    def __init__(self, column_width: int = 260, most: int = 2, parent=None):
        super().__init__(parent)
        self.column_width, self.most, self.items, self.columns = column_width, most, [], 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)

    def add(self, widget: QWidget, full: bool = False) -> QWidget:
        self.items.append((widget, full))
        self.columns = 0
        self._arrange()
        return widget

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def minimumSizeHint(self) -> QSize:
        return QSize(120, super().minimumSizeHint().height())

    def _arrange(self) -> None:
        columns = max(1, min(self.most, (self.width() + 12) // (self.column_width + 12)))
        if columns == self.columns:
            return
        self.columns = columns
        for widget, _ in self.items:
            self.grid.removeWidget(widget)
        row = column = 0
        for widget, full in self.items:
            if full and column:
                row, column = row + 1, 0
            self.grid.addWidget(widget, row, column, 1, columns if full else 1, Qt.AlignTop)
            column += columns if full else 1
            if column >= columns:
                row, column = row + 1, 0
        for index in range(self.most):
            self.grid.setColumnStretch(index, 1 if index < columns else 0)


def card(layout_class) -> tuple[QFrame, QLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    return frame, layout_class(frame)


def scrolled(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(content)
    return area
