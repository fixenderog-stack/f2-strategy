@echo off
rem Start F2 + F3 live-timing recorders (leave running all day — idle costs
rem nothing, frames only flow during sessions). Logs -> data\recordings\*.jsonl
cd /d "%~dp0"
start "F2 recorder" /min cmd /k python -m f2strat record --series F2
start "F3 recorder" /min cmd /k python -m f2strat record --series F3
echo Recorders started (two minimized windows). Close those windows to stop.
pause
