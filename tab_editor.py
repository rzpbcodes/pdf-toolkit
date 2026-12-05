"""Edit Pages tab: visual page editor (reorder, rotate, delete, combine files)."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QListWidgetItem, QMessageBox,
    QPushButton, QSlider, QVBoxLayout, QWidget,
)

import pdftools as T
from ui_common import (
    ALL_FILTER, PagePreviewDialog, ThumbView, add_recent, ask_password, framed_pixmap, hint,
    last_dir, pages_word, placeholder_icon, primary_button, remember_dir, save_pdf_dialog,
    settings,
)
from version import APP_NAME

ROLE_PAGE = Qt.UserRole        # (source_index, page_index, rotation)
ROLE_ICON = Qt.UserRole + 1    # rotation the current icon was drawn with (None = placeholder)


class PageGrid(ThumbView):
    """Thumbnail grid with drag-to-reorder and file drops."""
    moved = Signal(list, int)      # rows, insert position
    filesDropped = Signal(list)

    def __init__(self):
        super().__init__(int(settings.value("opt/editor/thumb", 150)), label_lines=2)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self._drop_line: QRect | None = None

    def supportedDropActions(self):
        return Qt.CopyAction | Qt.MoveAction

    def _insert_pos(self, pos: QPoint) -> tuple[int, QRect | None]:
        idx = self.indexAt(pos)
        if idx.isValid():
            r = self.visualRect(idx)
            after = pos.x() > r.center().x()
            row = idx.row() + (1 if after else 0)
            x = r.right() + 3 if after else r.left() - 3
            return row, QRect(x - 1, r.top(), 3, r.height())
        if self.count():  # past the last item -> append
            r = self.visualRect(self.model().index(self.count() - 1, 0))
            if pos.y() > r.top():
                return self.count(), QRect(r.right() + 2, r.top(), 3, r.height())
        return self.count(), None

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if (e.mimeData().hasUrls() or e.source() is self) else e.ignore()

    def dragMoveEvent(self, e):
        if e.source() is self or e.mimeData().hasUrls():
            _, self._drop_line = self._insert_pos(e.position().toPoint())
            self.viewport().update()
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._drop_line = None
        self.viewport().update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        self._drop_line = None
        self.viewport().update()
        if e.source() is self:
            row, _ = self._insert_pos(e.position().toPoint())
            rows = sorted(self.row(i) for i in self.selectedItems())
            # Copy action tells Qt not to delete the dragged items; we move them ourselves.
            e.setDropAction(Qt.CopyAction)
            e.accept()
            if rows:
                self.moved.emit(rows, row)
        elif e.mimeData().hasUrls():
            e.setDropAction(Qt.CopyAction)
            e.accept()
            self.filesDropped.emit([u.toLocalFile() for u in e.mimeData().urls()])

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self.viewport())
        if self._drop_line is not None:
            p.fillRect(self._drop_line, QColor("#d64045"))
        if self.count() == 0:
            p.setPen(QColor("#999"))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       "Open a PDF to edit its pages\n(or drop PDFs / images here)")
        p.end()


class EditorTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.sources: list[T.Source] = []
        self.images: dict[tuple[int, int], object] = {}
        self.undo_stack: list[list] = []
        self.redo_stack: list[list] = []
        self.dirty = False

        self.grid = PageGrid()
        self.grid.moved.connect(self.move_rows)
        self.grid.filesDropped.connect(lambda paths: self.add_files(paths))
        self.grid.itemSelectionChanged.connect(self.update_status)
        self.grid.itemDoubleClicked.connect(self.open_big_preview)

        def btn(text, slot, tip=""):
            b = QPushButton(text)
            b.clicked.connect(slot)
            b.setToolTip(tip)
            return b

        self.undo_btn = btn("↶ Undo", self.undo, "Ctrl+Z")
        self.redo_btn = btn("↷ Redo", self.redo, "Ctrl+Y")
        bar = QHBoxLayout()
        for w in (btn("Open…", self.open_dialog, "Open a PDF (replaces current pages)"),
                  btn("Add file…", self.add_dialog, "Append pages from another PDF or image"),
                  None,
                  btn("⟲ Rotate left", lambda: self.rotate(-90), "Ctrl+L"),
                  btn("⟳ Rotate right", lambda: self.rotate(90), "Ctrl+R"),
                  btn("🗑 Delete", self.delete, "Delete selected pages (Del)"),
                  None, self.undo_btn, self.redo_btn):
            if w is None:
                bar.addSpacing(14)
            else:
                bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(QLabel("Size:"))
        self.size_slider = QSlider(Qt.Horizontal, minimum=80, maximum=220,
                                   value=self.grid.thumb_size, maximumWidth=120)
        self.size_slider.valueChanged.connect(self.set_thumb_size)
        bar.addWidget(self.size_slider)

        for seq, slot in ((QKeySequence.Delete, self.delete), (QKeySequence.Undo, self.undo),
                          (QKeySequence.Redo, self.redo), ("Ctrl+Y", self.redo),
                          ("Ctrl+L", lambda: self.rotate(-90)), ("Ctrl+R", lambda: self.rotate(90)),
                          (QKeySequence.SelectAll, self.grid.selectAll),
                          (QKeySequence.Save, self.save_as)):
            a = QAction(self)
            a.setShortcut(QKeySequence(seq))
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            a.triggered.connect(slot)
            self.addAction(a)

        self.status = QLabel("")
        self.save_btn = primary_button("Save as…", self.save_as)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addWidget(self.grid, 1)
        lay.addWidget(hint("Click to select (Ctrl/Shift for several) · drag to reorder · "
                           "double-click to enlarge · Del to delete · Ctrl+L / Ctrl+R to rotate"))
        lay.addLayout(bottom)

        self._icon_timer = QTimer(self, singleShot=True, interval=120)
        self._icon_timer.timeout.connect(self.apply_icons)
        self.update_status()

    # ---- files ----
    def accept_file(self, path: str):
        if self.grid.count() == 0 or self.confirm_discard():
            self.add_files([path], replace=True)

    def open_dialog(self):
        if self.grid.count() and not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", last_dir(), ALL_FILTER)
        if path:
            self.add_files([path], replace=True)

    def add_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add pages from…", last_dir(), ALL_FILTER)
        if paths:
            self.add_files(paths)

    def add_files(self, paths: list[str], replace: bool = False):
        new_sources, skipped = [], []
        for p in paths:
            if os.path.isdir(p) or not T.file_kind(p):
                skipped.append(f"{Path(p).name}: unsupported")
                continue
            try:
                pw = ask_password(self, p) if T.file_kind(p) == "pdf" else None
                src = T.source_from_file(p, pw)
                n = T.page_count(p, pw) if src.data is None else _count(src)
            except T.PdfToolError as e:
                skipped.append(str(e))
                continue
            remember_dir(p)
            add_recent(p)
            new_sources.append((src, n))
        if skipped:
            QMessageBox.warning(self, APP_NAME, "Some files were not added:\n\n" + "\n".join(skipped))
        if not new_sources:
            return
        if replace:
            self.grid.stop_loader()
            self.grid.clear()
            self.sources.clear()
            self.images.clear()
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.dirty = False
        else:
            self.push_undo()
        ph = placeholder_icon(self.grid.thumb_size)
        for src, n in new_sources:
            si = len(self.sources)
            self.sources.append(src)
            for pi in range(n):
                self.grid.addItem(self._make_item((si, pi, 0), ph))
        if not replace:
            self.dirty = True
        self.renumber()
        self.load_missing_thumbs()

    def _make_item(self, data, ph=None) -> QListWidgetItem:
        it = QListWidgetItem(ph or placeholder_icon(self.grid.thumb_size), "")
        it.setData(ROLE_PAGE, data)
        it.setData(ROLE_ICON, None)
        it.setTextAlignment(Qt.AlignHCenter)
        it.setFlags(it.flags() | Qt.ItemIsDragEnabled)
        return it

    def load_missing_thumbs(self):
        jobs, keys = [], []
        for si, src in enumerate(self.sources):
            for pi in range(self._pages_in(si)):
                if (si, pi) not in self.images:
                    jobs.append((src, pi))
                    keys.append((si, pi))
        if not jobs:
            return
        self._job_keys = keys

        def ready(i, img, keys=keys):
            self.images[keys[i]] = img
            if not self._icon_timer.isActive():
                self._icon_timer.start()
        self.grid.load_thumbs(jobs, ready)

    def _pages_in(self, si: int) -> int:
        if not hasattr(self, "_page_counts"):
            self._page_counts = {}
        if si not in self._page_counts or self._page_counts[si][0] is not self.sources[si]:
            src = self.sources[si]
            n = T.page_count(src.path, src.password) if src.data is None else _count(src)
            self._page_counts[si] = (src, n)
        return self._page_counts[si][1]

    def apply_icons(self):
        for i in range(self.grid.count()):
            it = self.grid.item(i)
            si, pi, rot = it.data(ROLE_PAGE)
            if it.data(ROLE_ICON) != rot and (si, pi) in self.images:
                it.setIcon(framed_pixmap(self.images[(si, pi)], rot))
                it.setData(ROLE_ICON, rot)

    def set_thumb_size(self, v: int):
        self.grid.set_thumb_size(v)
        settings.setValue("opt/editor/thumb", v)

    # ---- state / undo ----
    def snapshot(self) -> list:
        return [self.grid.item(i).data(ROLE_PAGE) for i in range(self.grid.count())]

    def restore(self, snap: list):
        self.grid.clear()
        for data in snap:
            self.grid.addItem(self._make_item(tuple(data)))
        self.apply_icons()
        self.renumber()

    def push_undo(self):
        self.undo_stack.append(self.snapshot())
        self.undo_stack[:] = self.undo_stack[-100:]
        self.redo_stack.clear()

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self.snapshot())
            self.restore(self.undo_stack.pop())
            self.dirty = True

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self.snapshot())
            self.restore(self.redo_stack.pop())
            self.dirty = True

    def renumber(self):
        multi = len({self.grid.item(i).data(ROLE_PAGE)[0] for i in range(self.grid.count())}) > 1
        for i in range(self.grid.count()):
            it = self.grid.item(i)
            si, pi, rot = it.data(ROLE_PAGE)
            name = self.sources[si].name
            it.setText(f"{i + 1}" + (f"\n{_short(name)} p{pi + 1}" if multi else ""))
            it.setToolTip(f"{name} – page {pi + 1}" + (f" – rotated {rot}°" if rot else ""))
        self.update_status()

    def update_status(self):
        n, sel = self.grid.count(), len(self.grid.selectedItems())
        files = len({self.grid.item(i).data(ROLE_PAGE)[0] for i in range(n)})
        txt = pages_word(n)
        if files > 1:
            txt += f" from {files} files"
        if sel:
            txt += f"  ·  {sel} selected"
        if self.dirty:
            txt += "  ·  unsaved changes"
        self.status.setText(txt)
        self.save_btn.setEnabled(n > 0)
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(bool(self.redo_stack))

    # ---- edits ----
    def selected_rows(self) -> list[int]:
        return sorted(self.grid.row(i) for i in self.grid.selectedItems())

    def rotate(self, delta: int):
        rows = self.selected_rows()
        if not rows:
            self.win.statusBar().showMessage("Select pages to rotate first.", 3000)
            return
        self.push_undo()
        for r in rows:
            it = self.grid.item(r)
            si, pi, rot = it.data(ROLE_PAGE)
            it.setData(ROLE_PAGE, (si, pi, (rot + delta) % 360))
        self.dirty = True
        self.apply_icons()
        self.renumber()

    def delete(self):
        rows = self.selected_rows()
        if not rows:
            return
        if len(rows) == self.grid.count():
            QMessageBox.information(self, APP_NAME, "You can't delete every page.")
            return
        self.push_undo()
        for r in reversed(rows):
            self.grid.takeItem(r)
        self.dirty = True
        self.renumber()

    def move_rows(self, rows: list[int], target: int):
        if rows == list(range(target - len(rows), target)) or (len(rows) == 1 and rows[0] == target):
            return  # dropped in place
        self.push_undo()
        snap = self.snapshot()
        moving = [snap[r] for r in rows]
        rest = [d for i, d in enumerate(snap) if i not in set(rows)]
        target -= sum(1 for r in rows if r < target)
        new = rest[:target] + moving + rest[target:]
        self.restore(new)
        for i in range(target, target + len(moving)):
            self.grid.item(i).setSelected(True)
        self.dirty = True
        self.update_status()

    def open_big_preview(self, item: QListWidgetItem):
        pages = [(self.sources[si], pi, rot) for si, pi, rot in self.snapshot()]
        PagePreviewDialog(self, pages, self.grid.row(item)).exec()

    # ---- save ----
    def confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "The page editor has unsaved changes. Discard them?",
                                 QMessageBox.Discard | QMessageBox.Cancel)
        return r == QMessageBox.Discard

    def save_as(self):
        pages = self.snapshot()
        if not pages:
            return
        first = self.sources[pages[0][0]]
        base = Path(first.path) if first.path else Path(last_dir()) / "document.pdf"
        out = save_pdf_dialog(self, "Save edited PDF", str(base.with_name(f"{base.stem}_edited.pdf")))
        if not out:
            return
        self.grid.stop_loader()
        sources = list(self.sources)

        def done(n):
            self.dirty = False
            self.update_status()
            self.load_missing_thumbs()
            self.win.finished_file(out, f"Saved {pages_word(n)}.")
        self.win.run(T.build_from_pages, sources, pages, out, on_done=done)


def _count(src: T.Source) -> int:
    with T.LOCK, src.open() as d:
        return d.page_count


def _short(name: str, n: int = 14) -> str:
    return name if len(name) <= n else name[: n - 1] + "…"
