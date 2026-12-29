"""Data Standardization: ánh xạ tên cột -> thông số chuẩn, đổi đơn vị, chuẩn hóa thời gian,
chuyển bảng rộng (203 cột) sang bảng dài để lưu vào measurement."""
import re

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Parameter, ParameterAlias, UnitConversion
from .timeparse import parse_times


def norm_alias(name: str) -> str:
    """'Engine  Temp' / 'engine_temp' / 'ENGINE-TEMP' -> 'engine temp'."""
    return re.sub(r"[\s_\-\.]+", " ", str(name)).strip().lower()


def norm_unit(u: str | None) -> str | None:
    if u is None:
        return None
    u = u.strip().replace("°", "deg").replace(" ", "")
    return {"degc": "degC", "c": "degC", "degf": "degF", "f": "degF"}.get(u.lower(), u)


# Quy tắc đổi đơn vị có sẵn (std = value * factor + offset). Quy tắc khai báo trong bảng
# unit_conversion được ưu tiên hơn. Thiếu quy tắc thì giá trị bị đánh dấu lỗi (quality 2).
BUILTIN_CONV = {
    ("degF", "degC"): (5 / 9, -32 * 5 / 9), ("degC", "degF"): (9 / 5, 32.0),
    ("K", "degC"): (1.0, -273.15), ("degC", "K"): (1.0, 273.15),
    ("kPa", "bar"): (0.01, 0.0), ("bar", "kPa"): (100.0, 0.0), ("MPa", "bar"): (10.0, 0.0),
    ("psi", "bar"): (0.0689475729, 0.0), ("bar", "psi"): (14.5037738, 0.0), ("Pa", "bar"): (1e-5, 0.0),
    ("mA", "A"): (0.001, 0.0), ("A", "mA"): (1000.0, 0.0), ("mV", "V"): (0.001, 0.0), ("V", "mV"): (1000.0, 0.0),
    ("ms", "s"): (0.001, 0.0), ("min", "s"): (60.0, 0.0), ("h", "s"): (3600.0, 0.0),
    ("mm", "m"): (0.001, 0.0), ("cm", "m"): (0.01, 0.0), ("kW", "W"): (1000.0, 0.0), ("W", "kW"): (0.001, 0.0),
}


def suggest_code(key: str) -> str:
    """Mã thông số gợi ý từ tên cột đã chuẩn hóa: 'engine temp' -> 'ENGINE_TEMP'."""
    return re.sub(r"\W+", "_", key).strip("_").upper()[:100] or "UNNAMED"


def guess_type(s: pd.Series) -> str:
    s = s.dropna()
    return "float" if len(s) == 0 or pd.to_numeric(s, errors="coerce").notna().mean() >= 0.5 else "text"


def unmapped_issue(columns: list[str]) -> dict:
    return {"level": "INFO", "rule": "unmapped", "column_name": None, "row_no": None, "count": len(columns),
            "message": f"{len(columns)} cột chưa có trong danh mục, chờ admin duyệt: "
                       + ", ".join(columns[:20]) + (" ..." if len(columns) > 20 else "")}


class Standardizer:
    def __init__(self, db: Session):
        self.db = db
        self.aliases = {a.alias: a for a in db.scalars(select(ParameterAlias))}
        self.params = {p.id: p for p in db.scalars(select(Parameter))}
        self.conv = {(c.from_unit, c.to_unit): (c.factor, c.offset) for c in db.scalars(select(UnitConversion))}

    def auto_create_parameters(self, df: pd.DataFrame, columns, units) -> int:
        """Tạo ngay thông số + alias cho các cột chưa ánh xạ, không chờ duyệt (lệnh import --auto-params, công cụ thử)."""
        n = 0
        for c in columns:
            key = norm_alias(c)
            if key in self.aliases:
                continue
            code = suggest_code(key)
            p = self.db.scalar(select(Parameter).where(Parameter.code == code))
            if p is None:
                p = Parameter(code=code, name=c, std_unit=norm_unit(units.get(c)),
                              data_type=guess_type(df[c]))
                self.db.add(p)
                self.db.flush()
                self.params[p.id] = p
            a = ParameterAlias(alias=key, parameter_id=p.id, source_unit=norm_unit(units.get(c)))
            self.db.add(a)
            self.aliases[key] = a
            n += 1
        self.db.flush()
        return n

    def pending_columns(self, df: pd.DataFrame, units: dict, time_col: str | None) -> list[dict]:
        """Các cột chưa có trong danh mục, để ghi vào pending_column. Bỏ qua cột trống vì không có giá trị nào được lưu."""
        return [{"raw_name": c, "alias": norm_alias(c), "unit": norm_unit(units.get(c)), "data_type": guess_type(df[c]),
                 "n_values": int(df[c].notna().sum())}
                for c in df.columns if c != time_col and norm_alias(c) not in self.aliases and df[c].notna().any()]

    def _factor(self, src: str | None, dst: str | None) -> tuple[float, float]:
        if not src or not dst or src == dst:
            return 1.0, 0.0
        if (src, dst) in self.conv:
            return self.conv[(src, dst)]
        if (src, dst) in BUILTIN_CONV:
            return BUILTIN_CONV[(src, dst)]
        raise ValueError(f"Thiếu quy tắc đổi đơn vị {src} -> {dst}")

    def to_long(self, df: pd.DataFrame, units: dict, time_col: str | None):
        """Trả về (long_df, issues). long_df có các cột khớp bảng measurement."""
        issues = []
        ts = (parse_times(df[time_col])[0] if time_col else pd.Series(pd.NaT, index=df.index))
        if getattr(ts.dt, "tz", None) is not None:
            ts = ts.dt.tz_convert("UTC").dt.tz_localize(None)
        parts = []
        for c in df.columns:
            if c == time_col:
                continue
            s = df[c]
            mask = s.notna()
            if not mask.any():
                continue                       # không lưu ô trống (tiết kiệm dung lượng)
            alias = self.aliases.get(norm_alias(c))
            param = self.params.get(alias.parameter_id) if alias else None
            src_unit = norm_unit(units.get(c)) or (alias.source_unit if alias else None)
            unit = src_unit
            raw = s[mask]
            # float64: an toàn với số nguyên > 64-bit (không gây lỗi SQLite INTEGER)
            num = pd.to_numeric(raw, errors="coerce").astype("float64")
            quality = np.zeros(len(raw), dtype=np.int8)
            if param is not None:
                # Thông số chưa có đơn vị chuẩn: lấy đơn vị của lần nhập đầu tiên làm chuẩn,
                # để các file sau dùng đơn vị khác bị phát hiện thay vì trộn lẫn.
                if param.std_unit is None and src_unit:
                    param.std_unit = src_unit
                unit_bad = False
                try:
                    f, o = self._factor(src_unit, param.std_unit)
                    num = num * f + o
                    unit = param.std_unit or src_unit
                except ValueError as e:
                    # Không đổi được về đơn vị chuẩn: giữ đơn vị nguồn nhưng đánh dấu lỗi (quality 2)
                    # để thống kê "chỉ giá trị tốt" không gộp hai đơn vị khác nhau.
                    unit_bad = True
                    issues.append({"level": "ERROR", "rule": "unit", "column_name": c, "row_no": None,
                                   "count": int(mask.sum()),
                                   "message": f"{e}. Giá trị giữ đơn vị {src_unit} và bị đánh dấu lỗi; "
                                              f"thêm quy tắc đổi đơn vị rồi nhập lại file"})
                if param.data_type == "float":
                    quality[num.isna().to_numpy()] = 2
                if unit_bad:
                    quality[:] = 2
                out = np.zeros(len(raw), dtype=bool)
                if param.valid_min is not None:
                    out |= (num < param.valid_min).to_numpy()
                if param.valid_max is not None:
                    out |= (num > param.valid_max).to_numpy()
                if out.any():
                    quality[out] = np.maximum(quality[out], 1)
                    issues.append({"level": "WARN", "rule": "out_of_range", "column_name": c,
                                   "row_no": int(np.flatnonzero(out)[0]) + 1, "count": int(out.sum()),
                                   "message": f"{int(out.sum())} giá trị ngoài ngưỡng "
                                              f"[{param.valid_min}, {param.valid_max}] {param.std_unit or ''}"})
            parts.append(pd.DataFrame({
                "parameter_id": param.id if param else None,
                "raw_name": c,
                "row_no": raw.index.to_numpy() + 1,
                "ts": ts[mask].to_numpy(),
                "value_num": num.to_numpy(),
                # Chỉ giữ chuỗi gốc khi số thực không biểu diễn chính xác được
                # (văn bản, số nguyên > 2^53 ...) -> giảm mạnh dung lượng; file gốc vẫn lưu ở kho lưu trữ
                "value_text": raw.where(num.isna() | (num.abs() > 2**53)).to_numpy(),
                "unit": unit,
                "quality": quality,
            }))
        long_df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
        unmapped = [c["raw_name"] for c in self.pending_columns(df, units, time_col)]
        if unmapped:
            issues.append(unmapped_issue(unmapped))
        return long_df, issues
