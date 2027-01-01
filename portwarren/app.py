"""Start-up: one instance only, clean shutdown."""
from __future__ import annotations

import shutil
import signal
import sys
import time

from PySide6.QtCore import QLockFile, Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from . import platform_
from .manager import Manager
from .model import Store


def load_store() -> tuple[Store, str]:
    """A damaged file is set aside, never silently overwritten."""
    path = platform_.config_dir() / "connections.json"
    try:
        return Store(path), ""
    except (ValueError, OSError) as error:
        backup = path.with_name(f"connections.bad-{int(time.time())}.json")
        shutil.copy2(path, backup)
        path.unlink()
        return Store(path), f"The saved connections could not be read.\n\n{error}\n\nA copy is at {backup}."


def main() -> int:
    platform_.restore_library_path()
    hidden = "--hidden" in sys.argv
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)  # needed by the web view
    app = QApplication(sys.argv)
    app.setApplicationName("PortWarren")
    app.setDesktopFileName("portwarren")

    try:
        if "--install-shortcut" in sys.argv:
            print(f"Added: {platform_.install_shortcut()}")
            return 0
        if "--remove-shortcut" in sys.argv:
            platform_.remove_shortcut()
            print("Removed from the applications menu.")
            return 0
    except OSError as error:
        print(f"Could not change the shortcut: {error}", file=sys.stderr)
        return 1

    key = f"portwarren-{platform_.instance_key()}"
    lock = QLockFile(str(platform_.config_dir() / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        other = QLocalSocket()
        other.connectToServer(key)
        if other.waitForConnected(1000):
            other.write(b"show")
            other.waitForBytesWritten(1000)
        return 0

    from .ui import theme
    from .ui.main_window import MainWindow
    from .ui.tray import Tray

    app.setStyle("Fusion")
    app.setPalette(theme.palette())
    app.setStyleSheet(theme.STYLE)
    app.setWindowIcon(theme.app_icon())

    store, problem = load_store()
    manager = Manager(store)
    tray_available = QSystemTrayIcon.isSystemTrayAvailable()
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow(manager, tray_available)
    if tray_available:
        window.tray_object = Tray(window, manager)

    QLocalServer.removeServer(key)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    server.newConnection.connect(lambda: (server.nextPendingConnection().deleteLater(), window.show_and_raise()))
    server.listen(key)

    def stop(*_):
        window.quitting = True
        app.quit()

    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, stop)
    ticker = QTimer()  # lets Python run the signal handlers while Qt is idle
    ticker.timeout.connect(lambda: None)
    ticker.start(300)

    def shutdown():
        window.terminal.close_all()
        manager.shutdown()
        server.close()

    app.aboutToQuit.connect(shutdown)
    # Logging out or shutting down must not be stopped by "hide to tray".
    app.commitDataRequest.connect(lambda _session: setattr(window, "quitting", True))
    if not (hidden and tray_available):
        window.show()
    if problem:
        QMessageBox.warning(window, "PortWarren", problem)
    manager.start_saved()
    code = app.exec()
    lock.unlock()
    return code
