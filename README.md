# PDF Toolkit

A local Windows desktop app for working with PDFs. Everything runs offline; no files are uploaded anywhere.

## Features

- **Merge** PDFs and images (JPG, PNG, TIFF, …) by drag and drop. Reorder files and choose pages per file, e.g. `1-3, 5, 8-`. Each file gets a bookmark, and password-protected inputs are supported.
- **Split / Extract**: one file per page, every N pages, custom groups (`1-3; 4-6; 7-`), or extract chosen pages into one file.
- **Compress**: from lossless cleanup to strong image downsampling. Shows the size before and after.
- **Password**: add AES-256 protection with print/copy/edit permissions, or remove a password you know.

### Page range syntax

| Input  | Meaning              |
|--------|----------------------|
| *(empty)* / `all` | all pages |
| `1-3, 5` | pages 1, 2, 3, 5   |
| `8-`   | page 8 to the end    |
| `-4`   | pages 1 to 4         |
| `5-1`  | pages 5 to 1, reversed |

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

The output is `dist\PDF Toolkit.exe`, a single file that runs without Python.

## Project layout

| File | Purpose |
|------|---------|
| `app.py` | PySide6 GUI |
| `pdftools.py` | PDF operations (PyMuPDF), no GUI code |
| `make_icon.py` | Generates `icon.ico` for the build |
| `build.bat` / `run.bat` | Build the exe / run from source |

## License

[GNU AGPL-3.0](LICENSE). The app uses [PyMuPDF](https://pymupdf.readthedocs.io/), which is also AGPL-3.0 licensed.
