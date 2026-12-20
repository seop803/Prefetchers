@echo off
rem PrefetchLab GUI launcher (double-click). Needs Windows Python with tkinter.
rem Edit WSL_DISTRO / REPO at the top of tools\prefetchlab_gui.pyw if paths change.
set "GUI=\\wsl.localhost\Ubuntu\home\ankoon\project\ChampSim\tools\prefetchlab_gui.pyw"
where pythonw.exe >nul 2>&1
if errorlevel 1 (
  echo [ERROR] pythonw.exe not found. Install Python for Windows ^(python.org^) with tkinter.
  pause
  exit /b 1
)
start "" pythonw.exe "%GUI%"
