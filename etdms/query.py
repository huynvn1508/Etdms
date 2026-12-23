"""Data Query & Retrieval + Analytics (Min, Max, Average, Std, so sánh lịch sử)."""
import pandas as pd
from sqlalchemy import text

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
