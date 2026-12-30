"""Máy chủ LAN và bảo mật đăng nhập. Dùng một CSDL riêng, không đụng CSDL của test_etdms.py."""
import json
import socket
import sqlite3
import ssl
import threading
import time
import urllib.request

import pytest
from flask import Flask
from flask.sessions import SecureCookieSessionInterface

from etdms import auth, models, server
from etdms.models import AppUser

PW = "mat-khau-dai"


@pytest.fixture()
def web(tmp_path, monkeypatch):
    """Ứng dụng web chạy trên CSDL tạm, có admin và viewer."""
    from etdms.web import app as webapp
    webapp.flush_audit()
    eng = models.get_engine(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    models.init_db(eng)
    SF = models.make_session_factory(eng)
    for k, v in dict(ENGINE=eng, SF=SF, LOGINS={}, FAILS={}, SERVER_MODE=False,
                     ALLOWED_HOSTS={"localhost", "127.0.0.1"}).items():
        monkeypatch.setattr(webapp, k, v)
    monkeypatch.setitem(webapp.app.config, "SESSION_COOKIE_SECURE", False)
    with SF() as db, db.begin():
        db.add(AppUser(username="admin", role="admin", password_hash=auth.hash_password(PW)))
        db.add(AppUser(username="xem", role="viewer"))
    yield webapp
    webapp.flush_audit()
    eng.dispose()


def _login(web, user="admin", pw=PW, ip="127.0.0.1", **kw):
    c = web.app.test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    return c, c.post("/api/login", json={"username": user, "password": pw}, **kw)


def _role(c):
    return (c.get("/api/me").json["user"] or {}).get("role")


def test_sai_mat_khau_5_lan_bi_khoa_theo_may(web):
    assert [_login(web, pw="sai", ip="10.0.0.5")[1].status_code for _ in range(6)] == [401] * 5 + [429]
    assert _login(web, ip="10.0.0.5")[1].status_code == 429         # đúng mật khẩu cũng phải chờ
    assert _login(web, ip="10.0.0.6")[1].status_code == 200         # máy khác không bị ảnh hưởng


def test_dang_nhap_dung_xoa_so_lan_sai(web):
    for _ in range(3):
        for _ in range(4):
            assert _login(web, pw="sai")[1].status_code == 401
        assert _login(web)[1].status_code == 200


def test_dang_xuat_va_doi_mat_khau_huy_phien_cu(web):
    a, b, c = (_login(web)[0] for _ in range(3))
    cookie = a.get_cookie("etdms_session").value
    a.post("/api/logout")
    a.set_cookie("etdms_session", cookie)                            # dùng lại cookie đã chép
    assert _role(a) is None
    assert b.post("/api/password", json={"old": PW, "new": "mat-khau-khac"}).status_code == 200
    assert _role(b) == "admin" and _role(c) is None                  # máy đang đổi vẫn dùng tiếp, máy khác bị thoát


def test_khoa_tai_khoan_huy_phien(web):
    adm, xem = _login(web)[0], _login(web, "xem", "")[0]
    assert _role(xem) == "viewer"
    adm.post("/api/users", json={"action": "toggle", "username": "xem"})
    adm.post("/api/users", json={"action": "toggle", "username": "xem"})     # mở lại: phiên cũ vẫn không sống lại
    assert _role(xem) is None


def test_co_secret_key_khong_gia_duoc_admin(web):
    f = Flask("gia")
    f.secret_key = web.app.secret_key
    c = web.app.test_client()
    c.set_cookie("etdms_session", SecureCookieSessionInterface().get_signing_serializer(f).dumps({"uid": 1, "sid": "x"}))
    assert _role(c) is None


def test_chan_trang_khac_va_yeu_cau_lon(web):
    c = _login(web)[0]
    assert c.post("/api/logout", headers={"Origin": "http://localhost:9999"}).status_code == 403
    assert c.post("/api/logout", headers={"Origin": "null"}).status_code == 403
    assert _login(web, "x" * 2_000_000)[1].status_code == 413
    assert c.post("/api/scan", json={"folder": ".", "engine": "X/../../Y"}).status_code == 400
    assert c.post("/api/logout", headers={"Origin": "http://localhost"}).status_code == 200


def test_vai_tro_engineer_thanh_viewer(web):
    with web.SF() as db, db.begin():
        db.add(AppUser(username="kt", role="engineer", password_hash="x$y"))
    assert auth.drop_engineer_role(web.SF) == 1 and auth.drop_engineer_role(web.SF) == 0
    c, r = _login(web, "kt", "")
    assert r.json["user"]["perms"] == ["read"]


def test_mat_khau_dat_tu_ban_cu_van_dung():
    import hashlib
    old = "00ff$" + hashlib.pbkdf2_hmac("sha256", b"admin123", bytes.fromhex("00ff"), 200_000).hex()
    assert auth.verify_password("admin123", old) and not auth.verify_password("admin124", old)
    assert auth.verify_password("a", auth.hash_password("a"))


def test_admin_dau_tien_chi_tao_tai_may_chu(web):
    with web.SF() as db, db.begin():
        for u in db.query(AppUser):
            db.delete(u)
    c = web.app.test_client()
    b = {"username": "admin", "password": PW}
    assert c.post("/api/setup", json=b, environ_base={"REMOTE_ADDR": "10.0.0.5"}).status_code == 403
    assert c.post("/api/setup", json=b).status_code == 200


def test_https_qua_lan_va_doc_khi_dang_ghi(web, tmp_path, monkeypatch):
    """Chạy máy chủ thật: chứng chỉ hợp lệ, xem và đăng nhập được khi DB đang bị giữ để ghi, tải được file xuất."""
    monkeypatch.setattr(server.config, "DATA_DIR", tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv, _ = server.make_server(port, tls=True, bind="127.0.0.1")
    srv.prepare()
    threading.Thread(target=srv.serve, daemon=True).start()
    try:
        ctx = ssl.create_default_context(cafile=str(tmp_path / "tls" / "cert.pem"))
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx),
                                         urllib.request.HTTPCookieProcessor())

        def call(path, body=None):
            r = urllib.request.Request(f"https://127.0.0.1:{port}{path}", json.dumps(body).encode() if body is not None else None,
                                       {"Content-Type": "application/json"})
            return op.open(r, timeout=20).read()

        w = sqlite3.connect(tmp_path / "s.db", isolation_level=None)
        w.execute("BEGIN IMMEDIATE")                                 # như lúc admin đang nhập file lớn
        t = time.monotonic()
        me = json.loads(call("/api/login", {"username": "xem"}))
        assert me["server"] is True and me["db"] is None
        assert json.loads(call("/api/files")) == []
        exp = json.loads(call("/api/export?kind=issues"))
        assert call(exp["url"])[:2] == b"PK"                         # file xlsx
        assert time.monotonic() - t < 5
        w.execute("ROLLBACK")
        w.close()
        web.flush_audit()
        actions = {x["action"] for x in json.loads(call("/api/audit"))}
        assert {"login", "export"} <= actions                        # nhật ký ghi bù sau khi DB rảnh
    finally:
        srv.stop()


def test_chung_chi_dung_lai_va_tao_moi_khi_doi_ip(tmp_path):
    a = server.ensure_cert(tmp_path, {"localhost", "10.0.0.1"})[0].read_bytes()
    assert server.ensure_cert(tmp_path, {"localhost"})[0].read_bytes() == a
    assert server.ensure_cert(tmp_path, {"localhost", "10.0.0.2"})[0].read_bytes() != a


def test_xoa_va_phuc_hoi_chi_tai_may_chu(web, tmp_path):
    """Admin ở máy khác vẫn ghi được CSDL, riêng xóa lần thử và phục hồi bị máy chủ từ chối."""
    from etdms.backup import backup_sqlite
    with web.SF() as db, db.begin():
        db.add(models.TestSession(code="T1"))
    bak = str(backup_sqlite(web.ENGINE.url.database, tmp_path / "bk"))
    xa, tai_cho = _login(web, ip="10.0.0.5")[0], _login(web)[0]
    perms = [set(c.get("/api/me").json["user"]["perms"]) for c in (xa, tai_cho)]
    assert perms[1] - perms[0] == {"delete", "restore"}

    gia = {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1"}     # máy khác giả làm máy chủ
    for h in ({}, gia):
        r = xa.delete("/api/sessions/T1", headers=h)
        assert r.status_code == 403 and "tại máy chủ" in r.json["error"]
        assert xa.post("/api/restore", json={"path": bak}, headers=h).status_code == 403
    assert xa.post("/api/params", json={"code": "TEMP_X", "unit": "°C"}).status_code == 200
    assert [s["session"] for s in xa.get("/api/sessions").json] == ["T1"]

    assert tai_cho.delete("/api/sessions/T1").status_code == 200
    assert tai_cho.post("/api/restore", json={"path": bak}).status_code == 200
    assert _login(web, "xem", "")[0].delete("/api/sessions/T1").status_code == 403     # viewer tại máy chủ vẫn không xóa được
