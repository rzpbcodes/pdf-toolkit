@echo off
rem Runs the app from source (no build needed)
start "" "%USERPROFILE%\.venvs\mergepdf\Scripts\pythonw.exe" "%~dp0app.py" %*
