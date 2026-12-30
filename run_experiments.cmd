@echo off
setlocal
pushd "%~dp0"
".venv\Scripts\python.exe" -m examples.spice.lm358b_gain
set "code=%errorlevel%"
popd
if /i not "%~1"=="--no-pause" pause
exit /b %code%
