"""Đọc cột thời gian. Một chỗ duy nhất cho cả bước quét, kiểm tra và chuẩn hóa.

pandas đọc từng ô riêng lẻ: 10/04/2026 thành ngày 4 tháng 10, còn 13/04/2026 lại thành ngày 13 tháng 4.
Ở đây thứ tự ngày/tháng được quyết định MỘT lần cho cả cột."""
import re

import pandas as pd

# 10/04/2026, 10-04-2026, 10.04.26 (năm đứng cuối). Ngày kiểu 2026-04-10 không mơ hồ nên không xét.
_DMY = re.compile(r"^\s*(\d{1,2})[/\-.](\d{1,2})[/\-.](?:\d{4}|\d{2})(?!\d)")


def parse_times(s: pd.Series) -> tuple[pd.Series, str | None]:
    """Trả về (chuỗi thời gian, thứ tự). Thứ tự:
      "dmy", "mdy"  : trong cột có số > 12 nên biết chắc
      "ambiguous"   : cả hai cách đều hợp lệ, hiểu là ngày/tháng theo thói quen Việt Nam
      None          : không phải dạng này (vd 2026-04-10)
    Ô trái với thứ tự của cả cột thành NaT để bước kiểm tra báo lỗi, không tự đảo."""
    parts = s.astype("string").str.extract(_DMY).astype("Float64")
    a, b = parts[0], parts[1]
    if not a.notna().any():
        return pd.to_datetime(s, errors="coerce", format="mixed"), None
    a_big, b_big = (a > 12).fillna(False).astype(bool), (b > 12).fillna(False).astype(bool)
    order = "dmy" if a_big.any() else "mdy" if b_big.any() else "ambiguous"
    ts = pd.to_datetime(s, errors="coerce", format="mixed", dayfirst=order != "mdy")
    return (ts.mask(b_big) if order == "dmy" else ts), order
