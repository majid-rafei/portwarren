"""End to end against a private sshd. Runs both the Linux and Windows engines."""
import gc
import socket
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import QObject

from conftest import free_port
from portwarren.manager import Manager
from portwarren.model import DYNAMIC, REMOTE, Forward, Store
from portwarren.session import Session

MODES = [pytest.param(True, id="one-ssh"), pytest.param(False, id="ssh-per-forward")]


def ask(port: int) -> bytes:
    try:
        with socket.create_connection(("127.0.0.1", port), 2) as client:
            client.settimeout(2)
            client.sendall(b"hello")
            return client.recv(5)
    except OSError:
        return b""


@pytest.fixture
def make(app, tmp_path):
    sessions, owner = [], QObject()  # like the Manager, something owns each session

    def build(multiplex, *connections):
        store = Store(tmp_path / "store.json")
        for connection in connections:
            store.items[connection.id] = connection
        session = Session(connections[0], store, multiplex=multiplex, parent=owner)
        sessions.append(session)
        return session

    yield build
    for session in sessions:
        session.stop(wait=True)
        session.deleteLater()
    app.processEvents()


def listening(session, forward):
    return lambda: session.forward_status(forward)[0] == "listening"


@pytest.mark.parametrize("multiplex", MODES)
def test_forward_data_and_toggle(server, echo, make, wait, multiplex):
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    session = make(multiplex, server.connection(forwards=[forward]))
    session.start()
    wait(listening(session, forward))
    assert ask(forward.listen_port) == b"hello"
    pid = session.links.get("").process.processId() if multiplex else 0

    off = replace(forward, enabled=False)
    session.update(replace(session.connection, forwards=[off]))
    wait(lambda: not ask(forward.listen_port) and session.state == "up")
    session.update(replace(session.connection, forwards=[forward]))
    wait(listening(session, forward))
    wait(lambda: ask(forward.listen_port) == b"hello")
    if multiplex:
        assert session.links[""].process.processId() == pid  # no reconnect needed


@pytest.mark.parametrize("multiplex", MODES)
def test_reconnects_after_the_server_goes_away(server, echo, make, wait, multiplex):
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    session = make(multiplex, server.connection(forwards=[forward]))
    session.start()
    wait(listening(session, forward))
    server.stop()
    wait(lambda: session.state == "waiting")
    assert session.drops == 1
    server.start()
    wait(listening(session, forward), 30)
    assert ask(forward.listen_port) == b"hello"


@pytest.mark.parametrize("multiplex", MODES)
def test_busy_port_recovers(server, echo, make, wait, multiplex):
    blocker = socket.create_server(("127.0.0.1", 0))
    taken = Forward(listen_port=blocker.getsockname()[1], dest_port=echo.port)
    good = Forward(listen_port=free_port(), dest_port=echo.port)
    session = make(multiplex, server.connection(forwards=[taken, good]))
    session.start()
    wait(listening(session, good))
    assert session.forward_status(taken) == ("busy", "Port in use")
    blocker.close()
    session._retry_busy()
    wait(listening(session, taken))


@pytest.mark.parametrize("multiplex", MODES)
def test_stop_when_a_forward_fails(server, make, wait, multiplex):
    with socket.create_server(("127.0.0.1", 0)) as blocker:
        taken = Forward(listen_port=blocker.getsockname()[1], dest_port=1)
        connection = server.connection(forwards=[taken])
        connection.reconnect.stop_on_forward_failure = True
        session = make(multiplex, connection)
        session.start()
        wait(lambda: session.state == "failed" and not session.wanted)


def test_remote_and_socks(server, echo, make, wait):
    remote = Forward(kind=REMOTE, listen_port=free_port(), dest_port=echo.port)
    socks = Forward(kind=DYNAMIC, listen_port=free_port())
    session = make(True, server.connection(forwards=[remote, socks]))
    session.start()
    wait(listening(session, socks))
    wait(listening(session, remote))
    assert ask(remote.listen_port) == b"hello"
    with socket.create_connection(("127.0.0.1", socks.listen_port), 3) as client:
        client.sendall(b"\x05\x01\x00")
        assert client.recv(2) == b"\x05\x00"


@pytest.mark.parametrize("multiplex", MODES)
def test_jump_host(server, echo, make, wait, multiplex):
    gate = server.connection(name="gate")
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    inner = server.connection(name="inner", jump=gate.id, forwards=[forward])
    session = make(multiplex, inner, gate)
    session.start()
    wait(listening(session, forward), 30)
    assert ask(forward.listen_port) == b"hello"


def test_gives_up(server, make, wait):
    connection = server.connection()
    connection.reconnect.max_attempts = 2
    server.stop()
    session = make(True, connection)
    session.start()
    wait(lambda: session.state == "failed", 20)
    assert any("Gave up after 2" in line for _, line, _ in session.lines)


def test_restart_after_wake(server, echo, app, tmp_path, wait):
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    connection = server.connection(forwards=[forward])
    store = Store(tmp_path / "store.json")
    store.put(connection)
    manager = Manager(store)
    try:
        manager.connect_one(connection.id)
        session = manager.sessions[connection.id]
        wait(listening(session, forward))
        first = session.links[""].process.processId()
        manager._last_tick = time.time() - 120
        manager._tick()
        wait(listening(session, forward))
        assert session.links[""].process.processId() != first
    finally:
        manager.shutdown()


def test_delete_while_connected_or_failing(server, echo, app, tmp_path, wait):
    store = Store(tmp_path / "store.json")
    manager = Manager(store)
    try:
        with socket.create_server(("127.0.0.1", 0)) as blocker:
            for round_number in range(6):
                port = blocker.getsockname()[1] if round_number % 2 else free_port()
                connection = server.connection(name=f"c{round_number}",
                                               forwards=[Forward(listen_port=port, dest_port=echo.port)])
                connection.reconnect.stop_on_forward_failure = True
                manager.save(connection)
                manager.connect_one(connection.id)
                session = manager.sessions[connection.id]
                wait(lambda: session.state in ("up", "failed"))
                manager.delete(connection.id)
                gc.collect()
                app.processEvents()
        assert not manager.sessions and not store.items
    finally:
        manager.shutdown()


def test_shell(server, app, wait):
    from portwarren import platform_, sshconf
    from portwarren.ui.terminal import Bridge

    connection = server.connection()
    config = sshconf.write(connection, {connection.id: connection}, batch=False)
    bridge = Bridge([platform_.ssh_path(), "-F", str(config), sshconf.alias(connection)])
    seen = []
    bridge.output.connect(seen.append)
    bridge.ready(30, 100)
    wait(lambda: seen)
    bridge.input("echo mar''ker-$((6*7)); stty size\r")
    wait(lambda: "marker-42" in "".join(seen) and "30 100" in "".join(seen))
    bridge.input("exit\r")
    wait(lambda: "Session ended" in "".join(seen))
    bridge.close()


def test_balances_over_links(server, echo, make, wait):
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    session = make(True, server.connection(forwards=[forward], links=3))
    session.start()
    wait(lambda: session.forward_status(forward)[1] == "Listening · 3 of 3 links", 30)
    for _ in range(9):
        assert ask(forward.listen_port) == b"hello"
    balancer = session.balancers[forward.id]
    assert sorted(balancer.served.values()) == [3, 3, 3]

    session.links["_link0"].process.kill()  # one link dies: the port keeps working
    wait(lambda: session.forward_status(forward)[1] == "Listening · 2 of 3 links")
    assert session.state == "up"
    for _ in range(4):
        assert ask(forward.listen_port) == b"hello"
    wait(lambda: session.forward_status(forward)[1] == "Listening · 3 of 3 links", 30)

    session.stop()
    assert not ask(forward.listen_port)


def test_half_closed_connection_gets_its_reply(server, echo, make, wait):
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    session = make(True, server.connection(forwards=[forward], links=2))
    session.start()
    wait(listening(session, forward), 30)
    with socket.create_connection(("127.0.0.1", forward.listen_port), 3) as client:
        client.sendall(b"x" * 300_000)
        client.shutdown(socket.SHUT_WR)
        received = 0
        while data := client.recv(65536):
            received += len(data)
    assert received == 300_000


@pytest.mark.parametrize("multiplex", MODES)
def test_restarts_a_stalled_link(server, echo, make, wait, multiplex):
    forward = Forward(listen_port=free_port(), dest_port=echo.port)
    connection = server.connection(forwards=[forward])
    connection.reconnect.check_interval = 1
    connection.reconnect.check_timeout = 1
    connection.reconnect.check_failures = 2
    connection.reconnect.keepalive_interval = 600  # only the health check can notice
    session = make(multiplex, connection)
    session.start()
    wait(listening(session, forward))
    link = next(iter(session.links.values()))
    wait(lambda: link.latency > 0 or link._probe is None and link._probe_sent > 0)
    assert link.healthy and not any("open failed" in text for _, text, _ in session.lines)
    server.stall()
    wait(lambda: any("stalled" in text for _, text, _ in session.lines), 20)
    wait(listening(session, forward), 30)
    wait(lambda: ask(forward.listen_port) == b"hello")
