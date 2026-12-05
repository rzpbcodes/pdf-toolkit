"""Split / Extract / Delete tab."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFileDialog, QGridLayout, QGroupBox, QLabel, QLineEdit, QMessageBox,
    QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

import pdftools as T
from ui_common import (
    GroupsEdit, PdfInput, RangeHint, hint, pages_word, primary_button, right, save_pdf_dialog,
)
from version import APP_NAME


class SplitTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.input = PdfInput()
        self.input.changed.connect(self.update_hint)

        self.mode_single = QRadioButton("Every page into its own file", checked=True)
        self.mode_n = QRadioButton("Every N pages:")
        self.n = QSpinBox(minimum=1, maximum=100000, value=2)
        self.mode_groups = QRadioButton("Custom groups:\n(one file per line)")
        self.groups = GroupsEdit("1-10\n11-20\n21-")
        self.mode_extract = QRadioButton("Extract pages into ONE new file:")
        self.extract = QLineEdit(placeholderText="e.g.  1, 3, 5-7   or   all except 2")
        self.mode_delete = QRadioButton("Delete pages (save the rest):")
        self.delete = QLineEdit(placeholderText="e.g.  1, 4, 10-12")
        self.bg = QButtonGroup(self)
        for b in (self.mode_single, self.mode_n, self.mode_groups, self.mode_extract, self.mode_delete):
            self.bg.addButton(b)
        self.bg.buttonToggled.connect(lambda *_: self.update_hint())
        self.n.valueChanged.connect(lambda: (self.mode_n.setChecked(True), self.update_hint()))
        self.groups.textEdited.connect(lambda: (self.mode_groups.setChecked(True), self.update_hint()))
        self.extract.textEdited.connect(lambda: (self.mode_extract.setChecked(True), self.update_hint()))
        self.delete.textEdited.connect(lambda: (self.mode_delete.setChecked(True), self.update_hint()))

        box = QGroupBox("What to do")
        g = QGridLayout(box)
        g.addWidget(self.mode_single, 0, 0, 1, 2)
        g.addWidget(self.mode_n, 1, 0)
        g.addWidget(self.n, 1, 1)
        g.addWidget(self.mode_groups, 2, 0, Qt.AlignTop)
        g.addWidget(self.groups, 2, 1)
        g.addWidget(self.mode_extract, 3, 0)
        g.addWidget(self.extract, 3, 1)
        g.addWidget(self.mode_delete, 4, 0)
        g.addWidget(self.delete, 4, 1)
        g.setColumnStretch(1, 1)

        self.result = RangeHint()
        go = primary_button("Run", self.go)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Input PDF</b>"))
        lay.addWidget(self.input)
        lay.addWidget(box)
        lay.addWidget(self.result)
        lay.addWidget(hint("Page ranges: commas separate pages/ranges · “8-” = page 8 to the end · "
                           "“5-1” = reversed · “all except 3, 7” leaves pages out. "
                           "Overlapping ranges are kept as typed."))
        lay.addStretch()
        lay.addLayout(right(go))
        self.go_btn = go
        self.update_hint()

    def accept_file(self, path: str):
        self.input.set_path(path)

    # ---- live preview ----
    def update_hint(self):
        n = self.input.pages
        if not self.input.path:
            self.result.show_result("choose a PDF to see what will be created")
            return
        try:
            if self.mode_single.isChecked():
                self.result.show_result(f"{n} files, one page each")
            elif self.mode_n.isChecked():
                k = self.n.value()
                files = -(-n // k)
                last = n - (files - 1) * k
                extra = f" (last file has {pages_word(last)})" if last != k else ""
                self.result.show_result(f"{files} file(s) of {pages_word(k)}{extra}")
            elif self.mode_groups.isChecked():
                groups = T.parse_groups(self.groups.text(), n)
                parts = [f"#{i}: {T.format_sequence(g, 30)} ({len(g)})" for i, g in enumerate(groups, 1)]
                shown = "; ".join(parts[:6]) + (f"; … +{len(parts) - 6} more" if len(parts) > 6 else "")
                notes = [f"file #{i}: {T.range_note(g)}" for i, g in enumerate(groups, 1) if T.range_note(g)]
                self.result.show_result(f"{len(groups)} file(s) — {shown}", "; ".join(notes))
            elif self.mode_extract.isChecked():
                pages = T.parse_range(self.extract.text(), n)
                self.result.show_result(f"1 file, {pages_word(len(pages))} ({T.format_sequence(pages)})",
                                        T.range_note(pages))
            else:
                if not self.delete.text().strip():
                    self.result.show_error("Type the pages to delete")
                    return
                drop = set(T.parse_range(self.delete.text(), n))
                if len(drop) >= n:
                    self.result.show_error("That would delete every page")
                    return
                self.result.show_result(f"removes {pages_word(len(drop))} ({T.format_pages(list(drop))}), "
                                        f"{pages_word(n - len(drop))} remain")
        except T.PdfToolError as e:
            self.result.show_error(str(e))

    # ---- action ----
    def go(self):
        src = self.input.path
        if not src:
            QMessageBox.information(self, APP_NAME, "Choose a PDF first.")
            return
        self.update_hint()
        if not self.result.valid:
            QMessageBox.warning(self, APP_NAME, self.result.error_text)
            return
        stem, pw = Path(src).stem, self.input.password

        if self.mode_extract.isChecked() or self.mode_delete.isChecked():
            extract = self.mode_extract.isChecked()
            rng = (self.extract if extract else self.delete).text()
            out = save_pdf_dialog(self, "Save as", str(Path(src).with_name(
                f"{stem}_{'extract' if extract else 'edited'}.pdf")))
            if not out:
                return
            if extract:
                self.win.run(lambda progress: T.extract(src, rng, out, pw),
                             on_done=lambda n: self.win.finished_file(out, f"Extracted {pages_word(n)}."))
            else:
                self.win.run(T.delete_pages, src, rng, out, pw,
                             on_done=lambda n: self.win.finished_file(
                                 out, f"Pages deleted – {pages_word(n)} remain."))
            return

        folder = QFileDialog.getExistingDirectory(self, "Choose output folder", str(Path(src).parent))
        if not folder:
            return
        mode = "single" if self.mode_single.isChecked() else (
            "every_n" if self.mode_n.isChecked() else "groups")
        self.win.run(T.split, src, folder, mode, every_n=self.n.value(), groups=self.groups.text(),
                     password=pw, on_done=lambda files: self.win.finished_folder(
                         folder, f"Created {len(files)} file(s)."))
