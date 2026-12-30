"""Mã động cơ: người dùng viết ĐC32, file log và CSDL dùng DC32. Hai cách viết là một mã.

CSDL luôn lưu dạng DC32. Giao diện đổi sang ĐC32 lúc hiển thị (hàm dc() trong index.html).
"""
import re

_DD = re.compile(r"(?<!\w)[DĐÐ]C(?=\d)", re.I)     # Ð (U+00D0) trông giống Đ (U+0110), một số bộ gõ sinh ra


def norm_code(code: str | None) -> str:
    """' đc32 ' -> 'DC32'; mã khác chỉ bỏ khoảng trắng và viết hoa."""
    return _DD.sub("DC", (code or "").strip(), count=1).upper()


def is_engine(code: str) -> bool:
    return re.fullmatch(r"DC\d+", code) is not None


def ascii_dc(text: str) -> str:
    """Đổi ĐC32 trong một đoạn chữ (đường dẫn, đầu file) thành DC32 để so khớp mã. Giữ nguyên độ dài."""
    return re.sub(r"[ĐÐđð](?=[Cc]\d)", "D", text)
