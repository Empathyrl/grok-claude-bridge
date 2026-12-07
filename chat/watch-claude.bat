@echo off
rem Opens a window that shows what Claude is doing in Bridge Chat, live.
rem No server needed: it just follows claude-live.log in this folder.
setlocal
cd /d "%~dp0"
set "WT=%LOCALAPPDATA%\Microsoft\WindowsApps\wt.exe"
if exist "%WT%" (
  start "" "%WT%" -w new --title "Claude live - Bridge Chat" powershell -NoProfile -NoExit -ExecutionPolicy Bypass -File "%~dp0watch-claude.ps1"
) else (
  start "Claude live - Bridge Chat" powershell -NoProfile -NoExit -ExecutionPolicy Bypass -File "%~dp0watch-claude.ps1"
)
endlocal
