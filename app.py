"""PDF Toolkit – local desktop app to merge, split, compress and protect PDFs."""
from __future__ import annotations

import os
import subprocess
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSettings, Qt, QThreadPool, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPixmap, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QRadioButton, QSpinBox,
    QStyle, QStyledItemDelegate, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import pdftools as T

APP_NAME = "PDF Toolkit"
PDF_FILTER = "PDF files (*.pdf)"
ALL_FILTER = ("PDFs and images (" + " ".join(f"*{e}" for e in sorted(T.SUPPORTED_EXTS)) + ");;"
              "PDF files (*.pdf);;All files (*)")

settings = QSettings("PDFToolkit", "PDFToolkit")


def last_dir() -> str:
    return settings.value("last_dir", str(Path.home() / "Documents"))


def remember_dir(path: str) -> None:
    if path:
        settings.setValue("last_dir", str(Path(path).parent if Path(path).suffix else Path(path)))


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
    f = QFont("Segoe UI", 52, QFont.Bold)
    p.setFont(f)
    p.drawText(30, 60, 160, 200, Qt.AlignCenter, "PDF")
    p.end()
    return QIcon(pm)


def open_path(path: str) -> None:
    try:
        os.startfile(path)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def show_in_folder(path: str) -> None:
    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def ask_password(parent: QWidget, path: str) -> str | None:
    """Prompt until the right password is given; None if cancelled/not needed."""
    if not T.needs_password(path):
        return None
    prompt = f"'{Path(path).name}' is password-protected.\nEnter password:"
    while True:
        pw, ok = QInputDialog.getText(parent, "Password required", prompt, QLineEdit.Password)
        if not ok:
            raise T.PdfToolError(f"Skipped '{Path(path).name}' (no password).")
        if T.check_password(path, pw):
            return pw
        prompt = f"Wrong password for '{Path(path).name}'. Try again:"


# --------------------------------------------------------------------------- #
# Background worker
# --------------------------------------------------------------------------- #
class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str)


class Task(QRunnable):
    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Signals()

    def run(self):
        try:
            result = self.fn(*self.args, progress=self.signals.progress.emit, **self.kwargs)
            self.signals.done.emit(result)
        except T.PdfToolError as e:
            self.signals.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.signals.failed.emit(f"Unexpected error: {e}")


# --------------------------------------------------------------------------- #
# Reusable widgets
# --------------------------------------------------------------------------- #
class PdfInput(QWidget):
    """Line edit + Browse button that accepts a dropped PDF and handles passwords."""
    changed = Signal()

    def __init__(self, placeholder="Choose or drop a PDF…"):
        super().__init__()
        self.path = ""
        self.password: str | None = None
        self.pages = 0
        self.edit = QLineEdit(placeholderText=placeholder, readOnly=True)
        self.info = QLabel("")
        self.info.setStyleSheet("color: #666;")
        btn = QPushButton("Browse…")
        btn.clicked.connect(self.browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(btn)
        row.addWidget(self.info)
        self.setAcceptDrops(True)
        self.ask_pw = True

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose PDF", last_dir(), PDF_FILTER)
        if path:
            self.set_path(path)

    def set_path(self, path: str):
        try:
            pw = ask_password(self, path) if self.ask_pw else None
            pages = T.page_count(path, pw) if (pw is not None or not T.needs_password(path)) else 0
        except T.PdfToolError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        remember_dir(path)
        self.path, self.password, self.pages = path, pw, pages
        self.edit.setText(path)
        self.info.setText(f"{pages} pages" if pages else "🔒 protected")
        self.changed.emit()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls()]
        pdfs = [u for u in urls if T.file_kind(u) == "pdf"]
        if pdfs:
            self.set_path(pdfs[0])


class RangeDelegate(QStyledItemDelegate):
    """Only the 'Pages to include' column is editable."""

    def createEditor(self, parent, option, index):
        if index.column() != 2:
            return None
        ed = QLineEdit(parent)
        ed.setPlaceholderText("all  (e.g. 1-3, 5, 8-)")
        return ed


class FileList(QTreeWidget):
    filesDropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setColumnCount(3)
        self.setHeaderLabels(["File", "Pages", "Pages to include (double-click to edit)"])
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setItemDelegate(RangeDelegate(self))
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                             | QAbstractItemView.SelectedClicked)
        h = self.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Interactive)
        h.resizeSection(2, 260)
        h.setStretchLastSection(False)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self.filesDropped.emit([u.toLocalFile() for u in e.mimeData().urls()])
            e.acceptProposedAction()
        else:
            super().dropEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.topLevelItemCount() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor("#999"))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       "Drag & drop PDFs or images here\n(or click “Add files…”)")


# --------------------------------------------------------------------------- #
# Tabs
# --------------------------------------------------------------------------- #
def right(widget: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(widget)
    return row


class BaseTab(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win

    def save_dialog(self, title: str, suggested: str) -> str:
        path, _ = QFileDialog.getSaveFileName(self, title, suggested, PDF_FILTER)
        if path and not path.lower().endswith(".pdf"):
            path += ".pdf"
        if path:
            remember_dir(path)
        return path


class MergeTab(BaseTab):
    def __init__(self, win):
        super().__init__(win)
        self.list = FileList()
        self.list.filesDropped.connect(self.add_paths)
        self.list.itemChanged.connect(self.validate_item)

        btns = QVBoxLayout()
        for text, slot, tip in (
            ("Add files…", self.browse, "Add PDFs or images (Ctrl+O)"),
            ("Remove", self.remove, "Remove selected (Del)"),
            ("Move up", lambda: self.move(-1), "Ctrl+Up"),
            ("Move down", lambda: self.move(1), "Ctrl+Down"),
            ("Sort by name", self.sort_by_name, ""),
            ("Clear all", self.clear, ""),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            btns.addWidget(b)
        btns.addStretch()

        for seq, slot in ((QKeySequence.Delete, self.remove), ("Ctrl+Up", lambda: self.move(-1)),
                          ("Ctrl+Down", lambda: self.move(1)), (QKeySequence.Open, self.browse)):
            a = QAction(self)
            a.setShortcut(QKeySequence(seq))
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            a.triggered.connect(slot)
            self.addAction(a)

        top = QHBoxLayout()
        top.addWidget(self.list, 1)
        top.addLayout(btns)

        self.bookmarks = QCheckBox("Add a bookmark for each file", checked=True)
        self.optimize = QCheckBox("Optimize output size (lossless)", checked=True)
        self.img_size = QComboBox()
        self.img_size.addItems(["A4", "Letter", "Original"])
        self.img_size.setToolTip("Page size used for images. A4/Letter fit the image; "
                                 "orientation follows the image.")
        opts = QHBoxLayout()
        opts.addWidget(self.bookmarks)
        opts.addWidget(self.optimize)
        opts.addSpacing(20)
        opts.addWidget(QLabel("Image page size:"))
        opts.addWidget(self.img_size)
        opts.addStretch()

        self.summary = QLabel("")
        self.merge_btn = QPushButton("Merge PDF")
        self.merge_btn.setObjectName("primary")
        self.merge_btn.clicked.connect(self.merge)
        bottom = QHBoxLayout()
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(self.merge_btn)

        lay = QVBoxLayout(self)
        lay.addLayout(top, 1)
        lay.addLayout(opts)
        lay.addLayout(bottom)
        self.update_summary()

    # ---- list management ----
    def browse(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", last_dir(), ALL_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths: list[str]):
        expanded: list[str] = []
        for p in paths:
            if os.path.isdir(p):
                expanded += sorted(str(f) for f in Path(p).iterdir()
                                   if f.is_file() and T.file_kind(str(f)))
            else:
                expanded.append(p)
        skipped = []
        for p in expanded:
            kind = T.file_kind(p)
            if not kind:
                skipped.append(f"{Path(p).name}: unsupported type")
                continue
            try:
                pw = ask_password(self, p) if kind == "pdf" else None
                n = T.page_count(p, pw)
            except T.PdfToolError as e:
                skipped.append(str(e))
                continue
            remember_dir(p)
            item = QTreeWidgetItem([Path(p).name, "", ""])
            item.setData(0, Qt.UserRole, {"path": p, "password": pw, "pages": n, "kind": kind})
            item.setToolTip(0, p)
            item.setIcon(0, self.style().standardIcon(QStyle.SP_FileIcon))
            item.setFlags((item.flags() | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
                          & ~Qt.ItemIsDropEnabled)
            if kind == "image":
                item.setText(1, "image" if n == 1 else f"image ({n} frames)")
            self.list.addTopLevelItem(item)
            self.validate_item(item)
        if skipped:
            QMessageBox.warning(self, APP_NAME, "Some files were not added:\n\n" + "\n".join(skipped))
        self.update_summary()

    def validate_item(self, item: QTreeWidgetItem, column: int = 2):
        if column != 2:
            return
        d = item.data(0, Qt.UserRole)
        if not d:
            return
        self.list.blockSignals(True)
        try:
            sel = T.parse_range(item.text(2), d["pages"])
            item.setForeground(2, QColor("black"))
            item.setToolTip(2, "")
            if d["kind"] == "pdf":
                used = len(sel)
                item.setText(1, f"{d['pages']}" if used == d["pages"] and not item.text(2).strip()
                             else f"{used} of {d['pages']}")
            item.setData(2, Qt.UserRole, len(sel))
        except T.PdfToolError as e:
            item.setForeground(2, QColor("#c62828"))
            item.setToolTip(2, str(e))
            item.setData(2, Qt.UserRole, None)
            if not item.text(2).strip():
                item.setText(2, "")
        finally:
            self.list.blockSignals(False)
        self.update_summary()

    def items(self) -> list[QTreeWidgetItem]:
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(it))
        self.update_summary()

    def move(self, delta: int):
        sel = sorted((self.list.indexOfTopLevelItem(i) for i in self.list.selectedItems()),
                     reverse=delta > 0)
        if not sel:
            return
        if min(sel) + delta < 0 or max(sel) + delta >= self.list.topLevelItemCount():
            return
        moved = []
        for idx in sel:
            it = self.list.takeTopLevelItem(idx)
            self.list.insertTopLevelItem(idx + delta, it)
            moved.append(it)
        self.list.clearSelection()
        for it in moved:
            it.setSelected(True)
        self.list.setCurrentItem(moved[0])

    def sort_by_name(self):
        its = sorted((self.list.takeTopLevelItem(0) for _ in range(self.list.topLevelItemCount())),
                     key=lambda i: i.text(0).lower())
        self.list.addTopLevelItems(its)

    def clear(self):
        self.list.clear()
        self.update_summary()

    def update_summary(self):
        its = self.items()
        total = sum((i.data(2, Qt.UserRole) or 0) for i in its)
        bad = sum(1 for i in its if i.data(2, Qt.UserRole) is None)
        txt = f"{len(its)} file(s), {total} page(s) in output"
        if bad:
            txt += f"  —  ⚠ {bad} invalid page range(s) (hover for details)"
        self.summary.setText(txt)
        self.merge_btn.setEnabled(bool(its) and not bad)

    # ---- action ----
    def merge(self):
        its = self.items()
        if not its:
            return
        first = Path(its[0].data(0, Qt.UserRole)["path"])
        out = self.save_dialog("Save merged PDF", str(first.parent / "merged.pdf"))
        if not out:
            return
        merge_items = []
        for it in its:
            d = it.data(0, Qt.UserRole)
            merge_items.append(T.MergeItem(d["path"], it.text(2), d["password"]))
        self.win.run(T.merge, merge_items, out, bookmarks=self.bookmarks.isChecked(),
                     optimize=self.optimize.isChecked(), image_page_size=self.img_size.currentText(),
                     on_done=lambda n: self.win.finished_file(out, f"Merged {n} pages."))


class SplitTab(BaseTab):
    def __init__(self, win):
        super().__init__(win)
        self.input = PdfInput()

        self.mode_single = QRadioButton("Every page into its own file", checked=True)
        self.mode_n = QRadioButton("Every N pages:")
        self.n = QSpinBox(minimum=1, maximum=10000, value=2)
        self.mode_groups = QRadioButton("Custom groups (one file per group):")
        self.groups = QLineEdit(placeholderText="e.g.  1-3; 4-6; 7-")
        self.mode_extract = QRadioButton("Extract pages into ONE new file:")
        self.extract = QLineEdit(placeholderText="e.g.  1, 3, 5-7")
        self.bg = QButtonGroup(self)
        for b in (self.mode_single, self.mode_n, self.mode_groups, self.mode_extract):
            self.bg.addButton(b)
        self.n.valueChanged.connect(lambda: self.mode_n.setChecked(True))
        self.groups.textEdited.connect(lambda: self.mode_groups.setChecked(True))
        self.extract.textEdited.connect(lambda: self.mode_extract.setChecked(True))

        box = QGroupBox("How to split")
        g = QFormLayout(box)
        g.addRow(self.mode_single)
        g.addRow(self.mode_n, self.n)
        g.addRow(self.mode_groups, self.groups)
        g.addRow(self.mode_extract, self.extract)
        hint = QLabel("Page ranges: commas separate pages/ranges, “8-” means 8 to end, "
                      "“5-1” reverses. Groups are separated by semicolons.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666;")

        go = QPushButton("Split / Extract")
        go.setObjectName("primary")
        go.clicked.connect(self.go)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Input PDF</b>"))
        lay.addWidget(self.input)
        lay.addWidget(box)
        lay.addWidget(hint)
        lay.addStretch()
        lay.addWidget(go, alignment=Qt.AlignRight)

    def go(self):
        src = self.input.path
        if not src:
            QMessageBox.information(self, APP_NAME, "Choose a PDF first.")
            return
        stem = Path(src).stem
        if self.mode_extract.isChecked():
            try:
                T.parse_range(self.extract.text(), self.input.pages)
            except T.PdfToolError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
                return
            out = self.save_dialog("Save extracted pages",
                                   str(Path(src).with_name(f"{stem}_extract.pdf")))
            if out:
                rng, pw = self.extract.text(), self.input.password
                self.win.run(lambda progress: T.extract(src, rng, out, pw),
                             on_done=lambda n: self.win.finished_file(out, f"Extracted {n} pages."))
            return

        if self.mode_groups.isChecked():
            try:
                T.parse_groups(self.groups.text(), self.input.pages)
            except T.PdfToolError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
                return
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder",
                                                  str(Path(src).parent))
        if not folder:
            return
        mode = "single" if self.mode_single.isChecked() else (
            "every_n" if self.mode_n.isChecked() else "groups")
        self.win.run(T.split, src, folder, mode, every_n=self.n.value(),
                     groups=self.groups.text(), password=self.input.password,
                     on_done=lambda files: self.win.finished_folder(
                         folder, f"Created {len(files)} file(s)."))


class CompressTab(BaseTab):
    def __init__(self, win):
        super().__init__(win)
        self.input = PdfInput()
        self.level = QComboBox()
        self.level.addItems(list(T.COMPRESS_LEVELS))
        self.level.setCurrentIndex(1)
        self.result = QLabel("")
        go = QPushButton("Compress")
        go.setObjectName("primary")
        go.clicked.connect(self.go)

        form = QFormLayout()
        form.addRow("Input PDF:", self.input)
        form.addRow("Level:", self.level)
        hint = QLabel("Lossless keeps everything identical and just removes waste. Higher levels "
                      "downsample and re-encode images – great for scans, but images get blurrier.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666;")
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(hint)
        lay.addWidget(self.result)
        lay.addStretch()
        lay.addWidget(go, alignment=Qt.AlignRight)

    def go(self):
        src = self.input.path
        if not src:
            QMessageBox.information(self, APP_NAME, "Choose a PDF first.")
            return
        out = self.save_dialog("Save compressed PDF",
                               str(Path(src).with_name(f"{Path(src).stem}_compressed.pdf")))
        if not out:
            return

        def done(sizes):
            before, after = sizes
            pct = (1 - after / before) * 100 if before else 0
            msg = (f"{T.human_size(before)} → {T.human_size(after)}  "
                   f"({pct:.0f}% {'smaller' if pct >= 0 else 'larger'})")
            if after >= before:
                msg += "\nThis file was already well compressed – try a stronger level."
            self.result.setText(msg)
            self.win.finished_file(out, msg)

        self.win.run(T.compress, src, out, self.level.currentText(),
                     password=self.input.password, on_done=done)


class SecurityTab(BaseTab):
    def __init__(self, win):
        super().__init__(win)
        # Protect
        self.p_input = PdfInput()
        self.pw1 = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Password to open")
        self.pw2 = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Repeat password")
        self.show_pw = QCheckBox("Show")
        self.show_pw.toggled.connect(lambda on: [w.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
                                                 for w in (self.pw1, self.pw2)])
        self.allow_print = QCheckBox("Allow printing", checked=True)
        self.allow_copy = QCheckBox("Allow copying text", checked=True)
        self.allow_modify = QCheckBox("Allow editing", checked=False)
        pbtn = QPushButton("Protect PDF")
        pbtn.setObjectName("primary")
        pbtn.clicked.connect(self.protect)
        pbox = QGroupBox("Add password (AES-256)")
        pf = QFormLayout(pbox)
        pf.addRow("Input PDF:", self.p_input)
        pwrow = QHBoxLayout()
        pwrow.addWidget(self.pw1)
        pwrow.addWidget(self.pw2)
        pwrow.addWidget(self.show_pw)
        pf.addRow("Password:", pwrow)
        perms = QHBoxLayout()
        for w in (self.allow_print, self.allow_copy, self.allow_modify):
            perms.addWidget(w)
        perms.addStretch()
        pf.addRow("Permissions:", perms)
        pf.addRow(right(pbtn))

        # Remove
        self.u_input = PdfInput("Choose or drop a protected PDF…")
        self.u_input.ask_pw = False
        self.upw = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Current password")
        ubtn = QPushButton("Remove password")
        ubtn.setObjectName("primary")
        ubtn.clicked.connect(self.unprotect)
        ubox = QGroupBox("Remove password")
        uf = QFormLayout(ubox)
        uf.addRow("Input PDF:", self.u_input)
        uf.addRow("Password:", self.upw)
        uf.addRow(right(ubtn))

        lay = QVBoxLayout(self)
        lay.addWidget(pbox)
        lay.addWidget(ubox)
        lay.addStretch()

    def protect(self):
        src = self.p_input.path
        if not src:
            QMessageBox.information(self, APP_NAME, "Choose a PDF first.")
            return
        if not self.pw1.text():
            QMessageBox.information(self, APP_NAME, "Enter a password.")
            return
        if self.pw1.text() != self.pw2.text():
            QMessageBox.warning(self, APP_NAME, "Passwords do not match.")
            return
        out = self.save_dialog("Save protected PDF",
                               str(Path(src).with_name(f"{Path(src).stem}_protected.pdf")))
        if not out:
            return
        kw = dict(allow_print=self.allow_print.isChecked(), allow_copy=self.allow_copy.isChecked(),
                  allow_modify=self.allow_modify.isChecked(), password=self.p_input.password)
        pw = self.pw1.text()
        self.win.run(lambda progress: T.protect(src, out, pw, **kw),
            on_done=lambda _: self.win.finished_file(out, "PDF is now password-protected."))

    def unprotect(self):
        src = self.u_input.path
        if not src:
            QMessageBox.information(self, APP_NAME, "Choose a PDF first.")
            return
        if not T.check_password(src, self.upw.text()):
            QMessageBox.warning(self, APP_NAME, "Wrong password.")
            return
        out = self.save_dialog("Save unlocked PDF",
                               str(Path(src).with_name(f"{Path(src).stem}_unlocked.pdf")))
        if not out:
            return
        pw = self.upw.text()
        self.win.run(lambda progress: T.unprotect(src, out, pw),
                     on_done=lambda _: self.win.finished_file(out, "Password removed."))


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_icon())
        self.resize(900, 600)
        self.pool = QThreadPool.globalInstance()
        self._tasks: set[Task] = set()

        self.tabs = QTabWidget()
        self.merge_tab = MergeTab(self)
        self.tabs.addTab(self.merge_tab, "Merge")
        self.tabs.addTab(SplitTab(self), "Split / Extract")
        self.tabs.addTab(CompressTab(self), "Compress")
        self.tabs.addTab(SecurityTab(self), "Password")
        self.setCentralWidget(self.tabs)

        self.busy = QProgressBar(maximumWidth=160, maximum=0)
        self.busy.hide()
        self.statusBar().addPermanentWidget(self.busy)
        self.statusBar().showMessage("Ready – everything runs locally on this computer.")

        geo = settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    def closeEvent(self, e):
        settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(e)

    def run(self, fn, *args, on_done, **kwargs):
        task = Task(fn, *args, **kwargs)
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
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Information)
        box.setText(f"{message}\n\nSaved to:\n{path}")
        open_btn = box.addButton("Open file", QMessageBox.AcceptRole)
        folder_btn = box.addButton("Show in folder", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            open_path(path)
        elif box.clickedButton() is folder_btn:
            show_in_folder(path)

    def finished_folder(self, folder: str, message: str):
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Information)
        box.setText(f"{message}\n\nFolder:\n{folder}")
        open_btn = box.addButton("Open folder", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            open_path(folder)


STYLE = """
QWidget { font-size: 10pt; }
QPushButton { padding: 6px 14px; }
QPushButton#primary { background: #d64045; color: white; border: none; border-radius: 4px;
                      padding: 8px 22px; font-weight: bold; }
QPushButton#primary:hover { background: #b8353a; }
QPushButton#primary:disabled { background: #e8a5a7; }
QGroupBox { font-weight: bold; margin-top: 12px; }
QGroupBox QWidget { font-weight: normal; }
QTreeWidget { font-size: 10pt; }
"""


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(make_icon())
    win = MainWindow()
    # Files passed on the command line (e.g. "Open with…" or dropped onto the .exe)
    files = [a for a in sys.argv[1:] if os.path.isfile(a) or os.path.isdir(a)]
    if files:
        win.merge_tab.add_paths(files)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
