@echo off
setlocal EnableExtensions DisableDelayedExpansion

pushd "%~dp0.." || exit /b 1
if exist ".runtime\update-dependencies" (
    call install.cmd --no-pause
    if errorlevel 1 goto install_failed
    del ".runtime\update-dependencies"
)
if not exist ".venv\Scripts\python.exe" (
    >&2 echo Local Python environment is missing. Run install.cmd first.
    popd
    exit /b 1
)

if not "%~1"=="" goto with_arguments
".venv\Scripts\python.exe" scripts\launch.py
goto finished

:with_arguments
".venv\Scripts\python.exe" main.py %*

:finished
set "WUWA_SCORE_EXIT=%errorlevel%"
popd
exit /b %WUWA_SCORE_EXIT%

:install_failed
popd
exit /b 1
