"""Quy trình: File -> Import -> Parser -> Validation -> Standardization -> Database."""
import hashlib
import shutil
from pathlib import Path

import pandas as pd
from sqlalchemy import select

from . import config
from .filetime import start_time
from .models import AuditLog, Equipment, PendingColumn, SourceFile, TestSession, ValidationIssue
from .parsers import parse_file
from .standardize import Standardizer
from .validate import validate_table


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_or_create_session(db, session_code, equipment_code=None, test_type=None, operator=None):
    eq = None
    if equipment_code:
        eq = db.scalar(select(Equipment).where(Equipment.code == equipment_code))
        if eq is None:
            eq = Equipment(code=equipment_code)
            db.add(eq)
            db.flush()
    ts = db.scalar(select(TestSession).where(TestSession.code == session_code))
    # Chặn ghi nhầm thiết bị: lần thử đã thuộc thiết bị khác thì không gộp vào
    if ts is not None and eq is not None and ts.equipment_id not in (None, eq.id):
        raise ValueError(f"Lần thử {session_code} đã thuộc thiết bị khác, không ghi vào {equipment_code}")
    if ts is None:
        ts = TestSession(code=session_code, equipment_id=eq.id if eq else None,
                         test_type=test_type, operator=operator)
        db.add(ts)
        db.flush()
    return ts


def new_session_code(db, base: str, start=None) -> str:
    """Mã lần thử chưa dùng. Hai file khác nội dung nhưng trùng tên (vd log.csv của hai ngày) phải là hai
    lần thử riêng: mã sau thêm ngày giờ, vẫn trùng thì thêm số thứ tự."""
    base = base[:70]
    if start is not None and db.scalar(select(TestSession.id).where(TestSession.code == base)):
        base = f"{base}_{start:%Y%m%d_%H%M%S}"
    code, n = base, 1
    while db.scalar(select(TestSession.id).where(TestSession.code == code)):
        n += 1
        code = f"{base}_{n}"
    return code


def import_file(engine, SessionFactory, path, session_code, equipment_code=None, test_type=None,
                user=None, auto_params=False, force=False, source_path=None, start=None) -> dict:
    """Nhập 1 file. start: ngày giờ bắt đầu, dùng khi trong file không có cột thời gian đầy đủ.
    Trả về tóm tắt. Toàn bộ chạy trong 1 transaction: lỗi thì không ghi gì."""
    path = Path(path)
    digest = sha256_of(path)
    with SessionFactory() as db, db.begin():
        old = db.scalar(select(SourceFile).where(SourceFile.sha256 == digest))
        if old and not force:
            return {"file": path.name, "status": "skipped", "reason": f"đã nhập (source_file.id={old.id})"}
        if old and force:
            db.delete(old)
            db.flush()

        # 1. Parse
        pt = parse_file(path, start)
        # 2. Validate
        issues = validate_table(pt.df, pt.time_col) + pt.notes
        if any(i["level"] == "ERROR" and i["rule"] == "empty" for i in issues):
            return {"file": path.name, "status": "rejected", "issues": issues}
        # 3. Standardize
        sess = get_or_create_session(db, session_code, equipment_code, test_type, user)
        std = Standardizer(db)
        n_new = std.auto_create_parameters(pt.df, [c for c in pt.df.columns if c != pt.time_col], pt.units) \
            if auto_params else 0
        long_df, std_issues = std.to_long(pt.df, pt.units, pt.time_col)
        issues += std_issues
        pending = std.pending_columns(pt.df, pt.units, pt.time_col)      # cột lạ: lưu giá trị, chờ admin duyệt

        # 4. Lưu metadata file
        sf = SourceFile(session_id=sess.id, file_name=path.name, file_format=path.suffix.lstrip(".").lower(),
                        sha256=digest, size_bytes=path.stat().st_size, parser_name=pt.parser_name,
                        n_rows=len(pt.df), n_columns=len(pt.df.columns), raw_header=pt.columns_raw,
                        file_meta={**pt.meta, "source_path": str(source_path or path.resolve())}, imported_by=user)
        db.add(sf)
        db.flush()
        db.add_all(ValidationIssue(source_file_id=sf.id, **i) for i in issues)
        db.add_all(PendingColumn(source_file_id=sf.id, **c) for c in pending)

        # Cập nhật khoảng thời gian của phiên thử nghiệm
        t0 = t1 = None
        if not long_df.empty and long_df["ts"].notna().any():
            t0, t1 = long_df["ts"].min().to_pydatetime(), long_df["ts"].max().to_pydatetime()
        else:                                      # file không có cột thời gian: lấy ở đầu file hoặc tên file
            t0 = start or start_time(pt, path.stem)[0]
        if t0:
            sess.started_at = min(filter(None, [sess.started_at and sess.started_at.replace(tzinfo=None), t0]))
        if t1:
            sess.ended_at = max(filter(None, [sess.ended_at and sess.ended_at.replace(tzinfo=None), t1]))

        # 5. Ghi measurement theo lô, dùng chung connection của transaction
        if not long_df.empty:
            long_df.insert(0, "session_id", sess.id)
            long_df.insert(0, "source_file_id", sf.id)
            long_df["parameter_id"] = long_df["parameter_id"].astype("Int64")
            long_df["ts"] = pd.to_datetime(long_df["ts"])
            long_df.to_sql("measurement", db.connection(), if_exists="append", index=False,
                           chunksize=config.INSERT_CHUNK, method="multi" if engine.dialect.name == "postgresql" else None)

        # 6. Lưu bản sao file gốc vào kho (sau khi mọi bước trên thành công)
        if config.ARCHIVE_DIR:
            dst = Path(config.ARCHIVE_DIR) / digest[:2] / f"{digest}{path.suffix.lower()}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                shutil.copy2(path, dst)
            sf.file_meta = {**(sf.file_meta or {}), "archive_path": str(dst)}

        db.add(AuditLog(username=user, action="import", object_type="source_file", object_id=str(sf.id),
                        detail={"file": path.name, "session": session_code, "rows": len(pt.df),
                                "columns": len(pt.df.columns), "measurements": len(long_df),
                                "new_parameters": n_new, "pending_columns": len(pending)}))
    return {"file": path.name, "status": "imported", "source_file_id": sf.id, "rows": len(pt.df),
            "columns": len(pt.df.columns), "measurements": len(long_df), "new_parameters": n_new,
            "pending_columns": len(pending),
            "issues": issues}
