"""Core PDF operations (no GUI code). Built on PyMuPDF."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pymupdf

PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".jxr", ".pnm", ".pgm", ".ppm"}
SUPPORTED_EXTS = PDF_EXTS | IMAGE_EXTS

PAGE_SIZES = {
    "A4": pymupdf.paper_rect("a4"),
    "Letter": pymupdf.paper_rect("letter"),
}

Progress = Callable[[str], None] | None


class PdfToolError(Exception):
    """User-facing error with a readable message."""


# --------------------------------------------------------------------------- #
# Page range parsing
# --------------------------------------------------------------------------- #
def parse_range(text: str, page_count: int) -> list[int]:
    """Parse a 1-based page range string into 0-based page indices.

    Accepts e.g. "1-3, 5, 8-", "-4", "10-7" (reversed), "" / "all" (all pages).
    """
    text = (text or "").strip().lower()
    if text in ("", "all", "*"):
        return list(range(page_count))

    pages: list[int] = []
    for raw in text.replace(" ", "").split(","):
        if not raw:
            continue
        if "-" in raw:
            a, _, b = raw.partition("-")
            if "-" in b:
                raise PdfToolError(f"Invalid range '{raw}'")
            start = _page_num(a, page_count) if a else 1
            end = _page_num(b, page_count) if b else page_count
            step = 1 if end >= start else -1
            pages.extend(range(start - 1, end - 1 + step, step))
        else:
            pages.append(_page_num(raw, page_count) - 1)
    if not pages:
        raise PdfToolError("No pages selected")
    return pages


def _page_num(token: str, page_count: int) -> int:
    if token in ("end", "last"):
        return page_count
    if not token.isdigit():
        raise PdfToolError(f"'{token}' is not a page number")
    n = int(token)
    if n < 1 or n > page_count:
        raise PdfToolError(f"Page {n} is out of range (1-{page_count})")
    return n


def parse_groups(text: str, page_count: int) -> list[list[int]]:
    """Parse ';'-separated groups, e.g. "1-3; 4-6; 7-" -> list of page lists."""
    groups = [g for g in (text or "").split(";") if g.strip()]
    if not groups:
        raise PdfToolError("Enter at least one group, e.g. 1-3; 4-6")
    return [parse_range(g, page_count) for g in groups]


def describe_pages(pages: list[int]) -> str:
    """Compact 1-based label for a list of 0-based pages, e.g. '1-3_7'."""
    parts, i = [], 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        parts.append(f"{pages[i] + 1}" if i == j else f"{pages[i] + 1}-{pages[j] + 1}")
        i = j + 1
    label = "_".join(parts)
    return label if len(label) <= 40 else f"{pages[0] + 1}-etc"


# --------------------------------------------------------------------------- #
# Opening files
# --------------------------------------------------------------------------- #
def file_kind(path: str) -> str | None:
    ext = Path(path).suffix.lower()
    if ext in PDF_EXTS:
        return "pdf"
    if ext in IMAGE_EXTS:
        return "image"
    return None


def needs_password(path: str) -> bool:
    with pymupdf.open(path) as doc:
        return bool(doc.needs_pass)


def open_pdf(path: str, password: str | None = None) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path)
    except Exception as e:  # noqa: BLE001
        raise PdfToolError(f"Cannot open '{Path(path).name}': {e}") from e
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise PdfToolError(f"Wrong or missing password for '{Path(path).name}'")
    if not doc.is_pdf:
        doc.close()
        raise PdfToolError(f"'{Path(path).name}' is not a PDF")
    return doc


def check_password(path: str, password: str) -> bool:
    with pymupdf.open(path) as doc:
        return not doc.needs_pass or bool(doc.authenticate(password))


def page_count(path: str, password: str | None = None) -> int:
    kind = file_kind(path)
    if kind == "pdf":
        with open_pdf(path, password) as doc:
            return doc.page_count
    if kind == "image":
        try:
            with pymupdf.open(path) as doc:
                return doc.page_count
        except Exception as e:  # noqa: BLE001
            raise PdfToolError(f"Cannot read image '{Path(path).name}': {e}") from e
    raise PdfToolError(f"Unsupported file type: {Path(path).name}")


def image_to_pdf(path: str, page_size: str = "A4", margin: float = 0) -> pymupdf.Document:
    """Convert an image (all frames) to a PDF document.

    page_size: "A4", "Letter" (image fitted, orientation follows the image)
               or "Original" (page matches image size).
    """
    try:
        img = pymupdf.open(path)
        src = pymupdf.open("pdf", img.convert_to_pdf())
        img.close()
    except Exception as e:  # noqa: BLE001
        raise PdfToolError(f"Cannot convert image '{Path(path).name}': {e}") from e

    if page_size not in PAGE_SIZES:
        return src

    out = pymupdf.open()
    base = PAGE_SIZES[page_size]
    for i, p in enumerate(src):
        w, h = base.width, base.height
        if p.rect.width > p.rect.height:  # landscape image -> landscape page
            w, h = h, w
        page = out.new_page(width=w, height=h)
        area = pymupdf.Rect(margin, margin, w - margin, h - margin)
        page.show_pdf_page(area, src, i, keep_proportion=True)
    src.close()
    return out


# --------------------------------------------------------------------------- #
# Merge
# --------------------------------------------------------------------------- #
@dataclass
class MergeItem:
    path: str
    page_range: str = ""
    password: str | None = None
    kind: str = field(init=False)

    def __post_init__(self):
        self.kind = file_kind(self.path) or "unknown"


def _check_not_overwriting(output: str, inputs: list[str]) -> None:
    out = os.path.normcase(os.path.abspath(output))
    for p in inputs:
        if os.path.normcase(os.path.abspath(p)) == out:
            raise PdfToolError("The output file cannot be one of the input files.")


def _save(doc: pymupdf.Document, output: str, optimize: bool = True, **kw) -> None:
    opts = dict(garbage=4 if optimize else 1, deflate=True, use_objstms=1 if optimize else 0)
    opts.update(kw)
    try:
        doc.save(output, **opts)
    except Exception as e:  # noqa: BLE001
        raise PdfToolError(f"Could not save '{output}': {e}") from e


def merge(items: list[MergeItem], output: str, *, bookmarks: bool = True,
          optimize: bool = True, image_page_size: str = "A4",
          progress: Progress = None) -> int:
    """Merge PDFs/images into output. Returns number of pages written."""
    if not items:
        raise PdfToolError("Add at least one file to merge.")
    _check_not_overwriting(output, [i.path for i in items])

    out = pymupdf.open()
    toc: list[list] = []
    try:
        for n, item in enumerate(items, 1):
            name = Path(item.path).name
            if progress:
                progress(f"Adding {n}/{len(items)}: {name}")
            if item.kind == "pdf":
                src = open_pdf(item.path, item.password)
            elif item.kind == "image":
                src = image_to_pdf(item.path, image_page_size)
            else:
                raise PdfToolError(f"Unsupported file type: {name}")
            try:
                pages = parse_range(item.page_range, src.page_count)
            except PdfToolError as e:
                src.close()
                raise PdfToolError(f"{name}: {e}") from e

            start = out.page_count
            # Insert contiguous runs in one call (keeps links/annotations efficient).
            i = 0
            while i < len(pages):
                j = i
                step = 1 if (i + 1 < len(pages) and pages[i + 1] >= pages[i]) else -1
                while j + 1 < len(pages) and pages[j + 1] == pages[j] + step:
                    j += 1
                out.insert_pdf(src, from_page=pages[i], to_page=pages[j])
                i = j + 1
            src.close()
            if bookmarks:
                toc.append([1, Path(item.path).stem, start + 1])

        if bookmarks and toc:
            out.set_toc(toc)
        if progress:
            progress("Saving…")
        _save(out, output, optimize)
        return out.page_count
    finally:
        out.close()


# --------------------------------------------------------------------------- #
# Split / extract
# --------------------------------------------------------------------------- #
def _write_pages(src: pymupdf.Document, pages: list[int], output: str) -> None:
    out = pymupdf.open()
    try:
        for p in pages:
            out.insert_pdf(src, from_page=p, to_page=p)
        _save(out, output)
    finally:
        out.close()


def extract(path: str, page_range: str, output: str, password: str | None = None) -> int:
    _check_not_overwriting(output, [path])
    with open_pdf(path, password) as src:
        pages = parse_range(page_range, src.page_count)
        _write_pages(src, pages, output)
        return len(pages)


def split(path: str, out_dir: str, mode: str, *, every_n: int = 1, groups: str = "",
          password: str | None = None, progress: Progress = None) -> list[str]:
    """Split a PDF. mode: 'single' | 'every_n' | 'groups'. Returns created files."""
    stem = Path(path).stem
    os.makedirs(out_dir, exist_ok=True)
    with open_pdf(path, password) as src:
        n = src.page_count
        if mode == "single":
            chunks = [[i] for i in range(n)]
        elif mode == "every_n":
            if every_n < 1:
                raise PdfToolError("N must be at least 1")
            chunks = [list(range(i, min(i + every_n, n))) for i in range(0, n, every_n)]
        elif mode == "groups":
            chunks = parse_groups(groups, n)
        else:
            raise PdfToolError(f"Unknown split mode {mode}")

        width = len(str(n))
        created = []
        for k, pages in enumerate(chunks, 1):
            if len(pages) == 1:
                label = f"page_{pages[0] + 1:0{width}d}"
            else:
                label = f"pages_{describe_pages(pages)}"
            output = os.path.join(out_dir, f"{stem}_{label}.pdf")
            _check_not_overwriting(output, [path])
            if progress:
                progress(f"Writing {k}/{len(chunks)}")
            _write_pages(src, pages, output)
            created.append(output)
        return created


# --------------------------------------------------------------------------- #
# Compress
# --------------------------------------------------------------------------- #
COMPRESS_LEVELS = {
    # name: (dpi_threshold, dpi_target, jpeg_quality) or None for lossless only
    "Lossless (clean up structure only)": None,
    "Medium (images 150 dpi)": (200, 150, 75),
    "Strong (images 96 dpi)": (120, 96, 55),
    "Extreme (images 72 dpi, low quality)": (90, 72, 40),
}


def compress(path: str, output: str, level: str, password: str | None = None,
             progress: Progress = None) -> tuple[int, int]:
    """Compress a PDF. Returns (size_before, size_after) in bytes."""
    _check_not_overwriting(output, [path])
    params = COMPRESS_LEVELS.get(level)
    with open_pdf(path, password) as doc:
        if params:
            if progress:
                progress("Recompressing images…")
            thr, target, quality = params
            try:
                doc.rewrite_images(dpi_threshold=thr, dpi_target=target, quality=quality)
            except Exception as e:  # noqa: BLE001
                raise PdfToolError(f"Image compression failed: {e}") from e
        if progress:
            progress("Saving…")
        _save(doc, output, optimize=True, clean=True, deflate_images=True,
              deflate_fonts=True, compression_effort=100)
    return os.path.getsize(path), os.path.getsize(output)


# --------------------------------------------------------------------------- #
# Security
# --------------------------------------------------------------------------- #
def protect(path: str, output: str, user_pw: str, owner_pw: str | None = None, *,
            allow_print: bool = True, allow_copy: bool = True, allow_modify: bool = False,
            password: str | None = None) -> None:
    if not user_pw:
        raise PdfToolError("Enter a password.")
    _check_not_overwriting(output, [path])
    perms = pymupdf.PDF_PERM_ACCESSIBILITY
    if allow_print:
        perms |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
    if allow_copy:
        perms |= pymupdf.PDF_PERM_COPY
    if allow_modify:
        perms |= (pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ANNOTATE
                  | pymupdf.PDF_PERM_FORM | pymupdf.PDF_PERM_ASSEMBLE)
    with open_pdf(path, password) as doc:
        # Object streams + encryption can yield corrupt files in MuPDF; keep them off.
        _save(doc, output, use_objstms=0, encryption=pymupdf.PDF_ENCRYPT_AES_256,
              user_pw=user_pw, owner_pw=owner_pw or user_pw, permissions=perms)


def unprotect(path: str, output: str, password: str) -> None:
    _check_not_overwriting(output, [path])
    with open_pdf(path, password) as doc:
        if not (doc.metadata or {}).get("encryption"):
            raise PdfToolError("This PDF is not password-protected.")
        _save(doc, output, encryption=pymupdf.PDF_ENCRYPT_NONE)


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"
