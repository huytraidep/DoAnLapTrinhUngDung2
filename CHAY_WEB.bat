@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Chatbot RAG - Nho ngu canh hoi thoai / Lich su SQL
echo Mo web: http://localhost:3000
python web.py
pause
