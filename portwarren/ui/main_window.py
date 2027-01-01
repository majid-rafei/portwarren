"""The window: sidebar on the left, the chosen connection on the right.

Below NARROW pixels the two become separate screens with a back button.
"""
from __future__ import annotations

from html import escape
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QBoxLayout, QDialog, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox,
                               QPlainTextEdit, QStackedWidget, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)

from .. import passwords
from .. import __version__, model, platform_, sshconf
from ..model import Connection
from . import theme
from .dialogs import ImportDialog
from .forwards import ForwardsTab
from .settings import Settings
from .sidebar import Sidebar
from .terminal import TerminalTab
from .titlebar import ResizeGrips, TitleBar

NARROW = 820
DESCRIPTION = ("Keeps your SSH connections and port forwards organised in one place, reconnects them "
               "when they drop, and gives you a shell on each server. Runs on Linux and Windows.")
COPYRIGHT = "Copyright © 2027 Majid Rafei"


def duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "less than a minute"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


class LogTab(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self.connection_id, self.shown = manager, "", None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setObjectName("log")
        self.text.setFont(theme.mono(13))
        self.text.setAccessibleName("Connection log")
        self.text.setPlaceholderText("Nothing yet. Messages appear when you connect.")
        layout.addWidget(self.text, 1)
        bar = QWidget()
        flow = theme.FlowLayout(bar)
        self.retry = theme.button("Retry now", "primary", lambda: self._session() and self._session().retry_now())
        self.stop = theme.button("Stop retrying", on_click=lambda: manager.disconnect_one(self.connection_id))
        flow.addWidget(self.retry)
        flow.addWidget(self.stop)
        flow.addWidget(theme.button("Copy log", on_click=lambda: QGuiApplication.clipboard().setText(self.text.toPlainText())))
        layout.addWidget(bar)

    def _session(self):
        return self.manager.sessions.get(self.connection_id)

    def show_for(self, connection_id: str) -> None:
        self.connection_id, self.shown = connection_id, None
        self.refresh()

    def refresh(self) -> None:
        session = self._session()
        lines = list(session.lines) if session else []
        if lines != self.shown:
            self.shown = lines
            self.text.clear()
            for when, message, level in lines:
                colour = {"warn": "#f0c05a", "error": "#ff8a80"}.get(level, "#e6e9ef")
                self.text.appendHtml(f'<span style="color:#8b95a7; white-space:pre">{when}  </span>'
                                     f'<span style="color:{colour}; white-space:pre-wrap">{escape(message)}</span>')
            bar = self.text.verticalScrollBar()
            bar.setValue(bar.maximum())
        waiting = bool(session and session.state in ("waiting", "failed") and session.wanted)
        self.retry.setEnabled(waiting)
        self.stop.setEnabled(waiting)


class MainWindow(QMainWindow):
    def __init__(self, manager, tray_available: bool = False):
        super().__init__()
        self.manager, self.store = manager, manager.store
        self.tray_available, self.quitting, self.told_about_tray = tray_available, False, False
        self.connection_id, self.narrow, self.showing_list = "", False, True
        self.setWindowTitle("PortWarren")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinMaxButtonsHint)
        self.setMinimumSize(360, 480)
        self.resize(1100, 760)

        central = QWidget()
        central.setObjectName("page")
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = Sidebar(manager)
        root.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        welcome = theme.label("Choose a connection, or add one.", theme.MUTED, wrap=True)
        welcome.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(welcome)
        self.detail = self._detail()
        self.stack.addWidget(self.detail)

        self.sidebar.picked.connect(self.select)
        self.sidebar.new_button.clicked.connect(lambda _=False: self.new_connection())
        self.sidebar.import_button.clicked.connect(lambda _=False: self.import_from_ssh())
        self.title_bar = TitleBar(self)
        self.setMenuWidget(self.title_bar)
        self._build_menus()
        self.grips = ResizeGrips(self)

        # Many changes can arrive together; redraw once.
        self._redraw = QTimer(self, singleShot=True, interval=30, timeout=self.refresh)
        manager.changed.connect(self._redraw.start)
        manager.logged.connect(lambda _: self._redraw.start())
        self._seconds = QTimer(self, interval=1000, timeout=self.refresh)
        self._seconds.start()
        self.refresh()
        self._layout_for(self.width())

    def _build_menus(self) -> None:
        # No keyboard shortcuts on purpose: keys like Ctrl+N, Ctrl+Q and Alt+F
        # must reach the shell in the Terminal tab.
        menu_bar = self.title_bar.menu_bar  # never self.menuBar(): it would replace the title bar
        file_menu = menu_bar.addMenu("File")
        file_menu.addAction("New connection", self.new_connection)
        file_menu.addSeparator()
        file_menu.addAction("Import from SSH config…", lambda: self.import_from_ssh())
        file_menu.addAction("Import from another SSH config file…", self.import_other_config)
        file_menu.addAction("Import connections (JSON)…", self.import_json)
        file_menu.addAction("Export connections (JSON)…", self.export_json)
        file_menu.addSeparator()
        for text, checked, slot in (
            ("Start at login", platform_.autostart_enabled(), self._set_autostart),
            ("Show in applications menu", platform_.shortcut_installed(), self._set_shortcut),
        ):
            action = file_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(checked)
            action.toggled.connect(slot)
        file_menu.addSeparator()
        file_menu.addAction("Quit", self.quit)
        help_menu = menu_bar.addMenu("Help")
        help_menu.addAction("About PortWarren", lambda: self.about_box().open())
        self.title_bar.fit_menus()

    def about_box(self) -> QMessageBox:
        box = QMessageBox(self)
        box.setWindowTitle("About PortWarren")
        box.setIconPixmap(theme.app_icon().pixmap(64, 64))
        box.setTextFormat(Qt.PlainText)
        box.setText(f"PortWarren {__version__}")
        box.setInformativeText(f"{DESCRIPTION}\n\n{COPYRIGHT}\n\nBuilt with Qt for Python and xterm.js.")
        box.setAttribute(Qt.WA_DeleteOnClose)
        return box

    def _detail(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        self.back = theme.button("‹ Connections", "link", self.show_list)
        layout.addWidget(self.back, 0, Qt.AlignLeft)

        self.title = theme.ElidedLabel()
        self.title.setStyleSheet("font-size:22px; font-weight:700;")
        self.title.setMinimumHeight(30)
        self.subtitle = theme.label("", theme.MUTED)
        self.subtitle.setFont(theme.mono(13))
        self.subtitle.setStyleSheet(f"color:{theme.MUTED}; font-family:'{theme.mono().family()}';")
        self.via = theme.ElidedLabel()
        self.via.setStyleSheet(f"color:{theme.MUTED};")
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(self.title)
        where = QHBoxLayout()
        where.setSpacing(0)
        where.addWidget(self.subtitle)
        where.addWidget(self.via, 1)
        names.addLayout(where)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(theme.button("Duplicate", on_click=self.duplicate))
        actions.addWidget(theme.button("Delete", "danger", self.delete))
        self.connect_button = theme.button("Connect", "primary", self._connect_clicked)
        actions.addWidget(self.connect_button)
        actions.addStretch(1)
        # Name on the left, buttons on the right; stacked when the window is narrow.
        self.header = QBoxLayout(QBoxLayout.LeftToRight)
        self.header.setSpacing(8)
        self.header.addLayout(names, 1)
        self.header.addLayout(actions)
        layout.addLayout(self.header)

        status = QHBoxLayout()
        self.dot = theme.Dot()
        self.status = theme.label("", bold=True, wrap=True)
        status.addWidget(self.dot)
        status.addWidget(self.status, 1)
        layout.addLayout(status)

        self.tabs = QTabWidget(usesScrollButtons=True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setElideMode(Qt.ElideNone)
        self.tabs.tabBar().setDrawBase(False)
        self.forwards = ForwardsTab(self.manager)
        self.forwards.show_connection.connect(self.select)
        self.settings = Settings(self.manager)
        self.terminal = TerminalTab(self.manager)
        self.log = LogTab(self.manager)
        for widget, name in ((self.settings.connection_page, "Connection"), (self.forwards, "Port forwards"),
                             (self.settings.reconnect_page, "Reconnection"), (self.terminal, "Terminal"), (self.log, "Log")):
            self.tabs.addTab(widget, name)
        layout.addWidget(self.tabs, 1)
        return page

    # ---------- responsive

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_for(event.size().width())
        if hasattr(self, "grips"):
            self.grips.update()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, "grips"):
            self.title_bar.state_changed()
            self.grips.update()

    def _layout_for(self, width: int) -> None:
        self.narrow = width < NARROW
        if self.narrow:
            self.sidebar.setMinimumWidth(0)
            self.sidebar.setMaximumWidth(16777215)
            listing = self.showing_list or not self.connection_id
            self.sidebar.setVisible(listing)
            self.stack.setVisible(not listing)
        else:
            self.sidebar.setFixedWidth(230 if width < 1100 else 260 if width < 1400 else 320)
            self.sidebar.show()
            self.stack.show()
        self.back.setVisible(self.narrow)
        self.header.setDirection(QBoxLayout.TopToBottom if self.narrow else QBoxLayout.LeftToRight)

    def show_list(self) -> None:
        self.showing_list = True
        self._layout_for(self.width())

    # ---------- selection

    def _leave_form(self) -> bool:
        """Deal with unsaved edits. False means stay where you are."""
        if not (self.settings.dirty and self.connection_id in self.store.items):
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes", f"Save your changes to {self.store.items[self.connection_id].name}?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.settings.save()
        if answer == QMessageBox.Discard:
            self.settings.show_for(self.connection_id)
            return True
        return False

    def select(self, connection_id: str) -> None:
        if connection_id != self.connection_id:
            if not self._leave_form():
                self.sidebar.current = self.connection_id
                self.sidebar.refresh()
                return
            self.connection_id = connection_id
            self.sidebar.current = connection_id
            for tab in (self.forwards, self.settings, self.terminal, self.log):
                tab.show_for(connection_id)
        self.showing_list = False
        self.stack.setCurrentWidget(self.detail)
        self.refresh()
        self._layout_for(self.width())

    def refresh(self) -> None:
        self.sidebar.refresh()
        connection = self.store.items.get(self.connection_id)
        if not connection:
            self.connection_id = self.sidebar.current = ""
            self.stack.setCurrentIndex(0)
            self._layout_for(self.width())
            return
        session = self.manager.sessions.get(connection.id)
        state = session.state if session else "off"
        self.title.setText(connection.name)
        where = f"{connection.user + '@' if connection.user else ''}{connection.host}:{connection.port}"
        jump = self.store.items.get(connection.jump)
        self.subtitle.setText(where)
        self.via.setText(f"  ·  through {jump.name if jump else connection.jump}" if connection.jump else "")
        active = bool(session and session.wanted)
        self.connect_button.setText("Disconnect" if active else "Connect")
        kind = "danger" if active else "primary"
        if self.connect_button.property("kind") != kind:
            self.connect_button.setProperty("kind", kind)
            self.connect_button.style().unpolish(self.connect_button)
            self.connect_button.style().polish(self.connect_button)

        if state == "up":
            text = f"Connected for {duration(time.time() - session.up_since)}"
            if session.drops:
                text += f" · {session.drops} reconnect{'s' * (session.drops != 1)}"
        elif state == "waiting":
            number, seconds = session.retry_info()
            text = f"Reconnecting · try {number} in {seconds} s · {session.last_error() or 'connection lost'}"
        elif state == "connecting":
            text = "Connecting…"
        elif state == "failed":
            text = f"Failed: {session.last_error() or 'see the Log tab'}"
        else:
            text = "Not connected"
        self.dot.set_state(state)
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{theme.STATE_COLOUR[state]}; font-weight:600;")
        self.forwards.refresh()
        self.log.refresh()

    def _connect_clicked(self) -> None:
        session = self.manager.sessions.get(self.connection_id)
        if session and session.wanted:
            session.stop()
            return
        if self._leave_form():
            self.manager.connect_one(self.connection_id)

    # ---------- actions

    def new_connection(self) -> None:
        if not self._leave_form():
            return
        connection = Connection(name=self.store.unique_name("New connection"), host="server.example.com")
        self.manager.save(connection)
        self.select(connection.id)
        self.tabs.setCurrentWidget(self.settings.connection_page)
        self.settings.host.selectAll()
        self.settings.host.setFocus()

    def duplicate(self) -> None:
        if not self._leave_form():
            return
        data = self.store.items[self.connection_id].to_dict()
        data.update(id=model.new_id(), name=self.store.unique_name(data["name"] + " copy"), connect_on_start=False)
        for forward in data["forwards"]:
            forward["id"] = model.new_id()
        copy = Connection.from_dict(data)
        if copy.use_password and (password := passwords.get(self.connection_id)):
            try:
                passwords.save(copy.id, password)
            except OSError as error:
                QMessageBox.warning(self, "Duplicate", str(error))
        self.manager.save(copy)
        self.select(copy.id)

    def delete(self) -> None:
        connection = self.store.items[self.connection_id]
        question = f"Delete “{connection.name}” and its {len(connection.forwards)} port forwards?"
        if QMessageBox.question(self, "Delete connection", question) != QMessageBox.Yes:
            return
        try:
            self.manager.delete(connection.id)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Cannot delete", str(error))
            return
        self.terminal.forget(connection.id)
        self.settings.dirty = False
        self.showing_list = True
        self.refresh()

    def import_from_ssh(self, path: Path | None = None) -> None:
        config = path or Path.home() / ".ssh" / "config"
        try:
            names = sshconf.list_aliases(config)
        except OSError as error:
            QMessageBox.warning(self, "Import", str(error))
            return
        if not names:
            QMessageBox.information(self, "Import", f"No hosts found in {config}.")
            return
        dialog = ImportDialog(names, {c.name for c in self.store.items.values()}, self)
        if dialog.exec() != QDialog.Accepted or not dialog.chosen():
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            created, problems = sshconf.import_hosts(dialog.chosen(), config, self.store.items)
            self.manager.save(*created)
        except (ValueError, OSError) as error:
            created, problems = [], [str(error)]
        finally:
            QGuiApplication.restoreOverrideCursor()
        text = f"Added {len(created)} connection{'s' * (len(created) != 1)}."
        if problems:
            text += "\n\n" + "\n".join(problems[:15])
        QMessageBox.information(self, "Import", text)
        self.refresh()

    def import_other_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose an SSH config file", str(Path.home() / ".ssh"))
        if path:
            self.import_from_ssh(Path(path))

    def export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export connections", str(Path.home() / "portwarren.json"),
                                              "JSON (*.json)")
        if not path:
            return
        try:
            model.write_file(Path(path), list(self.store.items.values()))
        except OSError as error:
            QMessageBox.warning(self, "Export", str(error))

    def import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import connections", str(Path.home()), "JSON (*.json)")
        if not path:
            return
        try:
            found = model.read_file(Path(path))
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Import", str(error))
            return
        commands = [f"{c.name}: {c.proxy_command}" for c in found if c.proxy_command]
        if commands:
            text = ("These connections run a command on this computer when they connect. "
                    "Import only if you trust the file:\n\n" + "\n".join(commands[:10]))
            if QMessageBox.warning(self, "Import", text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        replaced = [c for c in found if c.id in self.store.items]
        if replaced and QMessageBox.question(
                self, "Import", f"{len(replaced)} connections already exist. Replace them?") != QMessageBox.Yes:
            found = [c for c in found if c.id not in self.store.items]
        for item in found:
            clash = self.store.by_name(item.name)
            if clash and clash.id != item.id:
                item = replace(item, name=self.store.unique_name(item.name))
            self.manager.save(item)
        if self.connection_id:
            self.settings.show_for(self.connection_id)
            self.forwards.show_for(self.connection_id)
        self.refresh()

    def _set_autostart(self, enabled: bool) -> None:
        try:
            platform_.set_autostart(enabled)
        except OSError as error:
            QMessageBox.warning(self, "Start at login", str(error))

    def _set_shortcut(self, enabled: bool) -> None:
        try:
            platform_.install_shortcut() if enabled else platform_.remove_shortcut()
        except OSError as error:
            QMessageBox.warning(self, "Applications menu", str(error))

    # ---------- closing

    def show_and_raise(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit(self) -> None:
        if not self._leave_form():
            return
        if self.manager.active_count() or any(self.terminal.shells.values()):
            if QMessageBox.question(self, "Quit", "Quit and close all connections?") != QMessageBox.Yes:
                return
        self.quitting = True
        QGuiApplication.instance().quit()

    def closeEvent(self, event) -> None:
        if self.quitting:
            event.accept()
            return
        if self.tray_available:
            event.ignore()
            self.hide()
            if not self.told_about_tray and self.manager.active_count() and hasattr(self, "tray"):
                self.told_about_tray = True
                self.tray.showMessage("PortWarren is still running", "Connections stay open. Use the tray icon to quit.",
                                      QSystemTrayIcon.Information, 4000)
            return
        event.ignore()
        self.quit()
