@echo off
cd /d "%~dp0"
python check_signal.py
if "%1"=="" pause
