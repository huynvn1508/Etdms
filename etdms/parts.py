"""Linh kiện của từng động cơ và ghi chú số lô.

Danh mục loại linh kiện dùng chung cho mọi động cơ. Động cơ nào chưa ghi số lô cho loại nào thì không có dòng
trong engine_part, giao diện để trống ô đó: có động cơ đã thử nhưng không lưu lại lịch sử tích hợp.
"""
from sqlalchemy import func, select

from .assembly import get_or_create
from .codes import is_engine, norm_code
from .models import AuditLog, Component, EnginePart, PartType, utcnow

MAX_NAME, MAX_LOT = 100, 500


class PartError(Exception):
    pass


def list_parts(db, code: str) -> list[dict]:
    """Mọi loại linh kiện, kèm số lô của động cơ code ('' = chưa ghi). used: số động cơ đã ghi số lô cho loại đó."""
    lots = dict(db.execute(select(EnginePart.part_type_id, EnginePart.lot).join(Component)
                           .where(Component.code == norm_code(code))).all())
    used = dict(db.execute(select(EnginePart.part_type_id, func.count()).group_by(EnginePart.part_type_id)).all())
    return [{"id": t.id, "name": t.name, "lot": lots.get(t.id, ""), "used": used.get(t.id, 0)}
            for t in db.scalars(select(PartType).order_by(PartType.id))]


def _audit(db, user, code, msg):
    db.add(AuditLog(username=user, action="parts", object_type="component", object_id=code, detail={"msg": msg}))
    return msg


def set_lots(db, code: str, lots: dict, user: str | None = None) -> str:
    """Ghi số lô cho các loại có trong lots {id loại: ghi chú}. Để trống là xóa ghi chú. Loại khác giữ nguyên."""
    code = norm_code(code)
    if not is_engine(code):
        raise PartError("Chỉ ghi số lô linh kiện cho động cơ, vd ĐC32")
    if not isinstance(lots, dict):
        raise PartError("Dữ liệu số lô không hợp lệ")
    changes, comp = [], None
    for tid, lot in lots.items():
        t = db.get(PartType, int(tid)) if str(tid).isdecimal() else None
        if t is None:
            raise PartError("Loại linh kiện không còn trong danh mục, hãy tải lại trang")
        lot = str(lot or "").strip()
        if len(lot) > MAX_LOT:
            raise PartError(f"Ghi chú số lô của {t.name} dài quá {MAX_LOT} ký tự")
        comp = comp or get_or_create(db, code)
        row = db.scalar(select(EnginePart).where(EnginePart.component_id == comp.id, EnginePart.part_type_id == t.id))
        old = row.lot if row else ""
        if lot == old:
            continue
        if not lot:
            db.delete(row)
        elif row:
            row.lot, row.updated_by, row.updated_at = lot, user, utcnow()
        else:
            db.add(EnginePart(component_id=comp.id, part_type_id=t.id, lot=lot, updated_by=user))
        changes.append(f"{t.name}: {old or '(trống)'} → {lot or '(trống)'}")
    if not changes:
        return "Không có thay đổi"
    _audit(db, user, code, "; ".join(changes))       # số lô cũ vẫn tra lại được trong nhật ký
    return f"Đã lưu số lô linh kiện của {code}"


def add_type(db, name: str, user: str | None = None) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise PartError("Nhập tên loại linh kiện")
    if len(name) > MAX_NAME:
        raise PartError(f"Tên loại linh kiện dài quá {MAX_NAME} ký tự")
    if name.casefold() in {n.casefold() for n in db.scalars(select(PartType.name))}:
        raise PartError(f"Đã có loại linh kiện {name}")
    db.add(PartType(name=name))
    return _audit(db, user, None, f"Thêm loại linh kiện {name}")


def delete_type(db, type_id, user: str | None = None) -> str:
    t = db.get(PartType, int(type_id)) if str(type_id).isdecimal() else None
    if t is None:
        raise PartError("Loại linh kiện không còn trong danh mục")
    n = db.scalar(select(func.count()).where(EnginePart.part_type_id == t.id))
    if n:
        raise PartError(f"{n} động cơ đang có số lô {t.name}, xóa số lô trước")
    db.delete(t)
    return _audit(db, user, None, f"Xóa loại linh kiện {t.name}")
