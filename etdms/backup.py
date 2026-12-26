"""Sao lưu và phục hồi CSDL SQLite (Bản 1). Dùng chung cho dòng lệnh và giao diện."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

REQUIRED_TABLES = {"test_session", "source_file", "measurement", "app_user"}


def backup_sqlite(db_path: str | Path, out: str | Path) -> Path:
    """Chép DB đang chạy ra file mới bằng sqlite backup API (an toàn khi DB đang mở).
    out là thư mục (tự đặt tên theo thời gian) hoặc đường dẫn file .db."""
    out = Path(out)
    dest = out if out.suffix.lower() == ".db" else out / f"etdms_{datetime.now():%Y%m%d_%H%M%S}.db"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as s, sqlite3.connect(dest) as t:
        s.backup(t)
    return dest


def check_sqlite_backup(path: str | Path) -> str | None:
    """Kiểm tra file sao lưu. Trả về chuỗi lỗi, hoặc None nếu dùng được."""
    p = Path(path)
    if not p.is_file():
        return f"Không tìm thấy file: {p}"
    with open(p, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            return "File không phải CSDL SQLite"
    try:
        with sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True) as c:
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return "File sao lưu bị hỏng (integrity_check không đạt)"
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError as e:
        return f"Không đọc được file: {e}"
    if not REQUIRED_TABLES <= tables:
        return f"File sao lưu thiếu bảng: {', '.join(sorted(REQUIRED_TABLES - tables))}"
    return None


def restore_sqlite_file(db_path: str | Path, src: str | Path, user: str | None) -> Path | None:
    """Giữ một bản DB hiện tại (bản an toàn), rồi chép bản sao lưu đè lên DB.
    Gọi engine.dispose() trước khi gọi hàm này. Trả về đường dẫn bản an toàn."""
    db_path, src = Path(db_path), Path(src)
    safety = None
    if db_path.exists():
        safety = db_path.with_name(f"{db_path.stem}_truoc_phuc_hoi_{datetime.now():%Y%m%d_%H%M%S}.db")
        with sqlite3.connect(db_path) as s, sqlite3.connect(safety) as d:
            s.backup(d)
    with sqlite3.connect(src) as s, sqlite3.connect(db_path) as d:
        s.backup(d)
    with sqlite3.connect(db_path) as d:
        d.execute("INSERT INTO audit_log (at, username, action, detail) VALUES (?,?,?,?)",
                  (datetime.now().isoformat(" "), user, "restore",
                   json.dumps({"from": src.name, "safety": safety.name if safety else None}, ensure_ascii=False)))
    return safety


# Bản cũ chưa bật khóa ngoại: import --force xóa source_file nhưng để lại dòng con. SQLite dùng lại id vừa xóa,
# nên dòng cũ hoặc mồ côi (không còn file), hoặc nằm lẫn với dòng mới của cùng file (trùng cột và số dòng).
_STALE = {
    "measurement": "source_file_id, raw_name, row_no",
    "validation_issue": "source_file_id, level, rule, column_name, row_no, message",
}


def _stale_where(table: str) -> str:
    return (f"source_file_id NOT IN (SELECT id FROM source_file) "
            f"OR id NOT IN (SELECT MAX(id) FROM {table} GROUP BY {_STALE[table]})")


def count_stale_rows(conn) -> dict[str, int]:
    return {t: conn.execute(text(f"SELECT COUNT(*) FROM {t} WHERE {_stale_where(t)}")).scalar() for t in _STALE}


def delete_stale_rows(conn) -> None:
    """Xóa dòng mồ côi và dòng trùng, giữ dòng ghi sau cùng. Sao lưu DB trước khi gọi."""
    for t in _STALE:
        conn.execute(text(f"DELETE FROM {t} WHERE {_stale_where(t)}"))
