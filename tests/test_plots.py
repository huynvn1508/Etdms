"""Trang Tra cứu: 4 đồ thị, mọi đại lượng vẽ theo cột đầu tiên của file."""
import pandas as pd
import pytest

from etdms import models, pipeline, query
from etdms.parsers import parse_file


@pytest.fixture()
def db(tmp_path):
    eng = models.get_engine(f"sqlite:///{(tmp_path / 'p.db').as_posix()}")
    models.init_db(eng)
    SF = models.make_session_factory(eng)

    def add(name, body, auto=True):
        f = tmp_path / f"{name}.csv"
        f.write_text(body, encoding="utf-8")
        assert pipeline.import_file(eng, SF, f, name, "DC32", auto_params=auto)["status"] == "imported"
        return eng
    yield add
    eng.dispose()


def test_cot_dau_la_ngay_gio_du_co_cot_khac_ten_time(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("Luc do,Time,V\n2026-01-01 08:00:00,2020-01-01 00:00:00,1\n2026-01-01 08:00:01,2020-01-01 00:00:00,2\n")
    assert parse_file(f).time_col == "Luc do"


def test_cot_dau_chi_co_gio_van_ghep_voi_cot_ngay(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("Gio,Date,V\n08:00:00,2026-01-01,1\n08:00:01,2026-01-01,2\n")
    pt = parse_file(f)
    assert pd.Timestamp(pt.df[pt.time_col][1]) == pd.Timestamp("2026-01-01 08:00:01")


def test_truc_x_la_ngay_gio_trong_file(db):
    eng = db("a", "Time,Temp [degC],Speed [rpm]\n2026-01-01 08:00:00.250,80,1\n2026-01-01 08:00:01,81,2\n")
    d = query.plot_data(eng, ["TEMP", "SPEED"], ["a"])
    assert d["axes"]["a"] == {"kind": "ts", "name": "Time", "unit": None}
    t0 = pd.Timestamp("2026-01-01 08:00:00.250", tz="UTC").timestamp() * 1000
    assert d["series"]["TEMP"]["a"] == {"x": [t0, t0 + 750], "y": [80, 81], "unit": "degC"}
    assert d["series"]["SPEED"]["a"]["x"] == [t0, t0 + 750]
    assert [r["parameter"] for r in d["stats"]] == ["TEMP", "SPEED"]
    assert d["rows"][0]["x"] == "2026-01-01 08:00:00.250"


@pytest.mark.parametrize("auto", [True, False])
def test_truc_x_la_so_dem_khi_cot_dau_la_so(db, auto):
    """Cột thời gian dạng 0; 0.5; 1 giây: dùng đúng giá trị trong file, không dùng số thứ tự dòng."""
    eng = db("b", "Time [s];Temp\n0;80\n0.5;\n1;82\n", auto)
    p = "TEMP" if auto else "Temp"
    d = query.plot_data(eng, [p], ["b"])
    assert d["axes"]["b"] == {"kind": "num", "name": "Time", "unit": "s"}
    assert (d["series"][p]["b"]["x"], d["series"][p]["b"]["y"]) == ([0, 1], [80, 82])


def test_dinh_nhon_khong_mat_khi_rut_gon(db):
    v = [0] * 5000
    v[2501] = 999
    t = pd.date_range("2026-01-01", periods=5000, freq="s")
    eng = db("c", "Time,V\n" + "\n".join(f"{a},{b}" for a, b in zip(t, v)))
    s = query.plot_data(eng, ["V"], ["c"], buckets=100)["series"]["V"]["c"]
    assert max(s["y"]) == 999 and len(s["y"]) <= 202 and s["x"] == sorted(s["x"])


def test_thong_ke_khop_ban_xuat_excel_va_so_lon(db):
    eng = db("d", f"Time,N,V\n2026-01-01 08:00:00,{10**20},1\n2026-01-01 08:00:01,{10**20 + 7},4\n")
    d = query.plot_data(eng, ["N", "V"], ["d"])
    ref = query.stats(eng, params=["N", "V"], session=["d"], good_only=True).set_index("parameter")
    for r in d["stats"]:
        assert [r[k] for k in ("n", "min", "max", "mean", "std")] == pytest.approx(
            list(ref.loc[r["parameter"], ["n", "min", "max", "mean", "std"]]))
    assert d["rows"][1]["v"]["N"]["text"] == str(10**20 + 7)       # số vượt 64-bit giữ nguyên chuỗi gốc


def test_khong_chon_gi_hoac_lan_thu_khong_ton_tai(db):
    eng = db("e", "Time,V\n2026-01-01 08:00:00,1\n2026-01-01 08:00:01,2\n")
    assert query.plot_data(eng, [], ["e"])["series"] == {}
    assert query.plot_data(eng, ["V"], ["khong_co"])["stats"] == []


def test_phong_to_tra_ve_du_tung_diem(db):
    t = pd.date_range("2026-01-01", periods=5000, freq="s")
    eng = db("z", "Time,V\n" + "\n".join(f"{a},{i}" for i, a in enumerate(t)))
    t0 = pd.Timestamp("2026-01-01", tz="UTC").timestamp() * 1000
    zoom = lambda a, b: query.plot_data(eng, ["V"], ["z"], buckets=100, ranges={"z": (t0 + a, t0 + b)})   # noqa: E731
    d = zoom(1_000_000, 1_050_000)
    assert d["series"]["V"]["z"]["y"] == list(range(999, 1052))            # đủ mọi điểm, thêm một điểm mỗi bên
    assert d["stats"] == [] and d["rows"] == []
    assert zoom(1_000_200, 1_000_800)["series"]["V"]["z"]["y"] == [1000, 1001]    # vùng giữa hai điểm đo
    assert zoom(9e9, 9.1e9)["series"]["V"]["z"]["y"] == [4999]


def test_api_vung_phong_to_sai_bao_loi():
    from etdms.web import app as webapp
    with webapp.app.test_request_context("/api/plots?p=V&s=a&s=b&from=1&to=2"):
        with pytest.raises(webapp.ApiError):
            webapp.api_plots.__wrapped__(None)
