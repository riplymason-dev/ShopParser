@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import bs4, requests, flask, openpyxl, lxml" 2>nul || (
  echo Устанавливаю зависимости...
  python -m pip install -r requirements.txt
)
python shop_parser.py
pause
