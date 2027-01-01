"""Add/edit a port forward, and pick hosts to import."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QDir, Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QSpinBox, QVBoxLayout, QWidget)

from .. import ports
from ..model import DYNAMIC, LOCAL, REMOTE, Forward
from . import theme

EXPLAIN = {
    LOCAL: "A port on this PC that reaches a service on the server side.",
    REMOTE: "A port on the server that reaches a service on this PC or your network.",
    DYNAMIC: "A SOCKS proxy on this PC: programs using it connect through the server.",
}


def field(title: str, widget: QWidget) -> QWidget:
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    caption = theme.label(title, theme.MUTED, bold=True, size=12)
    caption.setBuddy(widget)
    widget.setAccessibleName(title)
    layout.addWidget(caption)
    layout.addWidget(widget)
    box.caption = caption
    return box


def home_relative(path: str) -> str:
    """~/... for files in the home folder, so exported connections work on both systems."""
    try:
        return "~/" + Path(path).relative_to(Path.home()).as_posix()
    except ValueError:
        return QDir.toNativeSeparators(path)


def path_row(edit: QLineEdit, browse) -> QWidget:
    """A text field with a button that opens a file chooser."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(edit, 1)
    layout.addWidget(theme.button("Browse…", on_click=browse))
    row.setFocusProxy(edit)
    return row


def spin(low: int, high: int, value: int, special: str = "") -> QSpinBox:
    widget = QSpinBox()
    widget.setRange(low, high)
    widget.setButtonSymbols(QSpinBox.NoButtons)
    widget.setMinimumWidth(70)
    if special:
        widget.setSpecialValueText(special)
    widget.setValue(value)
    return widget


class ForwardDialog(QDialog):
    def __init__(self, forward: Forward | None, parent=None):
        super().__init__(parent)
        self.original = forward
        self.result_forward: Forward | None = None
        start = forward or Forward()
        self.setWindowTitle("Edit port forward" if forward else "Add port forward")
        self.setMinimumWidth(340)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setSpacing(10)

        layout.addWidget(theme.label(self.windowTitle(), bold=True, size=16))
        kinds = QHBoxLayout()
        self.kinds = QButtonGroup(self)
        for index, (kind, title) in enumerate(((LOCAL, "Local"), (REMOTE, "Remote"), (DYNAMIC, "SOCKS"))):
            choice = theme.button(title, "segment")
            choice.setCheckable(True)
            choice.setChecked(kind == start.kind)
            choice.setProperty("forward_kind", kind)
            self.kinds.addButton(choice, index)
            kinds.addWidget(choice)
        layout.addLayout(kinds)
        self.explain = theme.label("", theme.MUTED, wrap=True)
        layout.addWidget(self.explain)

        self.name = QLineEdit(start.name, placeholderText="e.g. Database")
        layout.addWidget(field("Name", self.name))
        self.listen_host = QLineEdit(start.listen_host)
        self.listen_port = spin(0, 65535, start.listen_port, " ")
        self.listen_row = self._pair("Listen on", self.listen_host, self.listen_port)
        layout.addWidget(self.listen_row)
        self.dest_host = QLineEdit(start.dest_host)
        self.dest_port = spin(0, 65535, start.dest_port, " ")
        self.dest_row = self._pair("Destination host", self.dest_host, self.dest_port)
        layout.addWidget(self.dest_row)

        self.status = theme.label("", wrap=True)
        layout.addWidget(self.status)
        self.preview = theme.label("", wrap=True)
        self.preview.setObjectName("preview")
        self.preview.setFont(theme.mono())
        self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.preview)
        layout.addStretch(1)
        outer.addWidget(theme.scrolled(body), 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(12, 0, 12, 12)
        buttons.addStretch(1)
        buttons.addWidget(theme.button("Cancel", on_click=self.reject))
        self.accept_button = theme.button("Save" if forward else "Add forward", "primary", self._accept)
        self.accept_button.setDefault(True)
        buttons.addWidget(self.accept_button)
        outer.addLayout(buttons)

        self.kinds.buttonClicked.connect(lambda _: self._update())
        for edit in (self.listen_host, self.dest_host):
            edit.textChanged.connect(lambda _: self._update())
        for number in (self.listen_port, self.dest_port):
            number.valueChanged.connect(lambda _: self._update())
        self._update()
        self.resize(440, 520)

    def _pair(self, title: str, host: QLineEdit, port: QSpinBox) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        first = field(title, host)
        layout.addWidget(first, 3)
        layout.addWidget(field("Port", port), 1)
        row.caption = first.caption
        return row

    def _build(self) -> Forward:
        kind = self.kinds.checkedButton().property("forward_kind")
        forward = replace(
            self.original or Forward(), name=self.name.text(), kind=kind,
            listen_host=self.listen_host.text(), listen_port=self.listen_port.value(),
            dest_host=self.dest_host.text(), dest_port=self.dest_port.value(),
        )
        forward.validate()
        return forward

    def _update(self) -> None:
        kind = self.kinds.checkedButton().property("forward_kind")
        self.explain.setText(EXPLAIN[kind])
        self.listen_row.caption.setText("Listen on (server)" if kind == REMOTE else "Listen on")
        self.dest_row.setVisible(kind != DYNAMIC)
        try:
            forward = self._build()
        except ValueError as error:
            self.status.setText(str(error))
            self.status.setStyleSheet(f"color:{theme.MUTED}")
            self.preview.setText("")
            self.accept_button.setEnabled(False)
            return
        self.accept_button.setEnabled(True)
        self.preview.setText(f"ssh {forward.flag} {forward.spec}")
        unchanged = self.original and (self.original.listen_host, self.original.listen_port) == (
            forward.listen_host, forward.listen_port)
        problem = "" if kind == REMOTE or unchanged else ports.port_problem(forward.listen_host, forward.listen_port)
        if kind == REMOTE or unchanged:
            self.status.setText("")
        else:
            self.status.setText(f"{problem} ({forward.listen_port})." if problem else f"Port {forward.listen_port} is free.")
            self.status.setStyleSheet(f"color:{theme.BAD if problem else theme.OK}")

    def _accept(self) -> None:
        try:
            self.result_forward = self._build()
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.accept()


class ImportDialog(QDialog):
    def __init__(self, names: list[str], taken: set[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import from SSH config")
        self.setMinimumWidth(320)
        self.resize(420, 560)
        layout = QVBoxLayout(self)
        note = QLabel("Choose the hosts to copy. Your SSH config file is not changed. "
                      "Jump hosts they need are added too.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.list = QListWidget()
        for name in names:
            item = QListWidgetItem(f"{name}  (already added)" if name in taken else name)
            item.setData(Qt.UserRole, name)
            if name in taken:
                item.setFlags(Qt.NoItemFlags)
            else:
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.list.addItem(item)
        layout.addWidget(self.list, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(theme.button("Select all", "link", self._all))
        buttons.addStretch(1)
        buttons.addWidget(theme.button("Cancel", on_click=self.reject))
        buttons.addWidget(theme.button("Import", "primary", self.accept))
        layout.addLayout(buttons)

    def _all(self) -> None:
        for index in range(self.list.count()):
            item = self.list.item(index)
            if item.flags() & Qt.ItemIsUserCheckable:
                item.setCheckState(Qt.Checked)

    def chosen(self) -> list[str]:
        items = (self.list.item(i) for i in range(self.list.count()))
        return [i.data(Qt.UserRole) for i in items if i.checkState() == Qt.Checked]
