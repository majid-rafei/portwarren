"""Everything that differs between Linux and Windows lives here."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WINDOWS = sys.platform == "win32"

# ControlMaster lets one ssh process add and remove forwards while running.
# Windows' OpenSSH does not have it, so each forward gets its own process there.
CAN_MULTIPLEX = not WINDOWS


def restore_library_path() -> None:
    """A packaged Linux build adds its own libraries to LD_LIBRARY_PATH. Take
    them out again, so that ssh and terminal programs use the system's."""
    if WINDOWS or not getattr(sys, "frozen", False):
        return
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is None:
        os.environ.pop("LD_LIBRARY_PATH", None)
    else:
        os.environ["LD_LIBRARY_PATH"] = original


def make_private_dir(path: Path, parents: bool = False) -> None:
    """Create a folder only this user can read. Windows' profile folders already
    are, and asking for mode 0o700 there makes Python set permissions that
    Windows' ssh rejects for config files."""
    path.mkdir(parents=parents, exist_ok=True, mode=0o777 if WINDOWS else 0o700)


def config_dir() -> Path:
    override = os.environ.get("PORTWARREN_CONFIG_DIR")
    if override:
        path = Path(override)
    elif WINDOWS:
        path = Path(os.environ.get("APPDATA", Path.home())) / "portwarren"
    else:
        path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "portwarren"
    make_private_dir(path, parents=True)
    return path


def instance_key() -> str:
    """Differs per user and config folder, so separate setups don't collide."""
    text = f"{Path.home()}|{config_dir().resolve()}"
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def runtime_dir() -> Path:
    """Short path for control sockets (Unix limits them to about 100 bytes)."""
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    path = Path(base) / f"portwarren-{instance_key()}"
    make_private_dir(path)
    if not WINDOWS:
        if path.stat().st_uid != os.getuid():
            raise RuntimeError(f"{path} belongs to another user")
        path.chmod(0o700)
    return path


def ssh_path() -> str:
    if WINDOWS:
        # Prefer Windows' own OpenSSH: Git's copy can't see the Windows ssh-agent.
        builtin = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
        if builtin.exists():
            return str(builtin)
    return shutil.which("ssh") or "ssh"


def _launch_args(*extra: str) -> list[str]:
    """The command that starts this copy of the app, without needing uv or PATH."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra]
    exe = Path(sys.executable)
    if WINDOWS and (exe.with_name("pythonw.exe")).exists():
        exe = exe.with_name("pythonw.exe")
    return [str(exe), "-m", "portwarren", *extra]


def _desktop_entry(arguments: list[str], extra: str = "") -> str:
    quoted = " ".join(
        '"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"' for a in arguments)
    return f"[Desktop Entry]\nType=Application\nName=PortWarren\nExec={quoted}\nTerminal=false\n{extra}"


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _desktop_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / "portwarren.desktop"


def autostart_enabled() -> bool:
    if WINDOWS:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
                winreg.QueryValueEx(key, "PortWarren")
            return True
        except OSError:
            return False
    return _desktop_file().exists()


def set_autostart(enabled: bool) -> None:
    if WINDOWS:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, "PortWarren", 0, winreg.REG_SZ, subprocess.list2cmdline(_launch_args("--hidden")))
            elif autostart_enabled():
                winreg.DeleteValue(key, "PortWarren")
        return
    target = _desktop_file()
    if not enabled:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_desktop_entry(_launch_args("--hidden")), encoding="utf-8")


# ---------- the entry in the applications menu / Start menu

ICON = Path(__file__).resolve().parent / "assets" / "portwarren.svg"


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def _menu_entry() -> Path:
    if WINDOWS:
        return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "PortWarren.lnk"
    return _data_home() / "applications" / "portwarren.desktop"


def shortcut_installed() -> bool:
    return _menu_entry().exists()


def remove_shortcut() -> None:
    _menu_entry().unlink(missing_ok=True)


def install_shortcut() -> Path:
    """Add PortWarren to the applications menu (Linux) or Start menu (Windows)."""
    target = _menu_entry()
    target.parent.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        _write_windows_shortcut(target)
    else:
        icon = _data_home() / "icons" / "hicolor" / "scalable" / "apps" / "portwarren.svg"
        icon.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ICON, icon)
        extra = (f"Icon={icon}\nComment=SSH connections, port forwards and shells\n"
                 "Categories=Network;RemoteAccess;\nKeywords=ssh;tunnel;port;forward;\nStartupWMClass=portwarren\n")
        target.write_text(_desktop_entry(_launch_args(), extra), encoding="utf-8")
    return target


def _write_windows_shortcut(target: Path) -> None:
    from PySide6.QtGui import QImage

    icon = config_dir() / "portwarren.ico"  # Windows shortcuts can't use SVG
    QImage(str(ICON)).scaled(256, 256).save(str(icon), "ICO")
    program, *arguments = _launch_args()
    # Values go through the environment, so nothing in a path is read as script.
    values = {"PW_LINK": str(target), "PW_PROGRAM": program, "PW_ARGS": subprocess.list2cmdline(arguments),
              "PW_ICON": str(icon)}
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PW_LINK); "
              "$s.TargetPath = $env:PW_PROGRAM; $s.Arguments = $env:PW_ARGS; "
              "$s.IconLocation = $env:PW_ICON; $s.Save()")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            env={**os.environ, **values}, capture_output=True, text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise OSError(result.stderr.strip() or "PowerShell could not create the shortcut")


def open_system_terminal(argv: list[str]) -> bool:
    """Run argv in the desktop's terminal program. False if none was found."""
    if WINDOWS:
        if shutil.which("wt"):
            subprocess.Popen(["wt", *argv])
        else:
            subprocess.Popen(argv, creationflags=subprocess.CREATE_NEW_CONSOLE)
        return True
    for name, prefix in (
        ("x-terminal-emulator", ["-e"]),
        ("ptyxis", ["--new-window", "--"]),
        ("gnome-terminal", ["--"]),
        ("konsole", ["-e"]),
        ("xterm", ["-e"]),
    ):
        exe = shutil.which(name)
        if exe:
            subprocess.Popen([exe, *prefix, *argv], start_new_session=True)
            return True
    return False
