@echo off
setlocal
set "WS=%~dp0.."
set "PY=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -B "%WS%\scripts\launch_milo_control_room.py" --workspace "%WS%" --port 8770 --ensure-supervisor
