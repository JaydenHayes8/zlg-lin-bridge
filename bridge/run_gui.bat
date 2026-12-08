@echo off
cd /d "%~dp0"
python -m zlg_lin_bridge.gui
if errorlevel 1 pause
