"""Nhập nhiều file cùng lúc: tự lấy ngày giờ từ file, người dùng chỉ nhập mã linh kiện."""
import io
from datetime import datetime as D

import pytest

from etdms.filetime import find_datetime, start_time
from etdms.parsers import parse_file
from test_server import _login, web  # noqa: F401 - fixture dùng chung


@pytest.mark.parametrize("name, want", [
    ("DC32_2026-01-10_run", D(2026, 1, 10)),
    ("DC32_2026-01-10_0830", D(2026, 1, 10, 8, 30)),
    ("2026-01-10_08-30-15_DC32", D(2026, 1, 10, 8, 30, 15)),
    ("DC32_20260110", D(2026, 1, 10)),
    ("20260110083015", D(2026, 1, 10, 8, 30, 15)),
    ("20260110_083015_DC32", D(2026, 1, 10, 8, 30, 15)),
    ("10.04.2026 DC32", D(2026, 4, 10)),
    ("log_10042026", D(2026, 4, 10)),
    ("20122026", D(2026, 12, 20)),
    ("2026-01-10_123", D(2026, 1, 10)),          # 123 là số thứ tự, không phải giờ
    ("2026-01-10_9999", D(2026, 1, 10)),
    ("10/04/2026 8:05", D(2026, 4, 10, 8, 5)),
    ("DC32_run5", None), ("2026-13-45", None), ("SN1234567890", None),
])
def test_ngay_trong_ten_file(name, want):
    assert find_datetime(name) == want


def _start(tmp_path, name, text, mtime=None):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    pt = parse_file(p)
    return pt, *start_time(pt, p.stem, mtime)


def test_thu_tu_uu_tien(tmp_path):
    m = D(2020, 1, 1)
    full = "Timestamp,A\n2026-01-10 08:00:05,1\n2026-01-10 08:00:01,2\n"
    assert _start(tmp_path, "x_2025-05-05.csv", full, m)[1:] == (D(2026, 1, 10, 8, 0, 1), "content")
    head = "# Calibration date: 2024-01-01\n# Start time: 2026-02-03 09:10\nA,B\n1,2\n"
    assert _start(tmp_path, "y_2025-05-05.csv", head, m)[1:] == (D(2026, 2, 3, 9, 10), "header")
    assert _start(tmp_path, "z_2025-05-05.csv", "A,B\n1,2\n", m)[1:] == (D(2025, 5, 5), "name")
    assert _start(tmp_path, "z.csv", "A,B\n1,2\n", m)[1:] == (m, "mtime")
    assert _start(tmp_path, "z.csv", "A,B\n1,2\n")[1:] == (None, None)


def test_cot_chi_co_gio_khong_bi_gan_ngay_hom_nay(tmp_path):
    clock = "Time,A\n23:59:59,1\n00:00:01,2\n"
    pt, t, src = _start(tmp_path, "DC32_2026-01-10.csv", clock)
    assert (t, src) == (D(2026, 1, 10, 23, 59, 59), "name")
    assert pt.df["Time"].iloc[1].startswith("2026-01-11 00:00:01")          # qua nửa đêm
    pt, t, _ = _start(tmp_path, "run.csv", clock)
    assert pt.time_col is None and t is None and any(n["rule"] == "no_date" for n in pt.notes)
    assert parse_file(tmp_path / "run.csv", D(2026, 3, 4, 7)).df["Time"].iloc[0].startswith("2026-03-04 23:59:59")


def test_ngay_va_gio_hai_cot(tmp_path):
    pt, t, src = _start(tmp_path, "a.csv", "Date,Time,A\n10/01/2026,08:00:01,1\n10/01/2026,08:00:02,2\n")
    assert (t, src) == (D(2026, 1, 10, 8, 0, 1), "content") and list(pt.df.columns) == ["Date", "A"]


def test_cot_so_giay_khong_phai_ngay(tmp_path):
    pt, t, src = _start(tmp_path, "a_2026-01-10.csv", "Time [s],A\n2000,1\n2001,2\n")
    assert pt.time_col is None and (t, src) == (D(2026, 1, 10), "name") and "Time" in pt.df.columns


# ---------- API ----------
def _check(c, name, text, **form):
    return c.post("/api/import_check", data={"file": (io.BytesIO(text.encode()), name), **form},
                  content_type="multipart/form-data")


def test_nhap_nhieu_file(web, tmp_path, monkeypatch):  # noqa: F811
    from etdms import config
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    c = _login(web)[0]
    ts = "Timestamp,A\n2026-01-{0} 08:00:00,{1}\n"
    a = _check(c, "log.csv", ts.format(10, 1)).json
    b = _check(c, "log.csv", ts.format(11, 2)).json                          # trùng tên, khác nội dung
    d = _check(c, "DC33_x.csv", "# DC33\nA\n5\n", mtime="2026-02-02T07:00:00").json
    bad = _check(c, "hong.docx", "x").json
    assert (a["start"], a["start_source"]) == ("2026-01-10T08:00:00", "content")
    assert d["start_source"] == "mtime" and d["codes"] == ["DC33"] and bad["status"] == "error"
    assert c.get("/api/sessions").json == []                                 # chỉ đọc thử, chưa ghi

    def imp(r, **kw):
        return c.post("/api/import", json={"token": r["token"], "start": r["start"], **kw})
    assert imp(a).status_code == 400                                         # chưa nhập mã linh kiện
    assert imp(a, equipment="DC32").json["session"] == "DC32_log"
    assert imp(b, equipment="dc32").json["session"] == "DC32_log_20260111_080000"
    r = c.post("/api/import", json={"token": d["token"], "equipment": "LK5", "start": "2026-02-03T09:00"}).json
    assert r["status"] == "imported" and r["equipment"] == "LK5"
    got = {s["session"]: (s["equipment"], s["started_at"][:16]) for s in c.get("/api/sessions").json}
    assert got == {"DC32_log": ("DC32", "2026-01-10 08:00"), "DC32_log_20260111_080000": ("DC32", "2026-01-11 08:00"),
                   "LK5_DC33_x": ("LK5", "2026-02-03 09:00")}
    again = _check(c, "khac_ten.csv", ts.format(10, 1)).json
    assert again["status"] == "skipped" and "DC32_log" in again["reason"]
    assert imp(a, equipment="DC32").status_code == 400                       # không nhập lại lần hai


def test_huy_va_phan_quyen_file_cho(web, tmp_path, monkeypatch):  # noqa: F811
    from etdms import config
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    c = _login(web)[0]
    r = _check(c, "../../a.csv", "A\n1\n").json
    p = web.STAGED[r["token"]]["path"]
    assert p.name == "a.csv" and (tmp_path / "up") in p.parents
    assert c.post("/api/import_cancel", json={"token": r["token"]}).status_code == 200
    assert not p.exists()
    v = web.app.test_client()
    v.post("/api/login", json={"username": "xem"})
    assert _check(v, "a.csv", "A\n1\n").status_code == 403


# ---------- File V8_Logger giả lập ----------
def test_v8_logger_nhieu_cot_khac_utf8(tmp_path):
    """Ba cột có byte không phải UTF-8 + 12 chữ số: không thừa dòng, giữ đúng byte gốc, cột tiếng Việt vẫn đúng."""
    import make_v8_mock
    import nap_v8_logger
    import pandas as pd
    from etdms import models
    make_v8_mock.make(tmp_path / "v8", rows=400)
    for p in (tmp_path / "v8").iterdir():
        with pytest.raises(UnicodeDecodeError):
            pd.read_csv(p)
        sep = {"001": b",", "205": b";", "930": b"\t"}[p.stem[-3:]]
        raw = [ln.split(sep) for ln in p.read_bytes().split(b"\n")[1:-1]]
        pt = parse_file(p)
        assert pt.df.shape == (400, 203)
        assert set(pt.meta["column_encodings"]) == set(make_v8_mock.ID_COLS)
        for k, c in enumerate(make_v8_mock.ID_COLS, start=1):
            assert [x.encode(pt.meta["column_encodings"][c]) for x in pt.df[c]] == [r[k] for r in raw]
        assert set(pt.df["Ghi chú"]) == {"chạy ổn định", "tăng tải"}
    eng = models.get_engine(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    models.init_db(eng)
    r = nap_v8_logger.load_folder(tmp_path / "v8", "DC32", eng, models.make_session_factory(eng))
    assert list(r["ket_qua"]) == ["đã lưu"] * 3 and list(r["dong"]) == [400] * 3
    eng.dispose()


@pytest.mark.parametrize("name, data, col, want", [
    ("a.dat", b"# m\xe1y\n Time A B\n 2026-01-10T08:00:00 \x85\xa0123456789012 1\n", "A", "…\xa0123456789012"),
    ("a.csv", "Timestamp,Nhiệt độ\n2026-01-10 08:00:00,1\n".encode("utf-16"), "Nhiệt độ", "1"),
    ("b.csv", "# máy số à\nTimestamp,Ghi chú,B\n2026-01-10 08:00:00,à,".encode() + b"\xff\n", "Ghi chú", "à"),
])
def test_bang_ma_khac(tmp_path, name, data, col, want):
    (tmp_path / name).write_bytes(data)
    pt = parse_file(tmp_path / name)
    assert pt.df[col].tolist() == [want] and pt.time_col
    if name == "b.csv":
        assert pt.meta["header_comments"] == ["máy số à"]
