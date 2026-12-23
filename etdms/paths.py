"""Đường dẫn dùng chung, chạy đúng cả khi chạy từ mã nguồn và khi đã đóng gói exe (PyInstaller).

- resource_dir(): nơi chứa tài nguyên chỉ đọc đi kèm chương trình (trang giao diện static/).
  Khi đóng gói, PyInstaller giải nén vào thư mục tạm sys._MEIPASS, nên không được ghi dữ liệu vào đây.
- data_dir(): nơi ghi dữ liệu (DB, kho file gốc, sao lưu, file xuất, nhật ký).
  Thứ tự ưu tiên:
    1. Biến môi trường ETDMS_DATA_DIR.
    2. Khi chạy exe: thư mục "data" cạnh file exe (dễ chép đi cùng phần mềm).
       Nếu thư mục đó không ghi được (vd exe đặt trong C:\\Program Files) thì dùng %LOCALAPPDATA%\\ETDMS.
    3. Khi chạy mã nguồn: thư mục "data" trong thư mục đang đứng (cwd).
"""
import os
import sys
from pathlib import Path

APP_NAME = "ETDMS"


def is_frozen() -> bool:
    """True khi đang chạy từ file exe do PyInstaller tạo."""
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Thư mục gói etdms (chứa web/static). Khi đóng gói là sys._MEIPASS/etdms."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "etdms"
    return Path(__file__).resolve().parent


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".ghi_thu"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


def _user_data_dir() -> Path:
    """Thư mục dữ liệu riêng của người dùng khi không ghi được cạnh chương trình.
    Windows: %LOCALAPPDATA%\\ETDMS. macOS: ~/Library/Application Support/ETDMS. Linux: ~/.local/share/ETDMS."""
    if os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return base / APP_NAME


def data_dir() -> Path:
    env = os.environ.get("ETDMS_DATA_DIR")
    if env:
        d = Path(env).expanduser()
    elif is_frozen() and sys.platform == "darwin":
        # macOS: không ghi vào trong ETDMS.app (thay app khi cập nhật sẽ mất dữ liệu, và app tải về
        # thường bị chạy ở vị trí chỉ đọc). Dùng ~/Library/Application Support/ETDMS.
        d = _user_data_dir()
    elif is_frozen():
        d = Path(sys.executable).resolve().parent / "data"
        if not _writable(d):
            d = _user_data_dir()
    else:
        d = Path.cwd() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()
