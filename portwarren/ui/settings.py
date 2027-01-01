"""The Connection and Reconnection tabs: one form, saved together."""
from __future__ import annotations

import re
import shlex
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QDir, QProcess, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from .. import passwords, platform_, sshconf
from ..link import hint, process_environment
from ..model import Connection, Reconnect
from . import theme
from .dialogs import field, home_relative, path_row, spin
from .ssh_options import SshOptions


def option(title: str, detail: str) -> tuple[QWidget, theme.Toggle]:
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    toggle = theme.Toggle(title)
    layout.addWidget(toggle, 0, Qt.AlignTop)
    words = QVBoxLayout()
    words.setSpacing(0)
    words.addWidget(theme.label(title, bold=True, wrap=True))
    words.addWidget(theme.label(detail, theme.MUTED, size=12, wrap=True))
    layout.addLayout(words, 1)
    return box, toggle


class Fields(list):
    """Collects the fields the helpers build, to be arranged in rows afterwards."""

    def add(self, widget: QWidget, full: bool = False) -> QWidget:
        self.append(widget)
        return widget


def row(*widgets: QWidget) -> QHBoxLayout:
    """Fields side by side, sharing the width equally unless one has a fixed width."""
    line = QHBoxLayout()
    line.setSpacing(12)
    for widget in widgets:
        widget.setMinimumWidth(widget.minimumWidth() or 1)
        line.addWidget(widget, 1, Qt.AlignTop)
    return line


def with_program(command: str, program: str) -> str:
    """`command` with its program (the first word) replaced by `program`; arguments stay."""
    program = QDir.toNativeSeparators(program).replace("%", "%%")  # ssh expands %h, %p ...
    if platform_.WINDOWS:
        quoted = f'"{program}"' if " " in program else program
    else:
        quoted = shlex.quote(program)
    rest = re.sub(r"""^\s*("[^"]*"|'[^']*'|\S+)""", "", command)
    return quoted + (rest or " %h %p")


class Settings(QWidget):
    """Owns both form pages and the Save / Revert / Test buttons."""

    dirty_changed = Signal(bool)

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self.connection_id, self.loaded = manager, "", None
        self.dirty, self.test, self.forget_password = False, None, False
        self.connection_page = self._connection_page()
        self.reconnect_page = self._reconnect_page()

    # ---------- layout

    def _page(self, form: theme.Columns, footer_extra: bool) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        frame, inner = theme.card(QVBoxLayout)
        inner.setContentsMargins(16, 16, 16, 16)
        inner.addWidget(form)
        inner.addStretch(1)
        layout.addWidget(theme.scrolled(frame), 1)
        footer = QWidget()
        flow = theme.FlowLayout(footer, right=True)
        if footer_extra:
            flow.addWidget(theme.button("Test connection", on_click=self.run_test))
        revert = theme.button("Cancel", on_click=lambda: self.show_for(self.connection_id))
        save = theme.button("Save", "primary", self.save)
        flow.addWidget(revert)
        flow.addWidget(save)
        page.save_buttons = (revert, save)
        layout.addWidget(footer)
        return page

    def _line(self, form, title, full=False, font=False, tip="") -> QLineEdit:
        edit = QLineEdit()
        edit.setMinimumWidth(60)
        if font:
            edit.setFont(theme.mono())
        if tip:
            edit.setPlaceholderText(tip)
        edit.textChanged.connect(lambda _: self._touched())
        form.add(field(title, edit), full)
        return edit

    def _path_line(self, form, title, browse, tip="", hint_text="") -> QLineEdit:
        """A text field with a button that opens a file chooser."""
        edit = QLineEdit()
        edit.setMinimumWidth(60)
        edit.setFont(theme.mono())
        edit.setPlaceholderText(tip)
        edit.setToolTip(hint_text)
        edit.setAccessibleName(title)
        edit.textChanged.connect(lambda _: self._touched())
        box = field(title, path_row(edit, browse))
        box.caption.setBuddy(edit)
        form.add(box)
        return edit

    def browse_keys(self) -> None:
        current = self.keys.text().split(";")[0].strip()
        folder = Path(current).expanduser().parent if current else Path.home() / ".ssh"
        if not folder.is_dir():
            folder = Path.home()
        paths, _ = QFileDialog.getOpenFileNames(self.window(), "Choose private key file", str(folder))
        if not paths:
            return
        # Picking id_ed25519.pub means the key next to it.
        paths = [p[:-4] if p.endswith(".pub") and Path(p[:-4]).is_file() else p for p in paths]
        self.keys.setText("; ".join(dict.fromkeys(home_relative(p) for p in paths)))

    def browse_program(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self.window(), "Choose the proxy program", str(Path.home()))
        if path:
            self.proxy.setText(with_program(self.proxy.text(), path))

    def _number(self, form, title, low, high, special="") -> "QWidget":
        number = spin(low, high, low, special)
        number.valueChanged.connect(lambda _: self._touched())
        form.add(field(title, number))
        return number

    def _combo(self, form, title, full=False) -> QComboBox:
        combo = QComboBox()
        combo.setEditable(True)
        combo.setMinimumWidth(60)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.editTextChanged.connect(lambda _: self._touched())
        form.add(field(title, combo), full)
        return combo

    def _connection_page(self) -> QWidget:
        form = Fields()
        self.name = self._line(form, "Name")
        self.group = self._combo(form, "Group")
        self.host = self._line(form, "Host", font=True, tip="server.example.com or 203.0.113.10")
        self.port = self._number(form, "Port", 1, 65535)
        self.user = self._line(form, "User", font=True, tip="your local user name")
        self.keys = self._path_line(form, "Private key file", self.browse_keys, "blank: ssh's defaults",
                                    "For example ~/.ssh/id_ed25519. Separate several keys with ;")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setMinimumWidth(60)
        self.password.textChanged.connect(lambda _: self._touched())
        entry = QWidget()
        line = QHBoxLayout(entry)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        line.addWidget(self.password, 1)
        self.forget_button = theme.button("Remove", on_click=self.remove_password, tip="Forget the saved password")
        line.addWidget(self.forget_button)
        box = field("Password (if not using a key)", entry)
        box.caption.setBuddy(self.password)
        self.password.setAccessibleName("Password")
        form.add(box)
        self.jump = self._combo(form, "Jump host (ProxyJump)")
        self.links = self._number(form, "Parallel links", 1, 8)
        self.links.setToolTip("More than 1 spreads the connections to local and SOCKS forwards\n"
                              "over that many ssh connections")
        self.proxy = self._path_line(form, "Proxy command (optional)", self.browse_program,
                                     hint_text="Browse picks the program and keeps the arguments")
        self.options = SshOptions()
        self.options.changed.connect(self._touched)

        boxes = dict(zip(("name", "group", "host", "port", "user", "keys", "password", "jump", "links", "proxy"),
                         form, strict=True))
        boxes["port"].setFixedWidth(100)
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(12)
        rows.addWidget(theme.label("Connection", bold=True, size=16))
        for names in (("name", "group"), ("host", "port"), ("user", "password"), ("keys",), ("jump", "links"), ("proxy",)):
            rows.addLayout(row(*(boxes[n] for n in names)))
        rows.addWidget(self.options)
        rows.addWidget(theme.label(
            "A password is kept in your system's keyring, never in PortWarren's files or exports. "
            "Key passphrases come from ssh-agent. More than one parallel link balances local and SOCKS forwards.",
            theme.MUTED, size=12, wrap=True))
        page = self._page(content, footer_extra=True)
        return page

    def _reconnect_page(self) -> QWidget:
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(12)
        rows.addWidget(theme.label("Reconnection", bold=True, size=16))

        def switch(title: str, detail: str) -> theme.Toggle:
            box, toggle = option(title, detail)
            toggle.toggled.connect(lambda _: self._touched())
            rows.addWidget(box)
            return toggle

        def numbers(*specs) -> list:
            fields = Fields()
            found = [self._number(fields, *spec) for spec in specs]
            rows.addLayout(row(*fields))
            return found

        def note(text: str = ""):
            widget = theme.label(text, theme.MUTED, size=12, wrap=True)
            rows.addWidget(widget)
            return widget

        self.auto = switch("Reconnect automatically", "When the connection drops or ssh exits")
        self.on_wake = switch("Reconnect after sleep or network change", "Retry at once instead of waiting")
        self.on_start = switch("Connect when the app starts", "Restores this connection after login")
        self.notify = switch("Notify me when it drops", "Desktop notification")
        self.first_delay, self.max_delay, self.attempts = numbers(
            ("First retry after (s)", 1, 3600), ("Longest wait (s)", 1, 86400), ("Give up after (retries)", 0, 86400, "never"))
        self.delay_note = note()
        self.interval, self.count = numbers(("Keep-alive every (s)", 1, 3600), ("Missed replies allowed", 1, 100))
        self.alive_note = note()
        self.check_interval, self.check_timeout, self.check_failures = numbers(
            ("Health check every (s)", 0, 3600, "off"), ("Reply time limit (s)", 1, 600), ("Failed checks allowed", 1, 100))
        self.check_note = note()
        self.stop_on_failure = switch("Stop if any forward fails", "Off: the other forwards keep working")
        return self._page(content, footer_extra=False)

    # ---------- data

    def show_for(self, connection_id: str) -> None:
        connection = self.manager.store.items.get(connection_id)
        if not connection:
            return
        self.connection_id = connection_id
        self.loaded = None
        items = self.manager.store.items
        self.name.setText(connection.name)
        self.group.clear()
        self.group.addItems(sorted({c.group for c in items.values() if c.group}))
        self.group.setEditText(connection.group)
        self.host.setText(connection.host)
        self.port.setValue(connection.port)
        self.user.setText(connection.user)
        self.keys.setText("; ".join(connection.identity_files))
        self.links.setValue(connection.links)
        self.password.clear()
        self._password_state(connection.use_password)
        self.jump.clear()
        self.jump.addItem("")
        for other in sorted(items.values(), key=lambda c: c.name.lower()):
            if other.id != connection.id:
                self.jump.addItem(other.name, other.id)
        self.jump.setEditText(items[connection.jump].name if connection.jump in items else connection.jump)
        self.proxy.setText(connection.proxy_command)
        self.options.load(connection.options)
        settings = connection.reconnect
        for toggle, value in ((self.auto, settings.auto), (self.on_wake, settings.on_wake),
                              (self.on_start, connection.connect_on_start), (self.notify, connection.notify),
                              (self.stop_on_failure, settings.stop_on_forward_failure)):
            toggle.setChecked(value)
        self.first_delay.setValue(settings.first_delay)
        self.max_delay.setValue(settings.max_delay)
        self.attempts.setValue(settings.max_attempts)
        self.interval.setValue(settings.keepalive_interval)
        self.count.setValue(settings.keepalive_count)
        self.check_interval.setValue(settings.check_interval)
        self.check_timeout.setValue(settings.check_timeout)
        self.check_failures.setValue(settings.check_failures)
        self.loaded = connection
        self._notes()
        self._set_dirty(False)

    def build(self) -> Connection:
        """The connection as the form shows it. Raises ValueError."""
        items = self.manager.store.items
        base = items[self.connection_id]
        jump = self.jump.currentText().strip()
        match = next((c.id for c in items.values() if c.name == jump and c.id != base.id), "")
        connection = replace(
            base, name=self.name.text(), group=self.group.currentText(), host=self.host.text(),
            port=self.port.value(), user=self.user.text(), identity_files=self.keys.text().split(";"),
            jump=match or jump, proxy_command=self.proxy.text(), options=self.options.pairs(),
            connect_on_start=self.on_start.isChecked(), notify=self.notify.isChecked(),
            reconnect=Reconnect(
                auto=self.auto.isChecked(), on_wake=self.on_wake.isChecked(),
                first_delay=self.first_delay.value(), max_delay=self.max_delay.value(),
                max_attempts=self.attempts.value(), keepalive_interval=self.interval.value(),
                keepalive_count=self.count.value(), stop_on_forward_failure=self.stop_on_failure.isChecked(),
                check_interval=self.check_interval.value(), check_timeout=self.check_timeout.value(),
                check_failures=self.check_failures.value()),
            links=self.links.value(),
            use_password=bool(self.password.text()) or (base.use_password and not self.forget_password),
        )
        connection.validate()
        if any(c.id != connection.id and c.name == connection.name for c in items.values()):
            raise ValueError(f"Another connection is already called {connection.name}")
        sshconf.render(connection, {**items, connection.id: connection}, batch=True)  # catches jump loops
        return connection

    def _password_state(self, saved: bool) -> None:
        self.forget_password = False
        self.password.setPlaceholderText("saved; type to replace it" if saved else "")
        self.forget_button.setVisible(saved)

    def remove_password(self) -> None:
        self.password.clear()
        self._password_state(False)
        self.forget_password = True
        self._touched()

    def _notes(self) -> None:
        settings = Reconnect(first_delay=self.first_delay.value(), max_delay=self.max_delay.value())
        waits = ", ".join(str(settings.delay(n)) for n in range(1, 8))
        self.delay_note.setText(f"The wait doubles after each failure: {waits} … seconds.")
        self.alive_note.setText(f"A dead link is noticed after about {self.interval.value() * self.count.value()} seconds.")
        every = self.check_interval.value()
        self.check_note.setText(
            f"A link that stops answering is restarted after {self.check_failures.value()} failed checks." if every
            else "Stalled links are only noticed by the keep-alive above.")

    def _touched(self) -> None:
        if self.loaded:
            self._notes()
            self._set_dirty(True)

    def _set_dirty(self, dirty: bool) -> None:
        self.dirty = dirty
        for page in (self.connection_page, self.reconnect_page):
            for widget in page.save_buttons:
                widget.setEnabled(dirty)
        self.dirty_changed.emit(dirty)

    def save(self) -> bool:
        try:
            connection, typed = self.build(), self.password.text()
            had_password = self.manager.store.items[connection.id].use_password
            if typed:
                passwords.save(connection.id, typed)
            self.manager.save(connection)
            if had_password and not connection.use_password:
                passwords.delete(connection.id)
            if typed:
                self.manager.password_changed(connection.id)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Could not save", str(error))
            return False
        self.show_for(self.connection_id)
        return True

    # ---------- test

    def run_test(self) -> None:
        if self.test:
            return
        try:
            connection = self.build()
            items = {**self.manager.store.items, connection.id: connection}
            config = sshconf.write(connection, items, batch=True, suffix=".test")
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Test connection", str(error))
            return
        box = QMessageBox(QMessageBox.Information, "Test connection", f"Connecting to {connection.host}…",
                          QMessageBox.Cancel, self)
        process = QProcess(self)
        self.test = process
        limit = QTimer(process, singleShot=True, interval=45000, timeout=process.kill)
        environment = passwords.environment(connection, items, self.password.text())
        if environment:
            process.setProcessEnvironment(process_environment(environment))

        def done(code=-1, _status=None):
            if self.test is not process:
                return
            self.test = None
            limit.stop()
            output = bytes(process.readAllStandardError()).decode("utf-8", "replace").strip()
            lines = [l for l in output.splitlines() if not l.startswith(("Authenticated to", "Transferred", "Bytes per"))]
            if code == 0:
                text = "It works: logged in successfully."
            else:
                detail = "\n".join(lines[-4:]) or "No answer."
                text = f"It did not work.\n\n{detail}\n\n{hint(output)}".strip()
            box.setText(text)
            box.setStandardButtons(QMessageBox.Ok)
            process.deleteLater()
            config.unlink(missing_ok=True)

        process.finished.connect(done)
        process.errorOccurred.connect(lambda e: e == QProcess.FailedToStart and done())
        box.finished.connect(lambda _: self.test is process and process.kill())
        process.setStandardInputFile(QProcess.nullDevice())
        process.start(platform_.ssh_path(), ["-F", str(config), sshconf.alias(connection), "exit"])
        limit.start()
        box.open()
