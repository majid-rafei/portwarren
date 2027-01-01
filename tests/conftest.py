"""Shared fixtures. The integration tests start a private sshd on localhost.

They use it if `sshd` is installed (or PORTWARREN_TEST_SSHD points to one) and
never touch your own ~/.ssh or connections.
"""
from __future__ import annotations

import getpass
import os
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="session")
def app():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    return QApplication.instance() or QApplication([])


@pytest.fixture
def wait(app):
    def until(condition, timeout: float = 15):
        deadline = time.time() + timeout
        while time.time() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        raise AssertionError("timed out")

    return until


@pytest.fixture(autouse=True)
def private_config(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTWARREN_CONFIG_DIR", str(tmp_path / "config"))


class Echo:
    """A TCP service that sends back what it receives: the far end of a forward."""

    def __init__(self):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client):
        with client:
            while data := client.recv(4096):
                client.sendall(data)


@pytest.fixture
def echo():
    server = Echo()
    yield server
    server.listener.close()


def _children(pid: int) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, IndexError):
                continue
            if parent == pid:
                found += [int(entry.name), *_children(int(entry.name))]
    return found


class Server:
    def __init__(self, sshd: Path, folder: Path):
        self.folder, self.port, self.process = folder, free_port(), None
        for name in ("hostkey", "userkey"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(folder / name)], check=True)
        shutil.copy(folder / "userkey.pub", folder / "authorized_keys")
        lines = [f"Port {self.port}", "ListenAddress 127.0.0.1", f"HostKey {folder / 'hostkey'}",
                 f"AuthorizedKeysFile {folder / 'authorized_keys'}", f"PidFile {folder / 'pid'}",
                 "UsePAM no", "PasswordAuthentication no", "StrictModes no"]
        helpers = sshd.parent.parent / "lib" / "openssh"
        for option, name in (("SshdSessionPath", "sshd-session"), ("SshdAuthPath", "sshd-auth")):
            if (helpers / name).exists():
                lines.append(f"{option} {helpers / name}")
        (folder / "sshd_config").write_text("\n".join(lines) + "\n")
        self.command = [str(sshd), "-D", "-e", "-f", str(folder / "sshd_config")]
        self.start()

    def start(self):
        self.process = subprocess.Popen(self.command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("test sshd did not start")

    def stop(self):
        """Stop the server and every login on it (only its own processes)."""
        if self.process:
            logins = _children(self.process.pid)
            self.process.kill()
            self.process.wait()
            for pid in logins:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
            self.process = None

    def stall(self):
        """Freeze the logins that exist now: still connected, but nothing answers."""
        for pid in _children(self.process.pid):
            os.kill(pid, signal.SIGSTOP)

    def connection(self, **changes):
        from portwarren.model import Connection, Reconnect

        values = dict(
            name="test", host="127.0.0.1", port=self.port, user=getpass.getuser(),
            identity_files=[str(self.folder / "userkey")],
            options=[["IdentitiesOnly", "yes"], ["StrictHostKeyChecking", "accept-new"],
                     ["UserKnownHostsFile", str(self.folder / "known_hosts")]],
            reconnect=Reconnect(first_delay=1, max_delay=2),
        )
        values.update(changes)
        return Connection(**values)


@pytest.fixture
def server(tmp_path):
    found = os.environ.get("PORTWARREN_TEST_SSHD") or shutil.which("sshd") or "/usr/sbin/sshd"
    if os.name == "nt" or not Path(found).exists():
        pytest.skip("no sshd available")
    folder = tmp_path / "sshd"
    folder.mkdir()
    instance = Server(Path(found).resolve(), folder)
    yield instance
    instance.stop()
