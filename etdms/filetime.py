"""Tự lấy ngày giờ thử nghiệm từ thông tin của file.

Thứ tự ưu tiên:
  content  cột thời gian trong file (thời điểm sớm nhất)
  header   dòng chú thích đầu file, vd "# Start time: 2026-01-10 08:00"
  name     tên file, vd DC32_2026-01-10_0830.csv, 10.01.2026.csv, 20260110.csv
  mtime    ngày sửa đổi của file: kém tin cậy nhất, vì chép hoặc lưu lại file có thể làm đổi ngày này
"""
import re
from datetime import datetime

from .timeparse import parse_times

_TIME = r"(?:[T_\-. ]{0,3}(\d{2}|\d(?=[:h]))[:h_\-.]?(\d{2})(?:[:m_\-.]?(\d{2}))?(?!\d|[\-.]\d))?"
_PATTERNS = (                                      # (biểu thức, thứ tự năm/tháng/ngày trong các nhóm)
    (re.compile(r"(?<!\d)((?:19|20)\d{2})([\-_./ ])(\d{1,2})\2(\d{1,2})(?!\d)" + _TIME), (1, 3, 4, 5)),
    (re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})" + _TIME + r"(?!\d)"), (1, 2, 3, 4)),
    (re.compile(r"(?<!\d)(\d{1,2})([\-_./ ])(\d{1,2})\2((?:19|20)\d{2})(?!\d)" + _TIME), (4, 3, 1, 5)),
    (re.compile(r"(?<!\d)(\d{2})(\d{2})((?:19|20)\d{2})(?!\d)" + _TIME), (3, 2, 1, 4)),
)
_START_WORD = re.compile(r"date|time|start|begin|ngày|ngay|giờ|thời gian|thoi gian|bắt đầu|bat dau", re.I)
_OTHER_DATE = re.compile(r"calib|expir|due|hiệu chuẩn|hieu chuan|hết hạn|het han", re.I)


def find_datetime(text: str) -> datetime | None:
    """Ngày (kèm giờ nếu có) trong một chuỗi. Dạng số đứng trước năm hiểu là ngày/tháng/năm."""
    for rx, (y, mo, d, h) in _PATTERNS:
        for m in rx.finditer(text):
            ymd = (int(m[y]), int(m[mo]), int(m[d]))
            hms = [int(m[h + i] or 0) for i in range(3)]
            for args in ((*ymd, *hms), (*ymd, 0, 0, 0)):       # phần giờ vô lý thì chỉ lấy ngày
                try:
                    return datetime(*args)
                except ValueError:
                    pass
    return None


def date_in_header(comments) -> datetime | None:
    for c in comments or []:
        if _START_WORD.search(c) and not _OTHER_DATE.search(c):
            t = find_datetime(c)
            if t:
                return t
    return None


def start_time(pt, name: str, mtime: datetime | None = None) -> tuple[datetime | None, str | None]:
    """(ngày giờ bắt đầu, nguồn). pt là kết quả parse_file, name là tên file."""
    if pt.time_col:
        ts = parse_times(pt.df[pt.time_col])[0].dropna()
        if len(ts):
            t = ts.min()
            if t.tzinfo is not None:
                t = t.tz_convert("UTC").tz_localize(None)       # giống cách lưu ở standardize.to_long
            return t.to_pydatetime(), {"name": "name", "header": "header"}.get(pt.meta.get("date_from"), "content")
    for t, src in ((date_in_header(pt.meta.get("header_comments")), "header"),
                   (find_datetime(name), "name"), (mtime, "mtime")):
        if t:
            return t, src
    return None, None
