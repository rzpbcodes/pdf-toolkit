@echo off
rem Builds dist\PDF Toolkit.exe  (run from this folder)
set VENV=%USERPROFILE%\.venvs\mergepdf
if not exist "%VENV%\Scripts\python.exe" (
    python -m venv "%VENV%" || exit /b 1
    "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
)
cd /d "%~dp0"
"%VENV%\Scripts\python.exe" prepare_build.py || exit /b 1
"%VENV%\Scripts\pyinstaller.exe" --noconfirm --clean "PDF Toolkit.spec" || exit /b 1
echo.
echo Done: dist\PDF Toolkit.exe
