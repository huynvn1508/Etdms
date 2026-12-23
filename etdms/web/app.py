"""Phần máy chủ của giao diện desktop: Flask chạy cục bộ + trang HTML trong thư mục static.

Không chạy file này trực tiếp: dùng  python -m etdms.desktop  (hoặc file exe), chương trình
tự chọn cổng trống, chỉ nghe trên 127.0.0.1 và mở cửa sổ ứng dụng.
Mọi API kiểm tra đăng nhập và quyền theo vai trò giống bản dòng lệnh (etdms/auth.py).
"""
import csv
import io
import os
import secrets
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path

import pandas as pd
from flask import Flask, jsonify, request, send_from_directory, session
from sqlalchemy import delete, func, select, text

from .. import assembly as asm
from .. import auth, config, models, query, report
from ..models import (AppUser, AuditLog, Component, Measurement, Parameter, ParameterAlias, SourceFile, TestSession,
                      ValidationIssue)
from ..backup import backup_sqlite, check_sqlite_backup, restore_sqlite_file
from ..paths import resource_dir
from ..pipeline import import_file
from ..scan import scan_folder, session_code_for
from ..standardize import norm_alias, norm_unit

STATIC = resource_dir() / "web" / "static"     # đúng cả khi chạy mã nguồn lẫn exe
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 ** 3   # cho phép tải lên file log tới 2 GB
ENGINE = models.get_engine(config.DB_URL)
models.init_db(ENGINE)                         # lần chạy đầu: tạo bảng
SF = models.make_session_factory(ENGINE)
PICK_FOLDER = None                             # cửa sổ desktop gán hàm chọn thư mục (xem desktop.py)
SCANS: dict[str, dict] = {}          # kết quả quét đang chờ Update, theo mã quét


def _secret_key() -> bytes:
    """Khóa ký cookie phiên, tạo 1 lần và giữ cạnh DB."""
    if os.environ.get("ETDMS_SECRET"):
        return os.environ["ETDMS_SECRET"].encode()
    p = Path(config.SECRET_FILE)
    if not p.exists():
        p.write_text(secrets.token_hex(32))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    return p.read_text().strip().encode()


app.secret_key = _secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=8 * 3600)


# ---------- Bảo vệ máy chủ cục bộ ----------
@app.before_request
def _only_local():
    """Chỉ phục vụ yêu cầu gửi tới 127.0.0.1/localhost. Trang web lạ trỏ tên miền về 127.0.0.1
    (DNS rebinding) sẽ có Host khác và bị từ chối."""
    host = (request.host or "").split(":")[0]
    if host not in ("127.0.0.1", "localhost"):
        return jsonify(error="Chỉ truy cập từ máy này"), 403


@app.after_request
def _no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


# ---------- Tiện ích ----------
class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


@app.errorhandler(ApiError)
def _api_err(e):
    return jsonify(error=str(e)), e.code


@app.errorhandler(asm.AssemblyError)
def _asm_err(e):
    return jsonify(error=str(e)), 400


def df_json(df: pd.DataFrame):
    if df is None or df.empty:
        return []
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            df[c] = df[c].dt.strftime("%Y-%m-%d %H:%M:%S")
    return df.astype(object).where(df.notna(), None).to_dict("records")


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    with SF() as db:
        u = db.get(AppUser, uid)
        return u if u and u.active else None


def need(perm):
    """Bắt buộc đăng nhập và có quyền perm."""
    def deco(fn):
        @wraps(fn)
        def inner(*a, **kw):
            u = current_user()
            if not u:
                raise ApiError("Chưa đăng nhập", 401)
            if perm not in auth.ROLE_PERMS.get(u.role, set()):
                raise ApiError(f"Tài khoản {u.username} ({u.role}) không có quyền này", 403)
            return fn(u, *a, **kw)
        return inner
    return deco


def log(user, action, **detail):
    with SF() as db, db.begin():
        db.add(AuditLog(username=user, action=action, detail=detail or None))


def body():
    return request.get_json(silent=True) or {}


def parse_date(s):
    for f in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, f)
        except (TypeError, ValueError):
            pass
    raise ApiError(f"Ngày không hợp lệ: {s}")


# ---------- Trang ----------
@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


# ---------- Đăng nhập ----------
@app.post("/api/login")
def api_login():
    b = body()
    with SF() as db:
        u = db.scalar(select(AppUser).where(AppUser.username == b.get("username", "")))
        # viewer vào thẳng không cần mật khẩu; engineer và admin phải đúng mật khẩu
        ok = u is not None and bool(u.active) and (not auth.needs_password(u.role)
                                                   or auth.verify_password(b.get("password", ""), u.password_hash))
    if not ok:
        log(b.get("username"), "login_failed")
        raise ApiError("Sai tài khoản hoặc mật khẩu", 401)
    session.clear()
    session.permanent = True
    session["uid"] = u.id
    log(u.username, "login")
    return api_me()


@app.post("/api/logout")
def api_logout():
    u = current_user()
    session.clear()
    if u:
        log(u.username, "logout")
    return jsonify(ok=True)


@app.get("/api/login_users")
def api_login_users():
    """Danh sách tài khoản cho màn hình đăng nhập (giống màn hình khóa Windows). Không có mật khẩu."""
    with SF() as db:
        return jsonify([{"username": x.username, "name": x.full_name or x.username, "role": x.role,
                         "no_password": not auth.needs_password(x.role)}
                        for x in db.scalars(select(AppUser).where(AppUser.active == 1).order_by(AppUser.username))])


LAST_PING: float | None = None          # lần cuối trang gửi tín hiệu (chế độ trình duyệt dùng để tự thoát)


@app.post("/api/ping")
def api_ping():
    """Trang đang mở gọi mỗi 15 giây. Không cần đăng nhập, không trả dữ liệu."""
    global LAST_PING
    import time
    LAST_PING = time.monotonic()
    return jsonify(ok=True)


@app.get("/api/me")
def api_me():
    u = current_user()
    if not u:
        with SF() as db:
            return jsonify(user=None, need_setup=not auth.has_users(db))
    return jsonify(user={"username": u.username, "name": u.full_name or u.username, "role": u.role,
                         "perms": sorted(auth.ROLE_PERMS[u.role])}, edition=config.EDITION,
                   db=ENGINE.url.render_as_string(hide_password=True))


@app.post("/api/setup")
def api_setup():
    """Lần chạy đầu tiên: tạo admin. Chỉ chạy được khi DB chưa có tài khoản nào."""
    b = body()
    with SF() as db, db.begin():
        if auth.has_users(db):
            raise ApiError("Đã có tài khoản, không thể khởi tạo lại", 403)
        if len(b.get("password", "")) < 6 or not b.get("username"):
            raise ApiError("Cần tên tài khoản và mật khẩu từ 6 ký tự")
        db.add(AppUser(username=b["username"], full_name="Quản trị", role="admin",
                       password_hash=auth.hash_password(b["password"])))
    return api_login()


# ---------- Tổng quan ----------
@app.get("/api/summary")
@need("read")
def api_summary(u):
    with SF() as db:
        r = {"files": db.scalar(select(func.count(SourceFile.id))),
             "rows": db.scalar(select(func.coalesce(func.sum(SourceFile.n_rows), 0))),
             "values": db.scalar(select(func.count(Measurement.id))),
             "sessions": db.scalar(select(func.count(TestSession.id))),
             "params": db.scalar(select(func.count(Parameter.id))),
             "components": db.scalar(select(func.count(Component.id))),
             "issues": db.scalar(select(func.count(ValidationIssue.id)).where(ValidationIssue.level != "INFO"))}
    return jsonify(r)


# ---------- Quét động cơ, Update ----------
@app.post("/api/scan")
@need("scan")
def api_scan(u):
    b = body()
    folder, engine_code = (b.get("folder") or "").strip(), (b.get("engine") or "").strip().upper()
    if not folder or not Path(folder).is_dir():
        raise ApiError(f"Không tìm thấy thư mục: {folder}")
    if not engine_code:
        raise ApiError("Nhập số động cơ")
    with SF() as db:
        rows = scan_folder(db, folder, engine_code)
        out = []
        for i, r in enumerate(rows):
            chain = asm.chain_up(db, r.tag, r.first_ts) if r.tag and r.first_ts else []
            out.append({"i": i, "path": str(r.path), "rel": r.rel, "status": r.status, "tag": r.tag,
                        "candidates": r.candidates, "conflict": r.conflict, "reasons": r.reasons,
                        "first_ts": r.first_ts.strftime("%Y-%m-%d %H:%M") if r.first_ts else None, "chain": chain})
    sid = uuid.uuid4().hex
    SCANS[sid] = {"user": u.username, "engine": engine_code, "rows": rows, "at": datetime.now()}
    for k in [k for k, v in SCANS.items() if (datetime.now() - v["at"]).total_seconds() > 4 * 3600]:
        SCANS.pop(k, None)
    log(u.username, "scan", folder=folder, engine=engine_code, files=len(rows))
    return jsonify(scan_id=sid, engine=engine_code, rows=out)


@app.post("/api/chain")
@need("read")
def api_chain(u):
    b = body()
    with SF() as db:
        return jsonify(chain=asm.chain_up(db, b["tag"], parse_date(b["date"][:10])) if b.get("tag") and b.get("date") else [])


@app.post("/api/update")
@need("scan")
def api_update(u):
    b = body()
    sc = SCANS.get(b.get("scan_id"))
    if not sc:
        raise ApiError("Kết quả quét đã hết hạn, quét lại")
    results = []
    for it in b.get("items", []):
        r = sc["rows"][int(it["i"])]
        tag = (it.get("tag") or "").strip().upper()
        if r.status != "pending":
            results.append({"i": it["i"], "ok": False, "msg": "Không ở trạng thái chờ Update"})
            continue
        if not tag or tag not in r.candidates:
            results.append({"i": it["i"], "ok": False, "msg": f"Tag phải là một trong: {', '.join(r.candidates)}"})
            continue
        try:
            res = import_file(ENGINE, SF, r.path, session_code=session_code_for(r.path, tag), equipment_code=tag,
                              test_type="test", user=u.username, auto_params=True, source_path=r.path.resolve())
        except Exception as e:  # noqa: BLE001  1 file lỗi không chặn các file khác
            results.append({"i": it["i"], "ok": False, "msg": str(e)})
            continue
        ok = res["status"] == "imported"
        if ok:
            r.status, r.tag = "saved", tag
        results.append({"i": it["i"], "ok": ok, "tag": tag, "values": res.get("measurements", 0),
                        "msg": res.get("reason", "")})
    return jsonify(results=results)


@app.get("/api/scan_report")
@need("read")
def api_scan_report(u):
    """Báo cáo lỗi của lần quét: file CSV (mở được bằng Excel), đồng thời lưu vào data/reports."""
    sc = SCANS.get(request.args.get("scan_id"))
    if not sc:
        raise ApiError("Kết quả quét đã hết hạn, quét lại")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["file", "path", "ly_do"])
    for r in sc["rows"]:
        if r.status == "fail":
            w.writerow([r.path.name, str(r.path), "; ".join(r.reasons)])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")       # BOM để Excel đọc đúng tiếng Việt
    out = config.REPORT_DIR / f"bao_cao_loi_{sc['engine']}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    log(u.username, "scan_report", file=out.name)
    return jsonify(path=str(out), msg=f"Đã lưu báo cáo lỗi: {out}")


@app.post("/api/open_folder")
@need("read")
def api_open_folder(u):
    """Mở thư mục chứa file trong File Explorer. Chỉ cho các thư mục của chương trình."""
    p = Path(body().get("path") or config.DATA_DIR).resolve()
    allowed = [config.DATA_DIR.resolve(), Path(config.BACKUP_DIR).resolve()]
    if not any(p == a or a in p.parents for a in allowed):
        raise ApiError("Chỉ mở được thư mục dữ liệu của chương trình", 403)
    target = p if p.is_dir() else p.parent
    open_in_file_manager(target)
    return jsonify(path=str(target))


def open_in_file_manager(target: Path):
    """Mở thư mục bằng trình quản lý file của hệ điều hành: Explorer (Windows), Finder (macOS), xdg-open (Linux)."""
    if hasattr(os, "startfile"):
        os.startfile(target)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(target)])


@app.post("/api/pick_folder")
@need("read")
def api_pick_folder(u):
    """Mở hộp thoại chọn thư mục của hệ điều hành trên chính máy này."""
    if PICK_FOLDER is None:
        raise ApiError("Hộp thoại chọn thư mục chỉ có khi chạy bằng cửa sổ ứng dụng. Hãy dán đường dẫn vào ô.")
    return jsonify(folder=PICK_FOLDER() or "")


# ---------- Nhập file thủ công ----------
@app.post("/api/import")
@need("import")
def api_import(u):
    """Nhập các file được chọn trên giao diện vào lần thử chỉ định."""
    sess = (request.form.get("session") or "").strip()
    eq = (request.form.get("equipment") or "").strip().upper() or None
    if not sess:
        raise ApiError("Nhập mã lần thử")
    auto = request.form.get("auto", "1") == "1"
    out = []
    up = config.UPLOAD_DIR / datetime.now().strftime("%Y%m%d_%H%M%S")
    up.mkdir(parents=True, exist_ok=True)
    for f in request.files.getlist("files"):
        name = Path(f.filename or "file").name                    # bỏ phần thư mục, chống ghi ra ngoài
        dst = up / name
        f.save(dst)
        try:
            r = import_file(ENGINE, SF, dst, sess, eq, request.form.get("type") or "test", u.username, auto)
        except Exception as e:  # noqa: BLE001
            r = {"file": name, "status": "error", "reason": str(e)}
        out.append({k: r.get(k) for k in ("file", "status", "reason", "rows", "columns", "measurements",
                                           "new_parameters", "source_file_id")}
                   | {"errors": sum(1 for i in r.get("issues", []) if i["level"] == "ERROR"),
                      "warns": sum(1 for i in r.get("issues", []) if i["level"] == "WARN")})
    return jsonify(results=out)


@app.get("/api/files")
@need("read")
def api_files(u):
    df = pd.read_sql("""SELECT f.id, f.file_name, s.code AS session, e.code AS equipment, f.n_rows, f.n_columns,
                        f.imported_at, f.imported_by,
                        (SELECT COUNT(*) FROM validation_issue v WHERE v.source_file_id = f.id AND v.level='ERROR') AS errors,
                        (SELECT COUNT(*) FROM validation_issue v WHERE v.source_file_id = f.id AND v.level='WARN') AS warns
                        FROM source_file f JOIN test_session s ON s.id = f.session_id
                        LEFT JOIN equipment e ON e.id = s.equipment_id ORDER BY f.id DESC""", ENGINE)
    return jsonify(df_json(df))


# ---------- Lắp ghép ----------
@app.get("/api/components")
@need("read")
def api_components(u):
    with SF() as db:
        comps = {c.code for c in db.scalars(select(Component))}
        comps |= {e for (e,) in db.execute(text("SELECT code FROM equipment"))}
    return jsonify(sorted(comps))


@app.get("/api/asm")
@need("read")
def api_asm(u):
    code = (request.args.get("code") or "").strip().upper()
    t = parse_date(request.args["at"]) if request.args.get("at") else datetime.now()
    t_end = t.replace(hour=23, minute=59, second=59)
    param = request.args.get("param") or "ENGINE_TEMP"
    with SF() as db:
        chain, kids = asm.chain_up(db, code, t_end), asm.children_at(db, code, t_end)
        full = asm.chain_full(db, code, t_end)        # chuỗi đầy đủ cho mục Cập nhật lắp ghép
        h = asm.history(db, code)
        ss = asm.sessions_of(db, code)
        counts = {c: len(asm.sessions_of(db, c)) for c in chain + kids}
        cur_parent = asm.parent_at(db, code, datetime.now())
    st = pd.DataFrame()
    params = []
    if ss:
        codes = [s.code for s, _ in ss]
        params = query.params_of_sessions(ENGINE, codes)
        if param not in params and params:
            param = "ENGINE_TEMP" if "ENGINE_TEMP" in params else params[0]
        st = query.stats(ENGINE, params=[param], session=codes)
        cfg = {s.code: " → ".join(ch) for s, ch in ss}
        if not st.empty:
            st["chain"] = st["session"].map(cfg)
    return jsonify(code=code, chain=chain, full=full, kids=kids, counts=counts, parent=cur_parent, history=df_json(h),
                   param=param, params=params, stats=df_json(st))


@app.post("/api/asm")
@need("assembly")
def api_asm_set(u):
    """op: move (lắp/chuyển, mặc định), insert (chèn giữa lower và upper), replace, remove.
    Mỗi lệnh chạy trong một giao dịch: lỗi ở bước nào thì không ghi gì."""
    b = body()
    op, t = b.get("op") or "move", parse_date(b.get("date"))
    with SF() as db, db.begin():
        if op == "insert":
            msg = asm.insert_between(db, b.get("lower", ""), b.get("upper", ""), b.get("new", ""), t, u.username)
        elif op == "replace":
            msg = asm.replace_component(db, b.get("target", ""), b.get("new", ""), t, u.username)
        elif op == "remove":
            msg = asm.remove_component(db, b.get("target", ""), t, u.username)
        elif op == "move":
            msg = asm.set_parent(db, b.get("child", ""), b.get("parent") or None, t, u.username)
        else:
            raise ApiError(f"Thao tác không hợp lệ: {op}")
    return jsonify(msg=msg)


# ---------- Tra cứu, thống kê ----------
@app.get("/api/sessions")
@need("read")
def api_sessions(u):
    return jsonify(df_json(query.list_sessions(ENGINE)))


@app.get("/api/equipments")
@need("read")
def api_equipments(u):
    return jsonify([e for (e,) in ENGINE.connect().execute(text("SELECT code FROM equipment ORDER BY code"))])


@app.get("/api/params_of")
@need("read")
def api_params_of(u):
    eq = request.args.get("equipment") or None
    return jsonify(query.params_of_sessions(ENGINE, None, eq))


@app.get("/api/series")
@need("read")
def api_series(u):
    """Chuỗi giá trị của 1 thông số cho các lần thử, rút gọn còn tối đa ~1500 điểm mỗi lần thử."""
    param = request.args["param"]
    sessions = [s for s in request.args.get("sessions", "").split(",") if s]
    good = request.args.get("good", "1") == "1"
    eq = request.args.get("equipment") or None
    out = {}
    if sessions:
        df = query.query_measurements(ENGINE, limit=0, equipment=eq, session=sessions, params=[param], good_only=good)
        df = df[df["value_num"].notna()]
        for code, g in df.groupby("session"):
            g = g.sort_values(["ts", "row_no"])
            t0 = g["ts"].min()
            x = ((g["ts"] - t0).dt.total_seconds() / 60).fillna(g["row_no"] / 60.0)
            step = max(1, len(g) // 1500)
            out[code] = {"x": x.iloc[::step].round(3).tolist(), "y": g["value_num"].iloc[::step].round(6).tolist(),
                         "unit": g["unit"].dropna().iloc[0] if g["unit"].notna().any() else None}
    st = query.stats(ENGINE, params=[param], session=sessions, good_only=good) if sessions else pd.DataFrame()
    first = sessions[0] if sessions else None
    rows = query.query_measurements(ENGINE, limit=50, session=[first], params=[param]) if first else pd.DataFrame()
    return jsonify(series=out, stats=df_json(st), rows=df_json(rows))


@app.get("/api/compare")
@need("read")
def api_compare(u):
    df = query.compare_sessions(ENGINE, request.args["param"], None, request.args.get("equipment") or None)
    return jsonify(df_json(df))


@app.get("/api/export")
@need("read")
def api_export(u):
    kind = request.args.get("kind")
    if kind == "compare":
        df = query.compare_sessions(ENGINE, request.args["param"], None, request.args.get("equipment") or None)
    elif kind == "stats":
        sess = [s for s in request.args.get("sessions", "").split(",") if s]
        df = query.stats(ENGINE, params=[request.args["param"]], session=sess or None)
    elif kind == "issues":
        df = query.list_issues(ENGINE)
    else:
        raise ApiError("Loại xuất không hợp lệ")
    # Lưu vào data/export rồi trả đường dẫn (cửa sổ ứng dụng không cần hỏi chỗ tải về)
    out = Path(config.EXPORT_DIR) / f"{kind}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    report.export({kind: df}, out)
    log(u.username, "export", kind=kind, file=out.name)
    return jsonify(path=str(out), msg=f"Đã xuất: {out}")


@app.get("/api/issues")
@need("read")
def api_issues(u):
    fid = request.args.get("file_id", type=int)
    return jsonify(df_json(query.list_issues(ENGINE, fid)))


@app.delete("/api/sessions/<code>")
@need("delete")
def api_delete_session(u, code):
    with SF() as db, db.begin():
        s = db.scalar(select(TestSession).where(TestSession.code == code))
        if not s:
            raise ApiError("Không có lần thử này", 404)
        fids = [f.id for f in db.scalars(select(SourceFile).where(SourceFile.session_id == s.id))]
        n = db.execute(delete(Measurement).where(Measurement.session_id == s.id)).rowcount
        db.execute(delete(ValidationIssue).where(ValidationIssue.source_file_id.in_(fids)))
        db.execute(delete(SourceFile).where(SourceFile.session_id == s.id))
        db.delete(s)
        db.add(AuditLog(username=u.username, action="delete_session", object_id=code, detail={"measurements": n}))
    return jsonify(msg=f"Đã xóa {code}: {n} giá trị")


# ---------- Thông số chuẩn ----------
@app.get("/api/params")
@need("read")
def api_params(u):
    df = pd.read_sql("""SELECT p.code, p.name, p.std_unit, p.valid_min, p.valid_max, p.data_type,
                        GROUP_CONCAT(a.alias, ', ') AS aliases FROM parameter p
                        LEFT JOIN parameter_alias a ON a.parameter_id = p.id GROUP BY p.id ORDER BY p.code"""
                     if ENGINE.dialect.name == "sqlite" else
                     """SELECT p.code, p.name, p.std_unit, p.valid_min, p.valid_max, p.data_type,
                        STRING_AGG(a.alias, ', ') AS aliases FROM parameter p
                        LEFT JOIN parameter_alias a ON a.parameter_id = p.id GROUP BY p.id ORDER BY p.code""", ENGINE)
    conv = pd.read_sql("SELECT from_unit, to_unit, factor, \"offset\" FROM unit_conversion ORDER BY from_unit", ENGINE)
    return jsonify(params=df_json(df), conv=df_json(conv))


@app.post("/api/params")
@need("params")
def api_param_save(u):
    b = body()
    code = (b.get("code") or "").strip().upper()
    if not code:
        raise ApiError("Nhập mã thông số")
    with SF() as db, db.begin():
        p = db.scalar(select(Parameter).where(Parameter.code == code)) or Parameter(code=code, name=code)
        if b.get("unit"):
            p.std_unit = norm_unit(b["unit"])
        for k, attr in (("min", "valid_min"), ("max", "valid_max")):
            if b.get(k) not in (None, ""):
                setattr(p, attr, float(str(b[k]).replace(",", ".")))
        db.add(p)
        db.flush()
        if b.get("alias"):
            key = norm_alias(b["alias"])
            al = db.scalar(select(ParameterAlias).where(ParameterAlias.alias == key)) or ParameterAlias(alias=key)
            al.parameter_id = p.id
            db.add(al)
        db.add(AuditLog(username=u.username, action="param_upsert", object_id=code, detail=b))
    return jsonify(msg="Đã lưu, áp dụng cho các lần nhập sau")


# ---------- Tài khoản ----------
@app.get("/api/users")
@need("users")
def api_users(u):
    with SF() as db:
        return jsonify([{"username": x.username, "name": x.full_name, "role": x.role, "active": bool(x.active)}
                        for x in db.scalars(select(AppUser).order_by(AppUser.username))])


@app.post("/api/users")
@need("users")
def api_user_save(u):
    b = body()
    act = b.get("action")
    with SF() as db, db.begin():
        t = db.scalar(select(AppUser).where(AppUser.username == b.get("username")))
        if act == "add":
            if t:
                raise ApiError("Tài khoản đã có")
            if b.get("role") not in auth.ROLE_PERMS:
                raise ApiError("Vai trò không hợp lệ")
            if not b.get("username"):
                raise ApiError("Nhập tên tài khoản")
            pw = b.get("password") or ""
            if auth.needs_password(b["role"]) and len(pw) < 6:
                raise ApiError("Mật khẩu tối thiểu 6 ký tự")
            # viewer không dùng mật khẩu: không lưu gì, để sau này nâng quyền buộc phải đặt mật khẩu mới
            db.add(AppUser(username=b["username"], full_name=b.get("name"), role=b["role"],
                           password_hash=auth.hash_password(pw) if auth.needs_password(b["role"]) else None))
        else:
            if not t:
                raise ApiError("Không có tài khoản này", 404)
            if t.username == u.username:
                raise ApiError("Không tự đổi quyền, khóa hay đặt lại mật khẩu của chính mình ở đây")
            if act == "role" and b.get("role") in auth.ROLE_PERMS:
                # Nâng từ vai trò không mật khẩu (viewer) lên engineer/admin: bắt buộc đặt mật khẩu mới,
                # để không có tài khoản nào có quyền ghi mà đăng nhập không cần mật khẩu.
                if auth.needs_password(b["role"]) and not auth.needs_password(t.role):
                    if len(b.get("password") or "") < 6:
                        raise ApiError("Nâng quyền từ Viewer cần đặt mật khẩu mới từ 6 ký tự")
                    t.password_hash = auth.hash_password(b["password"])
                t.role = b["role"]
            elif act == "toggle":
                t.active = 0 if t.active else 1
            elif act == "password" and len(b.get("password", "")) >= 6:
                t.password_hash = auth.hash_password(b["password"])
            else:
                raise ApiError("Thao tác không hợp lệ")
        db.add(AuditLog(username=u.username, action="user_" + act, object_id=b.get("username"),
                        detail={"role": b.get("role")}))
    return jsonify(ok=True)


@app.post("/api/password")
@need("read")
def api_my_password(u):
    b = body()
    with SF() as db, db.begin():
        me = db.get(AppUser, u.id)
        if not auth.needs_password(me.role):
            raise ApiError("Tài khoản Viewer không dùng mật khẩu")
        if not auth.verify_password(b.get("old", ""), me.password_hash):
            raise ApiError("Mật khẩu cũ không đúng")
        if len(b.get("new", "")) < 6:
            raise ApiError("Mật khẩu mới tối thiểu 6 ký tự")
        me.password_hash = auth.hash_password(b["new"])
        db.add(AuditLog(username=u.username, action="change_password"))
    return jsonify(msg="Đã đổi mật khẩu")


# ---------- Nhật ký ----------
@app.get("/api/audit")
@need("read")
def api_audit(u):
    df = pd.read_sql("SELECT at, username, action, object_id, detail FROM audit_log ORDER BY id DESC LIMIT 500", ENGINE)
    df["detail"] = df["detail"].astype(str).replace({"None": "", "null": ""})
    return jsonify(df_json(df))


# ---------- Sao lưu, phục hồi ----------
@app.get("/api/backups")
@need("backup")
def api_backups(u):
    d = Path(request.args.get("dir") or config.BACKUP_DIR)
    files = sorted(d.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []
    return jsonify(dir=str(d.resolve()), files=[{"path": str(p.resolve()), "name": p.name, "size": p.stat().st_size,
                                                 "at": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}
                                                for p in files])


@app.post("/api/backup")
@need("backup")
def api_backup(u):
    if ENGINE.dialect.name != "sqlite":
        raise ApiError("Bản PostgreSQL: dùng chức năng sao lưu mã hóa")
    # Mặc định vào data/backup; có thể chỉ thư mục khác, vd ổ cứng ngoài E:\ETDMS_backup
    d = Path((body().get("dir") or "").strip() or config.BACKUP_DIR)
    try:
        dest = backup_sqlite(ENGINE.url.database, d)
    except OSError as e:
        raise ApiError(f"Không ghi được vào {d}: {e}")
    log(u.username, "backup", dest=str(dest))
    return jsonify(msg=f"Đã sao lưu: {dest}")


@app.post("/api/restore")
@need("restore")
def api_restore(u):
    if ENGINE.dialect.name != "sqlite":
        raise ApiError("Bản PostgreSQL: dùng chức năng phục hồi từ bản mã hóa")
    src = Path(body().get("path", ""))
    err = check_sqlite_backup(src)
    if err:
        raise ApiError(err)
    ENGINE.dispose()
    safety = restore_sqlite_file(ENGINE.url.database, src, u.username)
    SCANS.clear()
    session.clear()
    return jsonify(msg=f"Đã phục hồi từ {src.name}. Bản trước khi phục hồi: {Path(safety).name}. Đăng nhập lại.")
