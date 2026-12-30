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


def test_thanh_phan_da_tich_hop(web):
    post = lambda **k: web.post("/api/parts", json=k)  # noqa: E731
    get = lambda c: web.get("/api/parts?code=" + c).json  # noqa: E731
    lots = lambda c: [(p["name"], p["lot"]) for p in get(c)["parts"]]  # noqa: E731
    assert get("ĐC32") == {"parts": [], "types": []}                         # chưa ghi gì thì trống, không báo lỗi
    # Thêm bằng ĐC32, đọc bằng DC32; số lô để trống được
    assert post(op="add", code="ĐC32", name=" Bơm  A ", lot=" Lô 12 ").status_code == 200
    assert post(op="add", code="DC32", name="Van", lot="").status_code == 200
    assert lots("DC32") == [("Bơm A", "Lô 12"), ("Van", "")] and lots("DC33") == []
    assert post(op="add", code="DC32", name="bơm a").status_code == 400      # trùng tên
    assert post(op="add", code="DC33", name="bơm a", lot="9").status_code == 200
    assert lots("DC33") == [("Bơm A", "9")] and get("DC33")["types"] == ["Bơm A", "Van"]
    assert "DC33" in web.get("/api/components").json                         # động cơ chưa có file vẫn ghi được
    # Sửa số lô: xóa chữ trong ghi chú thì thành phần vẫn còn; số lô cũ nằm trong nhật ký
    bom, van = (p["id"] for p in get("DC32")["parts"])
    assert post(op="set", code="DC32", lots={bom: "", van: "V1"}).status_code == 200
    assert lots("DC32") == [("Bơm A", ""), ("Van", "V1")]
    assert any("Lô 12 → (trống)" in r["detail"] for r in web.get("/api/audit").json)
    # Xóa chỉ ảnh hưởng động cơ đang chọn; tên không còn ai dùng thì thôi gợi ý
    assert post(op="set", code="DC33", lots={van: "x"}).status_code == 400
    assert post(op="remove", code="DC32", id=bom).status_code == 200
    assert post(op="remove", code="DC32", id=van).status_code == 200
    assert lots("DC32") == [] and lots("DC33") == [("Bơm A", "9")] and get("DC33")["types"] == ["Bơm A"]
    assert post(op="remove", code="DC32", id=van).status_code == 400
    for bad in ({"code": "LK5", "name": "x"}, {"code": "", "name": "x"}, {"code": "DC32", "name": " "}):
        assert post(op="add", **bad).status_code == 400


def test_viewer_chi_xem_so_lo(web):
    web.post("/api/users", json={"action": "add", "username": "xem", "name": "xem", "role": "viewer"})
    web.post("/api/logout", json={})
    assert web.post("/api/login", json={"username": "xem", "password": ""}).status_code == 200
    assert web.get("/api/parts?code=DC32").status_code == 200
    for op in ("add", "set", "remove"):
        assert web.post("/api/parts", json={"op": op, "code": "DC32", "name": "x", "lots": {}}).status_code == 403


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_giao_dien_chon_dong_co(path):
    """Hai ô chọn động cơ, danh sách thành phần thay cho các ô liên kết LK, TP."""
    html = (ROOT / path).read_text(encoding="utf-8")
    muc = html.split('<section data-v="lapghep">')[1].split("</section>")[0]
    for el in ('<select id="aCode"', '<select id="eEng"', 'id="aParts"', 'id="eLot"', 'id="eAdd"'):
        assert el in muc
    assert "aFlow" not in html and "eChain" not in html
    assert "Lịch sử lắp ghép" not in html and "cfgText()" in html
