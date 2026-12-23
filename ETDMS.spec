# -*- mode: python ; coding: utf-8 -*-
# Cấu hình PyInstaller cho ETDMS Bản 1.  Đóng gói:  pyinstaller ETDMS.spec   (hoặc chạy build_exe.bat)
# Kết quả Windows: dist\ETDMS\ETDMS.exe (dạng thư mục), dữ liệu ở dist\ETDMS\data\ cạnh exe.
# Kết quả macOS:   dist/ETDMS.app, dữ liệu ở ~/Library/Application Support/ETDMS (xem etdms/paths.py).
import sys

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

# macOS: gói thành ETDMS.app để mở bằng Finder như ứng dụng thường
if sys.platform == "darwin":
    from etdms import __version__
    app = BUNDLE(
        coll,
        name="ETDMS.app",
        icon=None,            # đặt file .icns ở đây nếu có
        bundle_identifier="local.etdms.desktop",
        version=__version__,
        info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "11.0"},
    )
