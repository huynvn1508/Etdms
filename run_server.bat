@echo off
rem Chạy máy chủ ETDMS cho mạng LAN từ mã nguồn, dữ liệu ghi vào thư mục data\ ở đây
chcp 65001 >nul
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
python -m etdms.server %*
pause
