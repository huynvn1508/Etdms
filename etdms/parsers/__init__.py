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


def register(*exts):
    def deco(fn):
        for e in exts:
            _REGISTRY[e.lower()] = (fn.__name__, fn)
        return fn
    return deco


def parse_file(path: str | Path) -> ParsedTable:
    ext = Path(path).suffix.lower().lstrip(".")
    if ext not in _REGISTRY:
        raise ValueError(f"Chưa hỗ trợ định dạng .{ext}. Hỗ trợ: {sorted(_REGISTRY)}")
    name, fn = _REGISTRY[ext]
    pt = fn(Path(path))
    pt.parser_name = f"{ext}:{name}"
    _post_process(pt)
    return pt


# ---------- Tiện ích dùng chung ----------
_UNIT_RE = re.compile(r"^\s*(.*?)\s*[\[\(]\s*([^\]\)]+?)\s*[\]\)]\s*$")


def split_name_unit(header: str) -> tuple[str, str | None]:
    """'Engine Temp [degC]' -> ('Engine Temp', 'degC'); 'Speed (rpm)' -> ('Speed', 'rpm')."""
    m = _UNIT_RE.match(str(header))
    return (m.group(1), m.group(2)) if m else (str(header).strip(), None)


def _dedupe(cols: list[str]) -> list[str]:
    """Tên cột trùng -> thêm hậu tố __2, __3 để không bị ghi đè."""
    seen, out = {}, []
    for c in cols:
        c = str(c).strip() or "unnamed"
        if c in seen:
            seen[c] += 1
            out.append(f"{c}__{seen[c]}")
        else:
            seen[c] = 1
            out.append(c)
    return out


def _post_process(pt: ParsedTable) -> None:
    pt.columns_raw = list(pt.df.columns)
    names, units = [], {}
    for c in pt.df.columns:
        n, u = split_name_unit(c)
        names.append(n)
        units[n] = u
    names = _dedupe(names)
    pt.units = {n: units.get(n.split("__")[0]) for n in names}
    pt.df.columns = names
    pt.df = pt.df.dropna(how="all").reset_index(drop=True)   # bỏ dòng trống hoàn toàn
    pt.time_col = detect_time_col(pt.df)


def detect_time_col(df: pd.DataFrame) -> str | None:
    for c in df.columns:
        if c.lower().replace(" ", "_") in config.TIME_COLUMN_HINTS:
            return c
    # Thử cột đầu tiên: nếu >=90% parse được thành thời gian thì coi là cột thời gian
    if len(df.columns):
        c = df.columns[0]
        s = df[c].dropna().head(200)
        if len(s) and not pd.to_numeric(s, errors="coerce").notna().all():
            ok = pd.to_datetime(s, errors="coerce", format="mixed").notna().mean()
            if ok >= 0.9:
                return c
    return None


def read_text(path: Path) -> tuple[str, str]:
    """Đọc file văn bản, thử lần lượt các encoding hay gặp."""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1258", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def sniff_sep(sample: str) -> str:
    """Tự nhận ký tự phân cách: , ; \\t |  (mặc định ,)."""
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
        return max(counts, key=counts.get) if max(counts.values()) else ","


# Nạp các parser cụ thể để chúng tự đăng ký
from . import delimited, excel, dat  # noqa: E402,F401
