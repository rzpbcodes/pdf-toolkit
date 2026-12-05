"""Tools tab: rotate, page numbers, watermark, PDF to images, document info."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QRadioButton, QSlider, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget,
)

import pdftools as T
from ui_common import (
    IMAGE_FILTER, PdfInput, RangeHint, hint, last_dir, pages_word, persist, primary_button,
    remember_dir, right, save_pdf_dialog,
)
from version import APP_NAME


class ToolPage(QWidget):
    title = ""
    suffix = "edited"

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.input = PdfInput()
        self.form = QFormLayout()
        self.form.addRow("Input PDF:", self.input)
        self.range_edit: QLineEdit | None = None
        self.range_hint: RangeHint | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 0, 0, 0)
        lay.addWidget(QLabel(f"<h3 style='margin:0'>{self.title}</h3>"))
        lay.addLayout(self.form)
        self.extra = QVBoxLayout()
        lay.addLayout(self.extra)
        lay.addStretch()
        self.run_btn = primary_button(self.button_text(), self.run)
        lay.addLayout(right(self.run_btn))

    def button_text(self) -> str:
        return "Apply"

    def accept_file(self, path: str):
        self.input.set_path(path)

    def add_range_row(self, label="Pages:", placeholder="all   e.g. 2-   or   all except 1"):
        self.range_edit = QLineEdit(placeholderText=placeholder)
        self.range_hint = RangeHint()
        box = QVBoxLayout()
        box.setSpacing(2)
        box.addWidget(self.range_edit)
        box.addWidget(self.range_hint)
        self.form.addRow(label, box)
        self.range_edit.textChanged.connect(self.update_range_hint)
        self.input.changed.connect(self.update_range_hint)
        self.update_range_hint()

    def update_range_hint(self):
        if self.range_hint is None:
            return
        if not self.input.path:
            self.range_hint.clear_hint()
            return
        try:
            pages = sorted(set(T.parse_range(self.range_edit.text(), self.input.pages)))
            self.range_hint.show_result(f"{pages_word(len(pages))} ({T.format_pages(pages)})")
        except T.PdfToolError as e:
            self.range_hint.show_error(str(e))

    def check_ready(self) -> bool:
        if not self.input.path:
            QMessageBox.information(self, APP_NAME, "Choose a PDF first.")
            return False
        if self.range_hint is not None and not self.range_hint.valid:
            QMessageBox.warning(self, APP_NAME, self.range_hint.error_text)
            return False
        return True

    def ask_output(self) -> str:
        p = Path(self.input.path)
        return save_pdf_dialog(self, "Save as", str(p.with_name(f"{p.stem}_{self.suffix}.pdf")))

    def run(self):
        raise NotImplementedError


class RotatePage(ToolPage):
    title, suffix = "Rotate pages", "rotated"

    def __init__(self, win):
        super().__init__(win)
        self.angle = QComboBox()
        self.angle.addItems(["90° clockwise", "180°", "90° counter-clockwise"])
        self.form.addRow("Rotate:", self.angle)
        self.add_range_row()
        self.extra.addWidget(hint("Tip: the Edit Pages tab lets you rotate pages visually."))

    def button_text(self):
        return "Rotate"

    def run(self):
        if not self.check_ready() or not (out := self.ask_output()):
            return
        angle = {0: 90, 1: 180, 2: 270}[self.angle.currentIndex()]
        self.win.run(T.rotate_pages, self.input.path, self.range_edit.text(), angle, out,
                     self.input.password,
                     on_done=lambda n: self.win.finished_file(out, f"Rotated {pages_word(n)}."))


class NumbersPage(ToolPage):
    title, suffix = "Add page numbers", "numbered"

    def __init__(self, win):
        super().__init__(win)
        self.fmt = QComboBox(editable=True)
        self.fmt.addItems(T.NUMBER_FORMATS)
        self.fmt.setToolTip("{n} = page number, {total} = number of pages")
        self.position = QComboBox()
        self.position.addItems(T.POSITIONS)
        self.size = QSpinBox(minimum=5, maximum=72, value=10, suffix=" pt")
        self.start = QSpinBox(minimum=0, maximum=100000, value=1)
        for w, k in ((self.fmt, "fmt"), (self.position, "pos"), (self.size, "size")):
            persist(w, f"numbers/{k}")
        self.form.addRow("Format:", self.fmt)
        self.form.addRow("Position:", self.position)
        self.form.addRow("Font size:", self.size)
        self.form.addRow("Start at:", self.start)
        self.add_range_row("Number pages:", "all   e.g. 2-  to skip the cover")
        self.extra.addWidget(hint("{n} is replaced by the page number and {total} by the last number. "
                                  "Numbering counts only the pages you select."))

    def button_text(self):
        return "Add numbers"

    def run(self):
        if not self.check_ready():
            return
        if "{n}" not in self.fmt.currentText():
            QMessageBox.warning(self, APP_NAME, "The format must contain {n}.")
            return
        if not (out := self.ask_output()):
            return
        self.win.run(T.add_page_numbers, self.input.path, out, fmt=self.fmt.currentText(),
                     position=self.position.currentText(), fontsize=self.size.value(),
                     start=self.start.value(), page_range=self.range_edit.text(),
                     password=self.input.password,
                     on_done=lambda n: self.win.finished_file(out, f"Numbered {pages_word(n)}."))


class WatermarkPage(ToolPage):
    title, suffix = "Add watermark", "watermarked"

    def __init__(self, win):
        super().__init__(win)
        self.kind_text = QRadioButton("Text", checked=True)
        self.kind_image = QRadioButton("Image")
        bg = QButtonGroup(self)
        bg.addButton(self.kind_text)
        bg.addButton(self.kind_image)
        krow = QHBoxLayout()
        krow.addWidget(self.kind_text)
        krow.addWidget(self.kind_image)
        krow.addStretch()
        self.form.addRow("Type:", krow)

        # text options
        self.text = persist(QLineEdit("CONFIDENTIAL"), "wm/text")
        self.size = QSpinBox(minimum=0, maximum=300, value=0, suffix=" pt")
        self.size.setSpecialValueText("Auto-fit")
        self.angle = persist(QSpinBox(minimum=-90, maximum=90, value=45, suffix="°"), "wm/angle")
        self.color = "#888888"
        self.color_btn = QPushButton()
        self.color_btn.clicked.connect(self.pick_color)
        self._paint_color()
        # image options
        self.image = QLineEdit(placeholderText="Choose an image (PNG with transparency works best)",
                               readOnly=True)
        ib = QPushButton("Browse…")
        ib.clicked.connect(self.pick_image)
        irow = QHBoxLayout()
        irow.addWidget(self.image, 1)
        irow.addWidget(ib)
        self.scale = QSlider(Qt.Horizontal, minimum=10, maximum=100, value=50)
        self.scale_lab = QLabel()
        self.scale.valueChanged.connect(lambda v: self.scale_lab.setText(f"{v}% of page width"))
        srow = QHBoxLayout()
        srow.addWidget(self.scale, 1)
        srow.addWidget(self.scale_lab)
        # common
        self.opacity = persist(QSlider(Qt.Horizontal, minimum=5, maximum=100, value=25), "wm/opacity")
        self.op_lab = QLabel()
        self.opacity.valueChanged.connect(lambda v: self.op_lab.setText(f"{v}%"))
        orow = QHBoxLayout()
        orow.addWidget(self.opacity, 1)
        orow.addWidget(self.op_lab)
        self.behind = persist(QCheckBox("Place behind page content"), "wm/behind")
        self.behind.setToolTip("Behind = text stays readable, but full-page images/scans will hide it.")

        self.text_rows = [("Text:", self.text), ("Font size:", self.size), ("Angle:", self.angle),
                          ("Colour:", self.color_btn)]
        self.image_rows = [("Image:", irow), ("Size:", srow)]
        for label, w in self.text_rows + self.image_rows:
            self.form.addRow(label, w)
        self.form.addRow("Opacity:", orow)
        self.form.addRow("", self.behind)
        self.add_range_row()
        self.kind_text.toggled.connect(self.update_kind)
        self.scale.valueChanged.emit(self.scale.value())
        self.opacity.valueChanged.emit(self.opacity.value())
        self.update_kind()

    def button_text(self):
        return "Add watermark"

    def update_kind(self):
        text = self.kind_text.isChecked()
        for _, w in self.text_rows:
            self.form.setRowVisible(w, text)
        for _, w in self.image_rows:
            self.form.setRowVisible(w, not text)

    def _paint_color(self):
        self.color_btn.setText(self.color)
        self.color_btn.setStyleSheet(f"background:{self.color}; color:"
                                     f"{'black' if QColor(self.color).lightness() > 128 else 'white'};")

    def pick_color(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Watermark colour")
        if c.isValid():
            self.color = c.name()
            self._paint_color()

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose image", last_dir(), IMAGE_FILTER)
        if path:
            remember_dir(path)
            self.image.setText(path)

    def run(self):
        if not self.check_ready():
            return
        text_mode = self.kind_text.isChecked()
        if text_mode and not self.text.text().strip():
            QMessageBox.information(self, APP_NAME, "Enter watermark text.")
            return
        if not text_mode and not self.image.text():
            QMessageBox.information(self, APP_NAME, "Choose an image.")
            return
        if not (out := self.ask_output()):
            return
        common = dict(opacity=self.opacity.value() / 100, behind=self.behind.isChecked(),
                      page_range=self.range_edit.text(), password=self.input.password)
        done = lambda n: self.win.finished_file(out, f"Watermarked {pages_word(n)}.")  # noqa: E731
        if text_mode:
            self.win.run(T.add_text_watermark, self.input.path, out, self.text.text(),
                         fontsize=self.size.value(), angle=self.angle.value(), color=self.color,
                         on_done=done, **common)
        else:
            self.win.run(T.add_image_watermark, self.input.path, out, self.image.text(),
                         scale=self.scale.value() / 100, on_done=done, **common)


class ImagesPage(ToolPage):
    title = "Convert PDF pages to images"

    def __init__(self, win):
        super().__init__(win)
        self.fmt = QComboBox()
        self.fmt.addItems(["PNG", "JPG"])
        persist(self.fmt, "img/fmt")
        self.dpi = persist(QSpinBox(minimum=36, maximum=600, value=150, suffix=" dpi"), "img/dpi")
        self.quality = persist(QSpinBox(minimum=10, maximum=100, value=90, suffix=" %"), "img/q")
        self.form.addRow("Format:", self.fmt)
        self.form.addRow("Resolution:", self.dpi)
        self.form.addRow("JPG quality:", self.quality)
        self.add_range_row()
        self.fmt.currentTextChanged.connect(lambda t: self.quality.setEnabled(t == "JPG"))
        self.quality.setEnabled(self.fmt.currentText() == "JPG")
        self.extra.addWidget(hint("150 dpi is good for screens, 300 dpi for printing. "
                                  "PNG is sharper; JPG files are much smaller."))

    def button_text(self):
        return "Export images"

    def run(self):
        if not self.check_ready():
            return
        folder = QFileDialog.getExistingDirectory(self, "Save images to folder",
                                                  str(Path(self.input.path).parent))
        if not folder:
            return
        self.win.run(T.export_images, self.input.path, folder, page_range=self.range_edit.text(),
                     fmt=self.fmt.currentText().lower(), dpi=self.dpi.value(),
                     quality=self.quality.value(), password=self.input.password,
                     on_done=lambda files: self.win.finished_folder(
                         folder, f"Exported {len(files)} image(s)."))


class InfoPage(ToolPage):
    title, suffix = "Document info (metadata)", "info"

    def __init__(self, win):
        super().__init__(win)
        self.fields = {}
        for k in T.META_FIELDS:
            e = QLineEdit()
            self.fields[k] = e
            self.form.addRow(k.capitalize() + ":", e)
        self.strip = QCheckBox("Remove ALL metadata (privacy)")
        self.strip.toggled.connect(lambda on: [e.setEnabled(not on) for e in self.fields.values()])
        self.form.addRow("", self.strip)
        self.input.changed.connect(self.load)
        self.extra.addWidget(hint("Shown in a PDF viewer's “Properties”. Removing metadata also deletes "
                                  "hidden XMP data such as the creating program and edit history."))

    def button_text(self):
        return "Save"

    def load(self):
        try:
            meta = T.get_metadata(self.input.path, self.input.password)
        except T.PdfToolError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        for k, e in self.fields.items():
            e.setText(meta.get(k, ""))

    def run(self):
        if not self.check_ready() or not (out := self.ask_output()):
            return
        meta = {k: e.text() for k, e in self.fields.items()}
        self.win.run(T.set_metadata, self.input.path, out, meta, strip_all=self.strip.isChecked(),
                     password=self.input.password,
                     on_done=lambda _: self.win.finished_file(out, "Document info saved."))


class ToolsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.nav = QListWidget()
        self.nav.setFixedWidth(170)
        self.stack = QStackedWidget()
        for cls, label in ((RotatePage, "↻  Rotate pages"), (NumbersPage, "#  Page numbers"),
                           (WatermarkPage, "💧  Watermark"), (ImagesPage, "🖼  PDF → Images"),
                           (InfoPage, "ℹ  Document info")):
            self.nav.addItem(label)
            self.stack.addWidget(cls(win))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        lay = QHBoxLayout(self)
        lay.addWidget(self.nav)
        lay.addWidget(self.stack, 1)

    def accept_file(self, path: str):
        self.stack.currentWidget().accept_file(path)
