"""Kiểm thử ETDMS Bản 1 theo các nhánh của flowchart quét động cơ.

Chạy:  pip install pytest  rồi  pytest -q
Các test trong phần "Luồng giao diện" chạy theo thứ tự, dùng chung một CSDL tạm.
"""
import math
import sqlite3

import numpy as np
import pytest
from sqlalchemy import text as sa_text

from etdms import models, query
from etdms.pipeline import import_file
from etdms.scan import code_regex, scan_folder, session_code_for


# ======================= Kiểm thử đơn vị (mỗi test một CSDL riêng) =======================
@pytest.fixture()
def db(tmp_path):
    eng = models.get_engine(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    models.init_db(eng)
    return eng, models.make_session_factory(eng)


def test_khop_dung_ma_dong_co():
    rx = code_regex("DC32")
    assert rx.search("LOG/DC32/run.csv") and rx.search("2026_DC32_chay.csv")
    assert not rx.search("LOG/DC320/run.csv") and not rx.search("XDC32.csv")


def test_ma_lan_thu_co_tien_to_tag():
    from pathlib import Path
    assert session_code_for(Path("x/2026_DC32_run.csv"), "DC32") == "2026_DC32_run"
    assert session_code_for(Path("x/run1.csv"), "DC32") == "DC32_run1"


def test_quet_dc32_dung_cac_nhanh(db, mock_dir):
    _, SF = db
    with SF() as s:
        rows = {r.rel: r for r in scan_folder(s, mock_dir / "LOG", "DC32")}
    assert not any("DC320" in k for k in rows), "DC320 không được lấy khi quét DC32"
    assert rows["DC32/2026-01-10_DC32_chay_thu.csv"].status == "pending"
    assert rows["DC32/DC33_chay_thu_de_nham.csv"].conflict
    assert rows["DC32/2026-08-01_DC32_dau_file_ghi_DC33.csv"].conflict          # mã khác ở dòng chú thích
    fails = {k for k, r in rows.items() if r.status == "fail"}
    assert fails == {f"DC32/loi/{n}" for n in ("DC32_rong.csv", "DC32_khong_co_thoi_gian.csv",
                                                "DC32_thoi_gian_hong.csv", "DC32_chi_co_chu.csv", "DC32_bien_ban.docx")}


def test_chon_thang_thu_muc_dc32(db, mock_dir):
    """Chọn thẳng thư mục .../DC32: file bên trong vẫn được lấy (so khớp đường dẫn đầy đủ)."""
    _, SF = db
    with SF() as s:
        rows = scan_folder(s, mock_dir / "LOG" / "DC32" / "sao_chep", "DC32")
    assert len(rows) == 1 and rows[0].status == "pending"


def test_so_lon_10_mu_20_khong_tran(db, mock_dir):
    eng, SF = db
    r = import_file(eng, SF, mock_dir / "LOG/DC32/2026-11-12_DC32_203_cot.csv", "S1", "DC32", auto_params=True)
    assert r["status"] == "imported" and r["columns"] == 203
    with sqlite3.connect(eng.url.database) as c:
        txt = c.execute("SELECT value_text FROM measurement WHERE raw_name='Counter_ID' AND row_no=1").fetchone()[0]
    assert txt == str(10 ** 20)                                  # giữ nguyên chuỗi gốc


def test_do_lech_chuan_voi_gia_tri_lon(db, mock_dir):
    """Bộ đếm 10^20 + 65536*i: công thức cũ sumsq - n*mean^2 ra sai hàng triệu lần."""
    eng, SF = db
    import_file(eng, SF, mock_dir / "LOG/DC33/2026-02-01_DC33_chay_thu.csv", "S1", "DC33", auto_params=True)
    st = query.stats(eng, params=["COUNTER_ID"])
    v = np.array([float(10 ** 20 + 65536 * i) for i in range(1800)])
    assert math.isclose(st["std"].iloc[0], v.std(ddof=1), rel_tol=1e-3)


def test_doi_don_vi_va_don_vi_la(db, mock_dir):
    eng, SF = db
    L = mock_dir / "LOG/DC32"
    import_file(eng, SF, L / "2026-01-10_DC32_chay_thu.csv", "A", "DC32", auto_params=True)
    import_file(eng, SF, L / "2026-10-05_DC32_nhiet_do_F.csv", "B", "DC32", auto_params=True)
    r = import_file(eng, SF, L / "2026-07-07_DC32_don_vi_la.csv", "C", "DC32", auto_params=True)
    assert any(i["rule"] == "unit" and i["level"] == "ERROR" for i in r["issues"])
    st = query.stats(eng, params=["ENGINE_TEMP"], good_only=True).set_index("session")
    assert st.loc["B", "unit"] == "degC" and 79 < st.loc["B", "mean"] < 81      # degF đã đổi sang degC
    assert "C" not in st.index                                                  # đơn vị lạ bị loại
    allst = query.stats(eng, params=["ENGINE_TEMP"], group_by_session=False)
    assert "trộn đơn vị" in allst["unit"].iloc[0]


def test_khong_ghi_nham_sang_dong_co_khac(db, mock_dir):
    eng, SF = db
    import_file(eng, SF, mock_dir / "LOG/DC33/2026-02-01_DC33_chay_thu.csv", "RUN1", "DC33", auto_params=True)
    with pytest.raises(ValueError):
        import_file(eng, SF, mock_dir / "LOG/DC32/2026-03-15_DC32_chay_thu.txt", "RUN1", "DC32", auto_params=True)


def test_file_trung_noi_dung_bi_bo_qua(db, mock_dir):
    eng, SF = db
    L = mock_dir / "LOG/DC32"
    assert import_file(eng, SF, L / "2026-01-10_DC32_chay_thu.csv", "A", "DC32", auto_params=True)["status"] == "imported"
    r = import_file(eng, SF, L / "sao_chep/2026-01-10_DC32_chay_thu_ban_sao.csv", "B", "DC32", auto_params=True)
    assert r["status"] == "skipped"


# ======================= Luồng giao diện (API), chạy theo thứ tự =======================
@pytest.fixture(scope="module")
def client():
    from etdms.web.app import app
    app.config["TESTING"] = True
    return app.test_client()


def login(c, user, pw):
    c.post("/api/logout")
    return c.post("/api/login", json={"username": user, "password": pw})


def test_api_lan_dau_tao_admin_va_tai_khoan(client):
    assert client.get("/api/me").json["need_setup"] is True
    assert client.post("/api/setup", json={"username": "admin", "password": "admin12345"}).status_code == 200
    for u, r in (("quantri2", "admin"), ("xem1", "viewer")):
        assert client.post("/api/users", json={"action": "add", "username": u, "name": u, "password": u + "pw1",
                                               "role": r}).status_code == 200
    assert [u["username"] for u in client.get("/api/login_users").json] == ["admin", "quantri2", "xem1"]
    assert login(client, "admin", "sai").status_code == 401


def test_api_lap_ghep(client, mock_dir):
    import csv
    login(client, "quantri2", "quantri2pw1")
    for row in csv.DictReader(open(mock_dir / "lap_ghep.csv", encoding="utf-8")):
        r = client.post("/api/asm", json={"child": row["thanh_phan"], "parent": row["lap_vao"], "date": row["tu_ngay"]})
        assert r.status_code == 200, r.json
    # Lắp vòng lặp bị chặn
    assert client.post("/api/asm", json={"child": "TP3", "parent": "DC32", "date": "2026-12-01"}).status_code == 400
    d = client.get("/api/asm?code=DC32&at=2026-03-01").json
    assert d["chain"] == ["DC32", "LK5", "TP4"]
    assert client.get("/api/asm?code=DC32&at=2026-12-01").json["chain"] == ["DC32", "LK6", "TP3"]


def test_api_quet_va_update(client, mock_dir):
    login(client, "quantri2", "quantri2pw1")
    sc = client.post("/api/scan", json={"engine": "DC32", "folder": str(mock_dir / "LOG")}).json
    rows = {r["rel"]: r for r in sc["rows"]}
    ok = [r for r in sc["rows"] if r["status"] == "pending" and not r["conflict"]]
    res = client.post("/api/update", json={"scan_id": sc["scan_id"], "items": [{"i": r["i"], "tag": "DC32"} for r in ok]}).json
    saved = [x for x in res["results"] if x["ok"]]
    assert len(saved) == len(ok) - 1                       # bản sao trùng nội dung bị bỏ qua
    # Xung đột tag: không chọn tag thì không lưu; chọn tag ngoài danh sách cũng bị từ chối
    conf = rows["DC32/DC33_chay_thu_de_nham.csv"]
    bad = client.post("/api/update", json={"scan_id": sc["scan_id"], "items": [{"i": conf["i"], "tag": "DC99"}]}).json
    assert not bad["results"][0]["ok"]
    good = client.post("/api/update", json={"scan_id": sc["scan_id"], "items": [{"i": conf["i"], "tag": "DC33"}]}).json
    assert good["results"][0]["ok"]
    sess = {s["session"]: s["equipment"] for s in client.get("/api/sessions").json}
    assert sess["DC33_chay_thu_de_nham"] == "DC33"
    # Quét lại: các file đã lưu hiện "đã có trong DB"
    again = client.post("/api/scan", json={"engine": "DC32", "folder": str(mock_dir / "LOG")}).json
    assert {r["rel"] for r in again["rows"] if r["status"] == "exists"} >= {"DC32/2026-01-10_DC32_chay_thu.csv",
                                                                             "DC32/sao_chep/2026-01-10_DC32_chay_thu_ban_sao.csv"}
    rep = client.get(f"/api/scan_report?scan_id={again['scan_id']}").json
    assert rep["path"].endswith(".csv")


def test_api_tra_cuu_so_sanh(client):
    login(client, "quantri2", "quantri2pw1")
    d = client.get("/api/params").json
    assert d["params"] == [] and d["pending"]                            # quét, Update không tự thêm vào danh mục
    r = client.post("/api/params/approve", json={"items": [{"alias": p["alias"], "code": p["code"]} for p in d["pending"]]})
    assert r.status_code == 200, r.json
    login(client, "xem1", "xem1pw1")
    cmp = client.get("/api/compare?param=ENGINE_TEMP&equipment=DC32").json
    assert len(cmp) >= 5 and all(r["unit"] == "degC" for r in cmp)      # file đơn vị lạ bị loại
    tp3 = client.get("/api/asm?code=TP3&at=2026-12-23").json
    assert tp3["counts"]["TP3"] >= 3                                     # lần thử của DC32 khi lắp trong LK6


def test_api_phan_quyen(client):
    login(client, "xem1", "xem1pw1")
    assert client.post("/api/scan", json={"engine": "DC32", "folder": "."}).status_code == 403
    assert client.post("/api/asm", json={"child": "DC32", "parent": "LK5", "date": "2026-12-20"}).status_code == 403
    assert client.post("/api/update", json={}).status_code == 403
    assert client.post("/api/import", data={}).status_code == 403
    assert client.post("/api/params", json={"code": "X"}).status_code == 403
    assert client.delete("/api/sessions/DC33_chay_thu_de_nham").status_code == 403
    assert client.get("/api/users").status_code == 403
    assert client.post("/api/backup", json={}).status_code == 403
    assert client.get("/api/me", headers={"Host": "evil.example"}).status_code == 403


def test_api_sao_luu_phuc_hoi(client):
    login(client, "admin", "admin12345")
    n0 = len(client.get("/api/sessions").json)
    assert client.post("/api/backup", json={}).status_code == 200
    path = client.get("/api/backups").json["files"][0]["path"]
    assert client.delete("/api/sessions/DC33_chay_thu_de_nham").status_code == 200
    assert len(client.get("/api/sessions").json) == n0 - 1
    assert client.post("/api/restore", json={"path": __file__}).status_code == 400      # không phải SQLite
    assert client.post("/api/restore", json={"path": path}).status_code == 200
    login(client, "admin", "admin12345")
    assert len(client.get("/api/sessions").json) == n0


# ======================= Chèn, thay thế, tháo thành phần ở giữa chuỗi =======================
def test_chen_thay_thao_giu_lich_su(db):
    """Chuỗi 6 cấp, chèn/thay/tháo theo ngày. Cấu hình trước ngày áp dụng phải giữ nguyên."""
    from datetime import datetime as D
    from etdms import assembly as asm
    eng, SF = db
    t0, t1, t2, t3 = D(2026, 1, 1), D(2026, 5, 1), D(2026, 7, 1), D(2026, 9, 1)
    goc = ["DC32", "LK5", "KH1", "TP4", "MD2", "HT1"]
    with SF() as s, s.begin():
        for a, b in zip(goc, goc[1:]):
            asm.set_parent(s, a, b, t0, "test")
    with SF() as s, s.begin():
        asm.insert_between(s, "LK5", "KH1", "BL2", t1, "test")          # chèn vào giữa
    with SF() as s:
        assert asm.chain_full(s, "KH1", D(2026, 6, 1)) == ["DC32", "LK5", "BL2", "KH1", "TP4", "MD2", "HT1"]
        assert asm.chain_up(s, "DC32", D(2026, 3, 1)) == goc           # trước ngày chèn: cấu hình cũ
    with SF() as s, s.begin():
        asm.replace_component(s, "TP4", "TP9", t2, "test")              # thay thế
    with SF() as s, s.begin():
        asm.remove_component(s, "KH1", t3, "test")                      # tháo cấp giữa
    with SF() as s:
        assert asm.chain_up(s, "DC32", D(2026, 8, 1)) == ["DC32", "LK5", "BL2", "KH1", "TP9", "MD2", "HT1"]
        assert asm.chain_up(s, "DC32", D(2026, 10, 1)) == ["DC32", "LK5", "BL2", "TP9", "MD2", "HT1"]
        assert asm.parent_at(s, "TP4", D(2026, 10, 1)) is None
        assert asm.chain_up(s, "DC32", D(2026, 3, 1)) == goc
    # Lỗi thì không ghi gì: chèn mã đã có trong chuỗi, chèn sai cặp, ngày trước lần lắp hiện tại
    for f in (lambda s: asm.insert_between(s, "DC32", "LK5", "MD2", D(2026, 11, 1)),
              lambda s: asm.insert_between(s, "DC32", "TP9", "X1", D(2026, 11, 1)),
              lambda s: asm.insert_between(s, "BL2", "TP9", "X1", D(2026, 8, 1))):
        with pytest.raises(asm.AssemblyError):
            with SF() as s, s.begin():
                f(s)
    with SF() as s:
        assert asm.chain_up(s, "DC32", D(2026, 12, 1)) == ["DC32", "LK5", "BL2", "TP9", "MD2", "HT1"]
        assert asm.parent_at(s, "X1", D(2026, 12, 1)) is None


def test_api_chen_thay_thao(client):
    login(client, "quantri2", "quantri2pw1")
    for a, b in (("A1", "B1"), ("B1", "C1")):
        assert client.post("/api/asm", json={"child": a, "parent": b, "date": "2026-01-01"}).status_code == 200
    r = client.post("/api/asm", json={"op": "insert", "lower": "A1", "upper": "B1", "new": "X1", "date": "2026-02-01"})
    assert r.status_code == 200, r.json
    assert client.get("/api/asm?code=B1&at=2026-03-01").json["full"] == ["A1", "X1", "B1", "C1"]
    assert client.post("/api/asm", json={"op": "replace", "target": "X1", "new": "Y1", "date": "2026-03-01"}).status_code == 200
    assert client.post("/api/asm", json={"op": "remove", "target": "Y1", "date": "2026-04-01"}).status_code == 200
    assert client.get("/api/asm?code=A1&at=2026-05-01").json["full"] == ["A1", "B1", "C1"]
    assert client.get("/api/asm?code=A1&at=2026-02-15").json["full"] == ["A1", "X1", "B1", "C1"]
    assert client.post("/api/asm", json={"op": "xoa", "date": "2026-05-01"}).status_code == 400
    login(client, "xem1", "xem1pw1")
    assert client.post("/api/asm", json={"op": "remove", "target": "B1", "date": "2026-06-01"}).status_code == 403


def test_viewer_khong_can_mat_khau(client):
    """Viewer vào thẳng không cần mật khẩu nhưng vẫn chỉ được xem; nâng quyền phải đặt mật khẩu."""
    client.post("/api/logout")
    lu = {u["username"]: u for u in client.get("/api/login_users").json}
    assert lu["xem1"]["no_password"] is True and lu["quantri2"]["no_password"] is False
    assert client.post("/api/login", json={"username": "xem1"}).status_code == 200
    assert client.post("/api/asm", json={"child": "A1", "parent": "C1", "date": "2026-12-01"}).status_code == 403
    assert client.post("/api/password", json={"old": "", "new": "abcdef"}).status_code == 400
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "quantri2"}).status_code == 401
    # Admin thêm viewer không mật khẩu, rồi nâng lên admin: thiếu mật khẩu bị từ chối
    login(client, "admin", "admin12345")
    assert client.post("/api/users", json={"action": "add", "username": "xem2", "role": "viewer"}).status_code == 200
    assert client.post("/api/users", json={"action": "add", "username": "kt2", "role": "admin"}).status_code == 400
    assert client.post("/api/users", json={"action": "role", "username": "xem2", "role": "admin"}).status_code == 400
    assert client.post("/api/users", json={"action": "role", "username": "xem2", "role": "admin",
                                           "password": "matkhaumoi1"}).status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "xem2"}).status_code == 401
    assert login(client, "xem2", "matkhaumoi1").status_code == 200


# ======================= Lỗi làm sai số liệu khi nhập =======================
def _nhap(db, tmp_path, name, text, **kw):
    eng, SF = db
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    r = import_file(eng, SF, p, name, "DC32", auto_params=True, **kw)
    return r, query.query_measurements(eng, limit=0, session=[name])


def _rules(r):
    return {i["rule"]: i["level"] for i in r["issues"]}


def test_ngay_dd_mm_khong_bi_dao(db, tmp_path):
    r, df = _nhap(db, tmp_path, "a.csv", "Time,V\n" + "".join(f"{d}/04/2026 08:00:00,{d}\n" for d in range(10, 16)))
    assert [(t.month, t.day) for t in df["ts"]] == [(4, d) for d in range(10, 16)]
    assert "ambiguous_date" not in _rules(r)


def test_ngay_mm_dd_nhan_theo_ca_cot(db, tmp_path):
    _, df = _nhap(db, tmp_path, "a.csv", "Time,V\n" + "".join(f"04/{d}/2026,{d}\n" for d in range(10, 16)))
    assert [(t.month, t.day) for t in df["ts"]] == [(4, d) for d in range(10, 16)]


def test_ngay_mo_ho_hieu_la_ngay_thang_va_canh_bao(db, tmp_path):
    r, df = _nhap(db, tmp_path, "a.csv", "Time,V\n03/04/2026 08:00:00,1\n03/04/2026 08:00:01,2\n")
    assert {(t.month, t.day) for t in df["ts"]} == {(4, 3)}
    assert _rules(r)["ambiguous_date"] == "WARN"


def test_ngay_lan_hai_kieu_bao_loi(db, tmp_path):
    r, _ = _nhap(db, tmp_path, "a.csv", "Time,V\n13/04/2026,1\n04/14/2026,2\n")
    assert _rules(r)["bad_timestamp"] == "ERROR"


def test_ngay_iso_giu_nguyen(db, tmp_path):
    r, df = _nhap(db, tmp_path, "a.csv", "Time,V\n2026-04-10 08:00:00,1\n2026-04-13 08:00:00,2\n")
    assert [(t.month, t.day) for t in df["ts"]] == [(4, 10), (4, 13)]
    assert "ambiguous_date" not in _rules(r)


@pytest.mark.parametrize("name,sep", [("a.csv", ";"), ("a.txt", "\t"), ("a.dat", " ")])
def test_dau_phay_thap_phan(db, tmp_path, name, sep):
    rows = [["Time", "T[degC]", "P[bar]", "N"]] + [[f"2026-01-01T00:00:0{i}", f"80,{i}", f"-1,2{i}", "5"] for i in range(5)]
    r, df = _nhap(db, tmp_path, name, "\n".join(sep.join(x) for x in rows))
    assert df[df.parameter == "T"]["value_num"].tolist() == [80.0, 80.1, 80.2, 80.3, 80.4]
    assert df[df.parameter == "P"]["value_num"].tolist() == [-1.20, -1.21, -1.22, -1.23, -1.24]
    assert _rules(r)["decimal_comma"] == "INFO"


def test_dau_cham_hang_nghin(db, tmp_path):
    _, df = _nhap(db, tmp_path, "a.csv", "Time;V\n2026-01-01;1.234,5\n2026-01-02;1.234\n2026-01-03;12,5\n")
    assert df["value_num"].tolist() == [1234.5, 1234.0, 12.5]


def test_dau_phay_mo_ho_giu_chu_va_canh_bao(db, tmp_path):
    r, df = _nhap(db, tmp_path, "a.csv", 'Time,V [V]\n2026-01-01,"1,234"\n2026-01-02,"5,678"\n')
    assert df["value_num"].isna().all() and df["value_text"].tolist() == ["1,234", "5,678"]
    assert _rules(r)["ambiguous_decimal"] == _rules(r)["unit_not_numeric"] == "WARN"


def test_cot_trung_ten_khac_don_vi(db, tmp_path):
    _, df = _nhap(db, tmp_path, "a.csv", "Time,Temp [degC],Temp [degF],P__X [bar],P (kPa),P (kPa)\n"
                                         "2026-01-01,80,176,1,2,3\n2026-01-02,81,177.8,1,2,3\n")
    assert df.groupby("parameter")["unit"].first().to_dict() == \
        {"TEMP": "degC", "TEMP_2": "degF", "P_X": "bar", "P": "kPa", "P_2": "kPa"}


def test_nhap_lai_force_khong_nhan_doi(db, mock_dir):
    eng, SF = db
    f = mock_dir / "LOG/DC33/2026-02-01_DC33_chay_thu.csv"
    a = import_file(eng, SF, f, "A", "DC33", auto_params=True)
    b = import_file(eng, SF, f, "A", "DC33", auto_params=True, force=True)
    with eng.connect() as c:
        assert c.execute(sa_text("SELECT COUNT(*) FROM measurement")).scalar() == a["measurements"] == b["measurements"]


def test_don_dong_thua_cua_ban_cu(db, mock_dir):
    from etdms.backup import count_stale_rows, delete_stale_rows
    eng, SF = db
    r = import_file(eng, SF, mock_dir / "LOG/DC33/2026-02-01_DC33_chay_thu.csv", "A", "DC33", auto_params=True)
    cols = "session_id, parameter_id, raw_name, row_no, ts, value_num, value_text, unit, quality"
    with eng.connect() as c:                       # dựng lại DB hỏng: khóa ngoại tắt, dòng cũ còn sót
        c.exec_driver_sql("PRAGMA foreign_keys=OFF")
        assert count_stale_rows(c)["measurement"] == 0
        for sid in ("source_file_id", "source_file_id + 99"):     # trùng với file đang có, và mồ côi
            c.exec_driver_sql(f"INSERT INTO measurement (source_file_id, {cols}) SELECT {sid}, {cols} "
                              f"FROM measurement WHERE source_file_id = {r['source_file_id']} AND row_no <= 10")
        assert count_stale_rows(c)["measurement"] > 0
        delete_stale_rows(c)
        assert count_stale_rows(c) == {"measurement": 0, "validation_issue": 0}
        assert c.execute(sa_text("SELECT COUNT(*) FROM measurement")).scalar() == r["measurements"]
        c.commit()
        c.exec_driver_sql("PRAGMA foreign_keys=ON")
