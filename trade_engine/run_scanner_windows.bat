@echo off
setlocal
cd /d "%~dp0"
echo Starting ChartLab BTC research scanner. Keep this window open.
py -3 live_scanner.py
pause
