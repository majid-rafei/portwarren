"""Saved connections: data classes, validation and the JSON file."""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

LOCAL, REMOTE, DYNAMIC = "local", "remote", "dynamic"
KINDS = (LOCAL, REMOTE, DYNAMIC)

# Extra ssh options we keep from an imported config. Deliberately excludes
# anything that runs a command.
ALLOWED_OPTIONS = {
    "addkeystoagent", "addressfamily", "bindaddress", "certificatefile", "checkhostip",
    "ciphers", "compression", "connectionattempts", "connecttimeout", "forwardagent",
    "globalknownhostsfile", "hostkeyalgorithms", "hostkeyalias", "identitiesonly", "ipqos",
    "kexalgorithms", "macs", "pubkeyacceptedalgorithms", "stricthostkeychecking",
    "tcpkeepalive", "userknownhostsfile",
}


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _clean(value: str, what: str) -> str:
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"{what} contains a line break or control character")
    return value.strip()


def _port(value: int, what: str) -> int:
    if not 1 <= value <= 65535:
        raise ValueError(f"{what} must be between 1 and 65535")
    return value


# ssh can pass these values on to a shell (ProxyJump, ProxyCommand's %h and %r),
# so only characters that names and addresses need are accepted.
SAFE_HOST = r"(?!-)[\w.:%\[\]*-]+"
SAFE_USER = r"(?!-)[\w.@+\\$-]*"
SAFE_JUMP = r"(?!-)[\w.:%@+\[\],/\\-]*"


def _host(value: str, what: str) -> str:
    value = _clean(value, what)
    if not re.fullmatch(SAFE_HOST, value):
        raise ValueError(f"{what} must be a name or address, without spaces or symbols")
    return value


def _bracket(host: str) -> str:
    return f"[{host}]" if ":" in host else host


@dataclass
class Forward:
    name: str = ""
    kind: str = LOCAL
    listen_port: int = 0
    listen_host: str = "127.0.0.1"
    dest_host: str = "localhost"
    dest_port: int = 0
    enabled: bool = True
    id: str = field(default_factory=new_id)

    @property
    def flag(self) -> str:
        return {LOCAL: "-L", REMOTE: "-R", DYNAMIC: "-D"}[self.kind]

    @property
    def spec(self) -> str:
        listen = f"{_bracket(self.listen_host)}:{self.listen_port}"
        if self.kind == DYNAMIC:
            return listen
        return f"{listen}:{_bracket(self.dest_host)}:{self.dest_port}"

    @property
    def listens_here(self) -> bool:
        return self.kind != REMOTE

    def validate(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{8,32}", self.id):
            raise ValueError("invalid forward id")
        if self.kind not in KINDS:
            raise ValueError(f"unknown forward type {self.kind!r}")
        self.name = _clean(self.name, "Name")
        self.listen_host = _host(self.listen_host, "Listen address")
        _port(self.listen_port, "Listen port")
        if self.kind != DYNAMIC:
            self.dest_host = _host(self.dest_host, "Destination host")
            _port(self.dest_port, "Destination port")


@dataclass
class Reconnect:
    auto: bool = True
    on_wake: bool = True
    first_delay: int = 2
    max_delay: int = 60
    max_attempts: int = 0  # 0 means never give up
    keepalive_interval: int = 15
    keepalive_count: int = 3
    stop_on_forward_failure: bool = False
    check_interval: int = 10  # seconds between health checks, 0 turns them off
    check_timeout: int = 5
    check_failures: int = 3   # checks missed in a row before a link is restarted

    def delay(self, attempt: int) -> int:
        """Seconds to wait before retry number `attempt` (1-based)."""
        return min(self.first_delay * 2 ** min(attempt - 1, 20), max(self.max_delay, self.first_delay))

    def validate(self) -> None:
        for value, low, what in (
            (self.first_delay, 1, "First retry"), (self.max_delay, 1, "Longest wait"),
            (self.max_attempts, 0, "Give up after"), (self.keepalive_interval, 1, "Keep-alive interval"),
            (self.keepalive_count, 1, "Missed replies"),
            (self.check_interval, 0, "Health check interval"), (self.check_timeout, 1, "Health check time limit"),
            (self.check_failures, 1, "Failed checks allowed"),
        ):
            if not low <= value <= 86400:
                raise ValueError(f"{what} must be between {low} and 86400")


@dataclass
class Connection:
    name: str = ""
    group: str = ""
    host: str = ""
    port: int = 22
    user: str = ""
    identity_files: list[str] = field(default_factory=list)
    jump: str = ""  # another connection's id, or user@host:port
    proxy_command: str = ""
    options: list[list[str]] = field(default_factory=list)
    connect_on_start: bool = False
    notify: bool = True
    reconnect: Reconnect = field(default_factory=Reconnect)
    forwards: list[Forward] = field(default_factory=list)
    links: int = 1  # ssh connections that share the local and SOCKS forwards
    use_password: bool = False  # the password itself is in the system keyring
    id: str = field(default_factory=new_id)

    def validate(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{8,32}", self.id):
            raise ValueError("invalid connection id")
        self.name = _clean(self.name, "Name")
        if not self.name:
            raise ValueError("Name is required")
        self.group = _clean(self.group, "Group")
        self.host = _host(self.host, "Host")
        _port(self.port, "Port")
        self.user = _clean(self.user, "User")
        if not re.fullmatch(SAFE_USER, self.user):
            raise ValueError("User contains spaces or symbols that are not allowed")
        self.identity_files = [f for f in (_clean(f, "Key file") for f in self.identity_files) if f]
        if any('"' in f for f in self.identity_files):
            raise ValueError("Key file cannot contain quotes")
        self.jump = _clean(self.jump, "Jump host")
        self.proxy_command = _clean(self.proxy_command, "Proxy command")
        if not re.fullmatch(SAFE_JUMP, self.jump):
            raise ValueError("Jump host must be another connection, or user@host:port")
        if self.jump and self.proxy_command:
            raise ValueError("Use either a jump host or a proxy command, not both")
        for key, value in self.options:
            if key.lower() not in ALLOWED_OPTIONS:
                raise ValueError(f"ssh option {key!r} is not supported")
            _clean(value, key)
        if not 1 <= self.links <= 8:
            raise ValueError("Parallel links must be between 1 and 8")
        self.reconnect.validate()
        for forward in self.forwards:
            forward.validate()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Connection":
        def known(kind, values):
            names = {f.name for f in fields(kind)}
            return {k: v for k, v in values.items() if k in names}

        values = known(cls, data)
        values["reconnect"] = Reconnect(**known(Reconnect, data.get("reconnect", {})))
        values["forwards"] = [Forward(**known(Forward, f)) for f in data.get("forwards", [])]
        connection = cls(**values)
        connection.validate()
        return connection


def read_file(path: Path) -> list[Connection]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        found = [Connection.from_dict(c) for c in data["connections"]]
        if len({c.id for c in found}) != len(found):
            raise ValueError("two connections have the same id")
        return found
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"{path.name} is not a connections file: {error}") from error


def write_file(path: Path, connections: list[Connection]) -> None:
    payload = {"version": 1, "connections": [c.to_dict() for c in connections]}
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())  # survive a power cut
    os.chmod(temp, 0o600)
    os.replace(temp, path)


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.items: dict[str, Connection] = {}
        if path.exists():
            self.items = {c.id: c for c in read_file(path)}

    def save(self) -> None:
        write_file(self.path, list(self.items.values()))

    def put(self, connection: Connection) -> None:
        connection.validate()
        self.items[connection.id] = connection
        self.save()

    def remove(self, connection_id: str) -> None:
        self.items.pop(connection_id, None)
        self.save()

    def by_name(self, name: str) -> Connection | None:
        return next((c for c in self.items.values() if c.name == name), None)

    def unique_name(self, wanted: str) -> str:
        name, number = wanted, 2
        while self.by_name(name):
            name, number = f"{wanted} {number}", number + 1
        return name
