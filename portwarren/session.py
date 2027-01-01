"""A connection that is switched on: its ssh process(es) and forwards."""
from __future__ import annotations

import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import platform_, ports, sshconf
from .link import CONNECTING, FAILED, OFF, UP, WAITING, Link
from .model import Connection, Forward

LISTENING, PENDING, BUSY, ERROR = "listening", "pending", "busy", "error"
BASE = "_base"  # the process that carries no forward


class Session(QObject):
    changed = Signal()
    logged = Signal(str)       # connection id
    dropped = Signal(str, str)  # connection id, reason

    def __init__(self, connection: Connection, store, multiplex: bool = platform_.CAN_MULTIPLEX, parent=None):
        super().__init__(parent)
        self.connection, self.store, self.multiplex = connection, store, multiplex
        self.wanted = False
        self.error = ""
        self.lines: deque[tuple[str, str, str]] = deque(maxlen=500)
        self.drops = 0
        self.links: dict[str, Link] = {}
        self.config_path = None
        self.config_text = ""
        self._applied: dict[str, tuple[str, str]] = {}   # forward id -> (flag, spec)
        self._failed: dict[str, tuple[str, str]] = {}    # forward id -> (status, reason)
        self._control: QProcess | None = None
        self._recheck = QTimer(self, interval=10000, timeout=self._retry_busy)

    # ---------- public

    def start(self) -> None:
        if self.wanted:
            for link in self.links.values():
                link.retry_now()
            return
        self.error = ""
        try:
            self.config_text = sshconf.render(self.connection, self.store.items, batch=True)
            self.config_path = sshconf.write(self.connection, self.store.items, batch=True)
        except (ValueError, OSError) as error:
            self.error = str(error)
            self._log(self.error, "error")
            self.changed.emit()
            return
        self.wanted = True
        self._failed.clear()
        self._recheck.start()
        self._log("Connecting", "info")
        if self.multiplex:
            self._close_stale_master()
            self._add_link("", ["-N", "-M", "-S", self._socket()], self._socket())
        else:
            self._sync_links()
        self.changed.emit()

    def stop(self, wait: bool = False) -> None:
        was_wanted, self.wanted = self.wanted, False
        self._recheck.stop()
        self._drop_control()
        links, self.links = self.links, {}
        for link in links.values():
            link.stop(wait)
            link.deleteLater()
        self._applied.clear()
        self._failed.clear()
        if was_wanted:
            self._log("Disconnected", "info")
        self.changed.emit()

    def restart(self) -> None:
        self.stop()
        self.start()

    def retry_now(self) -> None:
        for link in self.links.values():
            link.retry_now()

    def update(self, connection: Connection) -> None:
        """Take edited settings: restart only if the ssh settings changed."""
        old, self.connection = self.connection, connection
        if not self.wanted:
            self.error = ""
            self.changed.emit()
            return
        try:
            text = sshconf.render(connection, self.store.items, batch=True)
        except ValueError as error:
            self.stop()
            self.error = str(error)
            return
        if text != self.config_text or old.reconnect != connection.reconnect:
            self.restart()
            return
        current = {f.id: (f.flag, f.spec) for f in connection.forwards if f.enabled}
        self._failed = {k: v for k, v in self._failed.items()
                        if k in current and current[k] == {f.id: (f.flag, f.spec) for f in old.forwards}.get(k)}
        if self.multiplex:
            self._reconcile()
        else:
            previous = {f.id: (f.flag, f.spec) for f in old.forwards}
            for key in list(self.links):
                if key != BASE and current.get(key) != previous.get(key):
                    self._remove_link(key)
            self._sync_links()
        self.changed.emit()

    @property
    def state(self) -> str:
        if not self.wanted:
            return FAILED if self.error else OFF
        states = {link.state for link in self.links.values()}
        for state in (WAITING, CONNECTING, UP, FAILED):
            if state in states:
                return state
        return CONNECTING

    @property
    def up_since(self) -> float:
        times = [l.up_since for l in self.links.values() if l.state == UP]
        return min(times) if times else 0.0

    def retry_info(self) -> tuple[int, int]:
        """(retry number, seconds left) for the next scheduled attempt."""
        waiting = [l for l in self.links.values() if l.state == WAITING]
        if not waiting:
            return 0, 0
        link = min(waiting, key=lambda l: l.retry_at)
        return link.attempt, max(0, round(link.retry_at - time.time()))

    def last_error(self) -> str:
        return self.error or next((l.error for l in self.links.values() if l.error), "")

    def forward_status(self, forward: Forward) -> tuple[str, str]:
        if not self.wanted or not forward.enabled:
            return OFF, "Off"
        if forward.id in self._failed:
            return self._failed[forward.id]
        if self.multiplex:
            if forward.id in self._applied:
                return LISTENING, "Listening" if forward.kind != "remote" else "Open on server"
        else:
            link = self.links.get(forward.id)
            if link and link.state == UP:
                return LISTENING, "Listening" if forward.kind != "remote" else "Open on server"
            if link and link.state == FAILED:
                return ERROR, "Failed"
        return PENDING, "Waiting"

    # ---------- links

    def _log(self, message: str, level: str) -> None:
        self.lines.append((time.strftime("%H:%M:%S"), message, level))
        self.logged.emit(self.connection.id)

    def _socket(self) -> str:
        return str(platform_.runtime_dir() / self.connection.id)

    def _add_link(self, key: str, extra: list[str], control_socket: str = "") -> None:
        args = ["-F", str(self.config_path), *extra, sshconf.alias(self.connection)]
        link = Link(args, self.connection.reconnect, control_socket, parent=self)
        name = next((f.name or f.spec for f in self.connection.forwards if f.id == key), "")
        link.log.connect(lambda message, level, n=name: self._log(f"{n}: {message}" if n else message, level))
        link.changed.connect(lambda k=key: self._link_changed(k))
        link.dropped.connect(lambda reason: self._dropped(reason))
        self.links[key] = link
        link.start()

    def _remove_link(self, key: str) -> None:
        link = self.links.pop(key, None)
        if link:
            link.stop()
            link.deleteLater()

    def _dropped(self, reason: str) -> None:
        self.drops += 1
        self.dropped.emit(self.connection.id, reason or "The connection was lost")

    def _link_changed(self, key: str) -> None:
        link = self.links.get(key)
        if link is None:
            return
        if self.multiplex:
            if link.state == UP:
                self._failed.clear()
                self._reconcile()
            else:
                self._drop_control()
                self._applied.clear()
        elif link.state == WAITING and self.connection.reconnect.stop_on_forward_failure \
                and "forward" in link.error.lower():
            QTimer.singleShot(0, self, lambda: self._give_up(link.error))
        self.changed.emit()

    def _give_up(self, reason: str) -> None:
        if self.wanted:
            self.stop()
            self.error = f"Stopped: {reason}"
            self._log(self.error, "error")
            self.changed.emit()

    def _blocked(self, forward: Forward) -> bool:
        """Note a local port that is taken. True if the forward cannot start."""
        if not forward.listens_here:
            return False
        problem = ports.port_problem(forward.listen_host, forward.listen_port)
        if not problem:
            return False
        if self._failed.get(forward.id, ("", ""))[1] != problem:
            self._log(f"{forward.name or forward.spec}: {problem} ({forward.listen_port})", "error")
        self._failed[forward.id] = (BUSY, problem)
        if self.connection.reconnect.stop_on_forward_failure:
            QTimer.singleShot(0, self, lambda: self._give_up(f"{problem} ({forward.listen_port})"))
        return True

    def _retry_busy(self) -> None:
        busy = [k for k, (status, _) in self._failed.items() if status == BUSY]
        freed = []
        for forward in self.connection.forwards:
            if forward.id in busy and not ports.port_problem(forward.listen_host, forward.listen_port):
                del self._failed[forward.id]
                freed.append(forward)
        if freed:
            self._reconcile() if self.multiplex else self._sync_links()
            self.changed.emit()

    # ---------- one process per forward (Windows)

    def _sync_links(self) -> None:
        if not self.wanted or self.multiplex:
            return
        enabled = [f for f in self.connection.forwards if f.enabled]
        desired: dict[str, Forward | None] = {}
        for forward in enabled:
            if forward.id in self.links or (forward.id not in self._failed and not self._blocked(forward)):
                desired[forward.id] = forward
        if not desired:
            desired[BASE] = None
        for key in list(self.links):
            if key not in desired:
                self._remove_link(key)
        for key, forward in desired.items():
            if key not in self.links:
                extra = ["-N"]
                if forward:
                    extra += ["-o", "ExitOnForwardFailure=yes", forward.flag, forward.spec]
                self._add_link(key, extra)

    # ---------- one process, forwards added with `ssh -O` (Linux)

    def _control_args(self, operation: str, extra: list[str]) -> list[str]:
        return ["-F", str(self.config_path), "-S", self._socket(), "-O", operation, *extra, sshconf.alias(self.connection)]

    def _close_stale_master(self) -> None:
        """A master left by a crashed run would still hold the ports."""
        if not Path(self._socket()).exists():
            return
        process = QProcess()
        process.start(platform_.ssh_path(), self._control_args("exit", []))
        process.waitForFinished(3000)
        Path(self._socket()).unlink(missing_ok=True)

    def _drop_control(self) -> None:
        process, self._control = self._control, None
        if process:
            process.kill()
            process.waitForFinished(500)
            process.deleteLater()

    def _reconcile(self) -> None:
        """Make the running forwards match the enabled ones, one step at a time."""
        link = self.links.get("")
        if self._control or not link or link.state != UP:
            return
        desired = {f.id: f for f in self.connection.forwards if f.enabled}
        for key, (flag, spec) in self._applied.items():
            forward = desired.get(key)
            if forward is None or (forward.flag, forward.spec) != (flag, spec):
                self._run_control("cancel", key, flag, spec, spec)
                return
        for key, forward in desired.items():
            if key in self._applied or key in self._failed or self._blocked(forward):
                continue
            self._run_control("forward", key, forward.flag, forward.spec, forward.name or forward.spec)
            return
        self.changed.emit()

    def _run_control(self, operation: str, key: str, flag: str, spec: str, label: str) -> None:
        process = QProcess(self)
        self._control = process

        def done(code: int, _status=None) -> None:
            if process is not self._control:
                return
            self._control = None
            output = bytes(process.readAllStandardError()).decode("utf-8", "replace").strip()
            process.deleteLater()
            if operation == "cancel":
                self._applied.pop(key, None)
                self._log(f"Closed {flag} {spec}", "info")
            elif code == 0:
                self._applied[key] = (flag, spec)
                self._log(f"{label}: forwarding {flag} {spec}", "info")
            else:
                reason = "Server refused" if flag == "-R" else "Failed"
                self._failed[key] = (ERROR, reason)
                self._log(f"{label}: {output.splitlines()[-1] if output else 'forwarding failed'}", "error")
                if self.connection.reconnect.stop_on_forward_failure:
                    QTimer.singleShot(0, self, lambda: self._give_up(f"{label} could not be forwarded"))
            self.changed.emit()
            self._reconcile()

        process.finished.connect(done)
        process.start(platform_.ssh_path(), self._control_args(operation, [flag, spec]))
