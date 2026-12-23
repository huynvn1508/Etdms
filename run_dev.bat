@echo off
rem Chạy ETDMS từ mã nguồn (không cần đóng gói), dữ liệu ghi vào thư mục data\ ở đây
chcp 65001 >nul
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
python -m etdms.desktop
