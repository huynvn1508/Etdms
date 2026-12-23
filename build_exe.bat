@echo off
rem ===== Đóng gói ETDMS Bản 1 thành file exe (chạy trên Windows) =====
rem Yêu cầu: đã cài Python 3.11+ (tick "Add Python to PATH" khi cài).
rem Lưu ý: PyInstaller XÓA toàn bộ dist\ETDMS trước khi build. Nếu đã dùng phần mềm tại đó,
rem thư mục dist\ETDMS\data (DB, sao lưu) được chuyển ra data_giu_lai\ trước khi build
rem và chuyển trả lại sau khi build xong. Build lỗi thì dữ liệu vẫn nằm an toàn trong data_giu_lai\.
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if exist data_giu_lai (
  echo Thu muc data_giu_lai da ton tai tu lan build truoc.
  echo Hay kiem tra va chep no ve dist\ETDMS\data hoac doi ten, roi chay lai.
  goto :loi
)
if exist dist\ETDMS\data (
  echo Chuyen du lieu dist\ETDMS\data ra data_giu_lai truoc khi build ...
  move dist\ETDMS\data data_giu_lai >nul || goto :loi
)

if not exist .venv (
  echo Tao moi truong ao .venv ...
  python -m venv .venv || goto :loi
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller || goto :loi
pyinstaller --noconfirm --clean ETDMS.spec || goto :loi

if exist data_giu_lai (
  echo Tra du lieu ve dist\ETDMS\data ...
  move data_giu_lai dist\ETDMS\data >nul || goto :loi
)
echo.
echo Xong. Phan mem nam o: dist\ETDMS\ETDMS.exe
echo Nen chep ca thu muc dist\ETDMS ra cho khac de dung (vd D:\ETDMS), khong dung truc tiep trong dist.
pause
exit /b 0
:loi
echo Co loi, xem thong bao phia tren.
if exist data_giu_lai echo Du lieu cu dang nam an toan trong thu muc data_giu_lai.
pause
exit /b 1
