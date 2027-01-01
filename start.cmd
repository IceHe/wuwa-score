@echo off
setlocal
call "%~dp0scripts\run.cmd" %*
set "WUWA_SCORE_EXIT=%errorlevel%"
if not "%WUWA_SCORE_EXIT%"=="0" if "%~1"=="" pause
exit /b %WUWA_SCORE_EXIT%
