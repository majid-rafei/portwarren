"""A connection that is switched on: its ssh process(es) and forwards."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import passwords, platform_, ports, sshconf
from .balancer import Balancer
from .link import CONNECTING, FAILED, OFF, UP, WAITING, Link
from .model import REMOTE, Connection, Forward

LISTENING, PENDING, BUSY, ERROR = "listening", "pending", "busy", "error"
BASE = "_base"  # the process that carries no forward
MEMBER = "_link"  # prefix of the processes that share the balanced forwards


def _balanced(connection: Connection) -> bool:
    return connection.links > 1 and any(f.enabled and f.listens_here for f in connection.forwards)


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
        self.balanced = False
        self.balancers: dict[str, Balancer] = {}          # forward id -> balancer
        self._member_ports: dict[str, dict[str, int]] = {}  # link key -> forward id -> local port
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
        self.balanced = _balanced(self.connection)
        if self.balanced:
            self._sync_balanced()
        elif self.multiplex:
            self._close_stale_master()
            self._add_link("", ["-N", "-M", "-S", self._socket()], self._socket())
        else:
            self._sync_links()
        self.changed.emit()

    def stop(self, wait: bool = False) -> None:
        was_wanted, self.wanted = self.wanted, False
        self._recheck.stop()
        self._drop_control()
        balancers, self.balancers = self.balancers, {}
        for balancer in balancers.values():
            balancer.close()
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
        if text != self.config_text or old.reconnect != connection.reconnect or old.links != connection.links:
            self.restart()
            return
        if self.balanced or _balanced(connection):
            # Every link carries every forward, so a change means new links.
            def wanted(c):
                return {(f.id, f.flag, f.spec) for f in c.forwards if f.enabled}

            if wanted(old) != wanted(connection):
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
        states = {link.state for key, link in self.links.items() if not key.startswith(MEMBER)}
        members = {link.state for link in self._members().values()}
        # Balanced links count as one: it is up while any of them is.
        states |= {next((s for s in (UP, WAITING, CONNECTING, FAILED) if s in members), CONNECTING)} if members else set()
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
        if self.balanced and forward.listens_here:
            members = self._members().values()
            up = sum(link.healthy for link in members)
            if any(link.state == UP for link in members):
                return LISTENING, f"Listening · {up} of {len(members)} links"
            if members and all(link.state == FAILED for link in members):
                return ERROR, "Failed"
            return PENDING, "Waiting"
        if self.multiplex and not self.balanced:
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
        prepare = (lambda k=key: self._member_args(k)) if key.startswith(MEMBER) else None
        link = Link(args, self.connection.reconnect, control_socket, parent=self, prepare=prepare,
                    environment=passwords.environment(self.connection, self.store.items))
        name = next((f.name or f.spec for f in self.connection.forwards if f.id == key), "")
        if prepare:
            name = f"Link {int(key[len(MEMBER):]) + 1}"
        link.log.connect(lambda message, level, n=name: self._log(f"{n}: {message}" if n else message, level))
        link.changed.connect(lambda k=key: self._link_changed(k))
        link.dropped.connect(lambda reason, k=key: self._dropped(reason, k))
        self.links[key] = link
        link.start()

    def _remove_link(self, key: str) -> None:
        link = self.links.pop(key, None)
        if link:
            link.stop()
            link.deleteLater()

    def _dropped(self, reason: str, key: str) -> None:
        self.drops += 1
        if key.startswith(MEMBER) and any(l.state == UP for k, l in self._members().items() if k != key):
            return  # the other links carry on, so there is nothing to announce
        self.dropped.emit(self.connection.id, reason or "The connection was lost")

    def _link_changed(self, key: str) -> None:
        link = self.links.get(key)
        if link is None:
            return
        if self.balanced:
            self._retarget()
        elif self.multiplex:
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
            if self.balanced:
                self._sync_balanced()
            elif self.multiplex:
                self._reconcile()
            else:
                self._sync_links()
            self.changed.emit()

    # ---------- balanced: several processes that each carry every local forward

    def _members(self) -> dict[str, Link]:
        return {k: l for k, l in self.links.items() if k.startswith(MEMBER)}

    def _member_args(self, key: str) -> list[str]:
        """Each link listens on ports of its own; the balancers connect to those."""
        chosen, args = {}, ["-o", "ExitOnForwardFailure=yes"]
        for forward in self.connection.forwards:
            if forward.id in self.balancers:
                chosen[forward.id] = port = ports.free_port()
                args += [forward.flag, replace(forward, listen_host="127.0.0.1", listen_port=port).spec]
        self._member_ports[key] = chosen
        return args

    def _sync_balanced(self) -> None:
        added = False
        for forward in self.connection.forwards:
            if not forward.enabled or not forward.listens_here or forward.id in self.balancers \
                    or forward.id in self._failed or self._blocked(forward):
                continue
            try:
                self.balancers[forward.id] = Balancer(forward.listen_host, forward.listen_port)
                added = True
            except OSError as error:
                self._failed[forward.id] = (BUSY, "Port in use")
                self._log(f"{forward.name or forward.spec}: {error}", "error")
        # Remote forwards are opened on the server, once, each by its own process.
        for forward in self.connection.forwards:
            if forward.enabled and forward.kind == REMOTE and forward.id not in self.links:
                self._add_link(forward.id, ["-N", "-o", "ExitOnForwardFailure=yes", forward.flag, forward.spec])
        for number in range(self.connection.links):
            key = f"{MEMBER}{number}"
            if key not in self.links:
                self._add_link(key, ["-N"])
            elif added:
                self.links[key].restart()
        self._retarget()

    def _retarget(self) -> None:
        """New connections go to healthy links, or to any that is up if none is."""
        members = self._members()
        usable = [k for k, l in members.items() if l.healthy] or [k for k, l in members.items() if l.state == UP]
        for forward_id, balancer in self.balancers.items():
            balancer.set_targets((k, self._member_ports[k][forward_id]) for k in usable
                                 if forward_id in self._member_ports.get(k, {}))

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
