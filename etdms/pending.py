"""Cột lạ chờ admin duyệt.

Khi nhập file, cột chưa có trong danh mục vẫn được lưu đủ giá trị (measurement.parameter_id = NULL, tên cột gốc,
đơn vị gốc) và được ghi vào bảng pending_column. Admin duyệt thì cột được gán vào một thông số chuẩn (mới hoặc có sẵn),
và các giá trị đã lưu được chuẩn hóa lại y như khi nhập một cột đã có trong danh mục.
"""
import re

from sqlalchemy import case, delete, func, insert, literal, select, update

from .models import AuditLog, Measurement, Parameter, ParameterAlias, PendingColumn, ValidationIssue
from .standardize import Standardizer, norm_alias, norm_unit, suggest_code, unmapped_issue


def fill_from_old_data(conn) -> None:
    """DB của bản cũ chưa có bảng pending_column: đưa các cột từng lưu mà chưa gán thông số vào danh sách chờ."""
    m = Measurement
    known = set(conn.scalars(select(ParameterAlias.alias)))
    rows = [dict(source_file_id=f, raw_name=raw, alias=norm_alias(raw), unit=unit, n_values=n,
                 data_type="float" if n_num >= n / 2 else "text")
            for f, raw, unit, n, n_num in conn.execute(
                select(m.source_file_id, m.raw_name, func.min(m.unit), func.count(), func.count(m.value_num))
                .where(m.parameter_id.is_(None)).group_by(m.source_file_id, m.raw_name)
                .order_by(m.source_file_id, func.min(m.id)))
            if norm_alias(raw) not in known]
    if rows:
        conn.execute(insert(PendingColumn), rows)


def list_pending(db) -> list[dict]:
    """Mỗi tên cột một dòng, gộp từ mọi file đang chờ, theo thứ tự cột trong file."""
    out: dict[str, dict] = {}
    for c in db.scalars(select(PendingColumn).order_by(PendingColumn.id)):
        r = out.setdefault(c.alias, {"alias": c.alias, "raw_name": c.raw_name, "units": [], "data_type": c.data_type,
                                     "code": suggest_code(c.alias), "files": set(), "values": 0})
        if c.unit and c.unit not in r["units"]:
            r["units"].append(c.unit)
        r["files"].add(c.source_file_id)
        r["values"] += c.n_values
    return [r | {"files": len(r["files"])} for r in out.values()]


def _number(v, label: str) -> float | None:
    if v in (None, ""):
        return None
    try:
        x = float(str(v).strip().replace(",", "."))
    except ValueError:
        x = float("nan")
    if not abs(x) < float("inf"):
        raise ValueError(f"{label} không phải số: {v}")
    return x


def approve(db, items: list[dict], user: str | None) -> dict:
    """items: [{alias, code, unit, min, max}]. Mã đã có trong danh mục thì gán cột vào thông số đó và giữ nguyên
    đơn vị, ngưỡng của nó; mã chưa có thì tạo thông số mới. Lỗi ở một cột thì báo lỗi, không ghi gì
    (nơi gọi chạy trong một giao dịch)."""
    waiting = {r["alias"]: r for r in list_pending(db)}
    params = {p.code: p for p in db.scalars(select(Parameter))}
    n_new, done = 0, []
    for it in items:
        w = waiting.pop(str(it.get("alias") or ""), None)
        if w is None:
            raise ValueError(f"Cột {it.get('alias')} không còn chờ duyệt. Tải lại trang")
        name = w["raw_name"]
        code = re.sub(r"\s+", "_", str(it.get("code") or "").strip()).upper()
        if not re.fullmatch(r"[\w.-]{1,100}", code):
            raise ValueError(f"Cột {name}: mã thông số chỉ gồm chữ, số, dấu _ - . và tối đa 100 ký tự")
        p = params.get(code)
        if p is None:
            lo, hi = _number(it.get("min"), f"Cột {name}: ngưỡng dưới"), _number(it.get("max"), f"Cột {name}: ngưỡng trên")
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"Cột {name}: ngưỡng dưới lớn hơn ngưỡng trên")
            unit = norm_unit(str(it.get("unit") or "")) or (w["units"][0] if w["units"] else None)
            p = params[code] = Parameter(code=code, name=name, std_unit=unit, data_type=w["data_type"],
                                         valid_min=lo, valid_max=hi)
            db.add(p)
            db.flush()
            n_new += 1
        db.add(ParameterAlias(alias=w["alias"], parameter_id=p.id, source_unit=w["units"][0] if w["units"] else None))
        done.append({"column": name, "parameter": code})
    db.flush()
    db.add(AuditLog(username=user, action="approve_columns", object_type="parameter_alias",
                    object_id=str(len(done)), detail={"columns": done}))
    return {"approved": len(done), "new_parameters": n_new, "unit_errors": apply_aliases(db)}


def apply_aliases(db) -> list[str]:
    """Chuẩn hóa giá trị của các cột đang chờ mà tên cột vừa có trong danh mục, rồi bỏ khỏi danh sách chờ.
    Trả về lỗi đổi đơn vị (nếu có). Kết quả giống hệt to_long với cột đã có trong danh mục."""
    std = Standardizer(db)
    todo: dict[int, list] = {}
    for c in db.scalars(select(PendingColumn).order_by(PendingColumn.id)):
        if c.alias in std.aliases:
            todo.setdefault(c.source_file_id, []).append(c)
    errors = []
    for fid, cols in todo.items():
        issues = []
        for c in cols:
            al = std.aliases[c.alias]
            p, src = std.params[al.parameter_id], c.unit or al.source_unit
            if p.std_unit is None and src:
                p.std_unit = src
            c.parameter_id, c.new_unit, c.factor, c.offset, c.unit_ok = p.id, p.std_unit or src, 1.0, 0.0, 1
            try:
                c.factor, c.offset = std._factor(src, p.std_unit)
            except ValueError as e:
                c.new_unit, c.unit_ok = src, 0
                errors.append(f"{c.raw_name}: {e}")
                issues.append(ValidationIssue(
                    source_file_id=fid, level="ERROR", rule="unit", column_name=c.raw_name, count=c.n_values,
                    message=f"{e}. Giá trị giữ đơn vị {src} và bị đánh dấu lỗi; "
                            f"thêm quy tắc đổi đơn vị rồi nhập lại file"))
        db.flush()
        _convert_file(db, fid)
        issues += _range_issues(db, fid, {c.raw_name: std.params[c.parameter_id] for c in cols})
        db.add_all(issues)
        db.execute(delete(PendingColumn).where(PendingColumn.source_file_id == fid, PendingColumn.parameter_id.is_not(None)))
        # Dòng "n cột chờ duyệt" trong kết quả kiểm tra của file: tính lại theo số cột còn chờ
        db.execute(delete(ValidationIssue).where(ValidationIssue.source_file_id == fid, ValidationIssue.rule == "unmapped"))
        left = list(db.scalars(select(PendingColumn.raw_name).where(PendingColumn.source_file_id == fid)))
        if left:
            db.add(ValidationIssue(source_file_id=fid, **unmapped_issue(left)))
        db.flush()
    return errors


def _convert_file(db, fid: int) -> None:
    """Một lệnh UPDATE cho mọi cột của một file: file 203 cột x 18.000 dòng có 3,6 triệu giá trị,
    chạy riêng từng cột sẽ phải quét lại cả file 203 lần."""
    m, c, p = Measurement, PendingColumn, Parameter
    v = m.value_num * c.factor + c.offset
    db.execute(update(m).where(
        m.source_file_id == fid, m.parameter_id.is_(None), c.source_file_id == fid, c.raw_name == m.raw_name,
        c.parameter_id.is_not(None), p.id == c.parameter_id,
    ).values(
        parameter_id=c.parameter_id, value_num=v, unit=c.new_unit,
        quality=case((c.unit_ok == 0, literal(2)), ((p.data_type == "float") & m.value_num.is_(None), literal(2)),
                     ((v < p.valid_min) | (v > p.valid_max), literal(1)), else_=literal(0)),
    ).execution_options(synchronize_session=False))


def _range_issues(db, fid: int, params: dict) -> list[ValidationIssue]:
    """Đếm giá trị ngoài ngưỡng của các cột vừa duyệt, gồm cả cột sai đơn vị như lúc nhập file."""
    params = {raw: p for raw, p in params.items() if p.valid_min is not None or p.valid_max is not None}
    if not params:
        return []
    m, p = Measurement, Parameter
    rows = db.execute(select(m.raw_name, func.count(), func.min(m.row_no)).join(p, p.id == m.parameter_id)
                      .where(m.source_file_id == fid, (m.value_num < p.valid_min) | (m.value_num > p.valid_max))
                      .group_by(m.raw_name)).all()
    return [ValidationIssue(source_file_id=fid, level="WARN", rule="out_of_range", column_name=raw, row_no=row, count=n,
                            message=f"{n} giá trị ngoài ngưỡng [{params[raw].valid_min}, {params[raw].valid_max}] "
                                    f"{params[raw].std_unit or ''}")
            for raw, n, row in rows if raw in params]
