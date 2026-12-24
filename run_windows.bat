@echo off
title ChartLab - Live Trading Chart
cd /d "%~dp0"
echo Starting ChartLab at http://localhost:8501
echo Keep this window open while using the chart.
py -m http.server 8501
pause
