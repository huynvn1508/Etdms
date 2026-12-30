"""Giao diện dòng lệnh. Chạy: python -m etdms <lệnh> --help

Mọi lệnh (trừ init-db lần đầu, login, logout) đều kiểm tra đăng nhập và quyền theo vai trò:
  viewer   : xem, tra cứu, xuất file
  admin    : + quét động cơ, Update vào DB, nhập file, cập nhật lắp ghép, thông số chuẩn, xóa lần thử, tài khoản, sao lưu, phục hồi
"""
import argparse
import getpass
import glob
import os
import sys
from datetime import datetime

import pandas as pd
from sqlalchemy import delete, select

from . import assembly as asm
from .codes import norm_code
from . import auth, config, models, query, report
from .models import (AppUser, AuditLog, Measurement, Parameter, ParameterAlias, SourceFile,
                     TestSession, UnitConversion, ValidationIssue)
from .pending import apply_aliases
from .pipeline import import_file
from .scan import copy_paths_to_clipboard, scan_folder, session_code_for, write_error_report
from .standardize import norm_alias, norm_unit

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 30)
pd.set_option("display.max_colwidth", 70)

# Quyền cần cho từng lệnh (None = không cần đăng nhập)
CMD_PERM = {
    "login": None, "logout": None, "whoami": None, "init-db": "users",
    "import": "import", "scan": "scan", "update": "scan",
    "param-add": "params", "alias-add": "params", "unit-add": "params",
    "params": "read", "sessions": "read", "issues": "read", "query": "read", "stats": "read", "compare": "read",
    "asm-set": "assembly", "asm-show": "read",
    "delete-session": "delete", "backup": "backup", "restore": "restore", "check-db": "delete",
    "user-add": "users", "user-role": "users", "user-disable": "users", "users": "users",
}


def _out(df: pd.DataFrame, args, sheet="data"):
    if getattr(args, "out", None):
        print("Đã xuất:", report.export({sheet: df}, args.out))
    else:
        print(df.to_string(index=False) if not df.empty else "(không có dữ liệu)")


def _flt(a):
    return dict(equipment=a.equipment, session=a.session, params=a.param,
                t_from=a.t_from, t_to=a.t_to, good_only=a.good_only)


def _password(prompt="Mật khẩu: ") -> str:
    return os.environ.get("ETDMS_PASSWORD") or getpass.getpass(prompt)


def _date(s: str) -> datetime:
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    raise SystemExit(f"Ngày không hợp lệ: {s} (dùng YYYY-MM-DD hoặc DD/MM/YYYY)")


def build_parser():
    ap = argparse.ArgumentParser(prog="etdms", description="Engineering Test Data Management System")
    ap.add_argument("--db", help="URL CSDL (mặc định lấy từ ETDMS_DB_URL hoặc data/etdms.db)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init-db", help="Tạo bảng; lần đầu tạo luôn tài khoản admin")
    p.add_argument("--admin", default="admin", help="Tên tài khoản admin đầu tiên")

    p = sub.add_parser("login", help="Đăng nhập (phiên 8 giờ)"); p.add_argument("username")
    sub.add_parser("logout", help="Đăng xuất")
    sub.add_parser("whoami", help="Tài khoản đang đăng nhập")

    # --- Quét động cơ theo flowchart ---
    p = sub.add_parser("scan", help="Quét thư mục theo số động cơ, chỉ xem trước, chưa lưu")
    p.add_argument("folder"); p.add_argument("--engine", required=True, help="Số động cơ, vd DC32")
    p.add_argument("--report-dir", default=None, help="Nơi ghi báo cáo lỗi CSV (mặc định data/reports)")
    p.add_argument("--copy", action="store_true", help="Đưa path các file lỗi vào clipboard")
    p = sub.add_parser("update", help="Chuẩn hóa và lưu vào DB các file đủ điều kiện (sau khi scan)")
    p.add_argument("folder"); p.add_argument("--engine", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--all", action="store_true", help="Update mọi file chờ (trừ file xung đột tag chưa chọn)")
    g.add_argument("--file", nargs="+", help="Path tương đối của file cần Update (như cột path của scan)")
    p.add_argument("--tag", nargs="*", default=[], help="Chọn tag cho file xung đột: PATH=DC33")

    p = sub.add_parser("import", help="Nhập trực tiếp file log vào một lần thử")
    p.add_argument("files", nargs="+")
    p.add_argument("--session", required=True, help="Mã lần thử nghiệm")
    p.add_argument("--equipment", help="Mã thiết bị / số động cơ")
    p.add_argument("--type", dest="test_type")
    p.add_argument("--auto-params", action="store_true", help="Duyệt luôn: tạo thông số cho cột lạ thay vì để chờ duyệt")
    p.add_argument("--force", action="store_true", help="Nhập lại file đã có (thay thế)")

    # --- Lắp ghép ---
    p = sub.add_parser("asm-set", help="Lắp CHILD vào PARENT từ ngày (PARENT là - để tháo ra)")
    p.add_argument("child"); p.add_argument("parent"); p.add_argument("--from", dest="date", required=True)
    p = sub.add_parser("asm-show", help="Chuỗi lắp ghép, lịch sử và data của một thành phần")
    p.add_argument("code"); p.add_argument("--at", help="Cấu hình tại ngày (mặc định hôm nay)")
    p.add_argument("--param", default="ENGINE_TEMP", help="Thông số để thống kê theo lần thử")
    p.add_argument("--out")

    # --- Danh mục ---
    p = sub.add_parser("param-add", help="Thêm/sửa thông số chuẩn")
    p.add_argument("code"); p.add_argument("--name"); p.add_argument("--unit")
    p.add_argument("--min", type=float); p.add_argument("--max", type=float)
    p.add_argument("--type", dest="data_type", default="float", choices=["float", "text"])
    p = sub.add_parser("alias-add", help="Ánh xạ tên cột gốc -> thông số chuẩn")
    p.add_argument("alias"); p.add_argument("param_code"); p.add_argument("--source-unit")
    p = sub.add_parser("unit-add", help="Quy tắc đổi đơn vị: std = value*factor + offset")
    p.add_argument("from_unit"); p.add_argument("to_unit")
    p.add_argument("--factor", type=float, default=1.0); p.add_argument("--offset", type=float, default=0.0)
    sub.add_parser("params", help="Danh mục thông số và alias")

    # --- Tra cứu ---
    p = sub.add_parser("sessions", help="Danh sách lần thử nghiệm"); p.add_argument("--out")
    p = sub.add_parser("issues", help="Kết quả kiểm tra dữ liệu")
    p.add_argument("--file-id", type=int); p.add_argument("--out")
    for name, hlp in (("query", "Truy xuất giá trị đo"), ("stats", "Thống kê Min/Max/Avg/Std")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--equipment"); p.add_argument("--session", nargs="*")
        p.add_argument("--param", nargs="*", help="Mã thông số chuẩn hoặc tên cột gốc")
        p.add_argument("--from", dest="t_from"); p.add_argument("--to", dest="t_to")
        p.add_argument("--good-only", action="store_true", help="Chỉ lấy giá trị quality=0")
        p.add_argument("--out", help="Xuất ra .xlsx hoặc .csv")
        if name == "query":
            p.add_argument("--limit", type=int, default=1000, help="0 = không giới hạn")
            p.add_argument("--wide", action="store_true", help="Xoay thành bảng rộng")
        else:
            p.add_argument("--overall", action="store_true", help="Gộp mọi phiên")
    p = sub.add_parser("compare", help="So sánh lịch sử 1 thông số giữa các lần thử nghiệm")
    p.add_argument("param"); p.add_argument("--session", nargs="*"); p.add_argument("--equipment")
    p.add_argument("--out")

    # --- Quản trị ---
    p = sub.add_parser("delete-session", help="Xóa một lần thử và data của nó (admin)")
    p.add_argument("code"); p.add_argument("--yes", action="store_true", help="Không hỏi lại")
    p = sub.add_parser("backup", help="Sao lưu CSDL SQLite"); p.add_argument("dest", nargs="?")
    p = sub.add_parser("restore", help="Phục hồi CSDL SQLite từ bản sao lưu (admin)")
    p.add_argument("backup_file"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("check-db", help="Tìm giá trị đo bị nhân đôi hoặc mồ côi do import --force của bản cũ (admin)")
    p.add_argument("--fix", action="store_true", help="Sao lưu DB rồi xóa các dòng thừa")
    p = sub.add_parser("user-add", help="Thêm tài khoản")
    p.add_argument("username"); p.add_argument("--role", default="viewer", choices=list(auth.ROLE_PERMS))
    p.add_argument("--full-name")
    p = sub.add_parser("user-role", help="Đổi vai trò"); p.add_argument("username")
    p.add_argument("role", choices=list(auth.ROLE_PERMS))
    p = sub.add_parser("user-disable", help="Khóa tài khoản"); p.add_argument("username")
    sub.add_parser("users", help="Danh sách tài khoản")
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    engine = models.get_engine(a.db)
    SF = models.make_session_factory(engine)
    try:
        run(a, engine, SF)
    except auth.AuthError as e:
        sys.exit(f"[TỪ CHỐI] {e}")
    except asm.AssemblyError as e:
        sys.exit(f"[LỖI LẮP GHÉP] {e}")


def run(a, engine, SF):
    # ---- Lệnh không cần đăng nhập ----
    if a.cmd == "init-db":
        models.init_db(engine)
        with SF() as db, db.begin():
            if auth.has_users(db):
                auth.require(db, "users")
            else:  # lần đầu: tạo admin
                pw = _password(f"Đặt mật khẩu cho {a.admin}: ")
                if len(pw) < auth.MIN_PASSWORD:
                    sys.exit(f"Mật khẩu tối thiểu {auth.MIN_PASSWORD} ký tự")
                db.add(AppUser(username=a.admin, full_name="Quản trị", role="admin", password_hash=auth.hash_password(pw)))
                print(f"Đã tạo tài khoản admin '{a.admin}'.")
            defaults = [("degF", "degC", 5 / 9, -32 * 5 / 9), ("K", "degC", 1, -273.15), ("bar", "kPa", 100, 0),
                        ("psi", "kPa", 6.894757, 0), ("MPa", "kPa", 1000, 0), ("mV", "V", 0.001, 0),
                        ("mA", "A", 0.001, 0), ("ms", "s", 0.001, 0), ("kW", "W", 1000, 0)]
            have = {(c.from_unit, c.to_unit) for c in db.scalars(select(UnitConversion))}
            db.add_all(UnitConversion(from_unit=f, to_unit=t, factor=k, offset=o)
                       for f, t, k, o in defaults if (f, t) not in have)
        print("Đã khởi tạo CSDL:", engine.url.render_as_string(hide_password=True))
        return
    if a.cmd == "login":
        try:
            with SF() as db, db.begin():
                u = auth.login(db, a.username, _password())
                print(f"Đã đăng nhập: {u.username} ({u.role}), hiệu lực {auth.SESSION_HOURS} giờ.")
        except auth.AuthError:
            with SF() as db, db.begin():   # ghi lại lần đăng nhập sai (transaction riêng)
                db.add(AuditLog(username=a.username, action="login_failed"))
            raise
        return
    if a.cmd == "logout":
        with SF() as db, db.begin():
            auth.logout(db)
        print("Đã đăng xuất.")
        return

    # ---- Các lệnh còn lại: kiểm tra quyền ----
    with SF() as db:
        if a.cmd == "whoami":
            u = auth.current_user(db)
            print(f"{u.username} ({u.role}). Quyền: {', '.join(sorted(auth.ROLE_PERMS[u.role]))}")
            return
        u = auth.require(db, CMD_PERM[a.cmd])
        user = u.username

    if a.cmd == "scan":
        with SF() as db:
            rows = scan_folder(db, a.folder, a.engine)
            out = []
            for r in rows:
                chain = " -> ".join(asm.chain_up(db, r.tag, r.first_ts)) if r.tag and r.first_ts else ""
                out.append({"path": r.rel, "trang_thai": {"exists": "Đã có trong DB", "fail": "Không đạt, bỏ qua",
                                                          "pending": "Chờ Update"}[r.status],
                            "tag": r.tag or ("CHỌN: " + "/".join(r.candidates) if r.conflict else ""),
                            "cau_hinh_luc_thu": chain,
                            "ghi_chu": "; ".join(r.reasons) or ("Xung đột tag" if r.conflict else "")})
        print(f"Số động cơ {norm_code(a.engine)}: {len(rows)} file khớp đúng mã.")
        print(pd.DataFrame(out).to_string(index=False) if out else "(không có file nào)")
        rep = write_error_report(rows, norm_code(a.engine), a.report_dir or config.REPORT_DIR)
        if rep:
            print("Báo cáo lỗi:", rep)
            if a.copy:
                print("Đã đưa path lỗi vào clipboard." if copy_paths_to_clipboard(rows) else "Không truy cập được clipboard.")
        n = sum(r.status == "pending" for r in rows)
        if n:
            print(f"{n} file chờ Update. Chạy: python -m etdms update \"{a.folder}\" --engine {a.engine} --all")

    elif a.cmd == "update":
        with SF() as db:
            rows = scan_folder(db, a.folder, a.engine)
        tags = dict(t.split("=", 1) for t in a.tag)
        picked = [r for r in rows if r.status == "pending" and (a.all or r.rel in (a.file or []))]
        if a.file:
            miss = set(a.file) - {r.rel for r in picked}
            for m in miss:
                print(f"[BỎ QUA] {m}: không ở trạng thái chờ Update (đã có, không đạt hoặc sai path)")
        for r in picked:
            tag = norm_code(tags.get(r.rel) or r.tag)
            if r.conflict and r.rel not in tags:
                print(f"[CHỜ CHỌN TAG] {r.rel}: path hoặc đầu file có {', '.join(r.candidates)}. "
                      f"Thêm --tag \"{r.rel}=<mã>\"")
                continue
            if tag not in r.candidates:
                print(f"[TỪ CHỐI] {r.rel}: tag {tag} không có trong path hoặc đầu file ({', '.join(r.candidates)})")
                continue
            try:
                res = import_file(engine, SF, r.path, session_code=session_code_for(r.path, tag), equipment_code=tag,
                                  test_type="test", user=user, source_path=r.path.resolve())
            except ValueError as e:      # vd lần thử đã thuộc thiết bị khác
                print(f"[TỪ CHỐI] {r.rel}: {e}")
                continue
            print(f"[{res['status']}] {r.rel} -> {tag}: {res.get('measurements', 0)} giá trị")

    elif a.cmd == "import":
        files = sorted({f for pat in a.files for f in (glob.glob(pat) or [pat])})
        for f in files:
            try:
                r = import_file(engine, SF, f, a.session, norm_code(a.equipment) or None, a.test_type, user, a.auto_params, a.force)
            except Exception as e:  # 1 file lỗi không chặn các file khác
                print(f"[LỖI] {f}: {e}", file=sys.stderr)
                continue
            iss = r.get("issues", [])
            cnt = {lv: sum(i["level"] == lv for i in iss) for lv in ("ERROR", "WARN", "INFO")}
            print(f"[{r['status']}] {r['file']}: {r.get('rows', '-')} dòng x {r.get('columns', '-')} cột, "
                  f"{r.get('measurements', 0)} giá trị, lỗi {cnt['ERROR']} / cảnh báo {cnt['WARN']}"
                  + (f" - {r['reason']}" if "reason" in r else ""))

    elif a.cmd == "asm-set":
        with SF() as db, db.begin():
            print(asm.set_parent(db, a.child, None if a.parent == "-" else a.parent, _date(a.date), user))

    elif a.cmd == "asm-show":
        t = _date(a.at) if a.at else datetime.now()
        code = norm_code(a.code)
        with SF() as db:
            chain, kids = asm.chain_up(db, code, t), asm.children_at(db, code, t)
            print(f"Cấu hình tại {t:%d/%m/%Y}: {' -> '.join(chain)}" + (f"   | đang chứa: {', '.join(kids)}" if kids else ""))
            h = asm.history(db, code)
            print("\nLịch sử lắp ghép:")
            print(h.to_string(index=False) if not h.empty else "(chưa có)")
            ss = asm.sessions_of(db, code)
        print(f"\nData thử nghiệm ({len(ss)} lần thử):")
        if ss:
            st = query.stats(engine, params=[a.param], session=[s.code for s, _ in ss])
            cfg = {s.code: " -> ".join(ch) for s, ch in ss}
            st["cau_hinh_luc_thu"] = st["session"].map(cfg)
            _out(st[["session", "started_at", "cau_hinh_luc_thu", "parameter", "unit", "n", "min", "max", "mean", "std"]],
                 a, "asm")

    elif a.cmd == "param-add":
        with SF() as db, db.begin():
            p = db.scalar(select(Parameter).where(Parameter.code == a.code)) or Parameter(code=a.code)
            p.name = a.name or p.name; p.std_unit = norm_unit(a.unit) or p.std_unit
            p.valid_min = a.min if a.min is not None else p.valid_min
            p.valid_max = a.max if a.max is not None else p.valid_max
            p.data_type = a.data_type
            db.add(p)
            db.add(AuditLog(username=user, action="param_upsert", object_type="parameter", object_id=a.code))
        print("OK")

    elif a.cmd == "alias-add":
        with SF() as db, db.begin():
            p = db.scalar(select(Parameter).where(Parameter.code == a.param_code))
            if not p:
                sys.exit(f"Không có thông số {a.param_code}. Tạo bằng param-add trước.")
            key = norm_alias(a.alias)
            al = db.scalar(select(ParameterAlias).where(ParameterAlias.alias == key)) or ParameterAlias(alias=key)
            al.parameter_id, al.source_unit = p.id, norm_unit(a.source_unit)
            db.add(al)
            db.flush()
            errs = apply_aliases(db)
            db.add(AuditLog(username=user, action="map_alias", object_type="parameter_alias", object_id=key,
                            detail={"parameter": a.param_code}))
        print("\n".join(["OK (áp dụng cho cột đang chờ duyệt và các lần nhập sau)", *errs]))

    elif a.cmd == "unit-add":
        with SF() as db, db.begin():
            db.add(UnitConversion(from_unit=norm_unit(a.from_unit), to_unit=norm_unit(a.to_unit),
                                  factor=a.factor, offset=a.offset))
            db.add(AuditLog(username=user, action="unit_add", detail={"from": a.from_unit, "to": a.to_unit}))
        print("OK")

    elif a.cmd == "params":
        df = pd.read_sql("""SELECT p.code, p.name, p.std_unit, p.valid_min, p.valid_max, a.alias, a.source_unit
                            FROM parameter p LEFT JOIN parameter_alias a ON a.parameter_id = p.id
                            ORDER BY p.code""", engine)
        print(df.to_string(index=False))
    elif a.cmd == "sessions":
        _out(query.list_sessions(engine), a, "sessions")
    elif a.cmd == "issues":
        _out(query.list_issues(engine, a.file_id), a, "issues")
    elif a.cmd == "query":
        _out(query.query_measurements(engine, limit=a.limit, wide=a.wide, **_flt(a)), a, "measurements")
    elif a.cmd == "stats":
        _out(query.stats(engine, group_by_session=not a.overall, **_flt(a)), a, "stats")
    elif a.cmd == "compare":
        _out(query.compare_sessions(engine, a.param, a.session, a.equipment), a, "compare")

    elif a.cmd == "delete-session":
        with SF() as db, db.begin():
            s = db.scalar(select(TestSession).where(TestSession.code == a.code))
            if not s:
                sys.exit(f"Không có lần thử {a.code}")
            if not a.yes and input(f"Xóa lần thử {a.code} và toàn bộ data? Gõ đúng mã để xác nhận: ") != a.code:
                sys.exit("Đã hủy.")
            fids = [f.id for f in db.scalars(select(SourceFile).where(SourceFile.session_id == s.id))]
            n = db.execute(delete(Measurement).where(Measurement.session_id == s.id)).rowcount
            db.execute(delete(ValidationIssue).where(ValidationIssue.source_file_id.in_(fids)))
            db.execute(delete(SourceFile).where(SourceFile.session_id == s.id))
            db.delete(s)
            db.add(AuditLog(username=user, action="delete_session", object_type="test_session", object_id=a.code,
                            detail={"measurements": n, "files": len(fids)}))
        print(f"Đã xóa {a.code}: {n} giá trị, {len(fids)} file. Quét lại để nhập lại nếu cần.")

    elif a.cmd == "backup":
        if engine.dialect.name != "sqlite":
            sys.exit("PostgreSQL: dùng pg_dump -Fc etdms > etdms_YYYYMMDD.dump")
        from .backup import backup_sqlite
        # Sao lưu an toàn kể cả khi đang có kết nối khác; mặc định vào data/backup
        dest = backup_sqlite(engine.url.database, a.dest or config.BACKUP_DIR)
        with SF() as db, db.begin():
            db.add(AuditLog(username=user, action="backup", detail={"dest": str(dest)}))
        print("Đã sao lưu:", dest)

    elif a.cmd == "restore":
        if engine.dialect.name != "sqlite":
            sys.exit("PostgreSQL: dùng pg_restore -c -d etdms etdms_YYYYMMDD.dump")
        restore_sqlite(engine, a.backup_file, user, a.yes)

    elif a.cmd == "check-db":
        if engine.dialect.name != "sqlite":
            sys.exit("Lệnh này chỉ dành cho SQLite")
        from .backup import backup_sqlite, delete_stale_rows, count_stale_rows
        with engine.connect() as c:
            n = count_stale_rows(c)
        print(f"Dòng thừa: {n['measurement']} giá trị đo, {n['validation_issue']} kết quả kiểm tra.")
        if a.fix and any(n.values()):
            print("Đã sao lưu:", backup_sqlite(engine.url.database, config.BACKUP_DIR))
            with SF() as db, db.begin():
                delete_stale_rows(db.connection())
                db.add(AuditLog(username=user, action="check_db_fix", detail=n))
            print("Đã xóa các dòng thừa.")
        elif any(n.values()):
            print("Chạy lại với --fix để sao lưu rồi xóa.")

    elif a.cmd == "user-add":
        pw = _password(f"Mật khẩu cho {a.username}: ")
        if len(pw) < auth.MIN_PASSWORD:
            sys.exit(f"Mật khẩu tối thiểu {auth.MIN_PASSWORD} ký tự")
        with SF() as db, db.begin():
            db.add(AppUser(username=a.username, full_name=a.full_name, role=a.role, password_hash=auth.hash_password(pw)))
            db.add(AuditLog(username=user, action="user_add", object_type="app_user", object_id=a.username,
                            detail={"role": a.role}))
        print("OK")
    elif a.cmd in ("user-role", "user-disable"):
        with SF() as db, db.begin():
            t = db.scalar(select(AppUser).where(AppUser.username == a.username))
            if not t:
                sys.exit("Không có tài khoản này")
            if t.username == user:
                sys.exit("Không tự đổi quyền hay khóa chính mình")
            if a.cmd == "user-role":
                t.role = a.role
            else:
                t.active = 0
            db.add(AuditLog(username=user, action=a.cmd.replace("-", "_"), object_id=a.username,
                            detail={"role": getattr(a, "role", None)}))
        print("OK")
    elif a.cmd == "users":
        print(pd.read_sql("SELECT username, full_name, role, active FROM app_user ORDER BY username", engine)
              .to_string(index=False))


def restore_sqlite(engine, backup_file, user, yes=False):
    """Phục hồi: kiểm tra bản sao lưu, chép DB hiện tại ra bản an toàn, rồi chép bản sao lưu vào."""
    from .backup import check_sqlite_backup, restore_sqlite_file
    err = check_sqlite_backup(backup_file)
    if err:
        sys.exit(err)
    cur = engine.url.database
    if not yes and input(f"Ghi đè {cur} bằng {backup_file}? Dữ liệu nhập sau thời điểm sao lưu sẽ mất. Gõ YES: ") != "YES":
        sys.exit("Đã hủy.")
    engine.dispose()
    safety = restore_sqlite_file(cur, backup_file, user)
    print(f"Đã phục hồi từ {backup_file}. Bản DB trước khi phục hồi: {safety}")
    print("Các file nhập sau thời điểm sao lưu: chạy lại scan và update để nhập lại. Phiên đăng nhập có thể cần đăng nhập lại.")


if __name__ == "__main__":
    main()
