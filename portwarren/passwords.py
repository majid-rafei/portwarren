"""Saved passwords live in the system keyring, never in our files.

ssh asks for a password by running the program named in SSH_ASKPASS. That is
PortWarren itself, which looks the password up and prints it.
"""
from __future__ import annotations

import getpass
import json
import os
import re
import sys
from pathlib import Path

from . import platform_
from .model import Connection

SERVICE = "PortWarren"
ASK = "PORTWARREN_ASKPASS"          # whose passwords ssh may be given
TYPED = "PORTWARREN_ASKPASS_TYPED"  # "Test connection" with a password not yet saved

# Only a password question is answered: never a key passphrase, a one-time
# code or "accept this host key?".
_QUESTIONS = (
    re.compile(r"(?P<user>.+)@(?P<host>[^@]+)'s password: ?"),
    re.compile(r"\((?P<user>.+)@(?P<host>[^@()]+)\) (?:.*\s)?password[^:]*: ?", re.IGNORECASE),
)


def _keyring():
    import keyring  # slow to import, and rarely needed

    return keyring


def get(connection_id: str) -> str | None:
    try:
        return _keyring().get_password(SERVICE, connection_id)
    except Exception as error:  # every keyring backend raises its own types
        print(f"PortWarren could not read the keyring: {error}", file=sys.stderr)
        return None


def save(connection_id: str, password: str) -> None:
    try:
        _keyring().set_password(SERVICE, connection_id, password)
    except Exception as error:
        raise OSError(f"The password could not be saved in the system keyring: {error}") from error


def delete(connection_id: str) -> None:
    try:
        _keyring().delete_password(SERVICE, connection_id)
    except Exception:
        pass  # nothing saved, or no keyring


def _login(connection: Connection) -> tuple[str, str]:
    """The user and host ssh names when it asks for this connection's password."""
    alias = next((v for k, v in connection.options if k.lower() == "hostkeyalias"), "")
    return connection.user or getpass.getuser(), alias or connection.host


def environment(connection: Connection, connections: dict[str, Connection], typed: str = "") -> dict[str, str]:
    """What an ssh process needs so that it can log in to `connection` and its
    jump hosts with saved passwords. Empty if none of them uses one."""
    chain, current = [], connection
    while current is not None and current not in chain:
        chain.append(current)
        current = connections.get(current.jump) if current.jump else None
    entries = [[*_login(c), c.id] for c in chain if c.use_password]
    if not entries:
        return {}
    name = "portwarren.exe" if platform_.WINDOWS else "portwarren"
    program = sys.executable if getattr(sys, "frozen", False) else str(Path(sys.executable).with_name(name))
    values = {"SSH_ASKPASS": program, "SSH_ASKPASS_REQUIRE": "force",
              "DISPLAY": os.environ.get("DISPLAY") or ":0", ASK: json.dumps(entries)}
    if typed:
        values[TYPED] = json.dumps([connection.id, typed])
    return values


def prompt(connection: Connection):
    """For the built-in terminal: (a test for ssh's question, how to get the answer), or None.
    Jump hosts are left to you: a server's login banner could imitate their prompt."""
    if not connection.use_password:
        return None
    user, host = _login(connection)
    return lambda line: asks_for(line, user, host), lambda: get(connection.id)


def asks_for(question: str, user: str, host: str) -> bool:
    """Whether `question` is ssh asking for this login's password."""
    match = next((m for p in _QUESTIONS if (m := p.fullmatch(question))), None)
    return bool(match) and match["user"] == user and match["host"].lower() == host.lower()


def answer(question: str) -> str | None:
    for user, host, connection_id in json.loads(os.environ.get(ASK, "[]")):
        if asks_for(question, user, host):
            typed_for, typed = json.loads(os.environ.get(TYPED, '["", ""]'))
            return typed if typed_for == connection_id else get(connection_id)
    return None


def _print(text: str) -> None:
    if sys.stdout is not None:
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.flush()
        return
    # A Windows program without a console has no sys.stdout, but ssh's pipe is there.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    data = text.encode("utf-8")
    kernel.WriteFile(kernel.GetStdHandle(-11), data, len(data), ctypes.byref(wintypes.DWORD()), None)


def askpass(question: str) -> int:
    password = answer(question)
    if password is None:
        return 1
    _print(password + "\n")
    return 0
