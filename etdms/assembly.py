"""Quản lý lắp ghép: DC32 -> LK5 -> TP4, thay đổi theo thời gian.

Data của một thành phần = các lần thử của động cơ đang lắp (trực tiếp hoặc gián tiếp) trong nó
vào thời điểm thử. Vì vậy chuyển DC32 sang LK6 không làm thay đổi data cũ của LK5.
"""
import re
from datetime import datetime

import pandas as pd
from sqlalchemy import and_, or_, select

from .models import AssemblyLink, AuditLog, Component, TestSession, Equipment


class AssemblyError(Exception):
    pass


def comp_type(code: str) -> str:
    m = re.match(r"[A-Za-z]+", code)
    return m.group(0).upper() if m else "?"


def get_or_create(db, code: str) -> Component:
    code = code.strip().upper()
    c = db.scalar(select(Component).where(Component.code == code))
    if c is None:
        c = Component(code=code, comp_type=comp_type(code))
        db.add(c)
        db.flush()
    return c


def _active(t: datetime):
    return and_(AssemblyLink.valid_from <= t, or_(AssemblyLink.valid_to.is_(None), AssemblyLink.valid_to > t))


def parent_at(db, code: str, t: datetime) -> str | None:
    c = db.scalar(select(Component).where(Component.code == code))
    if not c:
        return None
    l = db.scalar(select(AssemblyLink).where(AssemblyLink.child_id == c.id, _active(t)))
    return l.parent.code if l else None


def chain_up(db, code: str, t: datetime) -> list[str]:
    """[DC32, LK5, TP4] tại thời điểm t."""
    out = [code.upper()]
    while (p := parent_at(db, out[-1], t)) and p not in out:
        out.append(p)
    return out


def children_at(db, code: str, t: datetime) -> list[str]:
    c = db.scalar(select(Component).where(Component.code == code))
    if not c:
        return []
    return [l.child.code for l in db.scalars(select(AssemblyLink).where(AssemblyLink.parent_id == c.id, _active(t)))]


def set_parent(db, child: str, parent: str | None, t: datetime, user: str | None = None) -> str:
    """Lắp child vào parent từ ngày t (parent None = tháo ra). Tự đóng lần lắp đang mở."""
    child = child.strip().upper()
    parent = parent.strip().upper() if parent else None
    if parent == child:
        raise AssemblyError("Không thể lắp vào chính nó")
    c = get_or_create(db, child)
    if parent and child in chain_up(db, parent, t):
        raise AssemblyError(f"{parent} đang nằm trong {child}, lắp vậy sẽ tạo vòng lặp")
    open_l = db.scalar(select(AssemblyLink).where(AssemblyLink.child_id == c.id, AssemblyLink.valid_to.is_(None)))
    if open_l:
        if t <= open_l.valid_from:
            raise AssemblyError(f"Ngày phải sau {open_l.valid_from:%d/%m/%Y}, ngày {child} lắp vào {open_l.parent.code}")
        if parent and open_l.parent.code == parent:
            raise AssemblyError(f"{child} đang lắp vào {parent}")
        open_l.valid_to = t
    if parent:
        p = get_or_create(db, parent)
        db.add(AssemblyLink(child_id=c.id, parent_id=p.id, valid_from=t, created_by=user))
    msg = (f"{child} lắp vào {parent} từ {t:%d/%m/%Y}" if parent else f"{child} tháo ra từ {t:%d/%m/%Y}") \
        + (f" (tháo khỏi {open_l.parent.code})" if open_l else "")
    db.add(AuditLog(username=user, action="assembly", object_type="component", object_id=child, detail={"msg": msg}))
    return msg


def history(db, code: str) -> pd.DataFrame:
    c = db.scalar(select(Component).where(Component.code == code))
    if not c:
        return pd.DataFrame()
    rows = [{"thanh_phan": l.child.code, "lap_vao": l.parent.code, "tu_ngay": l.valid_from, "den_ngay": l.valid_to,
             "nguoi_cap_nhat": l.created_by}
            for l in db.scalars(select(AssemblyLink).where(or_(AssemblyLink.child_id == c.id,
                                                                  AssemblyLink.parent_id == c.id))
                                .order_by(AssemblyLink.valid_from))]
    return pd.DataFrame(rows)


def sessions_of(db, code: str) -> list[tuple[TestSession, list[str]]]:
    """Các lần thử gắn với thành phần, kèm chuỗi lắp ghép lúc thử."""
    code = code.upper()
    out = []
    q = select(TestSession, Equipment.code).join(Equipment, Equipment.id == TestSession.equipment_id) \
        .order_by(TestSession.started_at)
    for s, eq in db.execute(q):
        if s.started_at is None:
            continue
        t = s.started_at.replace(tzinfo=None)
        ch = chain_up(db, eq, t)
        if code in ch:
            out.append((s, ch))
    return out
