"""Write the ssh config each connection runs with, and import from ~/.ssh/config.

The app runs `ssh -F <its own file>`, so forwards listed in ~/.ssh/config are
never added behind your back, and that file is never changed.
"""
from __future__ import annotations

import glob
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

from . import platform_
from .model import ALLOWED_OPTIONS, DYNAMIC, LOCAL, REMOTE, Connection, Forward


def alias(connection: Connection) -> str:
    return f"t-{connection.id}"


def _block(connection: Connection, connections: dict[str, Connection], batch: bool, target: bool) -> list[str]:
    lines = [f"Host {alias(connection)}", f"  HostName {connection.host}", f"  Port {connection.port}"]
    if connection.user:
        lines.append(f"  User {connection.user}")
    for path in connection.identity_files:
        lines.append(f'  IdentityFile "{path.replace(chr(92), "/")}"')
    if connection.jump:
        jump = connections.get(connection.jump)
        lines.append(f"  ProxyJump {alias(jump) if jump else connection.jump}")
    elif connection.proxy_command:
        lines.append(f"  ProxyCommand {connection.proxy_command}")
    given = set()
    for key, value in connection.options:
        if key.lower() in ALLOWED_OPTIONS:
            if key.lower() == "certificatefile" and " " in value and not value.startswith('"'):
                value = f'"{value}"'
            lines.append(f"  {key} {value}")
            given.add(key.lower())
    lines += [
        f"  ServerAliveInterval {connection.reconnect.keepalive_interval}",
        f"  ServerAliveCountMax {connection.reconnect.keepalive_count}",
        "  SendEnv LANG LC_*",
    ]
    if "connecttimeout" not in given:
        lines.append("  ConnectTimeout 15")
    if batch:
        # No terminal to type into: fail with a message instead of hanging.
        if connection.use_password:
            lines += ["  BatchMode no", "  NumberOfPasswordPrompts 1"]
        else:
            lines.append("  BatchMode yes")
        if target:
            # "Authenticated to ..." on stderr is how we know the link is up.
            lines.append("  LogLevel VERBOSE")
    return lines


def render(connection: Connection, connections: dict[str, Connection], batch: bool) -> str:
    """Config text for `connection` and every jump host on the way to it."""
    chain, current = [], connection
    while current is not None:
        if any(c.id == current.id for c in chain):
            raise ValueError("Jump hosts form a loop: " + " → ".join(c.name for c in [*chain, current]))
        chain.append(current)
        current = connections.get(current.jump) if current.jump else None
    lines: list[str] = []
    for index, item in enumerate(chain):
        lines += _block(item, connections, batch, target=index == 0) + [""]
    return "\n".join(lines)


def write(connection: Connection, connections: dict[str, Connection], batch: bool, suffix: str = "") -> Path:
    folder = platform_.config_dir() / "ssh"
    platform_.make_private_dir(folder)
    path = folder / f"{connection.id}{suffix or ('' if batch else '.term')}.conf"
    path.write_text(render(connection, connections, batch), encoding="utf-8")
    path.chmod(0o600)
    return path


# ---------------------------------------------------------------- import

def list_aliases(config: Path) -> list[str]:
    """Concrete Host names in `config` and the files it includes."""
    found: list[str] = []
    seen: set[Path] = set()

    def scan(path: Path) -> None:
        if path in seen or not path.is_file():
            return
        seen.add(path)
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, _, rest = line.replace("=", " ", 1).partition(" ")
            try:
                words = shlex.split(rest, comments=True, posix=not platform_.WINDOWS)
            except ValueError:
                continue
            if key.lower() == "host":
                for word in words:
                    if not any(c in word for c in "*?!") and word not in found and not word.startswith("-"):
                        found.append(word)
            elif key.lower() == "include":
                for pattern in words:
                    pattern = os.path.expanduser(pattern)
                    if not os.path.isabs(pattern):
                        pattern = str(Path.home() / ".ssh" / pattern)
                    for match in sorted(glob.glob(pattern)):
                        scan(Path(match))

    scan(config)
    return found


def effective(host: str, config: Path | None) -> dict[str, list[str]]:
    command = [platform_.ssh_path(), "-G"]
    if config:
        command += ["-F", str(config)]
    result = subprocess.run(
        [*command, "--", host], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if platform_.WINDOWS else 0,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"ssh -G {host} failed")
    values: dict[str, list[str]] = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        values.setdefault(key, []).append(value)
    return values


def _endpoint(text: str, default_host: str) -> tuple[str, int]:
    """'[host]:80', 'host:80' or '80' as printed by ssh -G."""
    if text.startswith("["):
        host, _, port = text[1:].partition("]:")
    elif ":" in text:
        host, _, port = text.rpartition(":")
    else:
        host, port = default_host, text
    return host or default_host, int(port)


def parse_forward(kind: str, value: str) -> Forward | None:
    try:
        parts = value.split()
        listen_host, listen_port = _endpoint(parts[0], "127.0.0.1")
        forward = Forward(kind=kind, listen_host=listen_host, listen_port=listen_port)
        if kind != DYNAMIC:
            forward.dest_host, forward.dest_port = _endpoint(parts[1], "localhost")
        forward.name = f"Port {listen_port}" if kind != DYNAMIC else "SOCKS proxy"
        forward.validate()
        return forward
    except (ValueError, IndexError):
        return None  # e.g. Unix socket forwards, which the app doesn't manage


def import_hosts(names: list[str], config: Path, existing: dict[str, Connection]) -> tuple[list[Connection], list[str]]:
    """Return (new connections, problems). Jump hosts are pulled in as needed."""
    by_name = {c.name: c for c in existing.values()}
    created: list[Connection] = []
    problems: list[str] = []
    aliases = set(list_aliases(config))
    default_config = config == Path.home() / ".ssh" / "config"
    with tempfile.TemporaryDirectory() as folder:
        empty = Path(folder) / "empty"
        empty.write_text("", encoding="utf-8")

        def add(name: str, trail: tuple[str, ...]) -> Connection | None:
            if name in by_name:
                return by_name[name]
            try:
                real = effective(name, None if default_config else config)
                base = effective(name, empty)

                def first(key: str) -> str:
                    return real.get(key, [""])[0]

                connection = Connection(name=name, group="Imported", host=first("hostname") or name,
                                        port=int(first("port") or 22), user=first("user"))
                if real.get("identityfile") != base.get("identityfile"):
                    connection.identity_files = real.get("identityfile", [])
                command = first("proxycommand")
                if command and command != "none":
                    connection.proxy_command = command
                jump = first("proxyjump")
                if jump and jump != "none":
                    target = add(jump, (*trail, name)) if jump in aliases and jump not in trail else None
                    connection.jump = target.id if target else jump
                    connection.proxy_command = ""
                for key in sorted(ALLOWED_OPTIONS):
                    if key in real and real[key] != base.get(key):
                        connection.options += [[key, value] for value in real[key] if value]
                if int(first("serveraliveinterval") or 0) > 0:
                    connection.reconnect.keepalive_interval = int(first("serveraliveinterval"))
                    connection.reconnect.keepalive_count = max(1, int(first("serveralivecountmax") or 3))
                for kind, key in ((LOCAL, "localforward"), (REMOTE, "remoteforward"), (DYNAMIC, "dynamicforward")):
                    for value in real.get(key, []):
                        forward = parse_forward(kind, value)
                        if forward:
                            connection.forwards.append(forward)
                        else:
                            problems.append(f"{name}: skipped {key} {value}")
                connection.validate()
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                problems.append(f"{name}: {error}")
                return None
            by_name[name] = connection
            created.append(connection)
            return connection

        for name in names:
            add(name, ())
    return created, problems
