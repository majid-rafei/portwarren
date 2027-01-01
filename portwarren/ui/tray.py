"""Tray icon: switch connections on and off without opening the window."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import theme


class Tray(QObject):
    def __init__(self, window, manager, parent=None):
        super().__init__(parent)
        self.window, self.manager, self.signature = window, manager, None
        self.icon = QSystemTrayIcon(theme.app_icon(), self)
        self.icon.setToolTip("PortWarren")
        self.menu = QMenu()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(
            lambda reason: reason == QSystemTrayIcon.Trigger and window.show_and_raise())
        self.icon.messageClicked.connect(window.show_and_raise)
        manager.notify.connect(lambda title, text: self.icon.showMessage(title, text, QSystemTrayIcon.Warning, 6000))
        self._timer = QTimer(self, singleShot=True, interval=100, timeout=self.rebuild)
        manager.changed.connect(self._timer.start)
        self.rebuild()
        self.icon.show()
        window.tray = self.icon

    def rebuild(self) -> None:
        items = sorted(self.manager.store.items.values(), key=lambda c: (c.group.lower(), c.name.lower()))
        rows = []
        for connection in items:
            session = self.manager.sessions.get(connection.id)
            state = session.state if session else "off"
            note = {"waiting": " (reconnecting)", "connecting": " (connecting)", "failed": " (failed)"}.get(state, "")
            rows.append((connection.id, connection.name + note, bool(session and session.wanted)))
        if rows == self.signature:
            return
        self.signature = rows
        self.menu.clear()
        for connection_id, name, active in rows:
            action = self.menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(active)
            action.triggered.connect(
                lambda on, key=connection_id: self.manager.connect_one(key) if on else self.manager.disconnect_one(key))
        self.menu.addSeparator()
        self.menu.addAction("Open PortWarren", self.window.show_and_raise)
        self.menu.addAction("Disconnect all", self.manager.disconnect_all)
        self.menu.addAction("Quit", self.window.quit)
