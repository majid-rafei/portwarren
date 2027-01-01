"""Password login, against a small SSH server that runs on Windows and Linux."""
import asyncio
import threading

import asyncssh
import pytest
from PySide6.QtCore import QObject

from conftest import free_port
from portwarren import passwords, platform_, sshconf
from portwarren.manager import Manager
from portwarren.model import Connection, Forward, Store
from portwarren.session import Session
from portwarren.ui.settings import Settings
from portwarren.ui.terminal import Bridge
from test_tunnels import ask

PASSWORD = "pa ss'w\"rd-é"


class PasswordServer(asyncssh.SSHServer):
    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return password == PASSWORD

    def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
        return True


def greet(process):
    process.stdout.write("logged-in\r\n")
    process.exit(0)


@pytest.fixture
def port():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    number = free_port()

    async def start():
        return await asyncssh.create_server(PasswordServer, "127.0.0.1", number,
                                            server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
                                            process_factory=greet)

    server = asyncio.run_coroutine_threadsafe(start(), loop).result(10)
    yield number
    loop.call_soon_threadsafe(server.close)
    loop.call_soon_threadsafe(loop.stop)


@pytest.fixture
def saved(monkeypatch):
    """Give ssh a password without touching the keyring of whoever runs the
    tests. The real askpass program still runs."""
    def use(password):
        monkeypatch.setattr(passwords, "environment",
                            lambda c, all_, typed="", real=passwords.environment: real(c, all_, password))
    return use


def connection(tmp_path, port, **changes):
    return Connection(name="pw", host="127.0.0.1", port=port, user="someone", use_password=True,
                      options=[["StrictHostKeyChecking", "no"], ["UserKnownHostsFile", str(tmp_path / "known")],
                               ["IdentitiesOnly", "yes"]],
                      identity_files=[str(tmp_path / "no-such-key")], **changes)


@pytest.fixture
def start(app, tmp_path):
    sessions, owner = [], QObject()

    def build(item):
        store = Store(tmp_path / "store.json")
        store.items[item.id] = item
        session = Session(item, store, parent=owner)
        sessions.append(session)
        session.start()
        return session

    yield build
    for session in sessions:
        session.stop(wait=True)


def test_logs_in_and_forwards(tmp_path, port, echo, saved, start, wait):
    saved(PASSWORD)
    # Not "localhost": Windows tries ::1 first, and the echo server is IPv4 only.
    forward = Forward(listen_port=free_port(), dest_host="127.0.0.1", dest_port=echo.port)
    session = start(connection(tmp_path, port, forwards=[forward]))
    wait(lambda: session.forward_status(forward)[0] == "listening", 30)
    wait(lambda: ask(forward.listen_port) == b"hello")


def test_wrong_password_is_not_retried(tmp_path, port, saved, start, wait):
    saved("wrong")
    session = start(connection(tmp_path, port))
    wait(lambda: session.state == "failed", 30)
    assert any("not retrying" in text for _, text, _ in session.lines)


def test_terminal_types_the_password(tmp_path, port, monkeypatch, wait):
    monkeypatch.setattr(passwords, "get", lambda _id: PASSWORD)
    item = connection(tmp_path, port)
    config = sshconf.write(item, {item.id: item}, batch=False)
    bridge = Bridge([platform_.ssh_path(), "-F", str(config), sshconf.alias(item)], login=passwords.prompt(item))
    seen = []
    bridge.output.connect(seen.append)
    bridge.ready(30, 100)
    try:
        wait(lambda: "logged-in" in "".join(seen), 30)
        assert PASSWORD not in "".join(seen)
    finally:
        bridge.close()


def test_form_saves_and_removes_the_password(app, tmp_path, monkeypatch):
    ring = {}
    monkeypatch.setattr(passwords, "save", ring.__setitem__)
    monkeypatch.setattr(passwords, "delete", lambda key: ring.pop(key, None))
    store = Store(tmp_path / "store.json")
    item = Connection(name="a", host="example.com")
    store.put(item)
    manager = Manager(store)
    form = Settings(manager)
    form.show_for(item.id)
    form.password.setText("s3cret")
    assert form.save()
    assert ring == {item.id: "s3cret"} and store.items[item.id].use_password
    assert "s3cret" not in (tmp_path / "store.json").read_text()
    assert not form.password.text()  # not kept in the window
    form.remove_password()
    assert form.save()
    assert not ring and not store.items[item.id].use_password
    manager.shutdown()


def test_only_password_questions_are_answered(monkeypatch):
    item = Connection(name="a", host="example.com", user="me", use_password=True)
    for key, value in passwords.environment(item, {item.id: item}, "secret").items():
        monkeypatch.setenv(key, value)
    assert passwords.answer("me@example.com's password: ") == "secret"
    assert passwords.answer("(me@example.com) Password: ") == "secret"
    for question in ("Enter passphrase for key '/k': ", "(me@example.com) Verification code: ",
                     "me@other.example's password: ", "you@example.com's password: ",
                     "Are you sure you want to continue connecting (yes/no/[fingerprint])? "):
        assert passwords.answer(question) is None


def test_password_is_not_written_to_files():
    item = Connection(name="a", host="example.com", use_password=True)
    assert "secret" not in str(item.to_dict())
    assert passwords.environment(Connection(name="b", host="h"), {}) == {}
