@echo off
rem Starts the Square impact replay and opens the viewer. Close this window to stop it.
cd /d "%~dp0"
python replay_server.py
pause
