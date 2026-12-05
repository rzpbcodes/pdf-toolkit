"""Windows integration: Explorer menu, single-instance forwarding, update check."""
from __future__ import annotations

import getpass
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from version import APP_NAME, GITHUB_REPO, __version__

# --------------------------------------------------------------------------- #
# Explorer right-click menu ("Show more options" on Windows 11) + Send To
# --------------------------------------------------------------------------- #
VERB = "PDFToolkit"
MENU_TEXT = "Merge with PDF Toolkit"
MENU_EXTS = [".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"]
SENDTO = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "SendTo" / f"{APP_NAME}.lnk"


def _launch_parts() -> tuple[str, str]:
    """(executable, extra args before the file list)."""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(pyw if pyw.exists() else sys.executable), f'"{Path(__file__).with_name("app.py")}"'


def _verb_command() -> str:
    exe, pre = _launch_parts()
    return f'"{exe}" {pre} "%1"' if pre else f'"{exe}" "%1"'


def _key(ext: str) -> str:
    return rf"Software\Classes\SystemFileAssociations\{ext}\shell\{VERB}"


def explorer_menu_installed() -> bool:
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, _key(".pdf")))
        return True
    except OSError:
        return False


def install_explorer_menu() -> None:
    import winreg
    exe, pre = _launch_parts()
    for ext in MENU_EXTS:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _key(ext)) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, MENU_TEXT)
            winreg.SetValueEx(k, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
            if getattr(sys, "frozen", False):
                winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, f'"{exe}",0')
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _key(ext) + r"\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, _verb_command())
    # "Send to" passes all selected files in ONE launch - the most reliable way to merge many.
    q = lambda s: s.replace("'", "''")  # noqa: E731  (PowerShell single-quote escaping)
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(str(SENDTO))}');"
          f"$s.TargetPath='{q(exe)}';$s.Arguments='{q(pre)}';"
          f"$s.IconLocation='{q(exe)},0';$s.Description='Merge with {APP_NAME}';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30,
                   check=False)


def uninstall_explorer_menu() -> None:
    import winreg
    for ext in MENU_EXTS:
        for sub in (r"\command", ""):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _key(ext) + sub)
            except OSError:
                pass
    try:
        SENDTO.unlink()
    except OSError:
        pass


def refresh_explorer_menu_if_moved() -> None:
    """If the app was moved since the menu was installed, point the menu at the new location."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _key(".pdf") + r"\command") as k:
            current, _ = winreg.QueryValueEx(k, "")
    except OSError:
        return
    if current != _verb_command():
        try:
            install_explorer_menu()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# Single instance: later launches hand their files to the running window
# --------------------------------------------------------------------------- #
SERVER_NAME = f"PDFToolkit-{getpass.getuser()}"


def send_to_running_instance(files: list[str], wait_s: float = 10.0) -> bool:
    payload = json.dumps([os.path.abspath(f) for f in files]).encode()
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        sock = QLocalSocket()
        sock.connectToServer(SERVER_NAME)
        if sock.waitForConnected(300):
            sock.write(payload)
            sock.flush()
            sock.waitForBytesWritten(2000)
            sock.disconnectFromServer()
            return True
        time.sleep(0.2)
    return False


class InstanceServer(QObject):
    filesReceived = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        QLocalServer.removeServer(SERVER_NAME)
        self.server.listen(SERVER_NAME)
        self.server.newConnection.connect(self._on_connection)

    def _on_connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            buf = bytearray()
            sock.readyRead.connect(lambda s=sock, b=buf: b.extend(bytes(s.readAll())))

            def finished(s=sock, b=buf):
                b.extend(bytes(s.readAll()))
                try:
                    files = json.loads(bytes(b).decode() or "[]")
                except ValueError:
                    files = []
                s.deleteLater()
                self.filesReceived.emit(files)
            sock.disconnected.connect(finished)


# --------------------------------------------------------------------------- #
# Update check (GitHub Releases)
# --------------------------------------------------------------------------- #
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"


def parse_version(v: str) -> tuple[int, ...]:
    parts = []
    for p in v.strip().lstrip("vV").split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts)


def fetch_latest_release(progress=None) -> tuple[str, str]:
    """Returns (tag, url) of the latest GitHub release."""
    req = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"{APP_NAME}-update-check"})
    with urllib.request.urlopen(req, timeout=8) as r:
        data = json.load(r)
    return data["tag_name"], data.get("html_url") or RELEASES_URL


def is_newer(tag: str) -> bool:
    return parse_version(tag) > parse_version(__version__)
