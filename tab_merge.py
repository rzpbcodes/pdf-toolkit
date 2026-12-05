"""Merge tab: list of PDFs/images with per-file page ranges and a live page preview."""
from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidgetItem, QMessageBox, QPushButton, QSplitter, QStyle,
    QStyledItemDelegate, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import pdftools as T
from ui_common import (
    ALL_FILTER, AMBER, RED, PagePreviewDialog, RangeHint, ThumbView, add_recent, ask_password,
    faded, framed_pixmap, hint, last_dir, pages_word, persist, placeholder_icon, primary_button,
    remember_dir, save_pdf_dialog,
)
from version import APP_NAME

ROLE_INFO = Qt.UserRole          # column 0: dict(path, password, pages, kind)
ROLE_PAGES = Qt.UserRole + 1     # column 2: list of selected page indices, or None if invalid


class RangeDelegate(QStyledItemDelegate):
    """Only the 'Pages to include' column is editable."""

    def createEditor(self, parent, option, index):
        if index.column() != 2:
            return None
        ed = QLineEdit(parent)
        ed.setPlaceholderText("all   e.g. 1-3, 5, 8-   or   all except 2")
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
        h.resizeSection(2, 220)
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
                       "Drag & drop PDFs, images or folders here\n(or click “Add files…”)")


class MergeTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.list = FileList()
        self.list.filesDropped.connect(self.add_paths)
        self.list.itemChanged.connect(self.validate_item)
        self.list.currentItemChanged.connect(lambda *_: self.refresh_preview())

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
                          ("Ctrl+Down", lambda: self.move(1))):
            a = QAction(self)
            a.setShortcut(QKeySequence(seq))
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            a.triggered.connect(slot)
            self.addAction(a)

        self.item_hint = RangeHint()
        list_col = QVBoxLayout()
        list_col.setContentsMargins(0, 0, 0, 0)
        list_col.addWidget(self.list, 1)
        list_col.addWidget(self.item_hint)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addLayout(list_col, 1)
        top.addLayout(btns)
        left = QWidget()
        left.setLayout(top)

        # Preview pane
        self.preview_title = QLabel("<b>Preview</b>")
        self.preview = ThumbView(96)
        self.preview.setSelectionMode(QAbstractItemView.SingleSelection)
        self.preview.itemDoubleClicked.connect(self.open_big_preview)
        self.preview_hint = hint("Select a file to see its pages. Greyed pages are left out. "
                                 "Double-click a page to enlarge it.")
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        rl.addWidget(self.preview_title)
        rl.addWidget(self.preview, 1)
        rl.addWidget(self.preview_hint)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([620, 360])

        self.bookmarks = persist(QCheckBox("Add a bookmark for each file", checked=True), "merge/bookmarks")
        self.optimize = persist(QCheckBox("Optimize output size (lossless)", checked=True), "merge/optimize")
        self.img_size = QComboBox()
        self.img_size.addItems(["A4", "Letter", "Original"])
        self.img_size.setToolTip("Page size used for images. A4/Letter fit the image; "
                                 "orientation follows the image.")
        persist(self.img_size, "merge/img_size")
        self.img_size.currentTextChanged.connect(lambda: self.refresh_preview(force=True))
        opts = QHBoxLayout()
        opts.addWidget(self.bookmarks)
        opts.addWidget(self.optimize)
        opts.addSpacing(20)
        opts.addWidget(QLabel("Image page size:"))
        opts.addWidget(self.img_size)
        opts.addStretch()

        self.summary = QLabel("")
        self.merge_btn = primary_button("Merge PDF", self.merge)
        bottom = QHBoxLayout()
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(self.merge_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        lay.addLayout(opts)
        lay.addLayout(bottom)
        self._preview_for = None
        self._preview_imgs: dict = {}
        self._included: Counter = Counter()
        self.update_summary()

    # ---- list management ----
    def accept_file(self, path: str):
        self.add_paths([path])

    def browse(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", last_dir(), ALL_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths: list[str]):
        expanded: list[str] = []
        for p in paths:
            if os.path.isdir(p):
                expanded += sorted((str(f) for f in Path(p).iterdir()
                                    if f.is_file() and T.file_kind(str(f))), key=str.lower)
            else:
                expanded.append(p)
        skipped = []
        last = None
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
            add_recent(p)
            item = QTreeWidgetItem([Path(p).name, "", ""])
            item.setData(0, ROLE_INFO, {"path": p, "password": pw, "pages": n, "kind": kind})
            item.setToolTip(0, p)
            item.setIcon(0, self.style().standardIcon(QStyle.SP_FileIcon))
            item.setFlags((item.flags() | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
                          & ~Qt.ItemIsDropEnabled)
            self.list.addTopLevelItem(item)
            self.validate_item(item)
            last = item
        if skipped:
            QMessageBox.warning(self, APP_NAME, "Some files were not added:\n\n" + "\n".join(skipped))
        if last is not None and self.list.currentItem() is None:
            self.list.setCurrentItem(last)
        self.update_summary()

    def validate_item(self, item: QTreeWidgetItem, column: int = 2):
        if column != 2:
            return
        d = item.data(0, ROLE_INFO)
        if not d:
            return
        self.list.blockSignals(True)
        try:
            pages = T.parse_range(item.text(2), d["pages"])
            note = T.range_note(pages)
            item.setData(2, ROLE_PAGES, pages)
            item.setData(2, Qt.ForegroundRole, QColor(AMBER) if note else None)
            item.setToolTip(2, ("ℹ " + note[0].upper() + note[1:]) if note else "")
            total = d["pages"]
            if d["kind"] == "image":
                base = "image" if total == 1 else f"image ({total} frames)"
                item.setText(1, base if len(pages) == total else f"{len(pages)} of {total} frames")
            else:
                item.setText(1, f"{total}" if not item.text(2).strip() else f"{len(pages)} of {total}")
        except T.PdfToolError as e:
            item.setData(2, ROLE_PAGES, None)
            item.setData(2, Qt.ForegroundRole, QColor(RED))
            item.setToolTip(2, str(e))
        finally:
            self.list.blockSignals(False)
        if item is self.list.currentItem():
            self.refresh_preview()
        self.update_summary()

    def items(self) -> list[QTreeWidgetItem]:
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(it))
        self.update_summary()
        self.refresh_preview()

    def move(self, delta: int):
        sel = sorted((self.list.indexOfTopLevelItem(i) for i in self.list.selectedItems()),
                     reverse=delta > 0)
        if not sel or min(sel) + delta < 0 or max(sel) + delta >= self.list.topLevelItemCount():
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
        self.refresh_preview()

    def update_summary(self):
        its = self.items()
        total = sum(len(i.data(2, ROLE_PAGES) or []) for i in its)
        bad = sum(1 for i in its if i.data(2, ROLE_PAGES) is None)
        txt = f"{len(its)} file(s) → {pages_word(total)} in output"
        if bad:
            txt += f"  —  <span style='color:{RED}'>✖ {bad} invalid page range(s)</span>"
        self.summary.setText(txt)
        self.merge_btn.setEnabled(bool(its) and not bad)

        cur = self.list.currentItem()
        if cur is None:
            self.item_hint.clear_hint()
            return
        d, pages = cur.data(0, ROLE_INFO), cur.data(2, ROLE_PAGES)
        if pages is None:
            self.item_hint.show_error(f"{d and Path(d['path']).name}: {cur.toolTip(2)}")
        else:
            self.item_hint.show_result(f"{cur.text(0)}: {pages_word(len(pages))} "
                                       f"({T.format_sequence(pages)})", T.range_note(pages))

    # ---- preview ----
    def refresh_preview(self, force: bool = False):
        self.update_summary()
        cur = self.list.currentItem()
        if cur is None:
            self.preview.stop_loader()
            self.preview.clear()
            self.preview_title.setText("<b>Preview</b>")
            self._preview_for = None
            return
        d = cur.data(0, ROLE_INFO)
        key = (d["path"], self.img_size.currentText() if d["kind"] == "image" else "")
        if force or self._preview_for != key:
            self._preview_for = key
            try:
                src = (T.source_from_file(d["path"], d["password"], self.img_size.currentText())
                       if d["kind"] == "image" else T.Source(Path(d["path"]).name, d["path"], d["password"]))
            except T.PdfToolError as e:
                self.preview.clear()
                self.preview_title.setText(f"<b>Preview</b> – {e}")
                return
            self._preview_src = src
            self._preview_imgs = {}
            self.preview.stop_loader()
            self.preview.clear()
            ph = placeholder_icon(self.preview.thumb_size)
            for i in range(d["pages"]):
                it = QListWidgetItem(ph, str(i + 1))
                it.setTextAlignment(Qt.AlignHCenter)
                self.preview.addItem(it)
            self.preview.load_thumbs([(src, i) for i in range(d["pages"])], self._thumb_ready)
        self._mark_included(cur)

    def _thumb_ready(self, i: int, img):
        self._preview_imgs[i] = img
        self._set_icon(i)

    def _set_icon(self, i: int):
        it, img = self.preview.item(i), self._preview_imgs.get(i)
        if it is None or img is None:
            return
        it.setIcon(framed_pixmap(img) if self._included.get(i) else faded(framed_pixmap(img)))

    def _mark_included(self, cur: QTreeWidgetItem):
        pages = cur.data(2, ROLE_PAGES) or []
        counts = Counter(pages)
        self._included = counts
        for i in range(self.preview.count()):
            it = self.preview.item(i)
            n = counts.get(i, 0)
            it.setText(f"{i + 1}" + (f"  ×{n}" if n > 1 else "") + ("" if n else "  (skipped)"))
            it.setData(Qt.ForegroundRole, QColor(AMBER) if n > 1 else QColor("#999") if not n else None)
            self._set_icon(i)
        used = len(pages)
        self.preview_title.setText(f"<b>Preview</b> – {cur.text(0)} "
                                   f"<span style='color:gray'>({used} of {cur.data(0, ROLE_INFO)['pages']} "
                                   f"pages used)</span>")

    def open_big_preview(self, item: QListWidgetItem):
        src = getattr(self, "_preview_src", None)
        if src is None:
            return
        pages = [(src, i, 0) for i in range(self.preview.count())]
        PagePreviewDialog(self, pages, self.preview.row(item)).exec()

    # ---- action ----
    def merge(self):
        its = self.items()
        if not its:
            return
        first = Path(its[0].data(0, ROLE_INFO)["path"])
        out = save_pdf_dialog(self, "Save merged PDF", str(first.parent / "merged.pdf"))
        if not out:
            return
        merge_items = [T.MergeItem(it.data(0, ROLE_INFO)["path"], it.text(2),
                                   it.data(0, ROLE_INFO)["password"]) for it in its]
        self.win.run(T.merge, merge_items, out, bookmarks=self.bookmarks.isChecked(),
                     optimize=self.optimize.isChecked(), image_page_size=self.img_size.currentText(),
                     on_done=lambda n: self.win.finished_file(out, f"Merged {pages_word(n)}."))
