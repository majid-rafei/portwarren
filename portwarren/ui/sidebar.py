"""The list of connections, grouped."""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QFrame, QLineEdit, QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QVBoxLayout)

from . import theme

ID, SUB, STATE, HEADER = (Qt.UserRole + i for i in range(4))


def status_text(connection, session) -> str:
    """Second line under a connection's name."""
    state = session.state if session else "off"
    if state == "up":
        count = sum(f.enabled for f in connection.forwards)
        if connection.links > 1:
            return f"Connected · {connection.links} links"
        return f"Connected · {count} forward{'s' * (count != 1)}" if count else "Connected"
    if state == "waiting":
        number, seconds = session.retry_info()
        return f"Reconnecting · try {number} in {seconds} s"
    return {"connecting": "Connecting…", "failed": "Failed", "off": "Off"}[state]


class Delegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(100, 30 if index.data(HEADER) else 50)

    def paint(self, painter, option, index) -> None:
        painter.save()
        rect = option.rect
        font = QFont(option.font)
        if index.data(HEADER):
            font.setPixelSize(12)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(rect.adjusted(8, 8, 0, 0), int(Qt.AlignLeft | Qt.AlignVCenter), index.data().upper())
        else:
            selected = bool(option.state & QStyle.State_Selected)
            if selected or option.state & QStyle.State_MouseOver:
                painter.setRenderHint(painter.RenderHint.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("#e4ecfb" if selected else "#eef0f4"))
                painter.drawRoundedRect(rect.adjusted(0, 1, 0, -1), 8, 8)
            state = index.data(STATE)
            theme.draw_dot(painter, state, rect.left() + 10, rect.top() + 20)
            width = rect.width() - 36
            font.setBold(selected)
            painter.setFont(font)
            painter.setPen(QColor(theme.INK))
            name = painter.fontMetrics().elidedText(index.data(), Qt.ElideRight, width)
            painter.drawText(QRect(rect.left() + 30, rect.top() + 6, width, 20), int(Qt.AlignVCenter), name)
            font.setBold(False)
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(QColor(theme.STATE_COLOUR[state]))
            sub = painter.fontMetrics().elidedText(index.data(SUB), Qt.ElideRight, width)
            painter.drawText(QRect(rect.left() + 30, rect.top() + 26, width, 18), int(Qt.AlignVCenter), sub)
        painter.restore()


class Sidebar(QFrame):
    picked = Signal(str)

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self.current = manager, ""
        self.setObjectName("sidebar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.search = QLineEdit(placeholderText="Search name, host or port", clearButtonEnabled=True)
        self.search.setAccessibleName("Search connections")
        self.search.textChanged.connect(lambda _: self.refresh())
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setItemDelegate(Delegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self._clicked)
        self.list.itemActivated.connect(self._clicked)
        layout.addWidget(self.list, 1)
        self.empty = theme.label("No connections yet. Add one, or import from your SSH config.", theme.MUTED, wrap=True)
        layout.addWidget(self.empty)
        self.new_button = theme.button("+ New connection", "primary")
        self.import_button = theme.button("Import from ~/.ssh/config")
        layout.addWidget(self.new_button)
        layout.addWidget(self.import_button)

    def _clicked(self, item) -> None:
        if not item.data(HEADER):
            self.picked.emit(item.data(ID))

    def _matches(self, connection, needle: str) -> bool:
        words = [connection.name, connection.host, connection.user, connection.group,
                 *(str(f.listen_port) for f in connection.forwards), *(f.name for f in connection.forwards)]
        return needle in " ".join(words).lower()

    def _rows(self):
        needle = self.search.text().strip().lower()
        shown = [c for c in self.manager.store.items.values() if not needle or self._matches(c, needle)]
        shown.sort(key=lambda c: (c.group.lower(), c.name.lower()))
        group = None
        for connection in shown:
            if connection.group != group:
                group = connection.group
                yield None, group or "Ungrouped", "", ""
            session = self.manager.sessions.get(connection.id)
            yield connection.id, connection.name, status_text(connection, session), session.state if session else "off"

    def refresh(self) -> None:
        rows = list(self._rows())
        keys = [(r[0], r[1]) for r in rows]
        old = [(self.list.item(i).data(ID), self.list.item(i).data(Qt.DisplayRole)) for i in range(self.list.count())]
        if keys != old:
            self.list.clear()
            for key, name, _, _ in rows:
                item = QListWidgetItem(name)
                item.setData(ID, key)
                item.setData(HEADER, key is None)
                if key is None:
                    item.setFlags(Qt.NoItemFlags)
                self.list.addItem(item)
        for index, (key, _, sub, state) in enumerate(rows):
            item = self.list.item(index)
            item.setData(SUB, sub)
            item.setData(STATE, state)
            item.setData(Qt.AccessibleTextRole, f"{item.text()}, {sub}" if key else item.text())
            if key == self.current:
                self.list.setCurrentItem(item)
        self.empty.setVisible(not self.manager.store.items)
