"""Local port checks."""
from __future__ import annotations

import socket

from . import platform_
from .model import Connection, Forward

ANY = {"0.0.0.0", "::", "*"}


def port_problem(host: str, port: int) -> str:
    """Empty if we can listen on host:port, otherwise why not."""
    name = "" if host == "*" else host
    try:
        infos = socket.getaddrinfo(name or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE if not name else 0)
        family, kind, proto, _, address = infos[0]
        with socket.socket(family, kind, proto) as probe:
            if not platform_.WINDOWS:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(address)
            probe.listen(1)
    except PermissionError:
        return "Needs admin rights" if port < 1024 else "Not allowed"
    except OSError:
        return "Port in use"
    return ""


def overlaps(a: Forward, b: Forward) -> bool:
    if not (a.listens_here and b.listens_here) or a.listen_port != b.listen_port:
        return False
    hosts = {a.listen_host.replace("localhost", "127.0.0.1"), b.listen_host.replace("localhost", "127.0.0.1")}
    return len(hosts) == 1 or bool(hosts & ANY)


def configured_conflicts(connection: Connection, connections: dict[str, Connection]) -> list[tuple[Forward, Connection]]:
    """Forwards of `connection` whose local port another enabled forward also wants."""
    found = []
    for mine in connection.forwards:
        if not mine.enabled:
            continue
        for other in [connection, *(c for c in connections.values() if c.id != connection.id)]:
            if any(f.id != mine.id and f.enabled and overlaps(mine, f) for f in other.forwards):
                found.append((mine, other))
                break
    return found


def next_free_port(forward: Forward, connections: dict[str, Connection]) -> int:
    used = {f.listen_port for c in connections.values() for f in c.forwards if f.listens_here}
    for port in range(forward.listen_port + 1, 65536):
        if port not in used and not port_problem(forward.listen_host, port):
            return port
    return forward.listen_port


def free_port() -> int:
    """A local port nothing uses right now."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
