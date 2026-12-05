"""Shared GUI helpers: settings, background tasks, file inputs, range hints, thumbnails."""
from __future__ import annotations

import os
import subprocess
import sys
import traceback
from collections import OrderedDict
from pathlib import Path

import pymupdf
from PySide6.QtCore import QObject, QRunnable, QSettings, QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget, QDoubleSpinBox, QSlider,
)

import pdftools as T
from version import APP_NAME

PDF_FILTER = "PDF files (*.pdf)"
ALL_FILTER = ("PDFs and images (" + " ".join(f"*{e}" for e in sorted(T.SUPPORTED_EXTS)) + ");;"
              "PDF files (*.pdf);;All files (*)")
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)"

GREY, AMBER, RED = "#8a8a8a", "#c98400", "#e0484e"

settings = QSettings("PDFToolkit", "PDFToolkit")


# --------------------------------------------------------------------------- #
# Settings helpers
# --------------------------------------------------------------------------- #
def last_dir() -> str:
    d = settings.value("last_dir", "")
    return d if d and os.path.isdir(d) else str(Path.home() / "Documents")


def remember_dir(path: str) -> None:
    if path:
        p = Path(path)
        settings.setValue("last_dir", str(p if p.is_dir() else p.parent))


MAX_RECENT = 10


def recent_files() -> list[str]:
    items = settings.value("recent_files", []) or []
    if isinstance(items, str):
        items = [items]
    return [p for p in items if os.path.exists(p)]


def add_recent(path: str) -> None:
    if not path or not os.path.isfile(path):
        return
    items = [p for p in recent_files() if os.path.normcase(p) != os.path.normcase(path)]
    settings.setValue("recent_files", [path] + items[: MAX_RECENT - 1])


def clear_recent() -> None:
    settings.setValue("recent_files", [])


def persist(widget: QWidget, key: str) -> QWidget:
    """Load a widget's value from settings and save it whenever it changes."""
    key = "opt/" + key
    val = settings.value(key)
    if isinstance(widget, QCheckBox):
        if val is not None:
            widget.setChecked(str(val).lower() in ("true", "1"))
        widget.toggled.connect(lambda v: settings.setValue(key, v))
    elif isinstance(widget, QComboBox):
        if val is not None:
            i = widget.findText(str(val))
            if i >= 0:
                widget.setCurrentIndex(i)
            elif widget.isEditable():
                widget.setEditText(str(val))
        widget.currentTextChanged.connect(lambda v: settings.setValue(key, v))
    elif isinstance(widget, (QSpinBox, QSlider)):
        if val is not None:
            widget.setValue(int(val))
        widget.valueChanged.connect(lambda v: settings.setValue(key, v))
    elif isinstance(widget, QDoubleSpinBox):
        if val is not None:
            widget.setValue(float(val))
        widget.valueChanged.connect(lambda v: settings.setValue(key, v))
    elif isinstance(widget, QLineEdit):
        if val is not None:
            widget.setText(str(val))
        widget.textChanged.connect(lambda v: settings.setValue(key, v))
    return widget


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def open_path(path: str) -> None:
    try:
        os.startfile(path)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def show_in_folder(path: str) -> None:
    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def right(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addStretch()
    for w in widgets:
        row.addWidget(w)
    return row


def primary_button(text: str, slot) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary")
    b.clicked.connect(slot)
    return b


def hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(f"color: {GREY};")
    return lab


def ask_password(parent: QWidget, path: str) -> str | None:
    """Prompt until the right password is given; None if no password needed."""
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


def save_pdf_dialog(parent: QWidget, title: str, suggested: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, title, suggested, PDF_FILTER)
    if path and not path.lower().endswith(".pdf"):
        path += ".pdf"
    if path:
        remember_dir(path)
    return path


# --------------------------------------------------------------------------- #
# Background tasks
# --------------------------------------------------------------------------- #
class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str)


class Task(QRunnable):
    """Runs fn(*args, progress=callback, **kwargs) on the thread pool."""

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
            if sys.stderr is not None:  # windowed .exe has no console
                traceback.print_exc()
            self.signals.failed.emit(f"Unexpected error: {e}")


# --------------------------------------------------------------------------- #
# Inputs and hints
# --------------------------------------------------------------------------- #
class RangeHint(QLabel):
    """One-line preview under a page-range box: grey = result, amber = note, red = error."""

    def __init__(self):
        super().__init__("")
        self.setWordWrap(True)
        self.valid = True

    def show_result(self, text: str, note: str = ""):
        self.valid = True
        html = f"<span style='color:{GREY}'>→ {text}</span>"
        if note:
            html += f"<span style='color:{AMBER}'>  ·  ℹ {note}</span>"
        self.setText(html)

    def show_error(self, text: str):
        self.valid = False
        self.error_text = text
        self.setText(f"<span style='color:{RED}'>✖ {text}</span>")

    def clear_hint(self):
        self.valid = True
        self.setText("")


def pages_word(n: int) -> str:
    return f"{n} page{'s' if n != 1 else ''}"


class PdfInput(QWidget):
    """Line edit + Browse button; accepts a dropped PDF; handles passwords."""
    changed = Signal()

    def __init__(self, placeholder="Choose or drop a PDF…", ask_pw=True):
        super().__init__()
        self.path = ""
        self.password: str | None = None
        self.pages = 0
        self.ask_pw = ask_pw
        self.edit = QLineEdit(placeholderText=placeholder, readOnly=True)
        self.info = QLabel("")
        self.info.setStyleSheet(f"color: {GREY};")
        btn = QPushButton("Browse…")
        btn.clicked.connect(self.browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(btn)
        row.addWidget(self.info)
        self.setAcceptDrops(True)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose PDF", last_dir(), PDF_FILTER)
        if path:
            self.set_path(path)

    def set_path(self, path: str) -> bool:
        try:
            locked = T.needs_password(path)
            pw = ask_password(self, path) if (self.ask_pw and locked) else None
            pages = T.page_count(path, pw) if (pw is not None or not locked) else 0
        except T.PdfToolError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return False
        remember_dir(path)
        add_recent(path)
        self.path, self.password, self.pages = path, pw, pages
        self.edit.setText(path)
        self.info.setText(pages_word(pages) if pages else "🔒 protected")
        self.changed.emit()
        return True

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        pdfs = [u.toLocalFile() for u in e.mimeData().urls() if T.file_kind(u.toLocalFile()) == "pdf"]
        if pdfs:
            self.set_path(pdfs[0])


class GroupsEdit(QPlainTextEdit):
    """Multi-line range input (one group per line)."""
    textEdited = Signal()

    def __init__(self, placeholder: str):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.setFixedHeight(80)
        self.textChanged.connect(self.textEdited.emit)

    def text(self) -> str:
        return self.toPlainText()


# --------------------------------------------------------------------------- #
# Thumbnails
# --------------------------------------------------------------------------- #
THUMB_PX = 220  # rendered size (longest side); views scale down


class ThumbCache:
    _data: "OrderedDict[tuple, QImage]" = OrderedDict()
    LIMIT = 1500

    @classmethod
    def get(cls, key):
        img = cls._data.get(key)
        if img is not None:
            cls._data.move_to_end(key)
        return img

    @classmethod
    def put(cls, key, img: QImage):
        cls._data[key] = img
        cls._data.move_to_end(key)
        while len(cls._data) > cls.LIMIT:
            cls._data.popitem(last=False)


def source_key(src: T.Source) -> tuple:
    if src.data is not None:
        return ("d", id(src.data))
    try:
        return ("p", os.path.normcase(src.path), os.path.getmtime(src.path))
    except OSError:
        return ("p", src.path, 0)


class ThumbLoader(QThread):
    """Renders page thumbnails in the background. Emits (job_index, QImage)."""
    ready = Signal(int, QImage)

    def __init__(self, jobs: list[tuple[T.Source, int]], parent=None):
        super().__init__(parent)
        self.jobs = jobs

    def run(self):
        docs: dict[int, pymupdf.Document] = {}
        try:
            for i, (src, page_no) in enumerate(self.jobs):
                if self.isInterruptionRequested():
                    return
                key = (source_key(src), page_no)
                img = ThumbCache.get(key)
                if img is None:
                    try:
                        with T.LOCK:
                            if id(src) not in docs:
                                docs[id(src)] = src.open()
                            page = docs[id(src)][page_no]
                            z = THUMB_PX / max(page.rect.width, page.rect.height)
                            pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
                            img = QImage(pix.samples, pix.width, pix.height, pix.stride,
                                         QImage.Format_RGB888).copy()
                        ThumbCache.put(key, img)
                    except Exception:  # noqa: BLE001
                        continue
                self.ready.emit(i, img)
        finally:
            with T.LOCK:
                for d in docs.values():
                    d.close()


def _square(pm: QPixmap) -> QPixmap:
    """Centre a pixmap on a transparent square so every grid cell has the same shape."""
    side = max(pm.width(), pm.height())
    sq = QPixmap(side, side)
    sq.fill(Qt.transparent)
    p = QPainter(sq)
    p.drawPixmap((side - pm.width()) // 2, (side - pm.height()) // 2, pm)
    p.end()
    return sq


def placeholder_icon(size: int) -> QIcon:
    pm = QPixmap(int(size * 0.7), size)
    pm.fill(QColor("#d9d9d9"))
    return QIcon(_square(pm))


def framed_pixmap(img: QImage, rotation: int = 0) -> QPixmap:
    pm = QPixmap.fromImage(img)
    if rotation:
        pm = pm.transformed(QTransform().rotate(rotation), Qt.SmoothTransformation)
    framed = QPixmap(pm.width() + 2, pm.height() + 2)
    framed.fill(QColor("#9a9a9a"))
    p = QPainter(framed)
    p.drawPixmap(1, 1, pm)
    p.end()
    return _square(framed)


def faded(pm: QPixmap, opacity: float = 0.3) -> QPixmap:
    out = QPixmap(pm.size())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setOpacity(opacity)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


class ThumbView(QListWidget):
    """Grid of page thumbnails."""

    def __init__(self, size: int = 140, label_lines: int = 1):
        super().__init__()
        self.label_lines = label_lines
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(6)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.loader: ThumbLoader | None = None
        self.set_thumb_size(size)

    def set_thumb_size(self, size: int):
        self.thumb_size = size
        self.setIconSize(QSize(size, size))
        self.setGridSize(QSize(size + 24, size + self.label_lines * 18 + 16))

    def stop_loader(self):
        if self.loader is not None:
            self.loader.requestInterruption()
            self.loader.wait(3000)
            self.loader = None

    def load_thumbs(self, jobs: list[tuple[T.Source, int]], on_ready):
        """Start rendering; on_ready(job_index, QImage) is called in the GUI thread."""
        self.stop_loader()
        self.loader = ThumbLoader(jobs, self)
        self.loader.ready.connect(on_ready)
        self.loader.start()


class PagePreviewDialog(QDialog):
    """Large view of a page. Left/Right arrows to move between pages."""

    def __init__(self, parent, pages: list[tuple[T.Source, int, int]], index: int):
        super().__init__(parent)
        self.pages, self.index = pages, index
        self.resize(760, 900)
        self.label = QLabel(alignment=Qt.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.label)
        scroll.setWidgetResizable(True)
        prev_b, next_b = QPushButton("◀ Previous"), QPushButton("Next ▶")
        prev_b.clicked.connect(lambda: self.go(-1))
        next_b.clicked.connect(lambda: self.go(1))
        self.pos_label = QLabel()
        nav = QHBoxLayout()
        nav.addWidget(prev_b)
        nav.addStretch()
        nav.addWidget(self.pos_label)
        nav.addStretch()
        nav.addWidget(next_b)
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        lay.addLayout(nav)
        self.render()

    def go(self, d: int):
        self.index = max(0, min(len(self.pages) - 1, self.index + d))
        self.render()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Left, Qt.Key_PageUp):
            self.go(-1)
        elif e.key() in (Qt.Key_Right, Qt.Key_PageDown):
            self.go(1)
        else:
            super().keyPressEvent(e)

    def render(self):
        src, page_no, rot = self.pages[self.index]
        try:
            with T.LOCK, src.open() as doc:
                page = doc[page_no]
                target = max(400, self.height() - 120)
                r = page.rect
                h = r.width if rot in (90, 270) else r.height
                z = target / h
                pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z).prerotate(rot), alpha=False)
                img = QImage(pix.samples, pix.width, pix.height, pix.stride,
                             QImage.Format_RGB888).copy()
            self.label.setPixmap(QPixmap.fromImage(img))
        except Exception as e:  # noqa: BLE001
            self.label.setText(f"Cannot render page: {e}")
        self.setWindowTitle(f"{src.name} – page {page_no + 1}")
        self.pos_label.setText(f"{self.index + 1} / {len(self.pages)}")
