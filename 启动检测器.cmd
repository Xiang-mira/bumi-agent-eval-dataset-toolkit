@echo off
setlocal
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%PY%" (
  "%PY%" -B -X utf8 "%~dp0scripts\inspector.py" %*
) else (
  py -3 -B -X utf8 "%~dp0scripts\inspector.py" %*
)
if errorlevel 1 pause
endlocal
