"""Remote shells: a real pseudo-terminal shown with xterm.js."""
from __future__ import annotations

import codecs
import re
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (QBoxLayout, QHBoxLayout, QMessageBox, QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from .. import passwords, platform_, sshconf
from . import theme

PAGE = Path(__file__).resolve().parent.parent / "assets" / "terminal.html"


_ESCAPES = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-_])")


class Pty:
    """The same small interface over ptyprocess (Linux) and pywinpty (Windows)."""

    def __init__(self, argv: list[str], rows: int, cols: int):
        import os

        environment = {**os.environ, "TERM": "xterm-256color"}
        if platform_.WINDOWS:
            from winpty import PtyProcess

            self.process = PtyProcess.spawn(argv, dimensions=(rows, cols), env=environment)
            self.decoder = None
        else:
            from ptyprocess import PtyProcess

            self.process = PtyProcess.spawn(argv, dimensions=(rows, cols), env=environment)
            self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def read(self) -> str:
        """Block for output. Raises EOFError when the program has gone."""
        try:
            data = self.process.read(65536)
        except OSError as error:
            raise EOFError from error
        return self.decoder.decode(data) if self.decoder else data

    def write(self, text: str) -> None:
        try:
            self.process.write(text if platform_.WINDOWS else text.encode("utf-8"))
        except (OSError, EOFError):
            pass

    def resize(self, rows: int, cols: int) -> None:
        try:
            self.process.setwinsize(rows, cols)
        except (OSError, EOFError):
            pass

    def close(self) -> None:
        try:
            self.process.terminate(force=True)
        except (OSError, EOFError):
            pass


class Bridge(QObject):
    """What the JavaScript side can call and listen to."""

    output = Signal(str)
    paste = Signal(str)
    selection_wanted = Signal()
    exited = Signal(object)
    received = Signal(object, str)

    def __init__(self, argv: list[str], parent=None, login=None):
        """`login` is (test for the question, password getter), for a saved password."""
        super().__init__(parent)
        self.argv, self.pty, self.size = argv, None, (24, 80)
        self.login, self._asked, self._seen = login, True, ""
        self.received.connect(self._received)
        self.exited.connect(self._exited)

    def spawn(self) -> None:
        try:
            self.pty = Pty(self.argv, *self.size)
        except Exception as error:  # the libraries raise their own types
            self.output.emit(f"Could not start ssh: {error}\r\n")
            return
        self._asked, self._seen = self.login is None, ""
        threading.Thread(target=self._pump, args=(self.pty,), daemon=True).start()

    def _received(self, pty, text: str) -> None:
        if pty is not self.pty:
            return
        self.output.emit(text)
        if self._asked:
            return
        # Type the password once, when ssh asks for this server's own.
        asked, password = self.login
        self._seen = (self._seen + _ESCAPES.sub("", text))[-400:]
        if asked(self._seen.rstrip(" ").replace("\r", "\n").split("\n")[-1]):
            self._asked = True
            if secret := password():
                pty.write(secret + "\r")

    def _pump(self, pty: Pty) -> None:
        try:
            while True:
                text = pty.read()
                if text:
                    self.received.emit(pty, text)
        except EOFError:
            pass
        except RuntimeError:
            return  # the window closed while we were reading
        try:
            self.exited.emit(pty)
        except RuntimeError:
            pass

    def _exited(self, pty) -> None:
        if pty is self.pty:
            self.pty = None
            pty.close()
            self.output.emit("\r\n\x1b[33m[Session ended. Press Enter to reconnect.]\x1b[0m\r\n")

    def close(self) -> None:
        pty, self.pty = self.pty, None
        if pty:
            pty.close()

    @Slot(int, int)
    def ready(self, rows: int, cols: int) -> None:
        self.size = (rows, cols)
        if not self.pty:
            self.spawn()

    @Slot(str)
    def input(self, text: str) -> None:
        if self.pty:
            self.pty.write(text)
        elif "\r" in text:
            self.spawn()

    @Slot(int, int)
    def resize(self, rows: int, cols: int) -> None:
        self.size = (rows, cols)
        if self.pty:
            self.pty.resize(rows, cols)

    @Slot(str)
    def copy(self, text: str) -> None:
        if text:
            QGuiApplication.clipboard().setText(text)

    @Slot()
    def request_paste(self) -> None:
        self.paste.emit(QGuiApplication.clipboard().text())


class Shell(QWebEngineView):
    def __init__(self, argv: list[str], parent=None, login=None):
        super().__init__(parent)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.page().setBackgroundColor(QColor(theme.TERM_BG))
        self.settings().setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, False)
        self.bridge = Bridge(argv, self, login)
        channel = QWebChannel(self.page())
        channel.registerObject("bridge", self.bridge)
        self.page().setWebChannel(channel)
        self.load(QUrl.fromLocalFile(str(PAGE)))


class TerminalTab(QWidget):
    """Shells are kept per connection while you look at other ones."""

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self.connection_id = manager, ""
        self.shells: dict[str, list[Shell]] = {}
        self.counter: dict[str, int] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(0)
        self.tabs = QTabBar(expanding=False, usesScrollButtons=True)
        self.tabs.setObjectName("shells")
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.currentChanged.connect(self._select)
        shells = QHBoxLayout()
        shells.setSpacing(8)
        shells.addWidget(self.tabs, 0, Qt.AlignBottom)
        shells.addWidget(theme.button("+ New shell", "link", self.new_shell), 0, Qt.AlignVCenter)
        shells.addStretch(1)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.copy_button = theme.button("Copy", on_click=self._copy, tip="Copy selection (Ctrl+Shift+C)")
        self.paste_button = theme.button("Paste", on_click=self._paste, tip="Paste (Ctrl+Shift+V)")
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.paste_button)
        buttons.addWidget(theme.button("Open in system terminal", on_click=self._external))
        buttons.addStretch(1)
        # Shells on the left and actions on the right, on one row if there is room.
        self.bar = QBoxLayout(QBoxLayout.LeftToRight)
        self.bar.setSpacing(8)
        self.bar.addLayout(shells, 1)
        self.bar.addLayout(buttons)
        layout.addLayout(self.bar)
        self.stack = QStackedWidget()
        self.stack.setMinimumHeight(160)
        self.placeholder = theme.label(
            "No shell open. “+ New shell” logs in to this server.", theme.MUTED, wrap=True)
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.placeholder)
        layout.addWidget(self.stack, 1)
        layout.addSpacing(8)
        layout.addWidget(theme.label("Each shell is its own SSH session, so closing one leaves the port forwards running.",
                                     theme.MUTED, size=12, wrap=True))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        narrow = event.size().width() < 640
        self.bar.setDirection(QBoxLayout.BottomToTop if narrow else QBoxLayout.LeftToRight)

    def minimumSizeHint(self) -> QSize:
        return QSize(320, super().minimumSizeHint().height())

    def _command(self) -> list[str] | None:
        connection = self.manager.store.items.get(self.connection_id)
        if not connection:
            return None
        try:
            config = sshconf.write(connection, self.manager.store.items, batch=False)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Terminal", str(error))
            return None
        return [platform_.ssh_path(), "-F", str(config), sshconf.alias(connection)]

    def show_for(self, connection_id: str) -> None:
        self.connection_id = connection_id
        self._rebuild(0)

    def _rebuild(self, index: int) -> None:
        shells = self.shells.get(self.connection_id, [])
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        for shell in shells:
            index_added = self.tabs.addTab(shell.title)
            close = theme.button("×", "close", tip=f"Close {shell.title}",
                                 on_click=lambda _=False, s=shell: self._close(self.shells[self.connection_id].index(s)))
            self.tabs.setTabButton(index_added, QTabBar.RightSide, close)
        self.tabs.blockSignals(False)
        self.tabs.setVisible(bool(shells))
        self.copy_button.setEnabled(bool(shells))
        self.paste_button.setEnabled(bool(shells))
        if shells:
            index = max(0, min(index, len(shells) - 1))
            self.tabs.setCurrentIndex(index)
            self._select(index)
        else:
            self.stack.setCurrentWidget(self.placeholder)

    def new_shell(self) -> None:
        argv = self._command()
        if not argv:
            return
        connection = self.manager.store.items[self.connection_id]
        login = passwords.prompt(connection)
        shell = Shell(argv, login=login)
        number = self.counter[self.connection_id] = self.counter.get(self.connection_id, 0) + 1
        shell.title = f"Shell {number}"
        self.stack.addWidget(shell)
        self.shells.setdefault(self.connection_id, []).append(shell)
        self._rebuild(len(self.shells[self.connection_id]) - 1)

    def _current(self) -> Shell | None:
        shells = self.shells.get(self.connection_id, [])
        index = self.tabs.currentIndex()
        return shells[index] if 0 <= index < len(shells) else None

    def _select(self, _index: int) -> None:
        shell = self._current()
        if shell:
            self.stack.setCurrentWidget(shell)
            shell.setFocus()

    def _discard(self, shell: Shell) -> None:
        shell.bridge.close()
        self.stack.removeWidget(shell)
        shell.deleteLater()

    def _close(self, index: int) -> None:
        self._discard(self.shells[self.connection_id].pop(index))
        self._rebuild(index)

    def forget(self, connection_id: str) -> None:
        for shell in self.shells.pop(connection_id, []):
            self._discard(shell)

    def close_all(self) -> None:
        for connection_id in list(self.shells):
            self.forget(connection_id)

    def _copy(self) -> None:
        shell = self._current()
        if shell:
            shell.bridge.selection_wanted.emit()
            shell.setFocus()

    def _paste(self) -> None:
        shell = self._current()
        if shell:
            shell.bridge.request_paste()
            shell.setFocus()

    def _external(self) -> None:
        argv = self._command()
        if argv and not platform_.open_system_terminal(argv):
            QMessageBox.warning(self, "Terminal", "No terminal program was found on this computer.")
