@echo off
setlocal EnableExtensions DisableDelayedExpansion

pushd "%~dp0.." || exit /b 1
set "PYTHON=.venv\Scripts\python.exe"
if exist ".runtime\update-dependencies" goto install
if not exist "%PYTHON%" goto install
"%PYTHON%" -I scripts\check_dependencies.py
if "%errorlevel%"=="0" goto launch

:install
call install.cmd --no-pause
if not "%errorlevel%"=="0" goto install_failed
"%PYTHON%" -I scripts\check_dependencies.py
if not "%errorlevel%"=="0" goto install_failed
if exist ".runtime\update-dependencies" del ".runtime\update-dependencies"

:launch
if not "%~1"=="" goto with_arguments
"%PYTHON%" scripts\launch.py
if not "%errorlevel%"=="0" goto launch_failed
goto finished

:with_arguments
"%PYTHON%" main.py %*

:finished
set "WUWA_SCORE_EXIT=%errorlevel%"
popd
exit /b %WUWA_SCORE_EXIT%

:install_failed
echo Installation failed. Check your connection and folder permissions, then retry. 1>&2
goto help

:launch_failed
echo Startup failed. 1>&2
:help
if exist "cache\startup.log" echo Log: cache\startup.log 1>&2
echo Help: https://wuwa.icehe.life/wuwa-score 1>&2
echo Report: https://github.com/IceHe/wuwa-score/issues 1>&2
popd
exit /b 1
