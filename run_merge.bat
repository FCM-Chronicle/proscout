@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [BecomeAScout] data\imports\*.csv 자동 연동 및 index.html 내장 실행 중...
if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe scripts\merge_data.py --embed-html
) else (
    python scripts\merge_data.py --embed-html
)
echo.
echo 완료! index.html 을 브라우저에서 열거나 새로고침하세요.
pause
