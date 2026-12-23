# -*- mode: python ; coding: utf-8 -*-
# Cấu hình PyInstaller cho ETDMS Bản 1.  Đóng gói:  pyinstaller ETDMS.spec   (hoặc chạy build_exe.bat)
# Kết quả: dist\ETDMS\ETDMS.exe  (dạng thư mục: khởi động nhanh, dễ cập nhật)
# Dữ liệu được ghi vào dist\ETDMS\data\ cạnh file exe (xem etdms/paths.py).
from PyInstaller.utils.hooks import collect_submodules

hidden = (collect_submodules("etdms")              # các parser được nạp qua registry
          + collect_submodules("sqlalchemy.dialects.sqlite")
          + ["openpyxl", "webview"])

a = Analysis(
    ["run_etdms.py"],
    pathex=["."],
    datas=[("etdms/web/static", "etdms/web/static")],   # trang giao diện
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "psycopg", "psycopg2"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ETDMS",
    console=False,            # không hiện cửa sổ đen; nhật ký ghi vào data\etdms.log
    icon=None,                # đặt file .ico của bạn ở đây, vd "etdms.ico"
)
coll = COLLECT(exe, a.binaries, a.datas, name="ETDMS")
