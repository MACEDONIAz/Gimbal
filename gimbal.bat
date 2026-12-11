@echo off
py "%~dp0gimbal_cli.py" %*
if errorlevel 1 pause