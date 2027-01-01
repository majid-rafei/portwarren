"""The "Advanced" section: one field per extra ssh option.

A field left blank or on "Default" is not set.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QVBoxLayout, QWidget

from . import theme
from .dialogs import field, home_relative, path_row


@dataclass
class Option:
    name: str
    help: str
    choices: tuple[str, ...] = ()
    kind: str = "text"  # text, number, file (one path), files (several, split by ;)
    hint: str = "Default"


YES_NO = ("yes", "no")

OPTIONS = (
    Option("StrictHostKeyChecking", "What to do with an unknown or changed server key. "
           "“no” also accepts changed keys, which is unsafe.", ("accept-new", "ask", "yes", "no")),
    Option("Compression", "Compress traffic. Helps on slow links.", YES_NO),
    Option("ConnectTimeout", "Seconds to wait for the server to answer.", kind="number", hint="15"),
    Option("IdentitiesOnly", "Offer only the key files listed here, not every key in ssh-agent.", YES_NO),
    Option("ForwardAgent", "Let the server use your ssh-agent keys while you are connected. "
           "Only for servers you trust.", YES_NO),
    Option("UserKnownHostsFile", "Where accepted server keys are kept.", kind="file", hint="~/.ssh/known_hosts"),
    Option("AddKeysToAgent", "Add a key to ssh-agent after using it.", ("yes", "no", "ask", "confirm")),
    Option("AddressFamily", "inet is IPv4 only, inet6 is IPv6 only.", ("any", "inet", "inet6")),
    Option("BindAddress", "Local address to connect from."),
    Option("CertificateFile", "SSH certificate that goes with a key.", kind="files"),
    Option("CheckHostIP", "Also check the server's address against known_hosts.", YES_NO),
    Option("ConnectionAttempts", "Tries before ssh gives up.", kind="number", hint="1"),
    Option("GlobalKnownHostsFile", "System-wide list of server keys.", kind="file"),
    Option("HostKeyAlias", "Name to use for this server in known_hosts."),
    Option("TCPKeepAlive", "Use TCP keep-alive packets too.", YES_NO),
    Option("IPQoS", "Network priority, for example “lowdelay throughput”."),
    Option("Ciphers", "Encryption algorithms, separated by commas."),
    Option("MACs", "Integrity algorithms, separated by commas."),
    Option("KexAlgorithms", "Key exchange algorithms, separated by commas."),
    Option("HostKeyAlgorithms", "Server key types to accept."),
    Option("PubkeyAcceptedAlgorithms", "Key types to log in with. Old servers may need +ssh-rsa."),
)

# `ssh -G`, used by the import, writes some yes/no values as true/false.
SPOKEN = {"true": "yes", "false": "no"}


class Choice(QComboBox):
    """A combo box that the mouse wheel cannot change while you scroll past."""

    def __init__(self, choices: tuple[str, ...]):
        super().__init__()
        self.fixed = len(choices) + 1
        self.addItem("Default", "")
        for choice in choices:
            self.addItem(choice, choice)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(60)

    def wheelEvent(self, event) -> None:
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def set_value(self, value: str) -> None:
        while self.count() > self.fixed:
            self.removeItem(self.fixed)
        value = SPOKEN.get(value.lower(), value)
        index = self.findData(value)
        if index < 0:  # keep a value we don't list, rather than lose it
            self.addItem(value, value)
            index = self.count() - 1
        self.setCurrentIndex(index)


class SshOptions(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.inputs: dict[str, QWidget] = {}
        self._pairs: list[list[str]] = []      # as loaded
        self._shown: dict[str, str] = {}       # name -> text shown after loading
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.header = theme.button("", "link", lambda: self.set_open(self.body.isHidden()))
        layout.addWidget(self.header, 0, Qt.AlignLeft)
        self.body = self._grid(OPTIONS)
        layout.addWidget(self.body)
        self.changed.connect(self._title)
        self.set_open(False)

    def _grid(self, options) -> theme.Columns:
        grid = theme.Columns(250)
        for option in options:
            grid.add(field(option.name, self._input(option)))
        return grid

    def _input(self, option: Option) -> QWidget:
        if option.choices:
            widget = Choice(option.choices)
            widget.currentIndexChanged.connect(lambda _: self.changed.emit())
            self.inputs[option.name] = widget
            holder = widget
        else:
            widget = QLineEdit(placeholderText=option.hint)
            widget.setFont(theme.mono())
            widget.setMinimumWidth(60)
            widget.textChanged.connect(lambda _: self.changed.emit())
            self.inputs[option.name] = widget
            holder = widget
            if option.kind.startswith("file"):
                holder = path_row(widget, lambda o=option: self.browse(o))
        widget.setToolTip(option.help)
        widget.setAccessibleName(option.name)
        return holder

    def set_open(self, opened: bool) -> None:
        self.body.setVisible(opened)
        self._title()

    def _title(self) -> None:
        """Say how many options are set, so a folded section hides nothing."""
        count = sum(bool(self.text(name)) for name in self.inputs) if len(self.inputs) == len(OPTIONS) else 0
        arrow = "▸" if self.body.isHidden() else "▾"
        self.header.setText(f"{arrow}  Advanced" + (f"  ({count} set)" if count else ""))
        self.header.setAccessibleName("Advanced SSH options")

    def text(self, name: str) -> str:
        widget = self.inputs[name]
        return widget.currentData() if isinstance(widget, Choice) else widget.text().strip()

    def set(self, name: str, value: str) -> None:
        widget = self.inputs[name]
        if isinstance(widget, Choice):
            widget.set_value(value)
        else:
            widget.setText(value)
            widget.setCursorPosition(0)

    def load(self, pairs: list[list[str]]) -> None:
        self._pairs = [list(p) for p in pairs]
        for option in OPTIONS:
            values = [v for k, v in self._pairs if k.lower() == option.name.lower()]
            self.set(option.name, "; ".join(values))
            self._shown[option.name] = self.text(option.name)
        self._title()

    def pairs(self) -> list[list[str]]:
        """[name, value] pairs. Untouched fields keep exactly what was loaded,
        so saving something else does not reconnect over a spelling change."""
        result: list[list[str]] = []
        done: set[str] = set()
        options = {o.name.lower(): o for o in OPTIONS}

        def emit(option: Option) -> None:
            done.add(option.name)
            value = self.text(option.name)
            if value == self._shown.get(option.name, ""):
                result.extend(p for p in self._pairs if p[0].lower() == option.name.lower())
                return
            if option.kind == "number" and value and not (value.isdigit() and int(value) > 0):
                raise ValueError(f"{option.name} must be a whole number above 0")
            parts = value.split(";") if option.kind == "files" else [value]
            result.extend([option.name, part.strip()] for part in parts if part.strip())

        for key, _ in self._pairs:  # keep the loaded order
            option = options.get(key.lower())
            if option and option.name not in done:
                emit(option)
        for option in options.values():
            if option.name not in done:
                emit(option)
        return result

    def browse(self, option: Option) -> None:
        folder = Path.home() / ".ssh"
        path, _ = QFileDialog.getOpenFileName(
            self.window(), f"Choose {option.name}", str(folder if folder.is_dir() else Path.home()))
        if not path:
            return
        path = home_relative(path)
        if " " in path:
            path = f'"{path}"'
        current = self.text(option.name)
        self.set(option.name, f"{current}; {path}" if option.kind == "files" and current else path)
