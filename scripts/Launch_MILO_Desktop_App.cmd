@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "WS=E:\MILO\dev_workspaces\_tmp_unified_dev"
set "PY=C:\Users\j08da\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe"
if not exist "%PY%" set "PY=C:\Users\j08da\AppData\Local\Python\pythoncore-3.14-64\python.exe"
"%PY%" -B "%WS%\scripts\launch_milo_control_room.py" --workspace "%WS%" --port 8770 --ensure-supervisor
endlocal
