@echo off
setlocal
pushd "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -X utf8 -m examples.mcp.engineering_demo --model
set "code=%errorlevel%"
popd
if /i not "%~1"=="--no-pause" pause
exit /b %code%
