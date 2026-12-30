"""Thành phần (linh kiện) đã tích hợp của từng động cơ và ghi chú số lô.

Mỗi động cơ có danh sách riêng. Động cơ đã thử nhưng không lưu lịch sử tích hợp thì danh sách trống;
thành phần chưa biết số lô thì để trống ghi chú. part_type giữ tên các loại đã dùng để gợi ý khi thêm.
"""
from sqlalchemy import func, select

from .assembly import get_or_create
from .codes import is_engine, norm_code
from .models import AuditLog, Component, EnginePart, PartType, utcnow

MAX_NAME, MAX_LOT = 100, 500


class PartError(Exception):
    pass


def list_parts(db, code: str) -> list[dict]:
    q = select(PartType.id, PartType.name, EnginePart.lot).join(EnginePart, EnginePart.part_type_id == PartType.id) \
        .join(Component).where(Component.code == norm_code(code)).order_by(EnginePart.id)
    return [{"id": i, "name": n, "lot": lot} for i, n, lot in db.execute(q)]


def type_names(db) -> list[str]:
    return list(db.scalars(select(PartType.name).order_by(PartType.name)))


def _audit(db, user, code, msg):
    db.add(AuditLog(username=user, action="parts", object_type="component", object_id=code, detail={"msg": msg}))
    return msg


def _lot(name: str, lot) -> str:
    lot = str(lot or "").strip()
    if len(lot) > MAX_LOT:
        raise PartError(f"Ghi chú số lô của {name} dài quá {MAX_LOT} ký tự")
    return lot


def _row(db, code: str, type_id) -> tuple[EnginePart, PartType]:
    r = db.execute(select(EnginePart, PartType).join(PartType, PartType.id == EnginePart.part_type_id)
                   .join(Component, Component.id == EnginePart.component_id)
                   .where(Component.code == code, PartType.id == int(type_id))).first() if str(type_id).isdecimal() else None
    if r is None:
        raise PartError(f"Thành phần này không còn trong {code}, hãy tải lại trang")
    return r


def add_part(db, code: str, name: str, lot: str = "", user: str | None = None) -> str:
    """Thêm một thành phần vào động cơ. Tên trùng loại đã có (không phân biệt hoa thường) thì dùng lại loại đó."""
    code, name = norm_code(code), " ".join(str(name or "").split())
    if not is_engine(code):
        raise PartError("Chọn động cơ, vd ĐC32")
    if not name:
        raise PartError("Nhập tên thành phần")
    if len(name) > MAX_NAME:
        raise PartError(f"Tên thành phần dài quá {MAX_NAME} ký tự")
    lot = _lot(name, lot)
    t = next((x for x in db.scalars(select(PartType)) if x.name.casefold() == name.casefold()), None)
    if t is None:
        t = PartType(name=name)
        db.add(t)
        db.flush()
    comp = get_or_create(db, code)
    if db.scalar(select(EnginePart.id).where(EnginePart.component_id == comp.id, EnginePart.part_type_id == t.id)):
        raise PartError(f"{code} đã có {t.name}. Sửa ghi chú số lô ở dòng đó")
    db.add(EnginePart(component_id=comp.id, part_type_id=t.id, lot=lot, updated_by=user))
    return _audit(db, user, code, f"Thêm {t.name} vào {code}" + (f", số lô: {lot}" if lot else ""))


def set_lots(db, code: str, lots: dict, user: str | None = None) -> str:
    """Sửa ghi chú số lô {id loại: ghi chú}. Để trống vẫn giữ thành phần trong danh sách."""
    code = norm_code(code)
    if not isinstance(lots, dict):
        raise PartError("Dữ liệu số lô không hợp lệ")
    changes = []
    for tid, lot in lots.items():
        row, t = _row(db, code, tid)
        lot = _lot(t.name, lot)
        if lot != row.lot:
            changes.append(f"{t.name}: {row.lot or '(trống)'} → {lot or '(trống)'}")
            row.lot, row.updated_by, row.updated_at = lot, user, utcnow()
    if not changes:
        return "Không có thay đổi"
    _audit(db, user, code, "; ".join(changes))       # số lô cũ vẫn tra lại được trong nhật ký
    return f"Đã lưu số lô của {code}"


def remove_part(db, code: str, type_id, user: str | None = None) -> str:
    code = norm_code(code)
    row, t = _row(db, code, type_id)
    msg = f"Xóa {t.name} khỏi {code}" + (f", số lô: {row.lot}" if row.lot else "")
    db.delete(row)
    db.flush()
    if not db.scalar(select(func.count()).where(EnginePart.part_type_id == t.id)):
        db.delete(t)                                  # không động cơ nào còn dùng thì thôi gợi ý, tránh giữ tên gõ sai
    return _audit(db, user, code, msg)
