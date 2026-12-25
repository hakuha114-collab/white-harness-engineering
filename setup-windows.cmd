@echo off
setlocal DisableDelayedExpansion
set "script=%~dp0scripts\setup_codex.py"
py -3 -B -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>&1
if not errorlevel 1 (
    py -3 -B "%script%"
    goto finish
)
python -B -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>&1
if not errorlevel 1 (
    python -B "%script%"
    goto finish
)
set "bundled=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
"%bundled%" -B -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>&1
if not errorlevel 1 (
    "%bundled%" -B "%script%"
    goto finish
)
echo Please install Python 3.11 or later from https://www.python.org/downloads/ and retry.
pause
exit /b 1
:finish
set "result=%errorlevel%"
pause
exit /b %result%
