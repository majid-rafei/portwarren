"""All sessions, plus reacting to sleep and network changes."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QNetworkInformation

from . import passwords
from .link import WAITING
from .model import Connection, Store
from .session import Session


class Manager(QObject):
    changed = Signal()
    logged = Signal(str)
    notify = Signal(str, str)

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.sessions: dict[str, Session] = {}
        self._last_tick = time.time()
        self._clock = QTimer(self, interval=5000, timeout=self._tick)
        self._clock.start()
        if QNetworkInformation.loadDefaultBackend():
            QNetworkInformation.instance().reachabilityChanged.connect(self._network_changed)

    def session(self, connection_id: str) -> Session:
        session = self.sessions.get(connection_id)
        if session is None:
            session = Session(self.store.items[connection_id], self.store, parent=self)
            session.changed.connect(self.changed)
            session.logged.connect(self.logged)
            session.dropped.connect(self._dropped)
            self.sessions[connection_id] = session
        return session

    def connect_one(self, connection_id: str) -> None:
        self.session(connection_id).start()

    def disconnect_one(self, connection_id: str) -> None:
        if connection_id in self.sessions:
            self.sessions[connection_id].stop()

    def disconnect_all(self) -> None:
        for session in self.sessions.values():
            session.stop()

    def active_count(self) -> int:
        return sum(s.wanted for s in self.sessions.values())

    def start_saved(self) -> None:
        for connection in list(self.store.items.values()):
            if connection.connect_on_start:
                self.connect_one(connection.id)

    def save(self, *connections: Connection) -> None:
        for connection in connections:
            connection.validate()
        for connection in connections:
            self.store.items[connection.id] = connection
        self.store.save()
        # A jump host's edit changes every connection that goes through it.
        for key, session in list(self.sessions.items()):
            session.update(self.store.items[key])
        self.changed.emit()

    def password_changed(self, connection_id: str) -> None:
        """Log in again wherever this connection's password is used."""
        for key, session in list(self.sessions.items()):
            current, seen = self.store.items[key], set()
            while current and current.id not in seen:
                if current.id == connection_id:
                    if session.wanted:
                        session.restart()
                    break
                seen.add(current.id)
                current = self.store.items.get(current.jump)

    def delete(self, connection_id: str) -> None:
        users = [c.name for c in self.store.items.values() if c.jump == connection_id]
        if users:
            raise ValueError("It is the jump host for: " + ", ".join(users))
        session = self.sessions.pop(connection_id, None)
        if session:
            session.stop()
            session.deleteLater()
        had_password = self.store.items[connection_id].use_password
        self.store.remove(connection_id)
        if had_password:
            passwords.delete(connection_id)
        self.changed.emit()

    def shutdown(self) -> None:
        self._clock.stop()
        for session in self.sessions.values():
            session.stop(wait=True)

    def _dropped(self, connection_id: str, reason: str) -> None:
        connection = self.store.items.get(connection_id)
        if connection and connection.notify:
            self.notify.emit(f"{connection.name} dropped", reason)

    def _tick(self) -> None:
        now = time.time()
        gap, self._last_tick = now - self._last_tick, now
        if gap > 30:  # the computer was asleep
            self.woke()

    def woke(self) -> None:
        for session in list(self.sessions.values()):
            if session.wanted and session.connection.reconnect.on_wake:
                session.restart()

    def _network_changed(self, reachability) -> None:
        if reachability != QNetworkInformation.Reachability.Online:
            return
        for session in list(self.sessions.values()):
            if session.wanted and session.connection.reconnect.on_wake and session.state == WAITING:
                session.retry_now()
