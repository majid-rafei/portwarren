"""The Port forwards tab."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QFrame, QGridLayout, QHBoxLayout, QMessageBox, QVBoxLayout, QWidget

from .. import ports
from ..model import DYNAMIC, LOCAL, REMOTE, Connection
from . import theme
from .dialogs import ForwardDialog

KIND = {LOCAL: "Local", REMOTE: "Remote", DYNAMIC: "SOCKS"}
WIDE = 670
# (stretch, minimum width) of the wide columns: toggle, type, name, listen, destination, status, buttons
COLUMNS = ((0, 44), (0, 68), (3, 0), (0, 92), (4, 0), (0, 124), (0, 124))


def columns(grid: QGridLayout, wide: bool) -> None:
    for index, (stretch, width) in enumerate(COLUMNS):
        grid.setColumnStretch(index, stretch if wide else (1 if index == 2 else 0))
        grid.setColumnMinimumWidth(index, width if wide else 0)


class Row(QFrame):
    """One forward: a single line when wide, three lines when narrow."""

    def __init__(self, forward, on_toggle, on_edit, on_remove):
        super().__init__()
        self.setObjectName("row")
        self.forward_id, self.wide = forward.id, None
        title = forward.name or forward.spec
        self.toggle = theme.Toggle(f"Forward {title} on or off", forward.enabled)
        self.toggle.clicked.connect(on_toggle)
        self.kind = theme.label(KIND[forward.kind])
        self.kind.setObjectName("chip")
        self.kind.setAlignment(Qt.AlignCenter)
        self.kind.setFixedSize(66, 24)
        self.name = theme.ElidedLabel(forward.name)
        self.listen = theme.ElidedLabel()
        self.target = theme.ElidedLabel()
        self.status = theme.ElidedLabel()
        self.listen_text = str(forward.listen_port) if forward.listen_host == "127.0.0.1" else \
            f"{forward.listen_host}:{forward.listen_port}"
        self.target_text = self._target(forward)
        for widget in (self.listen, self.target):
            widget.setFont(theme.mono())
        self.buttons = QWidget()
        buttons = QHBoxLayout(self.buttons)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(2)
        buttons.addStretch(1)
        buttons.addWidget(theme.button("Edit", "link", on_edit, f"Edit {title}"))
        buttons.addWidget(theme.button("Remove", "link", on_remove, f"Remove {title}"))
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(16, 10, 16, 10)
        self.grid.setHorizontalSpacing(10)
        self.arrange(True)

    @staticmethod
    def _target(forward) -> str:
        if forward.kind == DYNAMIC:
            return "any destination"
        if forward.kind == REMOTE and forward.dest_host in ("localhost", "127.0.0.1"):
            return f"my PC :{forward.dest_port}"
        return f"{forward.dest_host}:{forward.dest_port}"

    def arrange(self, wide: bool) -> None:
        if wide == self.wide:
            return
        self.wide = wide
        widgets = (self.toggle, self.kind, self.name, self.listen, self.target, self.status, self.buttons)
        for widget in widgets:
            self.grid.removeWidget(widget)
        columns(self.grid, wide)
        if wide:
            self.listen.setText(self.listen_text)
            self.target.setText(self.target_text)
            self.target.show()
            for index, widget in enumerate(widgets):
                self.grid.addWidget(widget, 0, index)
        else:
            self.listen.setText(f"{self.listen_text} → {self.target_text}")
            self.target.hide()
            self.grid.addWidget(self.toggle, 0, 0)
            self.grid.addWidget(self.name, 0, 1, 1, 2)
            self.grid.addWidget(self.kind, 0, 3)
            self.grid.addWidget(self.listen, 1, 1, 1, 3)
            self.grid.addWidget(self.status, 2, 1, 1, 2)
            self.grid.addWidget(self.buttons, 2, 3)
            self.grid.setColumnStretch(1, 1)

    def set_status(self, state: str, text: str) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{theme.STATE_COLOUR[state]}; font-weight:500; font-size:13px;")


class ForwardsTab(QWidget):
    show_connection = Signal(str)

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self.connection_id, self.rows, self.signature = manager, "", [], None
        self.wide = True
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)

        self.table, self.table_layout = theme.card(QVBoxLayout)
        self.table_layout.setContentsMargins(0, 0, 0, 0)
        self.table_layout.setSpacing(0)
        self.heading = QWidget()
        heading = QGridLayout(self.heading)
        heading.setContentsMargins(16, 10, 16, 10)
        heading.setHorizontalSpacing(10)
        columns(heading, True)
        for index, text in enumerate(("ON", "TYPE", "NAME", "LISTEN PORT", "GOES TO", "STATUS", "")):
            heading.addWidget(theme.label(text, theme.MUTED, bold=True, size=12), 0, index)
        self.table_layout.addWidget(self.heading)
        self.empty = theme.label("No port forwards yet.", theme.MUTED, wrap=True)
        self.empty.setContentsMargins(14, 14, 14, 14)
        self.table_layout.addWidget(self.empty)
        layout.addWidget(self.table)

        self.alert, alert = theme.card(QVBoxLayout)
        self.alert.setObjectName("alert")
        self.alert_text = theme.label("", wrap=True)
        alert.addWidget(self.alert_text)
        actions = QWidget()
        flow = theme.FlowLayout(actions)
        self.alert_move = theme.button("", on_click=self._move_port)
        self.alert_show = theme.button("Show that connection", "link", lambda: self.show_connection.emit(self.other_id))
        flow.addWidget(self.alert_move)
        flow.addWidget(self.alert_show)
        alert.addWidget(actions)
        layout.addWidget(self.alert)

        add = QHBoxLayout()
        add.addWidget(theme.button("+ Add port forward", on_click=lambda: self._edit(None)))
        add.addStretch(1)
        layout.addLayout(add)
        layout.addStretch(1)
        outer.addWidget(theme.scrolled(body))

    @property
    def connection(self) -> Connection | None:
        return self.manager.store.items.get(self.connection_id)

    def show_for(self, connection_id: str) -> None:
        self.connection_id, self.signature = connection_id, None
        self.refresh()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._set_wide(event.size().width() >= WIDE)

    def _set_wide(self, wide: bool) -> None:
        self.wide = wide
        self.heading.setVisible(wide)
        for row in self.rows:
            row.arrange(wide)

    def refresh(self) -> None:
        connection = self.connection
        if not connection:
            return
        signature = [(f.id, f.name, f.kind, f.spec, f.enabled) for f in connection.forwards]
        if signature != self.signature:
            self.signature = signature
            for row in self.rows:
                row.hide()
                row.deleteLater()
            self.rows = []
            for forward in connection.forwards:
                key = forward.id
                row = Row(forward, lambda on, k=key: self._toggle(k, on), lambda k=key: self._edit(k),
                          lambda k=key: self._remove(k))
                self.rows.append(row)
                self.table_layout.addWidget(row)
            self._set_wide(self.wide)
        session = self.manager.sessions.get(connection.id)
        for row, forward in zip(self.rows, connection.forwards):
            state, text = session.forward_status(forward) if session else ("off", "Off")
            row.set_status(state, text)
        self.empty.setVisible(not connection.forwards)
        self._refresh_alert(connection)

    def _refresh_alert(self, connection) -> None:
        clashes = ports.configured_conflicts(connection, self.manager.store.items)
        self.alert.setVisible(bool(clashes))
        if not clashes:
            return
        forward, other = clashes[0]
        self.clash_id, self.other_id = forward.id, other.id
        where = "another forward here" if other.id == connection.id else f"“{other.name}”"
        more = f" ({len(clashes) - 1} more)" if len(clashes) > 1 else ""
        self.alert_text.setText(f"Port {forward.listen_port} is also used by {where}.{more} "
                                "Only one of them can be open at a time.")
        self.free_port = ports.next_free_port(forward, self.manager.store.items)
        self.alert_move.setText(f"Use {self.free_port} here instead")
        self.alert_show.setVisible(other.id != connection.id)

    def _save(self, forwards) -> None:
        try:
            self.manager.save(replace(self.connection, forwards=forwards))
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Could not save", str(error))
        QTimer.singleShot(0, self.refresh)  # not while a row's button is still handling the click

    def _toggle(self, forward_id: str, enabled: bool) -> None:
        self._save([replace(f, enabled=enabled) if f.id == forward_id else f for f in self.connection.forwards])

    def _move_port(self) -> None:
        self._save([replace(f, listen_port=self.free_port) if f.id == self.clash_id else f
                    for f in self.connection.forwards])

    def _edit(self, forward_id: str | None) -> None:
        connection = self.connection
        current = next((f for f in connection.forwards if f.id == forward_id), None)
        dialog = ForwardDialog(current, self)
        if dialog.exec() != QDialog.Accepted:
            return
        edited = dialog.result_forward
        forwards = [edited if f.id == edited.id else f for f in self.connection.forwards]
        if current is None:
            forwards.append(edited)
        self._save(forwards)

    def _remove(self, forward_id: str) -> None:
        forward = next(f for f in self.connection.forwards if f.id == forward_id)
        question = f"Remove the forward “{forward.name or forward.spec}”?"
        if QMessageBox.question(self, "Remove port forward", question) == QMessageBox.Yes:
            self._save([f for f in self.connection.forwards if f.id != forward_id])
