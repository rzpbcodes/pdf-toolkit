"""PDF Toolkit – local desktop app to merge, edit, split, compress and protect PDFs."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QDir, QLockFile, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QActionGroup, QColor, QDesktopServices, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QMessageBox, QProgressBar, QPushButton, QTabWidget,
)

import system
import ui_common as U
from tab_compress import CompressTab
from tab_editor import EditorTab
from tab_merge import MergeTab
from tab_security import SecurityTab
from tab_split import SplitTab
from tab_tools import ToolsTab
from version import APP_NAME, GITHUB_REPO, __version__


def make_icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    for dx, color in ((40, "#9fb3c8"), (0, "#d64045")):
        p.setBrush(QColor(color))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(30 + dx, 20 + (40 - dx), 160, 200, 18, 18)
    p.setPen(QColor("white"))
    p.setFont(QFont("Segoe UI", 52, QFont.Bold))
    p.drawText(30, 60, 160, 200, Qt.AlignCenter, "PDF")
    p.end()
    return QIcon(pm)


THEMES = {"System": Qt.ColorScheme.Unknown, "Light": Qt.ColorScheme.Light, "Dark": Qt.ColorScheme.Dark}


def dark_palette() -> QPalette:
    pal = QPalette()
    c = {
        QPalette.Window: "#2b2b2b", QPalette.WindowText: "#e6e6e6", QPalette.Base: "#1f1f1f",
        QPalette.AlternateBase: "#282828", QPalette.ToolTipBase: "#333333",
        QPalette.ToolTipText: "#eeeeee", QPalette.Text: "#e6e6e6", QPalette.Button: "#383838",
        QPalette.ButtonText: "#e6e6e6", QPalette.BrightText: "#ff6b6b", QPalette.Highlight: "#3d6fb6",
        QPalette.HighlightedText: "#ffffff", QPalette.Link: "#6ab0ff", QPalette.PlaceholderText: "#8a8a8a",
        QPalette.Light: "#4a4a4a", QPalette.Midlight: "#3e3e3e", QPalette.Mid: "#303030",
        QPalette.Dark: "#1a1a1a", QPalette.Shadow: "#000000",
    }
    for role, col in c.items():
        pal.setColor(role, QColor(col))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        pal.setColor(QPalette.Disabled, role, QColor("#7a7a7a"))
    return pal


def apply_theme(name: str) -> None:
    app = QApplication.instance()
    hints = QApplication.styleHints()
    hints.setColorScheme(THEMES.get(name, Qt.ColorScheme.Unknown))  # also sets the title bar colour
    dark = (name == "Dark" or (name not in THEMES or name == "System")
            and hints.colorScheme() == Qt.ColorScheme.Dark)
    app.setPalette(dark_palette() if dark else app.style().standardPalette())
    app.setStyleSheet(app.styleSheet())  # re-polish widgets with the new palette


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_icon())
        self.resize(1040, 680)
        self.setAcceptDrops(True)
        self.pool = QThreadPool.globalInstance()
        self._tasks: set = set()

        self.tabs = QTabWidget()
        self.merge_tab = MergeTab(self)
        self.editor_tab = EditorTab(self)
        for w, name in ((self.merge_tab, "Merge"), (self.editor_tab, "Edit Pages"),
                        (SplitTab(self), "Split / Extract / Delete"), (CompressTab(self), "Compress"),
                        (ToolsTab(self), "Tools"), (SecurityTab(self), "Password")):
            self.tabs.addTab(w, name)
        self.setCentralWidget(self.tabs)
        self.tabs.setCurrentIndex(int(U.settings.value("last_tab", 0)))
        self.tabs.currentChanged.connect(lambda i: U.settings.setValue("last_tab", i))

        self.busy = QProgressBar(maximumWidth=160, maximum=0)
        self.busy.hide()
        self.update_btn = QPushButton()
        self.update_btn.setFlat(True)
        self.update_btn.setStyleSheet("color:#d64045; font-weight:bold;")
        self.update_btn.hide()
        self.update_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._update_url)))
        self.statusBar().addPermanentWidget(self.update_btn)
        self.statusBar().addPermanentWidget(self.busy)
        self.statusBar().showMessage("Ready – everything runs locally on this computer.")

        self.build_menus()
        geo = U.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

        if U.settings.value("check_updates", "true") == "true":
            QTimer.singleShot(2500, lambda: self.check_updates(manual=False))
        if system.explorer_menu_installed():
            system.refresh_explorer_menu_if_moved()

    # ---- menus ----
    def build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        a = m.addAction("Add files to Merge…", self.merge_tab.browse, "Ctrl+O")
        m.addAction("Open in Page Editor…", self.open_in_editor, "Ctrl+E")
        self.recent_menu = m.addMenu("Recent files")
        self.recent_menu.aboutToShow.connect(self.fill_recent)
        m.addSeparator()
        m.addAction("Exit", self.close, "Ctrl+Q")

        v = mb.addMenu("&View")
        tm = v.addMenu("Theme")
        group = QActionGroup(self)
        current = U.settings.value("theme", "System")
        for name in THEMES:
            act = tm.addAction(name, lambda n=name: self.set_theme(n))
            act.setCheckable(True)
            act.setChecked(name == current)
            group.addAction(act)

        s = mb.addMenu("&Settings")
        self.menu_act = s.addAction("Add “Merge with PDF Toolkit” to Explorer right-click menu")
        self.menu_act.setCheckable(True)
        self.menu_act.setChecked(system.explorer_menu_installed())
        self.menu_act.toggled.connect(self.toggle_explorer_menu)
        up = s.addAction("Check for updates on startup")
        up.setCheckable(True)
        up.setChecked(U.settings.value("check_updates", "true") == "true")
        up.toggled.connect(lambda on: U.settings.setValue("check_updates", "true" if on else "false"))

        h = mb.addMenu("&Help")
        h.addAction("Check for updates…", lambda: self.check_updates(manual=True))
        h.addAction("Project page on GitHub",
                    lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{GITHUB_REPO}")))
        h.addSeparator()
        h.addAction(f"About {APP_NAME}", self.about)

    def fill_recent(self):
        self.recent_menu.clear()
        files = U.recent_files()
        if not files:
            self.recent_menu.addAction("(none)").setEnabled(False)
            return
        for i, p in enumerate(files, 1):
            self.recent_menu.addAction(f"&{i % 10}  {Path(p).name}", lambda p=p: self.open_recent(p)
                                       ).setToolTip(p)
        self.recent_menu.addSeparator()
        self.recent_menu.addAction("Clear list", U.clear_recent)

    def open_recent(self, path: str):
        tab = self.tabs.currentWidget()
        (tab if hasattr(tab, "accept_file") else self.merge_tab).accept_file(path)

    def open_in_editor(self):
        self.tabs.setCurrentWidget(self.editor_tab)
        self.editor_tab.open_dialog()

    def set_theme(self, name: str):
        U.settings.setValue("theme", name)
        apply_theme(name)

    def toggle_explorer_menu(self, on: bool):
        try:
            if on:
                system.install_explorer_menu()
                msg = ("Added. Select files in Explorer, right-click → “Show more options” → "
                       "“Merge with PDF Toolkit”.\n\nTip: right-click → Send to → PDF Toolkit "
                       "opens many files in one go.")
                if not getattr(sys, "frozen", False):
                    msg += "\n\n(Running from source: the menu starts the Python script.)"
                QMessageBox.information(self, APP_NAME, msg)
            else:
                system.uninstall_explorer_menu()
                self.statusBar().showMessage("Removed from the Explorer menu.", 4000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"Could not change the Explorer menu: {e}")

    def about(self):
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<h3>{APP_NAME} {__version__}</h3>"
                          "<p>Merge, edit, split, compress and protect PDFs.<br>"
                          "Everything runs locally – no files are uploaded.</p>"
                          f"<p><a href='https://github.com/{GITHUB_REPO}'>github.com/{GITHUB_REPO}</a></p>"
                          "<p>License: GNU AGPL-3.0 · Built with PySide6 and PyMuPDF.</p>")

    # ---- updates ----
    def check_updates(self, manual: bool):
        if not manual:
            import time
            last = float(U.settings.value("last_update_check", 0) or 0)
            if time.time() - last < 24 * 3600:
                return
            U.settings.setValue("last_update_check", time.time())
        task = U.Task(system.fetch_latest_release)
        self._tasks.add(task)

        def ok(result):
            self._tasks.discard(task)
            tag, url = result
            if system.is_newer(tag):
                self._update_url = url
                self.update_btn.setText(f"⬆ Update available: {tag}")
                self.update_btn.show()
                if manual:
                    if QMessageBox.question(self, APP_NAME, f"Version {tag} is available "
                                            f"(you have {__version__}).\n\nOpen the download page?"
                                            ) == QMessageBox.Yes:
                        QDesktopServices.openUrl(QUrl(url))
            elif manual:
                QMessageBox.information(self, APP_NAME, f"You have the latest version ({__version__}).")

        def fail(msg):
            self._tasks.discard(task)
            if manual:
                QMessageBox.warning(self, APP_NAME, f"Could not check for updates:\n{msg}")

        task.signals.done.connect(ok)
        task.signals.failed.connect(fail)
        self.pool.start(task)

    # ---- external files (command line, Explorer menu, Send to, window drop) ----
    def receive_files(self, files: list[str]):
        files = [f for f in files if os.path.exists(f)]
        if not files:
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self)
        self.tabs.setCurrentWidget(self.merge_tab)
        self.merge_tab.add_paths(files)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        # Drops on empty window areas go to the current tab (if it takes files) or Merge.
        paths = [u.toLocalFile() for u in e.mimeData().urls()]
        tab = self.tabs.currentWidget()
        if tab is self.merge_tab or not hasattr(tab, "accept_file"):
            self.merge_tab.add_paths(paths)
        elif paths:
            tab.accept_file(paths[0])

    # ---- tasks ----
    def run(self, fn, *args, on_done, **kwargs):
        task = U.Task(fn, *args, **kwargs)
        self._tasks.add(task)
        self.tabs.setEnabled(False)
        self.busy.show()
        QApplication.setOverrideCursor(Qt.WaitCursor)

        def cleanup():
            self._tasks.discard(task)
            self.tabs.setEnabled(True)
            self.busy.hide()
            QApplication.restoreOverrideCursor()

        def ok(result):
            cleanup()
            self.statusBar().showMessage("Done.", 5000)
            on_done(result)

        def fail(msg):
            cleanup()
            self.statusBar().showMessage("Failed.", 5000)
            QMessageBox.critical(self, APP_NAME, msg)

        task.signals.done.connect(ok)
        task.signals.failed.connect(fail)
        task.signals.progress.connect(self.statusBar().showMessage)
        self.pool.start(task)

    def finished_file(self, path: str, message: str):
        U.add_recent(path)
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Information)
        box.setText(f"{message}\n\nSaved to:\n{path}")
        open_btn = box.addButton("Open file", QMessageBox.AcceptRole)
        folder_btn = box.addButton("Show in folder", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            U.open_path(path)
        elif box.clickedButton() is folder_btn:
            U.show_in_folder(path)

    def finished_folder(self, folder: str, message: str):
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Information)
        box.setText(f"{message}\n\nFolder:\n{folder}")
        open_btn = box.addButton("Open folder", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            U.open_path(folder)

    def closeEvent(self, e):
        if not self.editor_tab.confirm_discard():
            e.ignore()
            return
        self.editor_tab.grid.stop_loader()
        self.merge_tab.preview.stop_loader()
        U.settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(e)


STYLE = """
QWidget { font-size: 10pt; }
QPushButton { padding: 5px 12px; }
QPushButton#primary { background: #d64045; color: white; border: none; border-radius: 4px;
                      padding: 8px 22px; font-weight: bold; }
QPushButton#primary:hover { background: #b8353a; }
QPushButton#primary:disabled { background: #e8a5a7; }
QGroupBox { font-weight: bold; margin-top: 12px; }
QGroupBox QWidget { font-weight: normal; }
"""


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    apply_theme(U.settings.value("theme", "System"))
    # Follow Windows when it switches between light and dark (only in "System" mode).
    QApplication.styleHints().colorSchemeChanged.connect(
        lambda *_: U.settings.value("theme", "System") == "System" and apply_theme("System"))
    app.setWindowIcon(make_icon())

    files = [a for a in sys.argv[1:] if os.path.exists(a)]
    lock = QLockFile(QDir.temp().filePath(f"{system.SERVER_NAME}.lock"))
    primary = lock.tryLock(0)
    if not primary and files and system.send_to_running_instance(files):
        return 0  # handed the files to the window that is already open

    win = MainWindow()
    if primary:
        server = system.InstanceServer(win)
        server.filesReceived.connect(win.receive_files)
    win.show()
    if files:
        QTimer.singleShot(0, lambda: win.receive_files(files))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
