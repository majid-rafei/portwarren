"""The window's own actions, without a visible display."""
from pathlib import Path

import pytest
from PySide6.QtCore import QDir, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from conftest import free_port
from portwarren.manager import Manager
from portwarren.model import ALLOWED_OPTIONS, Forward, Store
from portwarren.ui import ssh_options
from portwarren.ui.main_window import MainWindow
from portwarren.ui.settings import with_program


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, text, *a, **k: warnings.append(text))
    manager = Manager(Store(tmp_path / "store.json"))
    view = MainWindow(manager)
    view.warnings = warnings
    view.show()
    yield view
    view.terminal.close_all()
    manager.shutdown()
    view.quitting = True
    view.close()


def test_new_edit_duplicate_delete(window):
    window.new_connection()
    form = window.settings
    assert not form.dirty
    form.name.setText("Database")
    form.host.setText("db.example.com")
    form.options.set("Compression", "yes")
    assert form.dirty and form.save()
    saved = window.store.items[window.connection_id]
    assert (saved.name, saved.host, saved.options) == ("Database", "db.example.com", [["Compression", "yes"]])

    form.host.setText("bad host")
    assert not form.save() and window.warnings
    form.show_for(window.connection_id)

    window.duplicate()
    assert sorted(c.name for c in window.store.items.values()) == ["Database", "Database copy"]
    window.delete()
    assert [c.name for c in window.store.items.values()] == ["Database"]


@pytest.mark.parametrize("width", [360, 700, 1000, 1920])
def test_fits_narrow_and_wide(window, app, width):
    window.new_connection()
    window.manager.save(*[window.store.items[window.connection_id]])
    window.resize(width, 700)
    for index in range(window.tabs.count()):
        window.tabs.setCurrentIndex(index)
        app.processEvents()
        assert window.width() == width, f"{window.tabs.tabText(index)} forces a wider window"
    narrow = width < 820
    assert window.back.isVisible() == narrow
    assert window.sidebar.isVisible() != narrow
    if narrow:
        window.show_list()
        assert window.sidebar.isVisible() and not window.stack.isVisible()


def test_toggle_and_connection_test(window, server, wait):
    forward = Forward(listen_port=free_port(), dest_port=1, enabled=False)
    connection = server.connection(forwards=[forward])
    window.manager.save(connection)
    window.select(connection.id)
    window.forwards.rows[0].toggle.click()
    assert window.store.items[connection.id].forwards[0].enabled

    window.settings.run_test()
    wait(lambda: window.settings.test is None)
    box = window.settings.findChild(QMessageBox)
    assert "logged in successfully" in box.text()
    box.close()


def test_browse_buttons_fill_the_path_fields(window, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    for name in ("id_test", "id_test.pub"):
        (home / ".ssh" / name).write_text("x")
    monkeypatch.setattr(Path, "home", lambda: home)
    window.new_connection()
    form = window.settings

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([str(home / ".ssh" / "id_test.pub")], ""))
    form.browse_keys()
    assert form.keys.text() == "~/.ssh/id_test" and form.dirty

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([], ""))  # cancelled
    form.browse_keys()
    assert form.keys.text() == "~/.ssh/id_test"


def test_choosing_a_program_keeps_the_arguments():
    native = QDir.toNativeSeparators("/usr/bin/ncat")  # backslashes on Windows
    assert with_program("", "/usr/bin/ncat") == f"{native} %h %p"
    assert with_program("ncat --proxy x:1 %h %p", "/usr/bin/ncat") == f"{native} --proxy x:1 %h %p"
    assert with_program('"/old dir/p" -W %h', "/new dir/p").endswith(" -W %h")


def test_ssh_option_fields(window, tmp_path, monkeypatch):
    window.new_connection()
    fields = window.settings.options

    # as the import stores them: lower case, true/false, and a value we don't list
    imported = [["stricthostkeychecking", "false"], ["compression", "yes"], ["addkeystoagent", "3600"]]
    fields.load(imported)
    assert fields.text("StrictHostKeyChecking") == "no" and fields.text("AddKeysToAgent") == "3600"
    assert fields.body.isHidden() and fields.header.text() == "▸  Advanced  (3 set)"  # folded, but says so
    fields.header.click()
    assert not fields.body.isHidden() and fields.header.text().startswith("▾")
    assert fields.pairs() == imported  # untouched means unchanged

    fields.set("Compression", "")
    fields.set("ConnectTimeout", "30")
    assert fields.pairs() == [["stricthostkeychecking", "false"], ["addkeystoagent", "3600"], ["ConnectTimeout", "30"]]
    fields.set("ConnectTimeout", "soon")
    with pytest.raises(ValueError):
        fields.pairs()

    fields.load([])
    assert fields.header.text().endswith("Advanced") and fields.pairs() == []
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(tmp_path / "my hosts"), ""))
    fields.browse(next(o for o in ssh_options.OPTIONS if o.name == "UserKnownHostsFile"))
    assert fields.pairs() == [["UserKnownHostsFile", '"~/my hosts"']]


def test_every_allowed_option_has_a_field():
    names = {o.name.lower() for o in ssh_options.OPTIONS}
    assert names == ALLOWED_OPTIONS


def test_menus_and_about(window):
    bar = window.title_bar
    menus = {a.text(): [i.text() for i in a.menu().actions() if i.text()] for a in bar.menu_bar.actions()}
    assert list(menus) == ["File", "Help"]
    assert {"New connection", "Export connections (JSON)…", "Start at login", "Quit"} <= set(menus["File"])
    assert menus["Help"] == ["About PortWarren"]
    assert bar.logo.isVisible() and not bar.logo.pixmap().isNull()
    box = window.about_box()
    assert "Copyright © 2027 Majid Rafei" in box.informativeText()
    box.close()


def test_title_bar_replaces_the_system_one(window, app):
    bar = window.title_bar
    assert window.windowFlags() & Qt.FramelessWindowHint and window.menuWidget() is bar
    window.resize(360, 600)
    app.processEvents()
    assert bar.close_button.geometry().right() < window.width()  # nothing pushed off a narrow window
    assert bar.menu_bar.width() >= bar.menu_bar.sizeHint().width()
    assert all(grip.isVisible() for grip in window.grips.grips)

    bar.maximise_button.click()
    app.processEvents()
    assert window.isMaximized() and bar.maximise_button.accessibleName() == "Restore"
    assert not any(grip.isVisible() for grip in window.grips.grips)
    bar.maximise_button.click()
    app.processEvents()
    assert not window.isMaximized()

    window.quitting = True
    bar.close_button.click()
    assert not window.isVisible()
