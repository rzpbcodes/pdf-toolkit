"""Password tab: add or remove PDF passwords."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QGroupBox, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget,
)

import pdftools as T
from ui_common import PdfInput, primary_button, right, save_pdf_dialog
from version import APP_NAME


class SecurityTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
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
        pf.addRow(right(primary_button("Protect PDF", self.protect)))

        # Remove
        self.u_input = PdfInput("Choose or drop a protected PDF…", ask_pw=False)
        self.upw = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Current password")
        ubox = QGroupBox("Remove password")
        uf = QFormLayout(ubox)
        uf.addRow("Input PDF:", self.u_input)
        uf.addRow("Password:", self.upw)
        uf.addRow(right(primary_button("Remove password", self.unprotect)))

        lay = QVBoxLayout(self)
        lay.addWidget(pbox)
        lay.addWidget(ubox)
        lay.addStretch()

    def accept_file(self, path: str):
        if T.needs_password(path):
            self.u_input.set_path(path)
        else:
            self.p_input.set_path(path)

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
        out = save_pdf_dialog(self, "Save protected PDF",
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
        out = save_pdf_dialog(self, "Save unlocked PDF",
                              str(Path(src).with_name(f"{Path(src).stem}_unlocked.pdf")))
        if not out:
            return
        pw = self.upw.text()
        self.win.run(lambda progress: T.unprotect(src, out, pw),
                     on_done=lambda _: self.win.finished_file(out, "Password removed."))
