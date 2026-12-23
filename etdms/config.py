"""Cấu hình chung.

Mọi dữ liệu ghi ra nằm trong DATA_DIR (xem etdms/paths.py):
  data/etdms.db         CSDL SQLite (Bản 1)
  data/archive/         bản sao bất biến của file log gốc, đặt tên theo sha256
  data/backup/          các bản sao lưu DB
  data/export/          file Excel xuất ra
  data/reports/         báo cáo lỗi khi quét
  data/uploads/         file nhập bằng cách chọn file trên giao diện
  data/secret.key       khóa ký cookie phiên đăng nhập của giao diện
  data/etdms.log        nhật ký chạy chương trình

Đổi CSDL bằng biến môi trường ETDMS_DB_URL, ví dụ
  postgresql+psycopg://user:pass@host:5432/etdms   (dành cho Bản 2)
"""
import os
from pathlib import Path

from .paths import data_dir

EDITION = 1                                  # Bản 1: một máy, SQLite không mã hóa
DATA_DIR = data_dir()

DB_FILE = DATA_DIR / "etdms.db"
DB_URL = os.environ.get("ETDMS_DB_URL", f"sqlite:///{DB_FILE.as_posix()}")

# Số dòng ghi mỗi lô khi insert measurement (bảng dài, có thể hàng triệu dòng)
INSERT_CHUNK = int(os.environ.get("ETDMS_INSERT_CHUNK", "50000"))

# Tên cột được coi là thời gian (so khớp không phân biệt hoa thường)
TIME_COLUMN_HINTS = ("timestamp", "time", "datetime", "date_time", "date", "thoi_gian", "thoigian")

# Kho lưu file gốc. Đặt ETDMS_ARCHIVE_DIR rỗng để tắt.
ARCHIVE_DIR = os.environ.get("ETDMS_ARCHIVE_DIR", str(DATA_DIR / "archive"))

BACKUP_DIR = Path(os.environ.get("ETDMS_BACKUP_DIR", DATA_DIR / "backup"))
EXPORT_DIR = DATA_DIR / "export"
REPORT_DIR = DATA_DIR / "reports"
UPLOAD_DIR = DATA_DIR / "uploads"
SECRET_FILE = DATA_DIR / "secret.key"
LOG_FILE = DATA_DIR / "etdms.log"

# Giao diện desktop: chỉ nghe trên máy này. Cổng 0 = tự chọn cổng trống.
HOST = "127.0.0.1"
PORT = int(os.environ.get("ETDMS_PORT", "0"))
