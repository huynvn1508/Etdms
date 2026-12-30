"""Phần máy chủ của giao diện desktop: Flask chạy cục bộ + trang HTML trong thư mục static.

Không chạy file này trực tiếp: dùng  python -m etdms.desktop  (hoặc file exe), chương trình
tự chọn cổng trống, chỉ nghe trên 127.0.0.1 và mở cửa sổ ứng dụng.
Mọi API kiểm tra đăng nhập và quyền theo vai trò giống bản dòng lệnh (etdms/auth.py).
"""
import csv
import io
import json
import logging
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

import pandas as pd
from flask import Flask, jsonify, request, send_from_directory, session
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import OperationalError

from .. import assembly as asm
from .. import auth, config, models, parts, query, report
from ..codes import ascii_dc, norm_code
from ..models import (AppUser, AuditLog, Component, Measurement, Parameter, ParameterAlias, PendingColumn, SourceFile,
                      TestSession, ValidationIssue)
from ..backup import backup_sqlite, check_sqlite_backup, restore_sqlite_file
from ..filetime import start_time
from ..parsers import _REGISTRY as SUPPORTED
from ..parsers import parse_file
from ..pending import apply_aliases, approve, list_pending
from ..paths import resource_dir
from ..pipeline import import_file, new_session_code, sha256_of
from ..scan import check_conditions, scan_folder, session_code_for
from ..standardize import norm_alias, norm_unit
from ..validate import validate_table

STATIC = resource_dir() / "web" / "static"     # đúng cả khi chạy mã nguồn lẫn exe
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 ** 3   # cho phép tải lên file log tới 2 GB
ENGINE = models.get_engine(config.DB_URL)
models.init_db(ENGINE)                         # lần chạy đầu: tạo bảng
SF = models.make_session_factory(ENGINE)
auth.drop_engineer_role(SF)                    # DB cũ còn vai trò engineer: chuyển thành viewer
PICK_FOLDER = None                             # cửa sổ desktop gán hàm chọn thư mục (xem desktop.py)
SCANS: dict[str, dict] = {}          # kết quả quét đang chờ Update, theo mã quét
SERVER_MODE = False                  # True khi chạy máy chủ LAN (xem server.py)
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}       # địa chỉ được phép dùng để mở trang; server.py thêm địa chỉ LAN
WRITE_LOCK = threading.Lock()        # nhập file và phục hồi DB xếp hàng, mỗi lúc một việc
MAX_JSON = 1024 * 1024               # yêu cầu thường tối đa 1 MB; chỉ nhập file mới được lớn hơn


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
app.config.update(SESSION_COOKIE_NAME="etdms_session", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=8 * 3600)


# ---------- Bảo vệ máy chủ ----------
@app.before_request
def _guard():
    """Chỉ phục vụ yêu cầu gửi tới đúng địa chỉ của máy chủ. Trang web lạ trỏ tên miền về máy này
    (DNS rebinding) sẽ có Host khác và bị từ chối. Lệnh ghi phải xuất phát từ chính trang này."""
    if (request.host or "").split(":")[0].lower() not in ALLOWED_HOSTS:
        return jsonify(error="Địa chỉ truy cập không hợp lệ"), 403
    origin = request.headers.get("Origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc.lower() != request.host.lower():
        return jsonify(error="Yêu cầu đến từ trang khác"), 403
    if request.path != "/api/import_check" and (request.content_length or 0) > MAX_JSON:
        return jsonify(error="Yêu cầu quá lớn"), 413


def is_local() -> bool:
    """True khi người dùng ngồi tại chính máy chạy chương trình."""
    return request.remote_addr in ("127.0.0.1", "::1")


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


@app.errorhandler(OperationalError)
def _db_err(e):
    logging.getLogger("etdms").exception("Lỗi CSDL")
    if "locked" in str(e.orig):
        return jsonify(error="CSDL đang bận ghi dữ liệu, thử lại sau ít phút"), 503
    return jsonify(error="Lỗi CSDL, xem nhật ký etdms.log"), 500


@app.errorhandler(asm.AssemblyError)
@app.errorhandler(parts.PartError)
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


# Phiên đăng nhập giữ trong bộ nhớ máy chủ; cookie chỉ mang mã phiên ngẫu nhiên. Nhờ vậy hủy phiên có hiệu lực
# ngay, và người có secret.key cũng không tự tạo được phiên. Khởi động lại chương trình thì phải đăng nhập lại.
LOGINS: dict[str, tuple[int, float]] = {}        # mã phiên -> (id tài khoản, hết hạn)
SESSION_SECONDS = auth.SESSION_HOURS * 3600


def start_session(uid: int) -> None:
    now = time.time()
    for k in [k for k, (_, exp) in list(LOGINS.items()) if exp < now]:
        LOGINS.pop(k, None)
    end_session()
    sid = secrets.token_urlsafe(32)
    LOGINS[sid] = (uid, now + SESSION_SECONDS)
    session.permanent = True
    session["sid"] = sid


def end_session() -> None:
    LOGINS.pop(session.get("sid"), None)
    session.clear()


def revoke_user(uid: int) -> None:
    """Hủy mọi phiên của một tài khoản (đổi mật khẩu, đổi vai trò, khóa)."""
    for k in [k for k, (i, _) in list(LOGINS.items()) if i == uid]:
        LOGINS.pop(k, None)


# Chống dò mật khẩu: sai MAX_FAILS lần liên tiếp thì khóa cặp (máy, tài khoản) đó LOCK_SECONDS giây.
# Tính theo từng máy để người khác không cố ý nhập sai làm admin bị khóa.
MAX_FAILS, LOCK_SECONDS = 5, 300
FAILS: dict[tuple, tuple[int, float]] = {}       # (IP, tài khoản) -> (số lần sai, lúc sai gần nhất)
FAILS_LOCK = threading.Lock()


def _reserve_attempt(key) -> None:
    """Tính trước lần thử này là sai rồi mới kiểm tra mật khẩu, để gửi nhiều yêu cầu cùng lúc không lách được."""
    now = time.monotonic()
    with FAILS_LOCK:
        for k in [k for k, (_, at) in FAILS.items() if now - at > LOCK_SECONDS]:
            del FAILS[k]
        n, at = FAILS.get(key, (0, now))
        if n >= MAX_FAILS:
            raise ApiError(f"Nhập sai quá {MAX_FAILS} lần. Thử lại sau {int(LOCK_SECONDS - (now - at)) // 60 + 1} phút", 429)
        FAILS[key] = (n + 1, now)


def current_user():
    uid, exp = LOGINS.get(session.get("sid"), (None, 0))
    if not uid or exp < time.time():
        return None
    with SF() as db:
        u = db.get(AppUser, uid)
        return u if u and u.active else None


def user_perms(u) -> set[str]:
    """Quyền của tài khoản trên máy đang dùng: LOCAL_PERMS chỉ có khi ngồi tại máy chủ."""
    perms = auth.ROLE_PERMS.get(u.role, set())
    return perms if is_local() else perms - auth.LOCAL_PERMS


def need(perm):
    """Bắt buộc đăng nhập và có quyền perm. Quyền trong auth.LOCAL_PERMS còn bắt buộc ngồi tại máy chủ."""
    def deco(fn):
        @wraps(fn)
        def inner(*a, **kw):
            u = current_user()
            if not u:
                raise ApiError("Chưa đăng nhập", 401)
            if perm not in auth.ROLE_PERMS.get(u.role, set()):
                raise ApiError(f"Tài khoản {u.username} ({u.role}) không có quyền này", 403)
            if perm not in user_perms(u):
                port = urlsplit(request.host_url).port
                raise ApiError("Xóa lần thử và phục hồi chỉ làm được tại máy chủ. Trên máy chủ, mở "
                               f"{request.scheme}://127.0.0.1{f':{port}' if port else ''}/", 403)
            return fn(u, *a, **kw)
        return inner
    return deco


AUDIT_Q: queue.Queue = queue.Queue()


def _audit_worker():
    while True:
        row = AUDIT_Q.get()
        try:
            while True:
                try:
                    with SF() as db, db.begin():
                        db.add(AuditLog(**row))
                    break
                except OperationalError as e:            # DB đang bận nhập file lớn: chờ rồi ghi lại
                    if "locked" not in str(e.orig):
                        raise
                    time.sleep(1)
        except Exception:  # noqa: BLE001 - không để lỗi một dòng làm dừng luồng ghi nhật ký
            logging.getLogger("etdms").exception("Không ghi được nhật ký: %s", row)
        finally:
            AUDIT_Q.task_done()


threading.Thread(target=_audit_worker, daemon=True, name="audit").start()


def log(user, action, **detail):
    """Ghi nhật ký ở luồng nền, để đăng nhập, xuất file không phải chờ khi admin đang nhập file lớn."""
    AUDIT_Q.put(dict(at=models.utcnow(), username=str(user or "")[:100], action=action, detail=detail or None))


def flush_audit(timeout: float = 10) -> None:
    end = time.monotonic() + timeout
    while AUDIT_Q.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.02)


def body():
    b = request.get_json(silent=True)
    return b if isinstance(b, dict) else {}


def file_result(path: Path):
    """Bản một máy: báo đường dẫn file vừa lưu. Máy chủ LAN: đưa link để trình duyệt tải file về máy người dùng."""
    if SERVER_MODE:
        return jsonify(url=f"/api/download/{path.parent.name}/{path.name}", msg=f"Đang tải {path.name}")
    return jsonify(path=str(path), msg=f"Đã lưu: {path}")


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
    name, pw = str(b.get("username") or "")[:100], str(b.get("password") or "")
    key = (request.remote_addr, name)
    _reserve_attempt(key)
    with SF() as db:
        u = db.scalar(select(AppUser).where(AppUser.username == name))
        # viewer vào thẳng không cần mật khẩu; admin phải đúng mật khẩu
        ok = u is not None and bool(u.active) and (not auth.needs_password(u.role)
                                                   or auth.verify_password(pw, u.password_hash))
    if not ok:
        log(name, "login_failed", ip=request.remote_addr)
        raise ApiError("Sai tài khoản hoặc mật khẩu", 401)
    with FAILS_LOCK:
        FAILS.pop(key, None)
    start_session(u.id)
    log(u.username, "login", ip=request.remote_addr)
    return api_me()


@app.post("/api/logout")
def api_logout():
    u = current_user()
    end_session()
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
    LAST_PING = time.monotonic()
    return jsonify(ok=True)


@app.get("/api/me")
def api_me():
    u = current_user()
    if not u:
        with SF() as db:
            return jsonify(user=None, need_setup=not auth.has_users(db), min_password=auth.MIN_PASSWORD)
    return jsonify(user={"username": u.username, "name": u.full_name or u.username, "role": u.role,
                         "perms": sorted(user_perms(u))}, edition=config.EDITION,
                   server=SERVER_MODE, local=is_local(), min_password=auth.MIN_PASSWORD,
                   db=ENGINE.url.render_as_string(hide_password=True) if not SERVER_MODE or u.role == "admin" else None)


@app.post("/api/setup")
def api_setup():
    """Lần chạy đầu tiên: tạo admin. Chỉ chạy được khi DB chưa có tài khoản nào."""
    b = body()
    if not is_local():
        raise ApiError("Máy chủ chưa có tài khoản. Hãy tạo tài khoản quản trị ngay tại máy chủ", 403)
    with SF() as db, db.begin():
        if auth.has_users(db):
            raise ApiError("Đã có tài khoản, không thể khởi tạo lại", 403)
        if len(b.get("password", "")) < auth.MIN_PASSWORD or not b.get("username"):
            raise ApiError(f"Cần tên tài khoản và mật khẩu từ {auth.MIN_PASSWORD} ký tự")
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
             "pending": db.scalar(select(func.count(func.distinct(PendingColumn.alias)))),
             "components": db.scalar(select(func.count(Component.id))),
             "issues": db.scalar(select(func.count(ValidationIssue.id)).where(ValidationIssue.level != "INFO"))}
    return jsonify(r)


# ---------- Quét động cơ, Update ----------
@app.post("/api/scan")
@need("scan")
def api_scan(u):
    b = body()
    folder, engine_code = (b.get("folder") or "").strip(), norm_code(b.get("engine"))
    if not folder or not Path(folder).is_dir():
        raise ApiError(f"Không tìm thấy thư mục: {folder}")
    if not engine_code:
        raise ApiError("Nhập số động cơ")
    if not re.fullmatch(r"[\w-]{1,50}", engine_code):      # mã này còn dùng để đặt tên file báo cáo
        raise ApiError("Số động cơ chỉ gồm chữ, số, dấu - và _")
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
        tag = norm_code(it.get("tag"))
        if r.status != "pending":
            results.append({"i": it["i"], "ok": False, "msg": "Không ở trạng thái chờ Update"})
            continue
        if not tag or tag not in r.candidates:
            results.append({"i": it["i"], "ok": False, "msg": f"Tag phải là một trong: {', '.join(r.candidates)}"})
            continue
        try:
            with WRITE_LOCK:
                res = import_file(ENGINE, SF, r.path, session_code=session_code_for(r.path, tag), equipment_code=tag,
                                  test_type="test", user=u.username, source_path=r.path.resolve())
        except Exception as e:  # noqa: BLE001  1 file lỗi không chặn các file khác
            results.append({"i": it["i"], "ok": False, "msg": str(e)})
            continue
        ok = res["status"] == "imported"
        if ok:
            r.status, r.tag = "saved", tag
        results.append({"i": it["i"], "ok": ok, "tag": tag, "values": res.get("measurements", 0),
                        "pending_columns": res.get("pending_columns", 0),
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
    return file_result(out)


@app.get("/api/download/<kind>/<name>")
@need("read")
def api_download(u, kind, name):
    """Tải file đã xuất (export) hoặc báo cáo lỗi (reports) về máy người dùng."""
    folder = {d.name: d for d in (Path(config.EXPORT_DIR), Path(config.REPORT_DIR))}.get(kind)
    if folder is None:
        raise ApiError("Không có file này", 404)
    return send_from_directory(folder, name, as_attachment=True)      # tự chặn ../


@app.post("/api/open_folder")
@need("read")
def api_open_folder(u):
    """Mở thư mục chứa file trong File Explorer. Chỉ cho các thư mục của chương trình."""
    if not is_local():
        raise ApiError("Chỉ mở được thư mục khi ngồi tại máy chủ", 403)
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
# Hai bước: chọn file -> /api/import_check đọc thử và tự lấy ngày giờ -> người dùng nhập mã linh kiện
# -> /api/import ghi vào CSDL. Mỗi yêu cầu một file, để một file lỗi không ảnh hưởng các file khác.
STAGED: dict[str, dict] = {}         # file đã tải lên, chờ nhập
STAGED_SECONDS = 4 * 3600
TEST_TYPES = ("test", "operation", "maintenance")


def _drop_staged(token: str) -> None:
    st = STAGED.pop(token, None)
    if st:
        shutil.rmtree(st["path"].parent, ignore_errors=True)


def _my_staged(u, token) -> dict:
    st = STAGED.get(str(token or ""))
    if not st or st["user"] != u.username:
        raise ApiError("File chờ nhập đã hết hạn, chọn lại file")
    return st


def parse_minute(s) -> datetime | None:
    """Ngày giờ từ trình duyệt (2026-01-10T08:30 hoặc có giây). Trống hoặc sai thì None."""
    try:
        t = datetime.fromisoformat(str(s)).replace(tzinfo=None)
    except ValueError:
        return None
    return t if 1990 <= t.year <= 2099 else None


@app.post("/api/import_check")
@need("import")
def api_import_check(u):
    """Nhận 1 file, đọc thử, trả về ngày giờ tự lấy được. Chưa ghi gì vào CSDL."""
    f = request.files.get("file")
    if f is None:
        raise ApiError("Chưa chọn file")
    for k in [k for k, v in list(STAGED.items()) if time.time() - v["at"] > STAGED_SECONDS]:
        _drop_staged(k)
    name = Path((f.filename or "file").replace("\\", "/")).name or "file"     # bỏ phần thư mục, chống ghi ra ngoài
    token = uuid.uuid4().hex
    dst = config.UPLOAD_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{token[:8]}" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    STAGED[token] = {"user": u.username, "path": dst, "at": time.time()}
    try:
        f.save(dst)
        if not dst.stat().st_size:
            raise ValueError("File rỗng")
        with SF() as db:
            old = db.execute(select(TestSession.code).join(SourceFile, SourceFile.session_id == TestSession.id)
                             .where(SourceFile.sha256 == sha256_of(dst))).scalar()
        if old:
            _drop_staged(token)
            return jsonify(file=name, status="skipped", reason=f"Đã có trong DB, lần thử {old}")
        pt = parse_file(dst)
        if pt.df.empty:
            raise ValueError("File không có dòng dữ liệu")
    except Exception as e:  # noqa: BLE001
        _drop_staged(token)
        return jsonify(file=name, status="error", reason=str(e))
    start, src = start_time(pt, dst.stem, parse_minute(request.form.get("mtime")))
    # Các mã xuất hiện trong tên file, đầu file: giao diện dùng để cảnh báo khi mã nhập vào khác với file
    text_ = ascii_dc(" ".join([dst.stem, *(pt.meta.get("header_comments") or [])])).upper()
    codes = sorted(set(re.findall(r"(?<![A-Z0-9])[A-Z]{1,6}\d{1,6}(?![A-Z0-9])", text_)))
    return jsonify(file=name, status="ready", token=token, rows=len(pt.df), columns=len(pt.df.columns),
                   start=start.isoformat(timespec="seconds") if start else None, start_source=src, codes=codes)


@app.post("/api/import_cancel")
@need("import")
def api_import_cancel(u):
    """Bỏ file đang chờ nhập."""
    token = body().get("token")
    _my_staged(u, token)
    _drop_staged(token)
    return jsonify(ok=True)


@app.post("/api/import")
@need("import")
def api_import(u):
    """Ghi 1 file đã kiểm tra vào CSDL. Mỗi file là một lần thử, mã lần thử lấy theo tên file."""
    b = body()
    st = _my_staged(u, b.get("token"))
    eq = norm_code(str(b.get("equipment") or ""))
    if not re.fullmatch(r"[\w-]{1,50}", eq):
        raise ApiError("Mã linh kiện chỉ gồm chữ, số, dấu - và _" if eq else "Nhập mã linh kiện")
    start = parse_minute(b.get("start"))
    if b.get("start") and start is None:
        raise ApiError("Ngày giờ không hợp lệ")
    typ = b.get("type") if b.get("type") in TEST_TYPES else "test"
    path = st["path"]
    try:
        with WRITE_LOCK:
            with SF() as db:
                code = new_session_code(db, session_code_for(path, eq), start)
            r = import_file(ENGINE, SF, path, code, eq, typ, u.username, start=start)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("etdms").exception("Không nhập được %s", path.name)
        return jsonify(file=path.name, status="error", reason=str(e))      # giữ file chờ để nhập lại được
    if r["status"] == "imported":
        STAGED.pop(b["token"], None)
    else:
        _drop_staged(b["token"])
    return jsonify({k: r.get(k) for k in ("file", "status", "reason", "rows", "columns", "measurements",
                                          "pending_columns", "source_file_id")}
                   | {"session": code, "equipment": eq,
                      "errors": sum(1 for i in r.get("issues", []) if i["level"] == "ERROR"),
                      "warns": sum(1 for i in r.get("issues", []) if i["level"] == "WARN")})


FILES_SQL = """SELECT f.id, f.file_name, s.code AS session, e.code AS equipment, f.n_rows, f.n_columns,
               f.imported_at, f.imported_by,
               (SELECT COUNT(*) FROM validation_issue v WHERE v.source_file_id = f.id AND v.level='ERROR') AS errors,
               (SELECT COUNT(*) FROM validation_issue v WHERE v.source_file_id = f.id AND v.level='WARN') AS warns
               FROM source_file f JOIN test_session s ON s.id = f.session_id
               LEFT JOIN equipment e ON e.id = s.equipment_id"""


@app.get("/api/files")
@need("read")
def api_files(u):
    return jsonify(df_json(pd.read_sql(FILES_SQL + " ORDER BY f.id DESC", ENGINE)))


# ---------- Kiểm tra một file theo đường dẫn ----------
def _saved_check(fid: int, **extra):
    f = df_json(pd.read_sql(text(FILES_SQL + " WHERE f.id = :id"), ENGINE, params={"id": fid}))[0]
    return jsonify(saved=True, file=f, issues=df_json(query.list_issues(ENGINE, fid)), reasons=[], **extra)


@app.post("/api/check_path")
@need("read")
def api_check_path(u):
    """Dán đường dẫn file: đã có trong CSDL thì trả kết quả đã lưu, chưa có thì đọc và kiểm tra tại chỗ, không ghi gì.
    Trên máy chủ LAN chỉ admin được đọc file theo đường dẫn; viewer chỉ tra được file đã có trong CSDL,
    để không dò được file khác trên máy chủ."""
    # "Copy as path" của Windows bọc đường dẫn trong dấu ngoặc kép
    raw = str(body().get("path") or "").strip().strip("\"'").strip()
    if not raw:
        raise ApiError("Dán đường dẫn file")
    may_read = not SERVER_MODE or "scan" in auth.ROLE_PERMS[u.role]
    p = Path(raw)
    try:
        exists = may_read and p.is_file()
    except (OSError, ValueError):                 # đường dẫn quá dài, có ký tự không hợp lệ
        exists = False
    if exists:
        if p.suffix.lower().lstrip(".") in SUPPORTED:
            try:
                sha = sha256_of(p)
            except OSError as e:
                raise ApiError(f"Không đọc được file: {e.strerror or e}") from e
            with SF() as db:
                fid = db.scalar(select(SourceFile.id).where(SourceFile.sha256 == sha))
            if fid:
                return _saved_check(fid, matched="content")
        reasons, pt = check_conditions(p)
        issues = validate_table(pt.df, pt.time_col) + pt.notes if pt else []
        order = {"ERROR": 0, "WARN": 1}
        return jsonify(saved=False, reasons=reasons, issues=sorted(issues, key=lambda i: order.get(i["level"], 2)),
                       file={"file_name": p.name, "n_rows": len(pt.df) if pt else None,
                             "n_columns": len(pt.df.columns) if pt else None})
    # Không đọc được file: tra đường dẫn gốc, rồi tên file, trong CSDL
    norm = lambda s: str(s or "").replace("\\", "/").casefold()  # noqa: E731
    with SF() as db:
        known = db.execute(select(SourceFile.id, SourceFile.file_name, SourceFile.file_meta).order_by(SourceFile.id.desc())).all()
    for fid, _, meta in known:
        if norm((meta or {}).get("source_path")) == norm(raw):
            return _saved_check(fid, matched="path")
    same = [fid for fid, name, _ in known if norm(name) == norm(PureWindowsPath(raw).name)]
    if same:
        return _saved_check(same[0], matched="name", same_name=len(same))
    if not may_read:
        raise ApiError("File này chưa có trong CSDL. Cần quyền Admin để kiểm tra file chưa nhập", 404)
    raise ApiError("Không tìm thấy file" + (" trên máy chủ. File nằm ở máy khác thì dùng nút Thêm file thủ công"
                                            if SERVER_MODE else f": {raw}"), 404)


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
    code = norm_code(request.args.get("code"))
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


# ---------- Thành phần đã tích hợp và số lô của động cơ ----------
@app.get("/api/parts")
@need("read")
def api_parts(u):
    with SF() as db:
        code = request.args.get("code") or ""
        return jsonify(parts=parts.list_parts(db, code), types=parts.type_names(db), history=parts.history(db, code))


@app.post("/api/parts")
@need("assembly")
def api_parts_set(u):
    """op: add {code, name, lot}, remove {code, id}, set {code, lots: {id: ghi chú số lô}} (chỉ gửi các ô đã sửa).
    date: ngày áp dụng YYYY-MM-DD, không gửi là hôm nay."""
    b = body()
    op, code = b.get("op"), b.get("code")
    with SF() as db, db.begin():
        if op == "add":
            msg = parts.add_part(db, code, b.get("name"), b.get("lot"), u.username, b.get("date"))
        elif op == "remove":
            msg = parts.remove_part(db, code, b.get("id"), u.username, b.get("date"))
        elif op == "set":
            msg = parts.set_lots(db, code, b.get("lots"), u.username, b.get("date"))
        else:
            raise ApiError("Thao tác không hợp lệ")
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


@app.get("/api/plots")
@need("read")
def api_plots(u):
    """Dữ liệu 4 đồ thị ở trang Tra cứu: /api/plots?p=ENGINE_TEMP&p=SPEED&s=<lần thử>&s=...&good=1
    Khi phóng to thêm from và to cho từng s, đúng thứ tự: chỉ trả về điểm vẽ trong vùng đó."""
    params, sessions = request.args.getlist("p"), request.args.getlist("s")
    if len(set(params)) > 4:
        raise ApiError("Tối đa 4 đại lượng")
    lo, hi, ranges = request.args.getlist("from"), request.args.getlist("to"), None
    if lo or hi:
        try:
            ranges = {s: (float(a), float(b)) for s, a, b in zip(sessions, lo, hi, strict=True)}
        except ValueError:
            raise ApiError("Vùng phóng to không hợp lệ") from None
    return jsonify(query.plot_data(ENGINE, params, sessions, good_only=request.args.get("good", "1") == "1",
                                   ranges=ranges))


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
        params, sess = request.args.getlist("p"), request.args.getlist("s")
        if not params or not sess:
            raise ApiError("Chọn đại lượng và lần thử trước khi xuất")
        df = query.stats(ENGINE, params=params, session=sess, good_only=request.args.get("good", "1") == "1")
    elif kind == "issues":
        df = query.list_issues(ENGINE)
    else:
        raise ApiError("Loại xuất không hợp lệ")
    # Lưu vào data/export rồi trả đường dẫn (cửa sổ ứng dụng không cần hỏi chỗ tải về)
    out = Path(config.EXPORT_DIR) / f"{kind}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    report.export({kind: df}, out)
    log(u.username, "export", kind=kind, file=out.name)
    return file_result(out)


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
    with SF() as db:
        pending = list_pending(db)
    return jsonify(params=df_json(df), conv=df_json(conv), pending=pending)


@app.post("/api/params/approve")
@need("params")
def api_param_approve(u):
    """Duyệt nhiều cột lạ cùng lúc: tạo thông số mới hoặc gán vào thông số có sẵn, rồi chuẩn hóa giá trị đã lưu."""
    items = body().get("items")
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        raise ApiError("Chọn cột cần duyệt")
    try:
        with WRITE_LOCK, SF() as db, db.begin():
            r = approve(db, items, u.username)
    except ValueError as e:
        raise ApiError(str(e)) from e
    msg = f"Đã duyệt {r['approved']} cột, thêm {r['new_parameters']} thông số mới"
    if r["unit_errors"]:
        msg += f". {len(r['unit_errors'])} cột không đổi được đơn vị, giá trị bị đánh dấu lỗi: " + "; ".join(r["unit_errors"][:3])
    return jsonify(r | {"msg": msg})


@app.post("/api/params")
@need("params")
def api_param_save(u):
    b = body()
    code = (b.get("code") or "").strip().upper()
    if not code:
        raise ApiError("Nhập mã thông số")
    with WRITE_LOCK, SF() as db, db.begin():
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
            db.flush()
            apply_aliases(db)             # cột này đang chờ duyệt thì coi như đã duyệt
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
            if auth.needs_password(b["role"]) and len(pw) < auth.MIN_PASSWORD:
                raise ApiError(f"Mật khẩu tối thiểu {auth.MIN_PASSWORD} ký tự")
            # viewer không dùng mật khẩu: không lưu gì, để sau này nâng quyền buộc phải đặt mật khẩu mới
            db.add(AppUser(username=b["username"], full_name=b.get("name"), role=b["role"],
                           password_hash=auth.hash_password(pw) if auth.needs_password(b["role"]) else None))
        else:
            if not t:
                raise ApiError("Không có tài khoản này", 404)
            if t.username == u.username:
                raise ApiError("Không tự đổi quyền, khóa hay đặt lại mật khẩu của chính mình ở đây")
            if act == "role" and b.get("role") in auth.ROLE_PERMS:
                # Nâng từ vai trò không mật khẩu (viewer) lên admin: bắt buộc đặt mật khẩu mới,
                # để không có tài khoản nào có quyền ghi mà đăng nhập không cần mật khẩu.
                if auth.needs_password(b["role"]) and not auth.needs_password(t.role):
                    if len(b.get("password") or "") < auth.MIN_PASSWORD:
                        raise ApiError(f"Nâng quyền từ Viewer cần đặt mật khẩu mới từ {auth.MIN_PASSWORD} ký tự")
                    t.password_hash = auth.hash_password(b["password"])
                t.role = b["role"]
            elif act == "toggle":
                t.active = 0 if t.active else 1
            elif act == "password":
                if len(b.get("password") or "") < auth.MIN_PASSWORD:
                    raise ApiError(f"Mật khẩu tối thiểu {auth.MIN_PASSWORD} ký tự")
                t.password_hash = auth.hash_password(b["password"])
            else:
                raise ApiError("Thao tác không hợp lệ")
            changed = t.id
        db.add(AuditLog(username=u.username, action="user_" + act, object_id=b.get("username"),
                        detail={"role": b.get("role")}))
    if act != "add":
        revoke_user(changed)          # vai trò, mật khẩu, trạng thái đổi: phải đăng nhập lại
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
        if len(b.get("new", "")) < auth.MIN_PASSWORD:
            raise ApiError(f"Mật khẩu mới tối thiểu {auth.MIN_PASSWORD} ký tự")
        me.password_hash = auth.hash_password(b["new"])
        db.add(AuditLog(username=u.username, action="change_password"))
    revoke_user(u.id)                 # các máy khác đang dùng tài khoản này phải đăng nhập lại
    start_session(u.id)
    return jsonify(msg="Đã đổi mật khẩu")


# ---------- Nhật ký ----------
def _detail_text(raw) -> str:
    """Chi tiết lưu dạng JSON với chữ có dấu bị mã hóa (\\u1eaf...): đổi lại thành chữ đọc được."""
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return raw
    if not isinstance(d, dict):
        return ""
    return str(d["msg"]) if set(d) == {"msg"} else json.dumps(d, ensure_ascii=False)


@app.get("/api/audit")
@need("read")
def api_audit(u):
    flush_audit(1)
    df = pd.read_sql("SELECT at, username, action, object_id, detail FROM audit_log ORDER BY id DESC LIMIT 500", ENGINE)
    df["detail"] = df["detail"].map(_detail_text)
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
    with WRITE_LOCK:
        ENGINE.dispose()
        safety = restore_sqlite_file(ENGINE.url.database, src, u.username)
        models.init_db(ENGINE)        # bản sao lưu từ bản cũ có thể thiếu bảng
        auth.drop_engineer_role(SF)
    SCANS.clear()
    LOGINS.clear()                    # tài khoản trong bản sao lưu có thể khác: mọi người đăng nhập lại
    session.clear()
    return jsonify(msg=f"Đã phục hồi từ {src.name}. Bản trước khi phục hồi: {Path(safety).name}. Đăng nhập lại.")
