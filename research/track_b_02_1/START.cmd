@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONOPTIMIZE="
set "PYTHONPATH="
set "PYTHONNOUSERSITE="
set "PYLAUNCHER_ALLOW_INSTALL="
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" goto active
where py.exe >nul 2>nul
if not errorlevel 1 (
  py -3 -B -X utf8 -c "import openpyxl,pypdfium2" >nul 2>nul
  if not errorlevel 1 goto launcher
)
if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" goto bundled
where python.exe >nul 2>nul
if errorlevel 1 goto failed
python.exe -B -X utf8 run_all.py %*
goto done
:active
"%VIRTUAL_ENV%\Scripts\python.exe" -B -X utf8 run_all.py %*
goto done
:launcher
py -3 -B -X utf8 run_all.py %*
goto done
:bundled
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -B -X utf8 run_all.py %*
:done
if errorlevel 1 goto failed
if "%~1"=="" pause
exit /b 0
:failed
echo See README.md for setup and input folders.
if "%~1"=="" pause
exit /b 1
