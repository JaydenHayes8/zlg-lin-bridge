@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   LIN bridge - environment setup
echo ============================================================

where python >nul 2>nul
if %errorlevel%==0 (
    python tools\setup_env.py %*
    goto :done
)

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 tools\setup_env.py %*
    goto :done
)

echo.
echo Python not found. Install Python 3.10+ (64-bit) first:
echo    https://www.python.org/downloads/windows/
echo Tick "Add python.exe to PATH" during installation.
echo.
pause
exit /b 1

:done
if errorlevel 1 pause
endlocal