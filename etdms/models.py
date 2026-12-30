"""Mô hình dữ liệu (SQLAlchemy 2.0). Chạy được trên SQLite và PostgreSQL.

Nguyên tắc tránh lỗi tràn số nguyên (SQLite INTEGER chỉ 64-bit):
  - Giá trị đo lưu ở 2 cột: value_num (Float, dùng để tính toán)
    và value_text (chuỗi gốc, giữ nguyên vẹn mọi số rất lớn).
  - Không bao giờ ghi số nguyên Python tùy ý vào cột Integer.
"""
from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, create_engine, delete, event, insert, inspect, select, update, JSON,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config
from .codes import norm_code


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ---------- Danh mục ----------
class Equipment(Base):
    """Thiết bị được thử nghiệm / đo kiểm."""
    __tablename__ = "equipment"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str | None] = mapped_column(String(255))
    model: Mapped[str | None] = mapped_column(String(255))
    serial_no: Mapped[str | None] = mapped_column(String(255))


class TestSession(Base):
    """Một lần thử nghiệm / đo kiểm / bảo dưỡng."""
    __tablename__ = "test_session"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(100), unique=True)
    equipment_id: Mapped[int | None] = mapped_column(ForeignKey("equipment.id"))
    test_type: Mapped[str | None] = mapped_column(String(100))   # thử nghiệm / vận hành / bảo dưỡng ...
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    operator: Mapped[str | None] = mapped_column(String(100))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    equipment = relationship("Equipment")


class SourceFile(Base):
    """File log đầu vào. sha256 dùng để chống nhập trùng."""
    __tablename__ = "source_file"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("test_session.id"))
    file_name: Mapped[str] = mapped_column(String(500))
    file_format: Mapped[str] = mapped_column(String(20))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    parser_name: Mapped[str] = mapped_column(String(100))
    n_rows: Mapped[int | None] = mapped_column(Integer)
    n_columns: Mapped[int | None] = mapped_column(Integer)
    raw_header: Mapped[list | None] = mapped_column(JSON)       # danh sách tên cột gốc
    file_meta: Mapped[dict | None] = mapped_column(JSON)        # sep, encoding, sheet...
    status: Mapped[str] = mapped_column(String(20), default="imported")
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    imported_by: Mapped[str | None] = mapped_column(String(100))
    session = relationship("TestSession")


class Parameter(Base):
    """Danh mục thông số kỹ thuật chuẩn."""
    __tablename__ = "parameter"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(100), unique=True)   # vd: ENGINE_TEMP
    name: Mapped[str | None] = mapped_column(String(255))
    std_unit: Mapped[str | None] = mapped_column(String(50))      # đơn vị chuẩn, vd: degC
    data_type: Mapped[str] = mapped_column(String(20), default="float")
    valid_min: Mapped[float | None] = mapped_column(Float)        # ngưỡng kiểm tra hợp lệ
    valid_max: Mapped[float | None] = mapped_column(Float)


# ---------- Chuẩn hóa ----------
class ParameterAlias(Base):
    """Quy tắc ánh xạ: tên cột gốc trong log -> thông số chuẩn."""
    __tablename__ = "parameter_alias"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(255))               # đã chuẩn hóa chữ thường
    parameter_id: Mapped[int] = mapped_column(ForeignKey("parameter.id"))
    source_unit: Mapped[str | None] = mapped_column(String(50))   # đơn vị trong log nếu khác chuẩn
    __table_args__ = (UniqueConstraint("alias", name="uq_alias"),)
    parameter = relationship("Parameter")


class PendingColumn(Base):
    """Cột trong file log chưa có trong danh mục, chờ admin duyệt (xem pending.py).
    Các cột từ parameter_id trở xuống chỉ dùng tạm trong lúc duyệt; duyệt xong thì dòng bị xóa."""
    __tablename__ = "pending_column"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_file.id", ondelete="CASCADE"))
    raw_name: Mapped[str] = mapped_column(String(255))
    alias: Mapped[str] = mapped_column(String(255), index=True)   # tên cột đã chuẩn hóa, giống parameter_alias
    unit: Mapped[str | None] = mapped_column(String(50))          # đơn vị ghi trong file
    data_type: Mapped[str] = mapped_column(String(20), default="float")
    n_values: Mapped[int] = mapped_column(Integer, default=0)
    parameter_id: Mapped[int | None] = mapped_column(ForeignKey("parameter.id"))
    new_unit: Mapped[str | None] = mapped_column(String(50))
    factor: Mapped[float | None] = mapped_column(Float)
    offset: Mapped[float | None] = mapped_column(Float)
    unit_ok: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("source_file_id", "raw_name", name="uq_pending"),)


class UnitConversion(Base):
    """std = value * factor + offset."""
    __tablename__ = "unit_conversion"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    from_unit: Mapped[str] = mapped_column(String(50))
    to_unit: Mapped[str] = mapped_column(String(50))
    factor: Mapped[float] = mapped_column(Float, default=1.0)
    offset: Mapped[float] = mapped_column(Float, default=0.0)
    __table_args__ = (UniqueConstraint("from_unit", "to_unit", name="uq_unit_conv"),)


# ---------- Dữ liệu đo ----------
class Measurement(Base):
    """Bảng dài (long format): mỗi dòng = 1 giá trị của 1 thông số tại 1 thời điểm.
    203 cột x 18.000 dòng -> ~3,6 triệu bản ghi; không cần đổi schema khi log thêm cột."""
    __tablename__ = "measurement"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_file.id", ondelete="CASCADE"))
    session_id: Mapped[int] = mapped_column(ForeignKey("test_session.id"))
    parameter_id: Mapped[int | None] = mapped_column(ForeignKey("parameter.id"))  # NULL = chưa ánh xạ
    raw_name: Mapped[str] = mapped_column(String(255))
    row_no: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    value_num: Mapped[float | None] = mapped_column(Float)       # giá trị đã chuẩn hóa đơn vị
    value_text: Mapped[str | None] = mapped_column(Text)         # giá trị gốc dạng chuỗi
    unit: Mapped[str | None] = mapped_column(String(50))
    quality: Mapped[int] = mapped_column(Integer, default=0)     # 0 OK, 1 cảnh báo, 2 lỗi
    __table_args__ = (
        Index("ix_meas_param_ts", "parameter_id", "ts"),
        Index("ix_meas_session_param", "session_id", "parameter_id"),
        Index("ix_meas_file", "source_file_id"),
    )


class ValidationIssue(Base):
    __tablename__ = "validation_issue"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_file.id", ondelete="CASCADE"))
    level: Mapped[str] = mapped_column(String(10))               # INFO / WARN / ERROR
    rule: Mapped[str] = mapped_column(String(50))                # missing / duplicate / non_numeric / out_of_range / outlier
    column_name: Mapped[str | None] = mapped_column(String(255))
    row_no: Mapped[int | None] = mapped_column(Integer)
    count: Mapped[int] = mapped_column(Integer, default=1)
    message: Mapped[str] = mapped_column(Text)


# ---------- Hệ thống ----------
class AppUser(Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    full_name: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="viewer")  # admin / viewer
    password_hash: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[int] = mapped_column(Integer, default=1)


class UserSession(Base):
    """Phiên đăng nhập. Chỉ lưu băm của token, token thật nằm trong file của người dùng."""
    __tablename__ = "user_session"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    user = relationship("AppUser")


# ---------- Lắp ghép thành phần ----------
class Component(Base):
    """Thành phần: động cơ (DC32), cụm (LK5), hệ (TP4)... Loại lấy theo tiền tố chữ của mã."""
    __tablename__ = "component"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(100), unique=True)
    comp_type: Mapped[str | None] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(Text)


class AssemblyLink(Base):
    """child lắp vào parent trong khoảng [valid_from, valid_to). valid_to NULL = đang lắp.
    Mỗi child chỉ có tối đa 1 bản ghi đang mở tại một thời điểm."""
    __tablename__ = "assembly_link"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    child_id: Mapped[int] = mapped_column(ForeignKey("component.id"))
    parent_id: Mapped[int] = mapped_column(ForeignKey("component.id"))
    valid_from: Mapped[datetime] = mapped_column(DateTime)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str | None] = mapped_column(String(100))
    child = relationship("Component", foreign_keys=[child_id])
    parent = relationship("Component", foreign_keys=[parent_id])
    __table_args__ = (Index("ix_asm_child", "child_id", "valid_from"), Index("ix_asm_parent", "parent_id", "valid_from"))


# ---------- Linh kiện của động cơ ----------
class PartType(Base):
    """Tên loại thành phần, dùng chung để gợi ý khi thêm vào động cơ."""
    __tablename__ = "part_type"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class EnginePart(Base):
    """Một thành phần đã tích hợp vào động cơ, kèm ghi chú số lô. lot = '' khi chưa biết số lô."""
    __tablename__ = "engine_part"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("component.id"))
    part_type_id: Mapped[int] = mapped_column(ForeignKey("part_type.id"))
    lot: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("component_id", "part_type_id", name="uq_engine_part"),)


class EnginePartPeriod(Base):
    """Lịch sử cấu hình: thành phần name với số lô lot nằm trong động cơ từ ngày valid_from tới trước ngày valid_to.
    valid_to NULL = đang lắp, khớp với engine_part. Đổi số lô thì đóng dòng cũ và mở dòng mới."""
    __tablename__ = "engine_part_period"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("component.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))          # giữ tên riêng, vì part_type bị xóa khi không còn dùng
    lot: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[str | None] = mapped_column(String(100))
    closed_by: Mapped[str | None] = mapped_column(String(100))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    username: Mapped[str | None] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(50))              # import / delete / map_alias ...
    object_type: Mapped[str | None] = mapped_column(String(50))
    object_id: Mapped[str | None] = mapped_column(String(100))
    detail: Mapped[dict | None] = mapped_column(JSON)


# ---------- Kết nối ----------
def get_engine(url: str | None = None):
    engine = create_engine(url or config.DB_URL, future=True)
    if engine.dialect.name == "sqlite":
        # SQLite mặc định KHÔNG thực thi khóa ngoại, nên ON DELETE CASCADE không chạy nếu thiếu lệnh này
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
            dbapi_conn.execute("PRAGMA busy_timeout=60000")     # chờ lượt ghi tới 60 giây thay vì 5
    return engine


def _merge_dd(conn) -> None:
    """Dữ liệu cũ nhập tay bằng mã ĐC32 được chuyển về DC32, vì từ nay hai cách viết là một mã."""
    for t in (Equipment.__table__, Component.__table__):
        ids = {code: i for i, code in conn.execute(select(t.c.id, t.c.code))}
        for code, i in ids.items():
            new = norm_code(code)
            if not code.startswith(("Đ", "Ð")) or new == code:
                continue
            if new not in ids:
                conn.execute(update(t).where(t.c.id == i).values(code=new))
            elif t is Equipment.__table__:
                conn.execute(update(TestSession).where(TestSession.equipment_id == i).values(equipment_id=ids[new]))
                conn.execute(delete(t).where(t.c.id == i))


def _fill_periods(conn) -> None:
    """DB cũ chưa có lịch sử cấu hình: thành phần đang có tính từ ngày ghi gần nhất."""
    q = select(EnginePart.component_id, PartType.name, EnginePart.lot, EnginePart.updated_by, EnginePart.updated_at) \
        .join(PartType, PartType.id == EnginePart.part_type_id).order_by(EnginePart.id)
    for comp, name, lot, user, at in conn.execute(q).all():
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)      # SQLite trả về giờ UTC không kèm múi giờ
        conn.execute(insert(EnginePartPeriod).values(component_id=comp, name=name, lot=lot, created_by=user,
                                                     valid_from=at.astimezone().date()))


def init_db(engine) -> None:
    has = inspect(engine).has_table
    old_db = has("measurement") and not has("pending_column")
    no_periods = has("engine_part") and not has("engine_part_period")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        _merge_dd(conn)
        if no_periods:
            _fill_periods(conn)
    if old_db:
        from .pending import fill_from_old_data
        with engine.begin() as conn:
            fill_from_old_data(conn)


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
