"""Module Parser độc lập theo định dạng. Thêm định dạng mới:
   1. Viết hàm parse(path) -> ParsedTable
   2. Đăng ký bằng @register("ext1", "ext2")
"""
import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .. import config
from ..timeparse import parse_times

_REGISTRY: dict[str, tuple[str, callable]] = {}


@dataclass
class ParsedTable:
    """Kết quả parser: bảng rộng, mọi ô là chuỗi (dtype=str) để không mất dữ liệu."""
    df: pd.DataFrame
    parser_name: str
    columns_raw: list[str]                         # tên cột gốc
    units: dict[str, str | None] = field(default_factory=dict)  # cột -> đơn vị tách từ header
    time_col: str | None = None
    meta: dict = field(default_factory=dict)
    notes: list[dict] = field(default_factory=list)  # cảnh báo lúc đọc file, cùng dạng với issue của validate.py


def register(*exts):
    def deco(fn):
        for e in exts:
            _REGISTRY[e.lower()] = (fn.__name__, fn)
        return fn
    return deco


def parse_file(path: str | Path, start=None) -> ParsedTable:
    """start: ngày giờ người dùng đã chọn, dùng làm ngày cho file chỉ ghi giờ."""
    ext = Path(path).suffix.lower().lstrip(".")
    if ext not in _REGISTRY:
        raise ValueError(f"Chưa hỗ trợ định dạng .{ext}. Hỗ trợ: {sorted(_REGISTRY)}")
    name, fn = _REGISTRY[ext]
    pt = fn(Path(path))
    pt.parser_name = f"{ext}:{name}"
    _post_process(pt, Path(path).stem, start)
    return pt


# ---------- Tiện ích dùng chung ----------
# Đuôi ".1", ".2" sau dấu ngoặc là do pandas thêm khi hai tiêu đề giống hệt nhau
_UNIT_RE = re.compile(r"^\s*(.*?)\s*[\[\(]\s*([^\]\)]+?)\s*[\]\)]\s*(?:\.\d+)?$")


def split_name_unit(header: str) -> tuple[str, str | None]:
    """'Engine Temp [degC]' -> ('Engine Temp', 'degC'); 'Speed (rpm)' -> ('Speed', 'rpm')."""
    m = _UNIT_RE.match(str(header))
    return (m.group(1), m.group(2)) if m else (str(header).strip(), None)


def _dedupe(cols: list[str]) -> list[str]:
    """Tên cột trùng -> thêm hậu tố __2, __3 để không bị ghi đè."""
    cols = [str(c).strip() or "unnamed" for c in cols]
    used, out = set(cols), []
    seen: dict[str, int] = {}
    for c in cols:
        seen[c] = seen.get(c, 0) + 1
        name = c
        if seen[c] > 1:
            while (name := f"{c}__{seen[c]}") in used:      # file đã có sẵn cột tên "X__2"
                seen[c] += 1
            used.add(name)
        out.append(name)
    return out


_COMMA_NUM = re.compile(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+),\d+(?:[eE][+-]?\d+)?")   # 80,5  1.234,5
_COMMA_3 = re.compile(r"[+-]?[1-9]\d{0,2},\d{3}")                                   # 1,234: thập phân hay hàng nghìn?
_DOT_GROUP = re.compile(r"[+-]?\d{1,3}(?:\.\d{3})+(?:,\d+)?")                       # 1.234 hoặc 1.234,5


def _fix_decimal_comma(pt: ParsedTable) -> None:
    """Đổi số dùng dấu phẩy thập phân (80,5) sang dấu chấm (80.5) để các bước sau hiểu là số.

    "1,234" có thể là 1.234 hoặc 1234. Trong file có giá trị chắc chắn là phẩy thập phân (vd 80,5) hoặc
    file phân cách bằng ; hay tab thì hiểu là thập phân. Không đủ căn cứ thì giữ nguyên chuỗi và cảnh báo."""
    found = {}                                     # cột -> (mặt nạ giá trị dạng số dùng dấu phẩy, có chắc không)
    for c in pt.df.columns:
        s = pt.df[c]
        cand = s.str.contains(",", regex=False, na=False)
        if not cand.any():
            continue
        t = s[cand].str.strip()
        ok = t.str.fullmatch(_COMMA_NUM)
        if not ok.any():
            continue
        found[c] = (ok[ok].index, bool((~t[ok].str.fullmatch(_COMMA_3)).any()))
    if not found:
        return
    sure = any(x for _, x in found.values())
    if not sure and pt.meta.get("sep") not in (";", "\t", r"\s+"):
        for c, (idx, _) in found.items():
            pt.notes.append({"level": "WARN", "rule": "ambiguous_decimal", "column_name": c, "row_no": int(idx[0]) + 1,
                             "count": len(idx), "message": f"Không rõ dấu phẩy là thập phân hay hàng nghìn "
                                                           f"(vd {pt.df[c][idx[0]]!r}), giữ dạng chữ"})
        return
    for c, (idx, _) in found.items():
        s = pt.df[c].copy()
        t = s[idx].str.strip()
        if t.str.contains(".", regex=False).any():       # cột có dấu chấm hàng nghìn: 1.234,5 và cả 1.234
            grp = s.str.strip().str.fullmatch(_DOT_GROUP).eq(True)
            s[grp] = s[grp].str.replace(".", "", regex=False)
        s[idx] = s[idx].str.strip().str.replace(",", ".", regex=False)
        pt.df[c] = s
    pt.meta["decimal"] = ","
    pt.notes.append({"level": "INFO" if sure else "WARN", "rule": "decimal_comma", "column_name": None, "row_no": None,
                     "count": len(found), "message": f"{len(found)} cột dùng dấu phẩy thập phân, đã đổi sang dấu chấm"
                     + ("" if sure else ". Mọi giá trị đều có 3 chữ số sau dấu phẩy: kiểm tra lại có phải hàng nghìn không")})


def _note_unit_not_numeric(pt: ParsedTable) -> None:
    """Cột có đơn vị mà đa số giá trị không đọc được thành số: cảnh báo, không im lặng lưu dạng chữ."""
    for c in pt.df.columns:
        s = pt.df[c].dropna()
        if c == pt.time_col or not pt.units.get(c) or s.empty:
            continue
        bad = pd.to_numeric(s, errors="coerce").isna()
        if bad.mean() > 0.5:
            pt.notes.append({"level": "WARN", "rule": "unit_not_numeric", "column_name": c,
                             "row_no": int(bad.idxmax()) + 1, "count": int(bad.sum()),
                             "message": f"Cột có đơn vị {pt.units[c]} nhưng {int(bad.sum())} giá trị không phải số "
                                        f"(vd {s[bad.idxmax()]!r})"})


_CLOCK = re.compile(r"\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:\s*[AaPp][Mm])?")        # chỉ có giờ: 08:00:01
_CLOCK_COLS = ("time", "gio", "giờ", "thoi_gian", "thời_gian")
_COMPACT = re.compile(r"(?:19|20)\d{6}(?:\d{4}(?:\d{2})?)?")                          # 20260110, 20260110080000


def _is_clock(s: pd.Series) -> bool:
    s = s.dropna()
    return len(s) > 0 and s.str.strip().str.fullmatch(_CLOCK).mean() >= 0.9


def _with_date(clock: pd.Series, day) -> pd.Series:
    """Ghép ngày vào cột chỉ có giờ. Giờ lùi hơn 12 tiếng so với dòng trước nghĩa là đã qua nửa đêm."""
    t = pd.to_datetime("2000-01-01 " + clock.str.strip().str.replace(",", ".", regex=False),
                       errors="coerce", format="mixed")
    days = (t.ffill().diff() < pd.Timedelta(hours=-12)).cumsum()
    out = pd.Timestamp(day).normalize() + (t - pd.Timestamp("2000-01-01")) + pd.to_timedelta(days, unit="D")
    return out.dt.strftime("%Y-%m-%d %H:%M:%S.%f").where(t.notna(), clock)


def _fix_time_col(pt: ParsedTable, stem: str, start) -> None:
    """Làm cho cột thời gian luôn có đủ ngày và giờ. Không đủ căn cứ thì bỏ vai trò cột thời gian:
    pandas tự điền ngày HÔM NAY cho ô chỉ có giờ, và hiểu số giây 2000 là năm 2000."""
    from ..filetime import date_in_header, find_datetime
    c = pt.time_col
    if c is None:
        return
    s = pt.df[c].dropna().str.strip()
    if s.empty:
        return
    if pd.to_numeric(s, errors="coerce").notna().all() and not s.str.fullmatch(_COMPACT).all():
        pt.time_col = None
        pt.notes.append({"level": "WARN", "rule": "relative_time", "column_name": c, "row_no": None, "count": 1,
                         "message": f"Cột {c} là số đếm, không phải ngày giờ: lưu như một thông số"})
        return
    if _is_clock(s):
        day, src = start, "user"
        if day is None:
            day, src = date_in_header(pt.meta.get("header_comments")), "header"
        if day is None:
            day, src = find_datetime(stem), "name"
        if day is None:
            pt.time_col = None
            pt.notes.append({"level": "WARN", "rule": "no_date", "column_name": c, "row_no": None, "count": 1,
                             "message": f"Cột {c} chỉ có giờ và không tìm thấy ngày trong file hay tên file"})
            return
        pt.df[c] = _with_date(pt.df[c], day)
        pt.meta["date_from"] = src
        return
    if s.str.contains(":", regex=False).any():
        return
    for k in pt.df.columns:                         # ngày và giờ ở hai cột riêng: Date | Time
        if k != c and k.lower().replace(" ", "_") in _CLOCK_COLS and _is_clock(pt.df[k]):
            day = parse_times(pt.df[c])[0]
            t = pd.to_datetime("2000-01-01 " + pt.df[k].str.strip().str.replace(",", ".", regex=False),
                               errors="coerce", format="mixed")
            ts = day.dt.normalize() + (t - pd.Timestamp("2000-01-01"))
            pt.df[c] = ts.dt.strftime("%Y-%m-%d %H:%M:%S.%f").where(ts.notna(), pt.df[c])
            pt.df = pt.df.drop(columns=k)
            return


def _post_process(pt: ParsedTable, stem: str = "", start=None) -> None:
    pt.columns_raw = list(pt.df.columns)
    pairs = [split_name_unit(c) for c in pt.df.columns]
    names = _dedupe([n for n, _ in pairs])
    # Đơn vị đi theo vị trí cột: "Temp [degC]" và "Temp [degF]" giữ đúng đơn vị riêng dù trùng tên
    pt.units = {n: u for n, (_, u) in zip(names, pairs)}
    pt.df.columns = names
    pt.df = pt.df.dropna(how="all").reset_index(drop=True)   # bỏ dòng trống hoàn toàn
    _fix_decimal_comma(pt)
    pt.time_col = detect_time_col(pt.df)
    _fix_time_col(pt, stem, start)
    _note_unit_not_numeric(pt)


def _is_datetime(s: pd.Series) -> bool:
    """>=90% giá trị đọc được thành thời gian (không tính cột toàn số: 2000 không phải năm 2000)."""
    s = s.dropna().head(200)
    return bool(len(s)) and not pd.to_numeric(s, errors="coerce").notna().all() and parse_times(s)[0].notna().mean() >= 0.9


def detect_time_col(df: pd.DataFrame) -> str | None:
    """Cột đầu tiên của file là cột thời gian. Chỉ tìm cột khác theo tên khi cột đầu không phải ngày giờ,
    hoặc chỉ có giờ (vd Gio | Date: ngày nằm ở cột kia)."""
    if not len(df.columns):
        return None
    first = df.columns[0]
    first_ok = _is_datetime(df[first])
    if first_ok and not _is_clock(df[first]):
        return first
    for c in df.columns:
        if c.lower().replace(" ", "_") in config.TIME_COLUMN_HINTS:
            return c
    return first if first_ok else None


ENCODINGS = ("utf-8", "cp1258", "cp1252", "latin-1")       # thử lần lượt; latin-1 đọc được mọi byte
RAW = "raw"


def read_text(path: Path) -> tuple[str, str]:
    """Đọc file văn bản, trả về (nội dung, bảng mã).

    File không phải UTF-8 trọn vẹn được đọc tạm bằng latin-1 (1 byte = 1 ký tự, không mất byte nào) và trả về
    bảng mã RAW. Sau khi tách cột, decode_table chọn bảng mã riêng cho từng cột: một hay nhiều cột có byte lạ
    không làm hỏng chữ tiếng Việt ở các cột khác."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        return raw.removeprefix(b"\xef\xbb\xbf").decode("latin-1"), RAW


def _decode(cells: list[str]) -> tuple[list[str], str]:
    """Giải mã các ô đã đọc bằng latin-1, theo bảng mã đầu tiên đọc được TẤT CẢ các ô."""
    raw = [c.encode("latin-1") for c in cells]
    for enc in ENCODINGS:
        try:
            return [b.decode(enc) for b in raw], enc
        except UnicodeDecodeError:
            continue
    raise AssertionError("latin-1 đọc được mọi byte")


def decode_table(df: pd.DataFrame, comments: list[str], enc: str):
    """Trả về (df, comments, meta, notes). meta["column_encodings"] ghi bảng mã của từng cột không phải UTF-8,
    nhờ đó lấy lại được đúng byte gốc: ô.encode(bảng mã)."""
    if enc != RAW:
        return df, comments, {"encoding": enc}, []
    comments = [_decode([c])[0][0] for c in comments]
    df.columns = [_decode([str(c)])[0][0] for c in df.columns]
    other = {}
    for i, name in enumerate(df.columns):
        s = df.iloc[:, i]
        odd = s.notna() & ~s.fillna("").map(str.isascii).astype(bool)
        if not odd.any():
            continue
        cells, e = _decode(s[odd].tolist())
        s = s.astype(object)
        s[odd] = cells
        df.isetitem(i, s.astype(df.dtypes.iloc[i]))
        if e != "utf-8":
            other[name] = e
    notes = [{"level": "INFO", "rule": "encoding", "column_name": None, "row_no": None, "count": len(other),
              "message": f"{len(other)} cột không phải UTF-8, đã giải mã riêng: "
                         + ", ".join(f"{c} ({e})" for c, e in list(other.items())[:20])}] if other else []
    return df, comments, {"encoding": "utf-8" if not other else "mixed", "column_encodings": other}, notes


def split_lines(text: str) -> list[str]:
    """Chỉ xuống dòng ở \\r\\n, \\n, \\r. str.splitlines() còn cắt ở byte 0x85, 0x0B, 0x1C... nên dòng có byte
    không phải UTF-8 bị cắt đôi."""
    return re.split(r"\r\n|\n|\r", text)


def sniff_sep(sample: str) -> str:
    """Tự nhận ký tự phân cách: , ; \\t |  (mặc định ,)."""
    # Ký tự xuất hiện đều nhau ở mọi dòng, kể cả dòng tiêu đề. Xét dấu phẩy sau cùng vì có thể là dấu thập phân (80,5)
    lines = [x for x in split_lines(sample) if x.strip()]
    for d in ("\t", ";", "|", ","):
        if lines and lines[0].count(d) and len({x.count(d) for x in lines}) == 1:
            return d
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
        return max(counts, key=counts.get) if max(counts.values()) else ","


# Nạp các parser cụ thể để chúng tự đăng ký
from . import delimited, excel, dat  # noqa: E402,F401
