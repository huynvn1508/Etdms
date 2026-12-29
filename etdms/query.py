"""Data Query & Retrieval + Analytics (Min, Max, Average, Std, so sánh lịch sử)."""
import json

import numpy as np
import pandas as pd
from sqlalchemy import text

from .parsers import split_name_unit

_BASE = """
FROM measurement m
JOIN test_session s ON s.id = m.session_id
LEFT JOIN equipment e ON e.id = s.equipment_id
LEFT JOIN parameter p ON p.id = m.parameter_id
WHERE 1=1
"""


def _filters(equipment=None, session=None, params=None, t_from=None, t_to=None, good_only=False):
    """Ghép điều kiện WHERE bằng tham số bind (chống SQL injection)."""
    sql, args = "", {}
    if equipment:
        sql += " AND e.code = :eq"; args["eq"] = equipment
    if session:
        sess = [session] if isinstance(session, str) else list(session)
        keys = [f"s{i}" for i in range(len(sess))]
        sql += f" AND s.code IN ({','.join(':' + k for k in keys)})"; args.update(zip(keys, sess))
    if params:
        keys = [f"p{i}" for i in range(len(params))]
        # Cho phép lọc theo mã thông số chuẩn hoặc tên cột gốc
        sql += (f" AND (p.code IN ({','.join(':' + k for k in keys)})"
                f" OR m.raw_name IN ({','.join(':' + k for k in keys)}))")
        args.update(zip(keys, params))
    if t_from:
        sql += " AND m.ts >= :t0"; args["t0"] = pd.Timestamp(t_from).to_pydatetime()
    if t_to:
        sql += " AND m.ts <= :t1"; args["t1"] = pd.Timestamp(t_to).to_pydatetime()
    if good_only:
        sql += " AND m.quality = 0"
    return sql, args


def query_measurements(engine, limit=1000, wide=False, **flt) -> pd.DataFrame:
    """Truy xuất giá trị đo. wide=True: xoay về dạng bảng rộng (mỗi thông số 1 cột)."""
    where, args = _filters(**flt)
    sql = (f"SELECT s.code AS session, e.code AS equipment, m.row_no, m.ts, "
           f"COALESCE(p.code, m.raw_name) AS parameter, m.value_num, m.value_text, m.unit, m.quality "
           f"{_BASE}{where} ORDER BY s.code, m.ts, m.source_file_id, m.row_no")
    if limit:
        sql += f" LIMIT {int(limit)}"
    df = pd.read_sql(text(sql), engine, params=args, parse_dates=["ts"])
    if wide and not df.empty:
        df = df.pivot_table(index=["session", "row_no", "ts"], columns="parameter",
                            values="value_num", aggfunc="first").reset_index()
    return df


def stats(engine, group_by_session=True, **flt) -> pd.DataFrame:
    """Min, Max, Average, Std (mẫu), Count theo thông số [và theo phiên].
    Tính bằng SQL aggregate để không phải tải hàng triệu dòng lên RAM.

    Độ lệch chuẩn tính hai lượt: lượt 1 lấy trung bình, lượt 2 cộng (x - mean)^2.
    Không dùng công thức sumsq - n*mean^2 vì công thức đó mất chính xác (có thể ra 0)
    khi giá trị lớn so với độ phân tán, vd cột bộ đếm cỡ 10^20."""
    where, args = _filters(**flt)
    key = "session, parameter" if group_by_session else "parameter"
    sql = f"""
    WITH b AS (
        SELECT s.code AS session, COALESCE(p.code, m.raw_name) AS parameter,
               m.unit AS unit, m.value_num AS v, s.started_at AS started_at
        {_BASE}{where} AND m.value_num IS NOT NULL
    ), a AS (
        SELECT {key}, AVG(v) AS mean FROM b GROUP BY {key}
    )
    SELECT {', '.join('b.' + k.strip() for k in key.split(','))},
           MIN(b.unit) AS unit_min, MAX(b.unit) AS unit_max,
           COUNT(b.v) AS n, MIN(b.v) AS min, MAX(b.v) AS max, a.mean AS mean,
           SUM((b.v - a.mean) * (b.v - a.mean)) AS ss, MIN(b.started_at) AS started_at
    FROM b JOIN a ON {' AND '.join(f'a.{k.strip()} = b.{k.strip()}' for k in key.split(','))}
    GROUP BY {', '.join('b.' + k.strip() for k in key.split(','))}, a.mean
    ORDER BY {'MIN(b.started_at), b.session, ' if group_by_session else ''}b.parameter
    """
    df = pd.read_sql(text(sql), engine, params=args)
    n = df["n"].astype(float)
    df["std"] = (df["ss"] / (n - 1).where(n > 1)).clip(lower=0) ** 0.5
    # Hai đơn vị khác nhau trong cùng nhóm: ghi rõ để người dùng biết, không âm thầm gộp
    mixed = df["unit_min"].notna() & (df["unit_min"] != df["unit_max"])
    df["unit"] = df["unit_max"].where(~mixed, df["unit_min"] + " / " + df["unit_max"] + " (trộn đơn vị)")
    cols = (["session"] if group_by_session else []) + ["parameter", "unit", "n", "min", "max", "mean",
                                                        "std"] + (["started_at"] if group_by_session else [])
    return df[cols]


def compare_sessions(engine, parameter, sessions=None, equipment=None, good_only=True) -> pd.DataFrame:
    """So sánh lịch sử 1 thông số giữa các lần thử nghiệm; thêm chênh lệch so với lần đầu.
    Mặc định chỉ dùng giá trị tốt (quality 0) để không so sánh giá trị sai đơn vị hoặc lỗi."""
    df = stats(engine, group_by_session=True, params=[parameter], session=sessions, equipment=equipment,
               good_only=good_only)
    if not df.empty:
        base = df["mean"].iloc[0]
        df["delta_mean_vs_first"] = df["mean"] - base
        df["delta_pct"] = df["delta_mean_vs_first"] / base * 100 if base else float("nan")
    return df


def list_sessions(engine) -> pd.DataFrame:
    return pd.read_sql(text("""
        SELECT s.code AS session, e.code AS equipment, s.test_type, s.started_at, s.ended_at,
               COUNT(DISTINCT f.id) AS files, SUM(f.n_rows) AS rows
        FROM test_session s LEFT JOIN equipment e ON e.id = s.equipment_id
        LEFT JOIN source_file f ON f.session_id = s.id
        GROUP BY s.id, s.code, e.code, s.test_type, s.started_at, s.ended_at ORDER BY s.started_at"""), engine)


def list_issues(engine, source_file_id=None) -> pd.DataFrame:
    sql = """SELECT f.file_name, v.level, v.rule, v.column_name, v.row_no, v.count, v.message
             FROM validation_issue v JOIN source_file f ON f.id = v.source_file_id"""
    args = {}
    if source_file_id:
        sql += " WHERE f.id = :fid"; args["fid"] = source_file_id
    sql += " ORDER BY f.id, CASE v.level WHEN 'ERROR' THEN 0 WHEN 'WARN' THEN 1 ELSE 2 END"
    return pd.read_sql(text(sql), engine, params=args)


def params_of_sessions(engine, sessions=None, equipment=None) -> list[str]:
    """Danh sách thông số (mã chuẩn hoặc tên cột gốc) có giá trị số trong các lần thử / thiết bị."""
    where, args = _filters(equipment=equipment, session=sessions)
    sql = f"SELECT DISTINCT COALESCE(p.code, m.raw_name) AS parameter {_BASE}{where} AND m.value_num IS NOT NULL ORDER BY 1"
    with engine.connect() as c:
        return [r[0] for r in c.execute(text(sql), args)]


# ---------- Dữ liệu cho 4 đồ thị ở trang Tra cứu ----------
def _first_column(conn, file_id: int, raw_header) -> tuple[str, int | None] | None:
    """Cột đầu tiên của file nếu nó được lưu như một thông số (thời gian dạng số đếm, vd 0; 0.1; 0.2 giây).
    Trả về (tên cột, parameter_id). None: cột đầu tiên là ngày giờ, đã nằm ở measurement.ts.

    to_long ghi lần lượt từng cột từ trái sang, nên bản ghi đầu tiên của file thuộc cột trái nhất được lưu."""
    if not raw_header:
        return None
    r = conn.execute(text("SELECT raw_name, parameter_id FROM measurement WHERE source_file_id = :f ORDER BY id LIMIT 1"),
                     {"f": file_id}).first()
    return (r[0], r[1]) if r and r[0] == split_name_unit(raw_header[0])[0] else None


def _x_axis(conn, session_id: int, df: pd.DataFrame) -> tuple[pd.Series, dict]:
    """Trục X của một lần thử, lấy từ cột đầu tiên của file. Trả về (x, thông tin trục):
      kind "ts" : ngày giờ, x là mili giây tính từ 1970 (giờ ghi trong file, không đổi múi giờ)
      kind "num": số đếm, x là đúng giá trị ghi trong file
      kind "row": file không có thời gian, x là số thứ tự dòng"""
    files = [(f.id, json.loads(f.raw_header) if isinstance(f.raw_header, str) else f.raw_header) for f in conn.execute(
        text("SELECT id, raw_header FROM source_file WHERE session_id = :s ORDER BY id"), {"s": session_id})]
    name = split_name_unit(files[0][1][0])[0] if files and files[0][1] else None
    first = [(fid, _first_column(conn, fid, head)) for fid, head in files]
    if first and all(c for _, c in first):
        parts = []
        for fid, (raw, pid) in first:
            cond = "parameter_id = :p" if pid is not None else "parameter_id IS NULL"
            args = {"s": session_id, "f": fid, "r": raw} | ({"p": pid} if pid is not None else {})
            parts.append(pd.read_sql(text(f"""SELECT source_file_id, row_no, value_num AS x, unit FROM measurement
                WHERE session_id = :s AND {cond} AND source_file_id = :f AND raw_name = :r AND value_num IS NOT NULL"""),
                                     conn, params=args))
        t = pd.concat(parts, ignore_index=True)
        if not t.empty:
            x = df[["source_file_id", "row_no"]].merge(t, how="left", on=["source_file_id", "row_no"])["x"]
            units = t["unit"].dropna().unique()
            return x.set_axis(df.index), {"kind": "num", "name": first[0][1][0], "unit": units[0] if len(units) else None}
    if df["ts"].notna().any():
        # Tính bằng hiệu thời gian vì datetime64 có thể ở đơn vị us hoặc ns tùy bản pandas
        return ((df["ts"] - pd.Timestamp(0)) / pd.Timedelta(milliseconds=1)).round(3), {"kind": "ts", "name": name, "unit": None}
    return df["row_no"].astype(float), {"kind": "row", "name": None, "unit": None}


def _thin(x: np.ndarray, y: np.ndarray, buckets: int) -> np.ndarray:
    """Chọn điểm để vẽ: mỗi đoạn giữ điểm nhỏ nhất và lớn nhất, nên đỉnh nhọn ngắn không bị mất như khi lấy cách quãng."""
    n = len(y)
    if n <= 2 * buckets:
        return np.arange(n)
    keep = {0, n - 1}
    for part in np.array_split(np.arange(n), buckets):
        keep.update((int(part[y[part].argmin()]), int(part[y[part].argmax()])))
    return np.array(sorted(keep))


def _window(x: np.ndarray, y: np.ndarray, lo: float, hi: float) -> tuple[np.ndarray, np.ndarray]:
    """Các điểm trong [lo, hi], kèm một điểm liền trước và liền sau để đường vẽ chạm mép vùng phóng to."""
    inside = (x >= lo) & (x <= hi)
    keep = inside.copy()
    if inside.any():
        keep[:-1] |= inside[1:]
        keep[1:] |= inside[:-1]
    else:                                         # vùng nằm giữa hai điểm đo
        before, after = np.flatnonzero(x < lo), np.flatnonzero(x > hi)
        keep[before[-1:]] = True
        keep[after[:1]] = True
    return x[keep], y[keep]


def plot_data(engine, params: list[str], sessions: list[str], good_only=True, buckets=750, n_rows=50,
              ranges: dict[str, tuple[float, float]] | None = None) -> dict:
    """Dữ liệu vẽ nhiều đại lượng của nhiều lần thử, tất cả theo cột đầu tiên của file.

    Đổi mã thông số ra id trước để SQLite dùng được chỉ mục (session_id, parameter_id): file 203 cột x 18.000 dòng
    có 3,6 triệu bản ghi, lọc theo tên phải quét hết.

    ranges: vùng đang phóng to của từng lần thử, theo đơn vị của trục X. Khi có, chỉ trả về axes và series, và việc
    rút gọn điểm chỉ tính trong vùng đó nên càng phóng to càng thấy đủ từng điểm đo."""
    params = list(dict.fromkeys(params))
    axes, series, stat, rows = {}, {p: {} for p in params}, [], []
    if not params or not sessions:
        return {"axes": axes, "series": series, "stats": stat, "rows": rows}
    with engine.connect() as conn:
        keys = {f"p{i}": p for i, p in enumerate(params)}
        ids = {r[0]: r[1] for r in conn.execute(
            text(f"SELECT id, code FROM parameter WHERE code IN ({','.join(':' + k for k in keys)})"), keys)}
        for si, code in enumerate(dict.fromkeys(sessions)):
            sid = conn.execute(text("SELECT id FROM test_session WHERE code = :c"), {"c": code}).scalar()
            if sid is None:
                continue
            cond = [f"(parameter_id IS NULL AND raw_name IN ({','.join(':' + k for k in keys)}))"]
            if ids:
                cond.append(f"parameter_id IN ({','.join(str(int(i)) for i in ids)})")
            cols = "source_file_id, row_no, ts, parameter_id, raw_name, value_num, value_text, unit, quality"
            # UNION ALL thay cho OR: mỗi nhánh dùng được chỉ mục
            sql = " UNION ALL ".join(f"SELECT {cols} FROM measurement WHERE session_id = :sid AND {c}" for c in cond)
            df = pd.read_sql(text(sql), conn, params={"sid": sid, **keys}, parse_dates=["ts"])
            if df.empty:
                continue
            df["parameter"] = df["parameter_id"].map(ids).astype(object).fillna(df["raw_name"])
            df["x"], axes[code] = _x_axis(conn, sid, df)
            order = ["ts", "source_file_id", "row_no"] if axes[code]["kind"] == "ts" else ["source_file_id", "row_no"]
            df = df.sort_values(order, kind="stable")
            if not rows and ranges is None:
                rows = _first_rows(df, code, axes[code], n_rows)
            num = df[np.isfinite(df["value_num"].astype(float))]
            if good_only:
                num = num[num["quality"] == 0]
            for p, g in num.groupby("parameter"):
                units = g["unit"].dropna().unique()
                unit = " / ".join(units) + (" (trộn đơn vị)" if len(units) > 1 else "") if len(units) else None
                v = g["value_num"].astype(float)
                if ranges is None:
                    stat.append({"session": code, "parameter": p, "unit": unit, "n": len(g), "min": float(v.min()),
                                 "max": float(v.max()), "mean": float(v.mean()),
                                 "std": float(v.std()) if len(g) > 1 else None})
                g = g[g["x"].notna()]             # dòng có thời gian lỗi không đặt được lên trục X
                x, y = g["x"].to_numpy(float), g["value_num"].to_numpy(float)
                if ranges is not None and code in ranges:
                    x, y = _window(x, y, *ranges[code])
                k = _thin(x, y, buckets)
                series[p][code] = {"x": x[k].tolist(), "y": y[k].tolist(), "unit": unit}
    pos = {p: i for i, p in enumerate(params)}
    stat.sort(key=lambda r: pos[r["parameter"]])  # giữ thứ tự lần thử trong từng đại lượng
    return {"axes": axes, "series": series, "stats": stat, "rows": rows}


def _first_rows(df: pd.DataFrame, code: str, axis: dict, n: int) -> list[dict]:
    """n dòng đầu của lần thử, mỗi đại lượng một cột. Giữ cả giá trị bị đánh dấu và chuỗi gốc để người dùng soi."""
    out: dict[tuple, dict] = {}
    for r in df.itertuples():
        key = (r.source_file_id, r.row_no)
        if key not in out:
            if len(out) == n:
                continue
            x = None if pd.isna(r.x) else (f"{r.ts:%Y-%m-%d %H:%M:%S.%f}"[:-3].removesuffix(".000")
                                           if axis["kind"] == "ts" else float(r.x))
            out[key] = {"session": code, "row_no": int(r.row_no), "x": x, "v": {}}
        v = r.value_num
        out[key]["v"][r.parameter] = {"v": float(v) if v is not None and np.isfinite(v) else None,
                                      "text": r.value_text or None, "q": int(r.quality)}
    return list(out.values())
