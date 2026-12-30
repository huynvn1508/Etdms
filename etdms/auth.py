"""Đăng nhập và phân quyền.

- Mật khẩu băm PBKDF2-SHA256, 600.000 vòng (mật khẩu đặt từ bản cũ: 200.000), salt ngẫu nhiên.
- `etdms login` tạo phiên 8 giờ: token ngẫu nhiên ghi vào ~/.etdms_session (chỉ chủ tài khoản đọc được),
  DB chỉ giữ băm của token.
- Mỗi lệnh kiểm tra quyền theo vai trò trước khi chạy.

Lưu ý: phân quyền trong phần mềm không bảo vệ được file SQLite nếu người khác mở được thư mục chứa nó.
Khi nhiều người dùng, đặt DB trên PostgreSQL ở máy chủ (xem docs/THIET_KE.md).
"""
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from .models import AppUser, AuditLog, UserSession

# Quyền theo vai trò: chỉ admin được ghi vào DB, viewer chỉ xem, tra cứu và xuất file
ROLE_PERMS = {
    "viewer": {"read"},
    "admin": {"read", "scan", "import", "assembly", "params", "delete", "users", "backup", "restore"},
}
# Quyền chỉ dùng được khi ngồi tại máy giữ CSDL (mở bằng 127.0.0.1). Máy khác trong LAN bị từ chối, kể cả admin.
LOCAL_PERMS = {"delete", "restore"}
SESSION_FILE = Path(os.environ.get("ETDMS_SESSION_FILE", Path.home() / ".etdms_session"))
SESSION_HOURS = 8
MIN_PASSWORD = 10
PBKDF2_ROUNDS = 600_000


class AuthError(Exception):
    pass


# Vai trò đăng nhập không cần mật khẩu (người dùng yêu cầu: viewer chỉ xem nên vào thẳng).
# Quyền của viewer vẫn bị chặn ở phía máy chủ theo ROLE_PERMS; máy chủ chỉ nhận kết nối từ chính máy này.
NO_PASSWORD_ROLES = {"viewer"}


def needs_password(role: str) -> bool:
    return role not in NO_PASSWORD_ROLES


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    return f"{PBKDF2_ROUNDS}${salt.hex()}$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ROUNDS).hex()


def verify_password(pw: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    *rounds, salt, h = stored.split("$")             # bản cũ chỉ có salt$hash, dùng 200.000 vòng
    calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(rounds[0]) if rounds else 200_000).hex()
    return hmac.compare_digest(calc, h)


def _now():
    return datetime.now(timezone.utc)


def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def login(db, username: str, password: str) -> AppUser:
    u = db.scalar(select(AppUser).where(AppUser.username == username))
    if not u or not u.active or (needs_password(u.role) and not verify_password(password, u.password_hash)):
        raise AuthError("Sai tài khoản hoặc mật khẩu")
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=u.id,
                       expires_at=_now() + timedelta(hours=SESSION_HOURS)))
    db.add(AuditLog(username=u.username, action="login"))
    SESSION_FILE.write_text(token)
    try:
        os.chmod(SESSION_FILE, 0o600)
    except OSError:
        pass
    return u


def logout(db) -> None:
    if SESSION_FILE.exists():
        th = hashlib.sha256(SESSION_FILE.read_text().strip().encode()).hexdigest()
        s = db.scalar(select(UserSession).where(UserSession.token_hash == th))
        if s:
            db.delete(s)
        SESSION_FILE.unlink()


def current_user(db) -> AppUser:
    if not SESSION_FILE.exists():
        raise AuthError("Chưa đăng nhập. Chạy: python -m etdms login <tài khoản>")
    th = hashlib.sha256(SESSION_FILE.read_text().strip().encode()).hexdigest()
    s = db.scalar(select(UserSession).where(UserSession.token_hash == th))
    if not s or _aware(s.expires_at) < _now() or not s.user.active:
        raise AuthError("Phiên đăng nhập đã hết hạn. Đăng nhập lại.")
    return s.user


def require(db, perm: str) -> AppUser:
    u = current_user(db)
    if perm not in ROLE_PERMS.get(u.role, set()):
        raise AuthError(f"Tài khoản {u.username} ({u.role}) không có quyền '{perm}'")
    return u


def has_users(db) -> bool:
    return db.scalar(select(AppUser.id).limit(1)) is not None


def drop_engineer_role(SF) -> int:
    """Vai trò engineer đã bỏ: tài khoản cũ chuyển thành viewer. Admin nâng lại lên admin nếu cần."""
    with SF() as db, db.begin():
        old = db.scalars(select(AppUser).where(AppUser.role == "engineer")).all()
        for u in old:
            u.role, u.password_hash = "viewer", None
            db.add(AuditLog(username="hệ thống", action="user_role", object_id=u.username,
                            detail={"from": "engineer", "role": "viewer"}))
        return len(old)
