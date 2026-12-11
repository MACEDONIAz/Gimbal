@echo off
py switchboard_cli.py %*
if errorlevel 1 pause
