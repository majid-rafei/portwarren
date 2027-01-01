import json
import os
import socket
import subprocess
import sys

import pytest

from portwarren import ports, sshconf
from portwarren.model import (DYNAMIC, LOCAL, REMOTE, Connection, Forward, Reconnect, Store, read_file)


def test_retry_delay_doubles_then_stays():
    settings = Reconnect(first_delay=2, max_delay=60)
    assert [settings.delay(n) for n in range(1, 8)] == [2, 4, 8, 16, 32, 60, 60]
    assert settings.delay(10_000) == 60


def test_forward_specs():
    assert Forward(listen_port=1, dest_port=2).spec == "127.0.0.1:1:localhost:2"
    assert Forward(kind=DYNAMIC, listen_port=1080).spec == "127.0.0.1:1080"
    assert Forward(listen_port=1, dest_host="::1", dest_port=2).spec == "127.0.0.1:1:[::1]:2"


def test_store_round_trip(tmp_path):
    path = tmp_path / "c.json"
    store = Store(path)
    store.put(Connection(name="a", host="h", forwards=[Forward(listen_port=8000, dest_port=80)]))
    assert Store(path).items == store.items


@pytest.mark.parametrize("changes", [
    {"host": "a\nProxyCommand evil"}, {"host": ""}, {"port": 0}, {"user": "a b"},
    {"options": [["LocalCommand", "evil"]]}, {"options": [["ProxyCommand", "evil"]]},
    {"jump": "x", "proxy_command": "y"}, {"id": "../../etc"},
    {"host": "a;touch${IFS}x"}, {"host": "-oProxyCommand=x"}, {"user": "`id`"}, {"jump": "a;b"},
])
def test_unsafe_values_are_rejected(changes):
    values = {"name": "a", "host": "h", **changes}
    with pytest.raises(ValueError):
        Connection(**values).validate()


def test_bad_file_raises_value_error(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"connections": 3}))
    with pytest.raises(ValueError):
        read_file(path)


def test_config_includes_jump_chain_and_detects_loops():
    gate = Connection(name="gate", host="g")
    inner = Connection(name="inner", host="i", jump=gate.id)
    both = {gate.id: gate, inner.id: inner}
    text = sshconf.render(inner, both, batch=True)
    assert f"ProxyJump t-{gate.id}" in text and f"Host t-{gate.id}" in text
    assert text.count("LogLevel VERBOSE") == 1
    assert "BatchMode" not in sshconf.render(inner, both, batch=False)
    gate.jump = inner.id
    with pytest.raises(ValueError, match="loop"):
        sshconf.render(inner, both, batch=True)


def test_import(tmp_path):
    if sys.platform == "win32":
        # Windows' ssh refuses config files with the temp folder's inherited permissions.
        subprocess.run(["icacls", str(tmp_path), "/inheritance:r", "/grant:r",
                        f"{os.environ['USERNAME']}:(OI)(CI)F"], check=True, capture_output=True)
    (tmp_path / "extra").write_text("Host inner\n  HostName 10.0.0.2\n  ProxyJump gate\n")
    config = tmp_path / "config"
    config.write_text(
        f"Include {tmp_path / 'extra'}\n"
        "Host gate\n  HostName gate.example.com\n  User alice\n  Port 2200\n  IdentityFile ~/.ssh/special\n"
        "  LocalForward 9000 127.0.0.1:90\n  DynamicForward 127.0.0.1:1080\n  RemoteForward 7000 localhost:70\n"
        "  Compression yes\n  ServerAliveInterval 30\n  LocalCommand touch /tmp/never\n"
        "Host *\n  ServerAliveCountMax 5\n")
    assert sorted(sshconf.list_aliases(config)) == ["gate", "inner"]
    created, problems = sshconf.import_hosts(["inner"], config, {})
    assert not problems
    found = {c.name: c for c in created}
    gate, inner = found["gate"], found["inner"]
    assert inner.jump == gate.id and inner.host == "10.0.0.2"
    assert (gate.host, gate.user, gate.port) == ("gate.example.com", "alice", 2200)
    assert gate.identity_files == ["~/.ssh/special"] and not inner.identity_files
    assert ["compression", "yes"] in gate.options
    assert (gate.reconnect.keepalive_interval, gate.reconnect.keepalive_count) == (30, 5)
    assert sorted((f.kind, f.listen_port) for f in gate.forwards) == [(DYNAMIC, 1080), (LOCAL, 9000), (REMOTE, 7000)]


def test_busy_port_and_conflicts():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        assert ports.port_problem("127.0.0.1", port) == "Port in use"
    assert ports.port_problem("127.0.0.1", port) == ""
    one = Connection(name="one", host="h", forwards=[Forward(listen_port=port, dest_port=1)])
    two = Connection(name="two", host="h", forwards=[Forward(listen_port=port, dest_port=1)])
    both = {one.id: one, two.id: two}
    [(forward, other)] = ports.configured_conflicts(one, both)
    assert other is two and ports.next_free_port(forward, both) > port
    two.forwards[0].enabled = False
    assert not ports.configured_conflicts(one, both)


def test_menu_shortcut(tmp_path, monkeypatch):
    from portwarren import platform_

    if platform_.WINDOWS:
        pytest.skip("Linux desktop entry")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    entry = platform_.install_shortcut()
    text = entry.read_text()
    assert platform_.shortcut_installed() and '"-m" "portwarren"' in text and "--hidden" not in text
    assert (tmp_path / "icons/hicolor/scalable/apps/portwarren.svg").is_file()
    platform_.remove_shortcut()
    assert not platform_.shortcut_installed()
