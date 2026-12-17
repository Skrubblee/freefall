@echo off
rem Starts Skyhand from any folder. Pass flags through, e.g.  start.bat --language sv
rem The Python environment lives on a short path, because Windows can't load the audio
rem and Whisper libraries from very long paths.
cd /d "%~dp0"
set "PY=%USERPROFILE%\.skyhand\venv\Scripts\python.exe"
if not exist "%PY%" if exist "%USERPROFILE%\.freefall\venv\Scripts\python.exe" set "PY=%USERPROFILE%\.freefall\venv\Scripts\python.exe"
if not exist "%PY%" if exist "%USERPROFILE%\.fritt-fall\venv\Scripts\python.exe" set "PY=%USERPROFILE%\.fritt-fall\venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Skyhand isn't installed yet. Run this in PowerShell first:
  echo   powershell -ExecutionPolicy Bypass -File "%~dp0install.ps1"
  exit /b 1
)
"%PY%" -X utf8 -m skyhand %*
