@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
python ses_tetik.py
pause
