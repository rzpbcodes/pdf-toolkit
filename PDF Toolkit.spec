# -*- mode: python ; coding: utf-8 -*-
# Build with:  pyinstaller --noconfirm --clean "PDF Toolkit.spec"   (or just run build.bat)
#
# Produces a single-file dist\PDF Toolkit.exe. Large parts of PySide6 and PyMuPDF that this
# app never uses are left out to keep the download small.

EXCLUDE_MODULES = [
    'tkinter', 'unittest', 'pydoc_data',
    'PySide6.QtQuick', 'PySide6.QtQml', 'PySide6.QtQuickWidgets', 'PySide6.QtPdf',
    'PySide6.QtPdfWidgets', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
    'PySide6.QtWebChannel', 'PySide6.QtWebSockets', 'PySide6.Qt3DCore', 'PySide6.QtMultimedia',
    'PySide6.QtCharts', 'PySide6.QtDataVisualization', 'PySide6.QtSql', 'PySide6.QtTest',
    'PySide6.QtSvg', 'PySide6.QtSvgWidgets', 'PySide6.QtOpenGLWidgets', 'PySide6.QtDesigner',
    'PySide6.QtBluetooth', 'PySide6.QtPositioning', 'PySide6.QtSerialPort', 'PySide6.QtSensors',
]

# Files dropped from the bundle (matched against the path inside the bundle, lower-case).
DROP = [
    'pymupdf/layout/',          # AI layout-analysis models (~50 MB), not used
    'pymupdf/mupdf-devel/',     # C headers / import libraries
    'opengl32sw.dll',           # software OpenGL fallback (~20 MB), not needed for widgets
    'qt6quick', 'qt6qml', 'qt6pdf', 'qt6virtualkeyboard', 'qt6svg', 'qt6opengl',
    'd3dcompiler', 'pyside6/translations/', 'pyside6/qml/',
    'plugins/iconengines/', 'plugins/imageformats/qsvg', 'plugins/imageformats/qpdf',
    'plugins/platforminputcontexts/', 'plugins/networkinformation/', 'plugins/tls/qopensslbackend',
    'plugins/generic/',
]


def keep(entry):
    name = entry[0].replace('\\', '/').lower()
    return not any(d in name for d in DROP)


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDE_MODULES,
    noarchive=False,
    optimize=1,
)
a.binaries = [b for b in a.binaries if keep(b)]
a.datas = [d for d in a.datas if keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='PDF Toolkit',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,            # UPX-packed exes trigger antivirus false positives
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
    version='version_info.txt',
)
