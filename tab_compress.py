"""Compress tab: one or many PDFs (batch)."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
    QVBoxLayout, QWidget,
)

import pdftools as T
from ui_common import (
    PDF_FILTER, add_recent, ask_password, hint, last_dir, persist, primary_button, remember_dir,
    right,
)
from version import APP_NAME


class DropList(QListWidget):
    def __init__(self, on_drop):
        super().__init__()
        self.on_drop = on_drop
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dropEvent(self, e):
        self.on_drop([u.toLocalFile() for u in e.mimeData().urls()])
        e.acceptProposedAction()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.count() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor("#999"))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       "Drop one or more PDFs (or a folder) here")


class CompressTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.files = DropList(self.add_paths)
        add_b, folder_b, rem_b, clr_b = (QPushButton(t) for t in
                                         ("Add files…", "Add folder…", "Remove", "Clear"))
        add_b.clicked.connect(self.browse)
        folder_b.clicked.connect(self.browse_folder)
        rem_b.clicked.connect(lambda: [self.files.takeItem(self.files.row(i))
                                       for i in self.files.selectedItems()])
        clr_b.clicked.connect(self.files.clear)
        side = QVBoxLayout()
        for b in (add_b, folder_b, rem_b, clr_b):
            side.addWidget(b)
        side.addStretch()
        top = QHBoxLayout()
        top.addWidget(self.files, 1)
        top.addLayout(side)

        self.level = QComboBox()
        self.level.addItems(list(T.COMPRESS_LEVELS))
        self.level.setCurrentIndex(1)
        persist(self.level, "compress/level")

        self.out_next = QRadioButton("Next to each original (adds “_compressed”)", checked=True)
        self.out_folder = QRadioButton("Into folder:")
        self.folder = QLineEdit(placeholderText="Choose a folder…", readOnly=True)
        fb = QPushButton("Browse…")
        fb.clicked.connect(self.choose_out_folder)
        bg = QButtonGroup(self)
        bg.addButton(self.out_next)
        bg.addButton(self.out_folder)
        frow = QHBoxLayout()
        frow.addWidget(self.out_folder)
        frow.addWidget(self.folder, 1)
        frow.addWidget(fb)

        form = QFormLayout()
        form.addRow("Level:", self.level)
        form.addRow("Save:", self.out_next)
        form.addRow("", frow)

        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)

        lay = QVBoxLayout(self)
        lay.addLayout(top, 1)
        lay.addLayout(form)
        lay.addWidget(hint("Lossless keeps everything identical and only removes waste. Higher levels "
                           "downsample and re-encode images – great for scans, but images get blurrier."))
        lay.addWidget(self.result)
        lay.addLayout(right(primary_button("Compress", self.go)))

    def accept_file(self, path: str):
        self.add_paths([path])

    def browse(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose PDFs", last_dir(), PDF_FILTER)
        self.add_paths(paths)

    def browse_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Choose folder", last_dir())
        if d:
            self.add_paths([d])

    def choose_out_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", last_dir())
        if d:
            self.folder.setText(d)
            self.out_folder.setChecked(True)

    def add_paths(self, paths: list[str]):
        expanded = []
        for p in paths:
            if os.path.isdir(p):
                expanded += sorted((str(f) for f in Path(p).iterdir()
                                    if f.suffix.lower() == ".pdf"), key=str.lower)
            elif T.file_kind(p) == "pdf":
                expanded.append(p)
        existing = {self.files.item(i).data(Qt.UserRole)[0] for i in range(self.files.count())}
        skipped = []
        for p in expanded:
            if p in existing:
                continue
            try:
                pw = ask_password(self, p)
            except T.PdfToolError as e:
                skipped.append(str(e))
                continue
            it = QListWidgetItem(f"{Path(p).name}    ({T.human_size(os.path.getsize(p))})")
            it.setData(Qt.UserRole, (p, pw))
            it.setToolTip(p)
            self.files.addItem(it)
            remember_dir(p)
            add_recent(p)
        if skipped:
            QMessageBox.warning(self, APP_NAME, "\n".join(skipped))

    def go(self):
        jobs = [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())]
        if not jobs:
            QMessageBox.information(self, APP_NAME, "Add at least one PDF.")
            return
        if self.out_folder.isChecked() and not self.folder.text():
            QMessageBox.information(self, APP_NAME, "Choose an output folder.")
            return
        level = self.level.currentText()
        folder = self.folder.text() if self.out_folder.isChecked() else None

        def work(progress):
            results = []
            for k, (path, pw) in enumerate(jobs, 1):
                p = Path(path)
                out = os.path.join(folder or str(p.parent), f"{p.stem}_compressed.pdf")
                progress(f"Compressing {k}/{len(jobs)}: {p.name}")
                try:
                    before, after = T.compress(path, out, level, pw)
                    results.append((p.name, before, after, None, out))
                except T.PdfToolError as e:
                    results.append((p.name, 0, 0, str(e), None))
            return results

        self.win.run(work, on_done=self.show_results)

    def show_results(self, results):
        lines, tb, ta = [], 0, 0
        for name, before, after, err, _ in results:
            if err:
                lines.append(f"✖ {name}: {err}")
                continue
            tb, ta = tb + before, ta + after
            pct = (1 - after / before) * 100 if before else 0
            change = f"−{pct:.0f}%" if pct >= 1 else "no gain – already compact"
            lines.append(f"{name}: {T.human_size(before)} → {T.human_size(after)} ({change})")
        ok = [r for r in results if not r[3]]
        summary = (f"Total: {T.human_size(tb)} → {T.human_size(ta)} "
                   f"({(1 - ta / tb) * 100:.0f}% smaller)" if tb else "")
        self.result.setText("\n".join(lines[:12] + ([f"… and {len(lines) - 12} more"] if len(lines) > 12 else [])
                                      + ([summary] if summary else [])))
        if len(ok) == 1 and len(results) == 1:
            self.win.finished_file(ok[0][4], lines[0])
        elif ok:
            self.win.finished_folder(str(Path(ok[0][4]).parent),
                                     f"Compressed {len(ok)} of {len(results)} file(s).\n{summary}")
        else:
            QMessageBox.warning(self, APP_NAME, "\n".join(lines))
