"""Mã ĐCx và bảng linh kiện, số lô của động cơ."""
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from etdms import models
from etdms.codes import ascii_dc, norm_code
from etdms.scan import scan_folder

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("raw, code", [("ĐC32", "DC32"), (" đc32 ", "DC32"), ("dc32", "DC32"), ("ÐC32", "DC32"),
                                       ("LK5", "LK5"), ("ĐCX", "ĐCX"), ("", ""), (None, "")])
def test_hai_cach_viet_la_mot_ma(raw, code):
    assert norm_code(raw) == code


def test_quet_thu_muc_ghi_dc_co_dau(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path/'a.db'}")
    models.init_db(engine)
    for name in ("ĐC32/chay.csv", "DC32/chay2.csv", "ĐC320/chay3.csv"):
        p = tmp_path / "LOG" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"Timestamp;Speed [rpm]\n2026-01-01 08:00:00;{len(name)}\n", encoding="utf-8")
    with models.make_session_factory(engine)() as db:
        rows = scan_folder(db, tmp_path / "LOG", "ĐC32")
    assert sorted(r.rel for r in rows) == ["DC32/chay2.csv", "ĐC32/chay.csv"]
    assert {r.tag for r in rows} == {"DC32"} and not any(r.conflict for r in rows)
    assert ascii_dc("LOG/ĐC32") == "LOG/DC32"


def test_du_lieu_cu_ghi_dc_co_dau_duoc_gop(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path/'a.db'}")
    models.init_db(engine)
    with engine.begin() as c:
        c.execute(text("INSERT INTO equipment(id, code) VALUES (1,'DC32'),(2,'ĐC32'),(3,'ĐC40')"))
        c.execute(text("INSERT INTO test_session(id, code, equipment_id, created_at) VALUES (1,'a',2,'2026-01-01')"))
    models.init_db(engine)
    with engine.connect() as c:
        assert [r[0] for r in c.execute(text("SELECT code FROM equipment ORDER BY id"))] == ["DC32", "DC40"]
        assert c.execute(text("SELECT equipment_id FROM test_session")).scalar() == 1


@pytest.fixture()
def web(tmp_path, monkeypatch):
    from etdms.web import app as webapp
    engine = models.get_engine(f"sqlite:///{tmp_path/'w.db'}")
    models.init_db(engine)
    monkeypatch.setattr(webapp, "ENGINE", engine)
    monkeypatch.setattr(webapp, "SF", models.make_session_factory(engine))
    c = webapp.app.test_client()
    assert c.post("/api/setup", json={"username": "admin", "password": "admin12345"}).status_code == 200
    return c


def test_so_lo_theo_dong_co(web):
    for n in ("Loại 1", "Loại 2"):
        assert web.post("/api/part_types", json={"op": "add", "name": n}).status_code == 200
    assert web.post("/api/part_types", json={"op": "add", "name": " loại  1 "}).status_code == 400
    a, b = web.get("/api/parts?code=ĐC32").json
    assert (a["lot"], b["lot"]) == ("", "")                                  # chưa điền thì để trống, không báo lỗi
    # Ghi bằng ĐC32, đọc bằng DC32; ô không gửi giữ nguyên
    assert web.post("/api/parts", json={"code": "ĐC32", "lots": {a["id"]: " Lô 12 "}}).status_code == 200
    assert [p["lot"] for p in web.get("/api/parts?code=DC32").json] == ["Lô 12", ""]
    assert [p["lot"] for p in web.get("/api/parts?code=DC33").json] == ["", ""]
    assert "DC32" in web.get("/api/components").json
    # Loại đang dùng thì không xóa được; xóa ghi chú xong thì xóa được
    assert web.post("/api/part_types", json={"op": "delete", "id": a["id"]}).status_code == 400
    assert web.post("/api/parts", json={"code": "DC32", "lots": {a["id"]: ""}}).status_code == 200
    assert web.post("/api/part_types", json={"op": "delete", "id": a["id"]}).status_code == 200
    assert any("Lô 12 → (trống)" in r["detail"] for r in web.get("/api/audit").json)      # số lô cũ còn trong nhật ký
    # Chỉ động cơ mới có số lô; loại không tồn tại bị từ chối
    assert web.post("/api/parts", json={"code": "LK5", "lots": {b["id"]: "x"}}).status_code == 400
    assert web.post("/api/parts", json={"code": "DC32", "lots": {"999": "x"}}).status_code == 400


def test_viewer_chi_xem_so_lo(web):
    web.post("/api/users", json={"action": "add", "username": "xem", "name": "xem", "role": "viewer"})
    web.post("/api/logout", json={})
    assert web.post("/api/login", json={"username": "xem", "password": ""}).status_code == 200
    assert web.get("/api/parts?code=DC32").status_code == 200
    assert web.post("/api/parts", json={"code": "DC32", "lots": {}}).status_code == 403
    assert web.post("/api/part_types", json={"op": "add", "name": "x"}).status_code == 403


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_giao_dien_co_bang_linh_kien(path):
    html = (ROOT / path).read_text(encoding="utf-8")
    assert 'id="aEng"' in html and "Ghi chú số lô" in html and 'placeholder="vd DC32"' not in html
