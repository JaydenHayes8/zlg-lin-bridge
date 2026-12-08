@echo off
cd /d "%~dp0"
python tools\converter_sim.py %*
pause
