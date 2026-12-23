"""Đăng nhập và phân quyền.

- Mật khẩu băm PBKDF2-SHA256, 200.000 vòng, salt ngẫu nhiên.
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

# Quyền theo vai trò (người dùng đã chốt: engineer chỉ thêm file và cập nhật lắp ghép)
ROLE_PERMS = {
    "viewer": {"read"},
    "engineer": {"read", "scan", "import", "assembly"},
    "admin": {"read", "scan", "import", "assembly", "params", "delete", "users", "backup", "restore"},
}
SESSION_FILE = Path(os.environ.get("ETDMS_SESSION_FILE", Path.home() / ".etdms_session"))
SESSION_HOURS = 8


class AuthError(Exception):
    pass


# Vai trò đăng nhập không cần mật khẩu (người dùng yêu cầu: viewer chỉ xem nên vào thẳng).
# Quyền của viewer vẫn bị chặn ở phía máy chủ theo ROLE_PERMS; máy chủ chỉ nhận kết nối từ chính máy này.
NO_PASSWORD_ROLES = {"viewer"}


def needs_password(role: str) -> bool:
    return role not in NO_PASSWORD_ROLES


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000).hex()


def verify_password(pw: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, h = stored.split("$", 1)
    calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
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
