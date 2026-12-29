"""Cột lạ chờ admin duyệt: không tự vào danh mục, không mất dữ liệu, duyệt xong giống như nhập sau khi đã có danh mục."""
import pandas as pd
import pytest
from sqlalchemy import select, text

from etdms import models, query
from etdms.models import Parameter, ParameterAlias, PendingColumn
from etdms.pending import apply_aliases, approve, list_pending
from etdms.pipeline import import_file
from test_server import _login, web  # noqa: F401 - fixture dùng chung

A = "Time,Temp [degF],Note,Big,Empty\n2026-01-01 08:00:00,212,ok,100000000000000000007,\n2026-01-01 08:00:01,abc,ok,1,\n2026-01-01 08:00:02,32,,2,\n"
B = "Time,TEMP [K],P [bar]\n2026-02-01 08:00:00,373.15,1\n2026-02-01 08:00:01,1000,2\n"
C = "Time,temp [lạ]\n2026-03-01 08:00:00,5\n"


@pytest.fixture()
def make(tmp_path):
    engines = []

    def new(name):
        eng = models.get_engine(f"sqlite:///{(tmp_path / name).as_posix()}")
        models.init_db(eng)
        engines.append(eng)
        return eng, models.make_session_factory(eng)
    yield new
    for e in engines:
        e.dispose()


def _load(db, tmp_path):
    for n, t in (("a", A), ("b", B), ("c", C)):
        (tmp_path / f"{n}.csv").write_text(t, encoding="utf-8")
        assert import_file(*db, tmp_path / f"{n}.csv", n, "DC32")["status"] == "imported"


def _dump(eng):
    m = pd.read_sql("""SELECT m.source_file_id, p.code, m.raw_name, m.row_no, m.ts, m.value_num, m.value_text, m.unit, m.quality
                       FROM measurement m LEFT JOIN parameter p ON p.id = m.parameter_id ORDER BY m.id""", eng)
    i = pd.read_sql("SELECT source_file_id, level, rule, column_name, row_no, count, message FROM validation_issue "
                    "ORDER BY source_file_id, rule, column_name", eng)
    return m, i


ITEMS = [{"alias": "temp", "code": "engine temp", "unit": "°C", "min": "", "max": "200,5"},
         {"alias": "note", "code": "NOTE"}, {"alias": "big", "code": "BIG"}, {"alias": "p", "code": "P"}]


def test_cho_duyet_roi_duyet_giong_het_nhap_khi_da_co_danh_muc(make, tmp_path):
    late, early = make("late.db"), make("early.db")
    _load(late, tmp_path)
    with late[1]() as db:
        assert db.scalars(select(Parameter)).all() == [] and db.scalars(select(ParameterAlias)).all() == []
        P = {r["alias"]: r for r in list_pending(db)}
    assert list(P) == ["temp", "note", "big", "p"]                      # cột trống không chờ duyệt
    assert P["temp"]["units"] == ["degF", "K", "lạ"] and P["temp"]["files"] == 3 and P["note"]["data_type"] == "text"
    assert "chờ admin duyệt" in " ".join(query.list_issues(late[0])["message"])
    with late[1]() as db, db.begin():
        r = approve(db, ITEMS, "admin")
    assert (r["approved"], r["new_parameters"], len(r["unit_errors"])) == (4, 4, 1)
    with early[1]() as db, db.begin():
        for i in ITEMS:
            p = Parameter(code=i["code"].upper().replace(" ", "_"), name=i["alias"], data_type="text" if i["alias"] == "note" else "float")
            if i["alias"] == "temp":
                p.std_unit, p.valid_max = "degC", 200.5
            db.add(p)
            db.flush()
            db.add(ParameterAlias(alias=i["alias"], parameter_id=p.id))
    _load(early, tmp_path)
    (m1, i1), (m2, i2) = _dump(late[0]), _dump(early[0])
    pd.testing.assert_frame_equal(m1, m2)
    pd.testing.assert_frame_equal(i1, i2)
    t = m1[m1.code == "ENGINE_TEMP"]
    assert t["value_num"].tolist()[0] == pytest.approx(100) and t["quality"].tolist() == [0, 2, 0, 0, 1, 2]
    with late[1]() as db:
        assert list_pending(db) == []


def test_duyet_mot_phan_va_loi_thi_khong_ghi_gi(make, tmp_path):
    db_ = make("x.db")
    _load(db_, tmp_path)
    before = _dump(db_[0])
    for bad in ([ITEMS[1], {"alias": "big", "code": ""}], [ITEMS[1], ITEMS[1]], [{"alias": "khong co", "code": "X"}],
                [{"alias": "p", "code": "P", "min": "5", "max": "1"}], [{"alias": "p", "code": "P", "min": "nan"}]):
        with pytest.raises(ValueError), db_[1]() as db, db.begin():
            approve(db, bad, "admin")
    pd.testing.assert_frame_equal(before[0], _dump(db_[0])[0])
    with db_[1]() as db, db.begin():
        approve(db, [ITEMS[1]], "admin")
    m, i = _dump(db_[0])
    assert set(m[m.code.notna()].raw_name) == {"Note"}
    assert i[(i.rule == "unmapped") & (i.source_file_id == 1)]["count"].tolist() == [2]
    # Cột đã duyệt thì lần nhập sau vào thẳng danh mục
    (tmp_path / "d.csv").write_text("Time,Note\n2026-04-01,x\n", encoding="utf-8")
    assert import_file(*db_, tmp_path / "d.csv", "d", "DC32")["pending_columns"] == 0


def test_db_ban_cu_va_xoa_file(make, tmp_path):
    eng, SF = make("old.db")
    _load((eng, SF), tmp_path)
    with SF() as db:
        want = list_pending(db)
    with eng.begin() as c:
        c.execute(text("DROP TABLE pending_column"))
    models.init_db(eng)                                                 # mở DB bản cũ
    with SF() as db:
        assert list_pending(db) == want
    models.init_db(eng)                                                 # mở lại không nhân đôi
    with SF() as db, db.begin():
        assert list_pending(db) == want
        db.execute(text("DELETE FROM source_file WHERE id = 1"))
    with SF() as db:
        assert {r["alias"] for r in list_pending(db)} == {"temp", "p"}
        assert db.scalar(select(PendingColumn).where(PendingColumn.source_file_id == 1)) is None
        assert apply_aliases(db) == []


def test_api_chi_admin_duyet(web, tmp_path):  # noqa: F811
    _load((web.ENGINE, web.SF), tmp_path)
    c, v = _login(web)[0], web.app.test_client()
    v.post("/api/login", json={"username": "xem"})
    assert len(v.get("/api/params").json["pending"]) == 4 and v.get("/api/params").json["params"] == []
    assert v.post("/api/params/approve", json={"items": ITEMS}).status_code == 403
    assert c.get("/api/summary").json["pending"] == 4
    assert c.post("/api/params/approve", json={"items": []}).status_code == 400
    assert c.post("/api/params/approve", json={"items": [{"alias": "p", "code": "?"}]}).status_code == 400
    # Thêm tên cột ở biểu mẫu cũ cũng là duyệt
    assert c.post("/api/params", json={"code": "PRESSURE", "alias": "P", "unit": "kPa"}).status_code == 200
    r = c.post("/api/params/approve", json={"items": ITEMS[:3]})
    assert r.status_code == 200 and r.json["approved"] == 3 and c.get("/api/summary").json["pending"] == 0
    assert query.stats(web.ENGINE, params=["PRESSURE"])["max"].tolist() == [200]
