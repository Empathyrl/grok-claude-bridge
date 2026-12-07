@echo off
setlocal
cd /d "%~dp0"
title Bridge Chat

set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo.
  echo Bridge Chat needs Python 3.10 or newer, and I could not find it.
  echo Tried "py -3" and "python". Install Python from python.org ^(tick "py launcher"^),
  echo then double-click this file again.
  echo.
  pause
  exit /b 1
)

rem bridge_chat.py opens the browser ~1s after it starts. If Bridge Chat is already
rem running on the port, it just opens the browser and exits with code 0.
echo Starting Bridge Chat...
%PY% bridge_chat.py --open
if errorlevel 1 (
  echo.
  echo Bridge Chat stopped with an error ^(see above^).
  pause
)
endlocal
