@echo off
cd /d "%~dp0"
python -m zlg_lin_bridge.cli %*
pause
