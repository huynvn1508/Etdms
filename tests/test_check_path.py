"""Trang Kiểm tra: dán đường dẫn file thay cho chọn từ danh sách."""
from test_server import _login, web  # noqa: F401 - fixture dùng chung

GOOD = "Timestamp,A\n2026-01-10 08:00:01,1\n2026-01-10 08:00:01,x\n"


def _check(c, path):
    return c.post("/api/check_path", json={"path": str(path)})


def test_kiem_tra_theo_duong_dan(web, tmp_path):  # noqa: F811
    c, _ = _login(web)
    f = tmp_path / "DC32_a.csv"
    f.write_text(GOOD, encoding="utf-8")
    # Chưa có trong CSDL: kiểm tra tại chỗ, không ghi; nhận cả đường dẫn có ngoặc kép
    r = _check(c, f'"{f}"').json
    assert not r["saved"] and r["reasons"] == [] and r["file"]["n_rows"] == 2 and r["issues"]
    assert c.get("/api/summary").json["files"] == 0
    # Quét và Update xong: trả kết quả đã lưu
    sc = c.post("/api/scan", json={"engine": "DC32", "folder": str(tmp_path)}).json
    i = next(x["i"] for x in sc["rows"] if x["rel"] == f.name)
    assert c.post("/api/update", json={"scan_id": sc["scan_id"], "items": [{"i": i, "tag": "DC32"}]}).json["results"][0]["ok"]
    r = _check(c, f).json
    assert r["saved"] and r["matched"] == "content" and r["file"]["session"] == "DC32_a" and r["issues"]
    # File gốc đã bị xóa: vẫn tra được theo đường dẫn, rồi theo tên
    f.unlink()
    assert _check(c, f).json["matched"] == "path"
    assert _check(c, r"C:\Users\x\dc32_A.csv").json["matched"] == "name"


def test_duong_dan_khong_hop_le(web, tmp_path):  # noqa: F811
    c, _ = _login(web)
    assert _check(c, "").status_code == 400
    assert _check(c, tmp_path / "khong_co.csv").status_code == 404
    assert _check(c, "a\0b.csv").status_code == 404
    assert _check(c, tmp_path).status_code == 404                                     # thư mục
    (tmp_path / "x.docx").write_text("a")
    r = _check(c, tmp_path / "x.docx").json
    assert "không hỗ trợ" in r["reasons"][0] and r["file"]["n_rows"] is None
    (tmp_path / "rong.csv").write_text("")
    assert _check(c, tmp_path / "rong.csv").json["reasons"]


def test_viewer_khong_do_duoc_file_tren_may_chu(web, tmp_path, monkeypatch):  # noqa: F811
    f = tmp_path / "DC32_a.csv"
    f.write_text(GOOD, encoding="utf-8")
    c, _ = _login(web, "xem", "")
    assert _check(c, f).status_code == 200                                            # bản một máy
    monkeypatch.setattr(web, "SERVER_MODE", True)
    co, khong = _check(c, f), _check(c, tmp_path / "khong_co.csv")
    assert co.status_code == khong.status_code == 404 and co.json == khong.json
