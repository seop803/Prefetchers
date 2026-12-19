@echo off
setlocal EnableExtensions
rem ======================================================================
rem  PrefetchLab weekend launcher (double-click to start).
rem  Runs inside WSL: doctor -> run/resume -> collect+validate -> report
rem                   -> export -> (opt-in) publish -> final status.
rem  Usage: run_weekend.bat [plan] [budget] [workers]
rem    e.g. run_weekend.bat experiments/pilot.yaml 8h 2
rem  Blocks idle sleep while running (tools\keep_awake.pyw, needs Windows Python);
rem  no Windows power settings are changed.
rem  See research/weekend_runs.md (sleep/hibernate caveats).
rem ======================================================================

rem ---- configuration (edit these) ----
set "WSL_DISTRO=Ubuntu"
set "REPO=/home/ankoon/project/ChampSim"
set "PLAN=experiments/EXP-001.yaml"
set "BUDGET=36h"
set "WORKERS=2"

if not "%~1"=="" set "PLAN=%~1"
if not "%~2"=="" set "BUDGET=%~2"
if not "%~3"=="" set "WORKERS=%~3"

title PrefetchLab - %PLAN%
echo [PrefetchLab] distro=%WSL_DISTRO%  repo=%REPO%
echo [PrefetchLab] plan=%PLAN%  budget=%BUDGET%  workers=%WORKERS%
echo [PrefetchLab] Keep this window open. Ctrl+C once: finish running jobs, then stop.
echo [PrefetchLab] Ctrl+C twice: stop now (interrupted jobs rerun on next start).
echo [PrefetchLab] Manual sleep, closing the lid or battery power can still pause the run.
echo.

where wsl.exe >nul 2>&1
if errorlevel 1 (
  echo [ERROR] wsl.exe not found. Install/enable WSL first.
  set "RC=10"
  goto :report
)

rem The helper exits when AWAKE_FLAG is deleted or this window is closed.
set "AWAKE=\\wsl.localhost\%WSL_DISTRO%%REPO:/=\%\tools\keep_awake.pyw"
set "AWAKE_FLAG=%TEMP%\prefetchlab-awake-%RANDOM%%RANDOM%.flag"
where pythonw.exe >nul 2>&1
if errorlevel 1 (
  echo [WARNING] pythonw.exe not found: idle sleep is NOT blocked.
) else (
  echo running>"%AWAKE_FLAG%"
  start "" /b pythonw.exe "%AWAKE%" --while-file "%AWAKE_FLAG%"
)

wsl.exe -d %WSL_DISTRO% --exec bash -lc "cd '%REPO%' || exit 11; mkdir -p .prefetchlab/logs; LOG=.prefetchlab/logs/weekend-$(date +%%Y%%m%%d-%%H%%M%%S).log; echo '[PrefetchLab] log:' %REPO%/$LOG; set -o pipefail; python3 -u lab.py weekend --plan '%PLAN%' --budget '%BUDGET%' --workers '%WORKERS%' 2>&1 | tee $LOG; rc=$?; python3 lab.py archive-log --file $LOG; exit $rc"
set "RC=%ERRORLEVEL%"
if exist "%AWAKE_FLAG%" del "%AWAKE_FLAG%"

:report
echo.
echo ======================================================================
if "%RC%"=="0"  echo  RESULT: COMPLETE - all jobs done, data validated, report generated.
if "%RC%"=="1"  echo  RESULT: FINISHED WITH FAILED JOBS - see log; "lab.py retry" to rerun.
if "%RC%"=="2"  echo  RESULT: ABORTED - environment/config problem (doctor). See messages above.
if "%RC%"=="3"  echo  RESULT: NOT STARTED - another PrefetchLab runner is active.
if "%RC%"=="4"  echo  RESULT: INCOMPLETE - budget/stop reached. Run this file again to resume.
if "%RC%"=="5"  echo  RESULT: VALIDATION OR POST-PROCESSING FAILED - simulations are kept, do not use the report. See log.
if "%RC%"=="6"  echo  RESULT: PUBLISH FAILED OR BLOCKED - local results are kept. See log.
if "%RC%"=="10" echo  RESULT: WSL NOT AVAILABLE.
if "%RC%"=="11" echo  RESULT: REPOSITORY PATH NOT FOUND IN WSL: %REPO%
set "UNKNOWN=1"
for %%R in (0 1 2 3 4 5 6 10 11) do if "%RC%"=="%%R" set "UNKNOWN="
if defined UNKNOWN echo  RESULT: FAILED - unexpected exit code. See log.
echo  exit code %RC%   (log: %REPO%/.prefetchlab/logs/, copy in export_dir\logs)
echo ======================================================================
pause
exit /b %RC%
