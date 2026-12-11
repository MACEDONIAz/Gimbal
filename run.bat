@echo off
py gimbal_cli.py %*
if errorlevel 1 pause
