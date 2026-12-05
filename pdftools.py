"""Core PDF operations (no GUI code). Built on PyMuPDF."""
from __future__ import annotations

import functools
import os
import threading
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


# MuPDF is not thread-safe: every public operation (and GUI thumbnail rendering) holds this lock.
LOCK = threading.RLock()


def _locked(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with LOCK:
            return fn(*args, **kwargs)
    return wrapper


# --------------------------------------------------------------------------- #
# Page range parsing
# --------------------------------------------------------------------------- #
def parse_range(text: str, page_count: int) -> list[int]:
    """Parse a 1-based page range string into 0-based page indices.

    Accepts e.g. "1-3, 5, 8-", "-4", "10-7" (reversed), "" / "all" (all pages),
    and exclusions: "all except 5", "1-20 except 3, 9-10", "except 1".
    Pages are returned in the order typed; overlaps are kept (duplicates).
    """
    text = (text or "").strip().lower()
    if "except" in text:
        base, _, excl = text.partition("except")
        if "except" in excl:
            raise PdfToolError("Use 'except' only once")
        if not excl.strip():
            raise PdfToolError("Say which pages to leave out after 'except'")
        keep = parse_range(base, page_count)
        drop = set(parse_range(excl, page_count))
        pages = [p for p in keep if p not in drop]
        if not pages:
            raise PdfToolError("No pages left after 'except'")
        return pages
    if text in ("", "all", "*"):
        if page_count < 1:
            raise PdfToolError("Document has no pages")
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
    """Parse groups separated by new lines or ';' -> one page list per output file."""
    groups = [g for g in (text or "").replace("\n", ";").split(";") if g.strip()]
    if not groups:
        raise PdfToolError("Enter at least one group, e.g. 1-3 on one line, 4-6 on the next")
    out = []
    for n, g in enumerate(groups, 1):
        try:
            out.append(parse_range(g, page_count))
        except PdfToolError as e:
            raise PdfToolError(f"Group {n} ('{g.strip()}'): {e}") from e
    return out


def find_duplicates(pages: list[int]) -> list[int]:
    """Sorted unique pages that occur more than once."""
    seen, dup = set(), set()
    for p in pages:
        (dup if p in seen else seen).add(p)
    return sorted(dup)


def format_pages(pages: list[int]) -> str:
    """Human label for 0-based pages (sorted, unique), e.g. '1–3, 7, 9–12'."""
    pages = sorted(set(pages))
    parts, i = [], 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        parts.append(f"{pages[i] + 1}" if i == j else f"{pages[i] + 1}–{pages[j] + 1}")
        i = j + 1
    return ", ".join(parts)


def format_sequence(pages: list[int], limit: int = 60) -> str:
    """Label for 0-based pages in the given order, e.g. '1–10, 5–20' (shortened if long)."""
    parts, i = [], 0
    while i < len(pages):
        j = i
        step = 1 if (i + 1 < len(pages) and pages[i + 1] >= pages[i]) else -1
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + step:
            j += 1
        parts.append(f"{pages[i] + 1}" if i == j else f"{pages[i] + 1}–{pages[j] + 1}")
        i = j + 1
    s = ", ".join(parts)
    return s if len(s) <= limit else s[: limit - 1].rsplit(",", 1)[0] + ", …"


def range_note(pages: list[int]) -> str:
    """Informational note about duplicates ('' if none)."""
    dup = find_duplicates(pages)
    if not dup:
        return ""
    return f"page{'s' if len(dup) > 1 else ''} {format_pages(dup)} included more than once"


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


@_locked
def needs_password(path: str) -> bool:
    with pymupdf.open(path) as doc:
        return bool(doc.needs_pass)


@_locked
def open_pdf(path: str, password: str | None = None) -> pymupdf.Document:
    try:
        # Read into memory so the file isn't locked (lets us save over the original on Windows).
        doc = pymupdf.open("pdf", Path(path).read_bytes())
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


@_locked
def check_password(path: str, password: str) -> bool:
    with pymupdf.open(path) as doc:
        return not doc.needs_pass or bool(doc.authenticate(password))


@_locked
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


@_locked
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


@_locked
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


@_locked
def extract(path: str, page_range: str, output: str, password: str | None = None) -> int:
    _check_not_overwriting(output, [path])
    with open_pdf(path, password) as src:
        pages = parse_range(page_range, src.page_count)
        _write_pages(src, pages, output)
        return len(pages)


@_locked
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


@_locked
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
@_locked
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


@_locked
def unprotect(path: str, output: str, password: str) -> None:
    _check_not_overwriting(output, [path])
    with open_pdf(path, password) as doc:
        if not (doc.metadata or {}).get("encryption"):
            raise PdfToolError("This PDF is not password-protected.")
        _save(doc, output, encryption=pymupdf.PDF_ENCRYPT_NONE)


# --------------------------------------------------------------------------- #
# Safe saving (allows overwriting the input file)
# --------------------------------------------------------------------------- #
def _save_atomic(doc: pymupdf.Document, output: str, optimize: bool = True, **kw) -> None:
    """Save to a temp file next to output, then replace. Safe even if output is an input."""
    folder = os.path.dirname(os.path.abspath(output)) or "."
    tmp = os.path.join(folder, f".~{Path(output).stem}.{os.getpid()}.tmp")
    try:
        _save(doc, tmp, optimize, **kw)
        try:
            os.replace(tmp, output)
        except PermissionError as e:
            raise PdfToolError(f"Could not write '{output}'. Is it open in another program?") from e
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# Delete / rotate / rebuild
# --------------------------------------------------------------------------- #
@_locked
def delete_pages(path: str, page_range: str, output: str, password: str | None = None,
                 progress: Progress = None) -> int:
    """Remove pages. Returns number of remaining pages."""
    with open_pdf(path, password) as doc:
        drop = sorted(set(parse_range(page_range, doc.page_count)))
        if len(drop) >= doc.page_count:
            raise PdfToolError("You can't delete every page.")
        doc.delete_pages(drop)
        _save_atomic(doc, output)
        return doc.page_count


@_locked
def rotate_pages(path: str, page_range: str, angle: int, output: str,
                 password: str | None = None, progress: Progress = None) -> int:
    """Rotate pages clockwise by angle (90/180/270). Returns number of pages rotated."""
    if angle % 90:
        raise PdfToolError("Angle must be a multiple of 90°")
    with open_pdf(path, password) as doc:
        pages = sorted(set(parse_range(page_range, doc.page_count)))
        for p in pages:
            page = doc[p]
            page.set_rotation((page.rotation + angle) % 360)
        _save_atomic(doc, output)
        return len(pages)


@dataclass
class Source:
    """A document used by the page editor: a PDF path (+password) or in-memory PDF bytes."""
    name: str
    path: str = ""
    password: str | None = None
    data: bytes | None = None

    def open(self) -> pymupdf.Document:
        if self.data is not None:
            return pymupdf.open("pdf", self.data)
        return open_pdf(self.path, self.password)


@_locked
def source_from_file(path: str, password: str | None = None, image_page_size: str = "A4") -> Source:
    kind = file_kind(path)
    if kind == "pdf":
        return Source(Path(path).name, path, password)
    if kind == "image":
        with image_to_pdf(path, image_page_size) as d:
            return Source(Path(path).name, path, None, d.tobytes())
    raise PdfToolError(f"Unsupported file type: {Path(path).name}")


@_locked
def build_from_pages(sources: list[Source], pages: list[tuple[int, int, int]], output: str,
                     progress: Progress = None) -> int:
    """Build a PDF from (source_index, page_index, extra_rotation) tuples."""
    if not pages:
        raise PdfToolError("There are no pages to save.")
    out = pymupdf.open()
    opened: dict[int, pymupdf.Document] = {}
    try:
        for k, (si, pi, rot) in enumerate(pages):
            if si not in opened:
                opened[si] = sources[si].open()
            src = opened[si]
            out.insert_pdf(src, from_page=pi, to_page=pi)
            if rot:
                page = out[out.page_count - 1]
                page.set_rotation((page.rotation + rot) % 360)
            if progress and k % 50 == 0:
                progress(f"Building page {k + 1}/{len(pages)}…")
        for d in opened.values():
            d.close()
        opened.clear()
        if progress:
            progress("Saving…")
        _save_atomic(out, output)
        return out.page_count
    finally:
        for d in opened.values():
            d.close()
        out.close()


# --------------------------------------------------------------------------- #
# Stamping helpers (page numbers / watermarks)
# --------------------------------------------------------------------------- #
def _to_page(page: pymupdf.Page, point: pymupdf.Point) -> pymupdf.Point:
    """Convert a point in the *visible* (rotated) page space to unrotated PDF space."""
    return point * page.derotation_matrix


def _visible_rect(page: pymupdf.Page) -> pymupdf.Rect:
    """Page rectangle as the user sees it (width/height swapped for 90/270 rotation)."""
    r = page.rect  # PyMuPDF's page.rect already reflects rotation
    return pymupdf.Rect(0, 0, r.width, r.height)


def _hex_to_rgb(color: str) -> tuple[float, float, float]:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _insert_text_visible(page, x, y, text, fontsize, color, opacity=1.0, angle=0.0,
                         overlay=True):
    """Insert text whose baseline-left is at visible (x, y), rotated by angle° counter-clockwise
    as seen on screen, correct for any page rotation."""
    p = _to_page(page, pymupdf.Point(x, y))
    # Visible rotation + page rotation -> rotation in unrotated space.
    m = pymupdf.Matrix(angle + page.rotation) if (angle or page.rotation) else None
    kw = dict(fontsize=fontsize, fontname="helv", color=color, fill_opacity=opacity,
              stroke_opacity=opacity, overlay=overlay)
    if m is not None:
        kw["morph"] = (p, m)
    page.insert_text(p, text, **kw)


POSITIONS = ["Bottom center", "Bottom right", "Bottom left", "Top center", "Top right", "Top left"]
NUMBER_FORMATS = ["Page {n} of {total}", "{n}", "{n} / {total}", "- {n} -", "Page {n}"]


@_locked
def add_page_numbers(path: str, output: str, *, fmt: str = "Page {n} of {total}",
                     position: str = "Bottom center", fontsize: float = 10, start: int = 1,
                     page_range: str = "", margin: float = 28, color: str = "#333333",
                     password: str | None = None, progress: Progress = None) -> int:
    """Stamp page numbers on the selected pages. {n} counts from `start` across selected pages."""
    if "{n}" not in fmt:
        raise PdfToolError("The format must contain {n}")
    rgb = _hex_to_rgb(color)
    with open_pdf(path, password) as doc:
        pages = sorted(set(parse_range(page_range, doc.page_count)))
        total = start + len(pages) - 1
        for k, p in enumerate(pages):
            page = doc[p]
            text = fmt.replace("{n}", str(start + k)).replace("{total}", str(total))
            vr = _visible_rect(page)
            w = pymupdf.get_text_length(text, fontname="helv", fontsize=fontsize)
            vert, horiz = position.lower().split()
            y = margin + fontsize if vert == "top" else vr.height - margin
            x = {"left": margin, "right": vr.width - margin - w}.get(horiz, (vr.width - w) / 2)
            _insert_text_visible(page, x, y, text, fontsize, rgb)
        _save_atomic(doc, output)
        return len(pages)


@_locked
def add_text_watermark(path: str, output: str, text: str, *, fontsize: float = 0,
                       opacity: float = 0.25, angle: float = 45, color: str = "#888888",
                       behind: bool = False, page_range: str = "",
                       password: str | None = None, progress: Progress = None) -> int:
    """Centered text watermark. fontsize 0 = auto-fit to the page."""
    import math
    if not text.strip():
        raise PdfToolError("Enter watermark text.")
    rgb = _hex_to_rgb(color)
    unit = pymupdf.get_text_length(text, fontname="helv", fontsize=1)
    with open_pdf(path, password) as doc:
        pages = sorted(set(parse_range(page_range, doc.page_count)))
        for p in pages:
            page = doc[p]
            vr = _visible_rect(page)
            a = math.radians(angle)
            if fontsize:
                fs = fontsize
            else:  # longest line through the centre at this angle, 70% of it
                c, s = abs(math.cos(a)), abs(math.sin(a))
                length = min(vr.width / c if c > 1e-6 else 1e9, vr.height / s if s > 1e-6 else 1e9)
                fs = max(8, min(200, 0.7 * length / unit))
            w = unit * fs
            # baseline-left so that the text box is centred on the page centre
            cx, cy = vr.width / 2, vr.height / 2
            dx, dy = -w / 2, fs * 0.35  # left by half width, down by ~ half cap height
            x = cx + dx * math.cos(a) + dy * math.sin(a)
            y = cy - dx * math.sin(a) + dy * math.cos(a)
            _insert_text_visible(page, x, y, text, fs, rgb, opacity, angle, overlay=not behind)
        _save_atomic(doc, output)
        return len(pages)


@_locked
def add_image_watermark(path: str, output: str, image_path: str, *, scale: float = 0.5,
                        opacity: float = 0.3, behind: bool = False, page_range: str = "",
                        password: str | None = None, progress: Progress = None) -> int:
    """Centered image watermark. scale = fraction of page width."""
    try:
        pix = pymupdf.Pixmap(image_path)
    except Exception as e:  # noqa: BLE001
        raise PdfToolError(f"Cannot read image: {e}") from e
    if pix.colorspace and pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    if opacity < 1:
        if not pix.alpha:
            pix = pymupdf.Pixmap(pix, 1)
            pix.set_alpha(bytes([255]) * (pix.width * pix.height))
        n = pix.n
        alpha = bytes(pix.samples)[n - 1::n]
        table = bytes(int(v * opacity) for v in range(256))
        pix.set_alpha(alpha.translate(table))
    img = pix.tobytes("png")
    aspect = pix.height / pix.width
    with open_pdf(path, password) as doc:
        pages = sorted(set(parse_range(page_range, doc.page_count)))
        xref = 0
        for p in pages:
            page = doc[p]
            vr = _visible_rect(page)
            w = vr.width * scale
            h = w * aspect
            if h > vr.height * 0.95:
                h = vr.height * 0.95
                w = h / aspect
            vis = pymupdf.Rect((vr.width - w) / 2, (vr.height - h) / 2,
                               (vr.width + w) / 2, (vr.height + h) / 2)
            rect = vis * page.derotation_matrix
            rect.normalize()
            # rotate image so it appears upright on rotated pages
            xref = page.insert_image(rect, stream=img if not xref else None, xref=xref,
                                     overlay=not behind, rotate=page.rotation,
                                     keep_proportion=True)
        _save_atomic(doc, output)
        return len(pages)


# --------------------------------------------------------------------------- #
# Export images / metadata
# --------------------------------------------------------------------------- #
@_locked
def export_images(path: str, out_dir: str, *, page_range: str = "", fmt: str = "png",
                  dpi: int = 150, quality: int = 90, password: str | None = None,
                  progress: Progress = None) -> list[str]:
    fmt = fmt.lower()
    if fmt not in ("png", "jpg"):
        raise PdfToolError("Format must be PNG or JPG")
    os.makedirs(out_dir, exist_ok=True)
    stem = Path(path).stem
    created = []
    with open_pdf(path, password) as doc:
        pages = sorted(set(parse_range(page_range, doc.page_count)))
        width = max(3, len(str(doc.page_count)))
        for k, p in enumerate(pages, 1):
            if progress:
                progress(f"Exporting page {k}/{len(pages)}…")
            pix = doc[p].get_pixmap(dpi=dpi, alpha=False)
            out = os.path.join(out_dir, f"{stem}_page_{p + 1:0{width}d}.{fmt}")
            if fmt == "jpg":
                pix.save(out, jpg_quality=quality)
            else:
                pix.save(out)
            created.append(out)
    return created


META_FIELDS = ["title", "author", "subject", "keywords", "creator", "producer"]


@_locked
def get_metadata(path: str, password: str | None = None) -> dict[str, str]:
    with open_pdf(path, password) as doc:
        m = doc.metadata or {}
        return {k: m.get(k) or "" for k in META_FIELDS}


@_locked
def set_metadata(path: str, output: str, meta: dict[str, str], *, strip_all: bool = False,
                 password: str | None = None, progress: Progress = None) -> None:
    with open_pdf(path, password) as doc:
        if strip_all:
            doc.set_metadata({})
            doc.del_xml_metadata()
        else:
            current = doc.metadata or {}
            new = {k: current.get(k) or "" for k in
                   ("format", "title", "author", "subject", "keywords", "creator", "producer",
                    "creationDate", "modDate", "trapped", "encryption")}
            new.update({k: meta.get(k, "") for k in META_FIELDS})
            doc.set_metadata({k: v for k, v in new.items() if k in
                              ("title", "author", "subject", "keywords", "creator", "producer",
                               "creationDate", "modDate", "trapped")})
        _save_atomic(doc, output)


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"
