"""Quét thư mục theo số động cơ (theo flowchart của người dùng).

Số động cơ -> quét thư mục, lấy file có ĐÚNG mã trong path -> đã có trong DB? (so SHA-256)
  có  -> bỏ qua, ra output
  chưa -> kiểm tra điều kiện -> không đạt: ghi path vào báo cáo lỗi, bỏ qua
                              -> đạt: trạng thái "pending", chờ người dùng Update (chuẩn hóa + lưu DB)
"""
import csv
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import select

from .codes import ascii_dc, norm_code
from .models import Equipment, SourceFile, TestSession
from .parsers import _REGISTRY, parse_file
from .pipeline import sha256_of
from .timeparse import parse_times
from .validate import validate_table

TIME_HINT_ERRORS = {"no_time_column", "bad_timestamp", "empty"}


def code_regex(code: str) -> re.Pattern:
    """DC32 khớp '.../DC32/...', 'DC32_run' nhưng không khớp 'DC320', 'XDC32'."""
    return re.compile(r"(?<![A-Z0-9])" + re.escape(code) + r"(?![A-Z0-9])", re.I)


def codes_in(text: str, engine: str) -> set[str]:
    """Mọi mã cùng tiền tố chữ với engine (vd DC + số) có trong text."""
    m = re.match(r"[A-Za-z]+", engine)
    if not m:
        return set()
    return {x.upper() for x in re.findall(r"(?<![A-Z0-9])(" + re.escape(m.group(0)) + r"\d+)(?![A-Z0-9])", text, re.I)}


@dataclass
class ScanRow:
    path: Path
    rel: str
    status: str = ""                 # exists / fail / pending / saved
    sha: str = ""
    tag: str | None = None           # tag động cơ sẽ lưu
    candidates: list = field(default_factory=list)
    conflict: bool = False
    reasons: list = field(default_factory=list)
    first_ts: datetime | None = None


def check_conditions(path: Path) -> tuple[list[str], object]:
    """Điều kiện tạm thời (chờ người dùng xác nhận): định dạng hỗ trợ, có dữ liệu, có cột thời gian,
    không có thời gian lỗi, có ít nhất 1 cột số."""
    ext = path.suffix.lower().lstrip(".")
    if ext not in _REGISTRY:
        return [f"Định dạng .{ext or '?'} không hỗ trợ"], None
    try:
        pt = parse_file(path)
    except Exception as e:  # noqa: BLE001
        return [f"Không đọc được: {e}"], None
    reasons = []
    issues = validate_table(pt.df, pt.time_col)
    for i in issues:
        if i["rule"] in TIME_HINT_ERRORS:
            reasons.append(i["message"])
    if not pt.df.empty:
        cols = [c for c in pt.df.columns if c != pt.time_col]
        if not any(pd.to_numeric(pt.df[c].head(200), errors="coerce").notna().any() for c in cols):
            reasons.append("Không có cột số")
    return reasons, pt


def scan_folder(db, root: str | Path, engine: str) -> list[ScanRow]:
    root = Path(root)
    engine = norm_code(engine)
    rx = code_regex(engine)
    known = {sf.sha256: (sf.id, sf.session_id) for sf in db.scalars(select(SourceFile))}
    rows = []
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        rel = p.relative_to(root).as_posix()
        # So khớp trên đường dẫn đầy đủ, không chỉ phần bên dưới thư mục đã chọn:
        # chọn thẳng D:\LOG\DC32 thì D:\LOG\DC32\run1.csv vẫn được lấy.
        full = ascii_dc(p.resolve().as_posix())      # thư mục ĐC32 cũng là DC32
        if not rx.search(full):
            continue
        r = ScanRow(path=p, rel=rel, tag=engine, candidates=[engine])
        r.sha = sha256_of(p)
        if r.sha in known:
            r.status = "exists"
            sess = db.get(TestSession, known[r.sha][1])
            eq = db.get(Equipment, sess.equipment_id) if sess and sess.equipment_id else None
            r.tag = eq.code if eq else None
            rows.append(r)
            continue
        reasons, pt = check_conditions(p)
        if reasons:
            r.status, r.reasons = "fail", reasons
        else:
            r.status = "pending"
            head = " ".join(pt.meta.get("header_comments", []) or []) + " " + " ".join(pt.columns_raw)
            head = ascii_dc(head)
            found = codes_in(full, engine) | codes_in(head, engine)
            r.candidates = sorted({engine} | found)
            r.conflict = any(c != engine for c in found)
            r.tag = None if r.conflict else engine
            if pt.time_col:
                ts = parse_times(pt.df[pt.time_col])[0].dropna()
                r.first_ts = ts.iloc[0].to_pydatetime().replace(tzinfo=None) if len(ts) else None
        rows.append(r)
    return rows


def session_code_for(path: Path, tag: str) -> str:
    """Mã lần thử cho file quét: tên file, thêm tiền tố tag nếu tên file không chứa đúng mã động cơ.
    Nhờ vậy file cùng tên của hai động cơ khác nhau không bị gộp chung một lần thử."""
    stem = Path(path).stem
    return stem if code_regex(tag).search(ascii_dc(stem)) else f"{tag}_{stem}"


def write_error_report(rows: list[ScanRow], engine: str, out_dir: str | Path = ".") -> Path | None:
    bad = [r for r in rows if r.status == "fail"]
    if not bad:
        return None
    out = Path(out_dir) / f"bao_cao_loi_{engine}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["file", "path", "ly_do"])
        for r in bad:
            w.writerow([r.path.name, str(r.path), "; ".join(r.reasons)])
    return out


def copy_paths_to_clipboard(rows: list[ScanRow]) -> bool:
    """Đưa path các file lỗi vào clipboard (cần tkinter, có sẵn trong Python trên Windows)."""
    text = "\n".join(str(r.path) for r in rows if r.status == "fail")
    if not text:
        return False
    try:
        import tkinter
        tk = tkinter.Tk()
        tk.withdraw()
        tk.clipboard_clear()
        tk.clipboard_append(text)
        tk.update()
        tk.destroy()
        return True
    except Exception:  # noqa: BLE001
        return False
