"""One long-running ssh process, restarted when it drops."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtNetwork import QTcpSocket

from . import platform_, ports
from .model import Reconnect

OFF, CONNECTING, UP, WAITING, FAILED = "off", "connecting", "up", "waiting", "failed"

SETTLE_MS = 800          # after login, wait before calling the link up
STABLE_SECONDS = 10      # up this long resets the retry counter
CONNECT_LIMIT_MS = 45000
NOISE = ("Transferred:", "Bytes per second:", "Authenticated to ", "OpenSSH_")


def hint(line: str) -> str:
    text = line.lower()
    if "host key verification failed" in text:
        return "Open the Terminal tab once to check and accept the server's key."
    if "permission denied" in text:
        return "Login refused. If the key has a passphrase, load it with ssh-add."
    if "could not resolve" in text:
        return "Check the host name and your network."
    return ""


def process_environment(extra: dict[str, str]) -> QProcessEnvironment:
    environment = QProcessEnvironment.systemEnvironment()
    for key, value in extra.items():
        environment.insert(key, value)
    return environment


class Link(QObject):
    changed = Signal()
    log = Signal(str, str)   # message, level: info | warn | error
    dropped = Signal(str)    # it was up and went away

    def __init__(self, args: list[str], settings: Reconnect, control_socket: str = "", parent=None, prepare=None,
                 environment: dict[str, str] | None = None):
        """`args` ends with the host. `prepare` gives further options for each start."""
        super().__init__(parent)
        self.args, self.settings, self.control_socket = args, settings, control_socket
        self.prepare, self.environment = prepare, environment or {}
        # Health check: misses in a row, and the last round trip in milliseconds.
        self.misses, self.latency = 0, 0
        self._probe: QTcpSocket | None = None
        self._probe_port, self._probe_sent, self._probe_noise = 0, 0.0, False
        self._checks = QTimer(self, interval=settings.check_interval * 1000, timeout=self._check)
        self._deadline = QTimer(self, singleShot=True, interval=settings.check_timeout * 1000, timeout=self._missed)
        self.state, self.error = OFF, ""
        self.attempt, self.up_since, self.retry_at = 0, 0.0, 0.0
        self.process: QProcess | None = None
        self._buffer = b""
        self._authenticated = False
        self._retry = QTimer(self, singleShot=True, timeout=self._spawn)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._up)
        self._limit = QTimer(self, singleShot=True, interval=CONNECT_LIMIT_MS, timeout=self._too_slow)
        self._socket_poll = QTimer(self, interval=50, timeout=self._check_socket)

    @property
    def healthy(self) -> bool:
        return self.state == UP and not self.misses

    def start(self) -> None:
        self.attempt = 0
        self._spawn()

    def retry_now(self) -> None:
        if self.state in (WAITING, FAILED):
            self._retry.stop()
            if self.state == FAILED:
                self.attempt = 0
            self._spawn()

    def restart(self) -> None:
        self.stop()
        self.start()

    def stop(self, wait: bool = False) -> None:
        for timer in (self._retry, self._settle, self._limit, self._socket_poll):
            timer.stop()
        self._stop_checks()
        process, self.process = self.process, None
        if process and process.state() != QProcess.NotRunning:
            if platform_.WINDOWS:
                process.kill()  # console programs ignore terminate()
            else:
                process.terminate()
            # Finishing before returning keeps the ports free for a restart.
            if not process.waitForFinished(2000 if wait else 1000):
                process.kill()
                process.waitForFinished(1000)
        if process:
            process.deleteLater()
        self._set(OFF)

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.changed.emit()

    def _spawn(self) -> None:
        self._buffer, self._authenticated, self.up_since = b"", False, 0.0
        if self.control_socket:
            # A killed ssh leaves its socket behind, which would block the next one.
            Path(self.control_socket).unlink(missing_ok=True)
        extra = self.prepare() if self.prepare else []
        if self.settings.check_interval:
            # A forward to a port nothing listens on: the server's refusal takes
            # one round trip through the link, whatever the real forwards lead to.
            self._probe_port = ports.free_port()
            extra += ["-L", f"127.0.0.1:{self._probe_port}:127.0.0.1:1"]
        self.misses, self.latency = 0, 0
        process = QProcess(self)
        self.process = process
        process.setProgram(platform_.ssh_path())
        if self.environment:
            process.setProcessEnvironment(process_environment(self.environment))
        process.setArguments([*self.args[:-1], *extra, self.args[-1]])
        process.setStandardInputFile(QProcess.nullDevice())
        process.setStandardOutputFile(QProcess.nullDevice())
        process.readyReadStandardError.connect(lambda p=process: self._read(p))
        process.finished.connect(lambda code, status, p=process: self._finished(p, code))
        process.errorOccurred.connect(lambda error, p=process: self._failed_to_start(p, error))
        self._set(CONNECTING)
        self._limit.start()
        process.start()

    def _read(self, process: QProcess) -> None:
        if process is not self.process:
            return
        self._buffer += bytes(process.readAllStandardError())
        *lines, self._buffer = self._buffer.split(b"\n")
        for raw in lines:
            self._line(raw.decode("utf-8", "replace").strip())

    def _line(self, line: str) -> None:
        if not line:
            return
        if line.startswith("Authenticated to ") and not self._authenticated:
            self._authenticated = True
            if self.control_socket:
                self._socket_poll.start()
            else:
                self._settle.start()
            return
        if line.startswith(NOISE):
            return
        if self._probe_noise and "open failed" in line:
            self._probe_noise = False  # the expected answer to a health check
            return
        lower = line.lower()
        bad = any(word in lower for word in ("error", "denied", "failed", "refused", "could not", "cannot", "timed out", "not responding"))
        if bad:
            self.error = line
        self.log.emit(line, "warn" if bad else "info")
        if hint(line):
            self.log.emit(hint(line), "warn")

    def _check_socket(self) -> None:
        if Path(self.control_socket).exists():
            self._socket_poll.stop()
            self._settle.start()

    def _up(self) -> None:
        if self.process and self.process.state() == QProcess.Running:
            self._limit.stop()
            self.up_since, self.error = time.time(), ""
            self.log.emit("Connected", "info")
            if self.settings.check_interval:
                self._checks.start()
            self._set(UP)

    def _too_slow(self) -> None:
        if self.process and self.state == CONNECTING:
            self.error = "No answer within 45 seconds"
            self.log.emit(self.error, "warn")
            self.process.kill()

    def _failed_to_start(self, process: QProcess, error) -> None:
        if process is self.process and error == QProcess.FailedToStart:
            self._limit.stop()
            self.error = "ssh was not found. Install the OpenSSH client."
            self.log.emit(self.error, "error")
            self.process = None
            self._set(FAILED)

    def _finished(self, process: QProcess, code: int) -> None:
        if process is not self.process:
            return
        self._read(process)
        if self._buffer:
            self._line(self._buffer.decode("utf-8", "replace").strip())
        for timer in (self._settle, self._limit, self._socket_poll):
            timer.stop()
        self._stop_checks()
        self.process = None
        process.deleteLater()
        was_up = self.state == UP
        if was_up and time.time() - self.up_since >= STABLE_SECONDS:
            self.attempt = 0
        self.log.emit(f"ssh exited ({code})", "warn")
        if was_up:
            self.dropped.emit(self.error)
        self.attempt += 1
        limit = self.settings.max_attempts
        if self.environment and "permission denied" in self.error.lower():
            # Trying a wrong password again and again gets the address banned.
            self.log.emit("The server refused the saved password; not retrying", "error")
            self._set(FAILED)
            return
        if not self.settings.auto or (limit and self.attempt > limit):
            if self.settings.auto:
                self.log.emit(f"Gave up after {limit} retries", "error")
            self._set(FAILED)
            return
        delay = self.settings.delay(self.attempt)
        self.retry_at = time.time() + delay
        self.log.emit(f"Retry {self.attempt} in {delay} s", "info")
        self._retry.start(delay * 1000)
        self._set(WAITING)

    # ---------- health check

    def _check(self) -> None:
        if self._probe or self.state != UP:
            return
        probe = self._probe = QTcpSocket(self)
        self._probe_sent, self._probe_noise = time.time(), True
        probe.disconnected.connect(lambda p=probe: self._answered(p))
        self._deadline.start()
        probe.connectToHost("127.0.0.1", self._probe_port)

    def _drop_probe(self) -> None:
        probe, self._probe = self._probe, None
        self._deadline.stop()
        if probe:
            probe.abort()
            probe.deleteLater()

    def _stop_checks(self) -> None:
        self._checks.stop()
        self._drop_probe()

    def _answered(self, probe: QTcpSocket) -> None:
        if probe is not self._probe:
            return
        self.latency = round((time.time() - self._probe_sent) * 1000)
        self._drop_probe()
        if self.misses:
            self.misses = 0
            self.log.emit(f"Link answers again ({self.latency} ms)", "info")
            self.changed.emit()

    def _missed(self) -> None:
        self._drop_probe()
        self.misses += 1
        self.log.emit(f"Health check got no reply ({self.misses} of {self.settings.check_failures})", "warn")
        if self.misses >= self.settings.check_failures and self.process:
            self.error = "The link stalled"
            self.log.emit("The link stalled; restarting it", "warn")
            self._checks.stop()
            self.process.kill()
        self.changed.emit()
