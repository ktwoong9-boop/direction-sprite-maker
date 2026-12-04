@echo off
chcp 65001 > nul
cd /d "%~dp0"
python -m pip install -r requirements.txt -q
if errorlevel 1 (
  echo 패키지 설치에 실패했습니다. Python이 PATH에 있는지 확인하세요.
  pause
  exit /b 1
)
python main.py
if errorlevel 1 pause
