@echo off
rem Builds dist\PDF Toolkit.exe  (run from this folder)
set VENV=%USERPROFILE%\.venvs\mergepdf
if not exist "%VENV%\Scripts\python.exe" (
    python -m venv "%VENV%" || exit /b 1
    "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
)
cd /d "%~dp0"
"%VENV%\Scripts\python.exe" make_icon.py
"%VENV%\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed ^
  --name "PDF Toolkit" --icon icon.ico ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtCharts --exclude-module PySide6.QtPdf ^
  --exclude-module tkinter ^
  app.py
echo.
echo Done: dist\PDF Toolkit.exe
