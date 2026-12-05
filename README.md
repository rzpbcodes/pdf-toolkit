# PDF Toolkit

A local Windows desktop app for working with PDFs. Everything runs offline; no files are uploaded anywhere.

## Features

**Merge**
- Combine PDFs and images (JPG, PNG, TIFF, …) by drag and drop. Folders work too.
- Reorder files and choose the pages to take from each file.
- A preview shows every page of the selected file. Skipped pages are faded and pages used twice are marked.
- Each file gets a bookmark. Password-protected PDFs are supported.

**Edit Pages** (visual editor)
- Page thumbnails: drag to reorder, rotate, delete, and add pages from other PDFs or images.
- Undo/redo, and double-click a page to see it full size.

**Split / Extract / Delete**
- One file per page, every N pages, or custom groups (one output file per line).
- Extract chosen pages into a new file, or delete pages and keep the rest.
- A live preview shows exactly what will be created before you click.

**Compress**
- Compress one PDF or a whole batch or folder, from lossless cleanup to strong image downsampling.
- Shows the size before and after.

**Tools**
- Rotate pages.
- Add page numbers ("Page X of Y", position, size, start number, skip the cover).
- Watermark with text (angle, colour, opacity, auto-fit) or an image.
- Export pages as PNG/JPG images.
- Edit or remove document info (title, author, … and hidden XMP metadata).

**Password**
- Add AES-256 protection with print/copy/edit permissions, or remove a password you know.

**Convenience**
- Optional *Merge with PDF Toolkit* entry in the Explorer right-click menu, plus *Send to → PDF Toolkit*.
- Light, dark or follow-Windows theme.
- Remembers your settings and recent files.
- Optional update check against GitHub Releases. This is the only network access, and you can turn it off under *Settings*.

### Page range syntax

| Input | Meaning |
|-------|---------|
| *(empty)* / `all` | all pages |
| `1-3, 5` | pages 1, 2, 3, 5 |
| `8-` | page 8 to the end |
| `-4` | pages 1 to 4 |
| `5-1` | pages 5 to 1, reversed |
| `all except 2, 7` | every page but 2 and 7 |
| `1-10 except 5` | pages 1–10 without 5 |
| `1-10, 5-20` | pages 1–10, then 5–20. Overlaps are kept, and the app shows a note. |

## Download

Get `PDF-Toolkit.exe` from the [Releases](../../releases) page. It's a single file that needs no installation.
Windows SmartScreen may warn the first time because the file isn't code-signed: click *More info → Run anyway*.

## Run from source

Requires Python 3.10+.

```bat
python -m venv %USERPROFILE%\.venvs\mergepdf
%USERPROFILE%\.venvs\mergepdf\Scripts\python -m pip install -r requirements.txt
run.bat
```

## Build the .exe

```bat
build.bat
```

The output is `dist\PDF Toolkit.exe`, a single file that runs without Python. The build settings are in `PDF Toolkit.spec`, which leaves out unused parts of Qt and PyMuPDF to keep the file small.

## Project layout

| File | Purpose |
|------|---------|
| `app.py` | Main window, menus, theme, startup |
| `tab_*.py` | One file per tab (merge, editor, split, compress, tools, security) |
| `ui_common.py` | Shared widgets: file inputs, range hints, thumbnails, background tasks |
| `pdftools.py` | All PDF operations (PyMuPDF), no GUI code |
| `system.py` | Explorer menu, single-instance hand-off, update check |
| `version.py` | Version number and repo name |
| `prepare_build.py` | Generates `icon.ico` and Windows version info for the build |
| `build.bat` / `run.bat` | Build the exe / run from source |

## License

[GNU AGPL-3.0](LICENSE). The app uses [PyMuPDF](https://pymupdf.readthedocs.io/), which is also AGPL-3.0 licensed.
