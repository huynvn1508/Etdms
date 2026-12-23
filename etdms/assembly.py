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


# ---------- Chèn, thay thế, tháo thành phần ở giữa chuỗi ----------
# Nguyên tắc chung: không sửa bản ghi cũ. Chỉ đóng liên kết đang mở tại ngày t (valid_to = t)
# rồi thêm liên kết mới từ t. Nhờ vậy lần thử trước ngày t vẫn tra ra cấu hình cũ.

def chain_full(db, code: str, t: datetime) -> list[str]:
    """Chuỗi đầy đủ quanh một mã: đi xuống theo thành phần con đầu tiên, rồi đi lên tới cấp cao nhất.
    Vd tra LK5 khi DC32 -> LK5 -> TP4 cho ra [DC32, LK5, TP4]."""
    code = code.strip().upper()
    down: list[str] = []
    x = code
    while (kids := sorted(children_at(db, x, t))) and kids[0] not in down and kids[0] != code:
        down.insert(0, kids[0])
        x = kids[0]
    return down + chain_up(db, code, t)


def _open_link(db, comp: Component) -> AssemblyLink | None:
    return db.scalar(select(AssemblyLink).where(AssemblyLink.child_id == comp.id, AssemblyLink.valid_to.is_(None)))


def _close(db, code: str, t: datetime) -> AssemblyLink | None:
    """Đóng liên kết đang mở của code tại t. Trả về liên kết vừa đóng (hoặc None)."""
    c = db.scalar(select(Component).where(Component.code == code))
    l = _open_link(db, c) if c else None
    if l is None:
        return None
    if t <= l.valid_from:
        raise AssemblyError(f"Ngày phải sau {l.valid_from:%d/%m/%Y}, ngày {code} lắp vào {l.parent.code}")
    l.valid_to = t
    return l


def _attach(db, child: str, parent: str, t: datetime, user: str | None):
    c, p = get_or_create(db, child), get_or_create(db, parent)
    db.add(AssemblyLink(child_id=c.id, parent_id=p.id, valid_from=t, created_by=user))


def _audit(db, user, code, msg):
    db.add(AuditLog(username=user, action="assembly", object_type="component", object_id=code, detail={"msg": msg}))
    return msg


def _norm(x: str | None) -> str:
    return (x or "").strip().upper()


def insert_between(db, lower: str, upper: str, new: str, t: datetime, user: str | None = None) -> str:
    """Chèn new vào giữa lower (cấp dưới) và upper (cấp trên) từ ngày t:
    lower -> upper đóng lại; thêm lower -> new và new -> upper."""
    lower, upper, new = _norm(lower), _norm(upper), _norm(new)
    if not new:
        raise AssemblyError("Nhập mã thành phần cần chèn")
    if parent_at(db, lower, t) != upper:
        raise AssemblyError(f"Tại ngày {t:%d/%m/%Y}, {lower} không lắp trực tiếp vào {upper}")
    if new in chain_full(db, lower, t):
        raise AssemblyError(f"{new} đã có trong chuỗi này")
    if children_at(db, new, t):
        raise AssemblyError(f"{new} đang chứa {', '.join(children_at(db, new, t))}. Tháo ra trước khi chèn")
    _close(db, lower, t)
    old = _close(db, new, t)              # new đang lắp chỗ khác thì tháo ra
    db.flush()
    _attach(db, lower, new, t, user)
    _attach(db, new, upper, t, user)
    msg = f"Chèn {new} giữa {lower} và {upper} từ {t:%d/%m/%Y}" + (f" (tháo {new} khỏi {old.parent.code})" if old else "")
    return _audit(db, user, new, msg)


def replace_component(db, target: str, new: str, t: datetime, user: str | None = None) -> str:
    """Thay target bằng new từ ngày t: new nhận đúng vị trí (cha và các con) của target."""
    target, new = _norm(target), _norm(new)
    if not new or new == target:
        raise AssemblyError("Nhập mã thành phần thay thế")
    if new in chain_full(db, target, t):
        raise AssemblyError(f"{new} đã có trong chuỗi này")
    if children_at(db, new, t):
        raise AssemblyError(f"{new} đang chứa {', '.join(children_at(db, new, t))}. Tháo ra trước khi thay")
    parent, kids = parent_at(db, target, t), children_at(db, target, t)
    if not parent and not kids:
        raise AssemblyError(f"{target} không lắp với thành phần nào tại ngày {t:%d/%m/%Y}")
    for k in kids:
        _close(db, k, t)
    _close(db, target, t)
    _close(db, new, t)
    db.flush()
    for k in kids:
        _attach(db, k, new, t, user)
    if parent:
        _attach(db, new, parent, t, user)
    return _audit(db, user, target, f"Thay {target} bằng {new} từ {t:%d/%m/%Y}")


def remove_component(db, target: str, t: datetime, user: str | None = None) -> str:
    """Tháo target khỏi chuỗi từ ngày t. Các thành phần đang lắp vào target chuyển lên lắp thẳng vào cha của target."""
    target = _norm(target)
    parent, kids = parent_at(db, target, t), children_at(db, target, t)
    if not parent and not kids:
        raise AssemblyError(f"{target} không lắp với thành phần nào tại ngày {t:%d/%m/%Y}")
    for k in kids:
        _close(db, k, t)
    _close(db, target, t)
    db.flush()
    if parent:
        for k in kids:
            _attach(db, k, parent, t, user)
    msg = f"Tháo {target} từ {t:%d/%m/%Y}" + (f", {', '.join(kids)} lắp thẳng vào {parent}" if kids and parent else "")
    return _audit(db, user, target, msg)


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
