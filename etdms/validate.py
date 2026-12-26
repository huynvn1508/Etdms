"""Data Validation: kiểm tra lỗi, thiếu, trùng lặp, bất thường trên bảng đã parse.
Trả về danh sách issue (dict) để lưu vào bảng validation_issue. Không sửa dữ liệu."""
import numpy as np
import pandas as pd

from .timeparse import parse_times

INT64_MAX = 2**63 - 1


def _issue(level, rule, msg, column=None, row=None, count=1):
    return {"level": level, "rule": rule, "column_name": column, "row_no": row,
            "count": int(count), "message": msg}


def validate_table(df: pd.DataFrame, time_col: str | None) -> list[dict]:
    issues: list[dict] = []
    if df.empty:
        return [_issue("ERROR", "empty", "File không có dòng dữ liệu")]

    # 1. Dòng trùng hoàn toàn
    dup = int(df.duplicated().sum())
    if dup:
        issues.append(_issue("WARN", "duplicate_row", f"{dup} dòng trùng lặp hoàn toàn", count=dup))

    # 2. Thời gian: không parse được, trùng, không tăng dần
    if time_col:
        ts, order = parse_times(df[time_col])
        bad = int(ts.isna().sum() - df[time_col].isna().sum())
        if bad:
            issues.append(_issue("ERROR", "bad_timestamp", f"{bad} giá trị thời gian không đọc được",
                                 column=time_col, count=bad))
        if order == "ambiguous":
            issues.append(_issue("WARN", "ambiguous_date", "Không rõ ngày/tháng hay tháng/ngày "
                                 f"(vd {df[time_col].dropna().iloc[0]!r}), đã hiểu là ngày/tháng", column=time_col))
        dts = int(ts.dropna().duplicated().sum())
        if dts:
            issues.append(_issue("WARN", "duplicate_timestamp", f"{dts} thời điểm bị lặp",
                                 column=time_col, count=dts))
        if not ts.dropna().is_monotonic_increasing:
            issues.append(_issue("INFO", "unordered_time", "Thời gian không tăng dần", column=time_col))
    else:
        issues.append(_issue("INFO", "no_time_column", "Không tìm thấy cột thời gian, dùng số thứ tự dòng"))

    # 3. Theo từng cột (vector hóa, đủ nhanh cho 203 cột x 18.000 dòng)
    for c in df.columns:
        if c == time_col:
            continue
        s = df[c]
        n_missing = int(s.isna().sum())
        if n_missing == len(s):
            issues.append(_issue("WARN", "empty_column", "Cột rỗng hoàn toàn", column=c, count=n_missing))
            continue
        if n_missing:
            issues.append(_issue("INFO", "missing", f"{n_missing} ô trống ({n_missing/len(s):.1%})",
                                 column=c, count=n_missing))

        num = pd.to_numeric(s, errors="coerce")
        nonnull = s.notna()
        n_nonnum = int((num.isna() & nonnull).sum())
        ratio_num = 1 - n_nonnum / max(int(nonnull.sum()), 1)
        if 0.5 <= ratio_num < 1:
            first = int(np.flatnonzero((num.isna() & nonnull).to_numpy())[0])
            issues.append(_issue("WARN", "non_numeric", f"{n_nonnum} giá trị không phải số trong cột số "
                                 f"(vd dòng {first + 1}: {s.iloc[first]!r})", column=c, row=first + 1,
                                 count=n_nonnum))
        if ratio_num < 0.5:
            continue  # cột văn bản/trạng thái: bỏ qua kiểm tra số học

        numf = num.astype("float64")
        # Số nguyên vượt 64-bit: vẫn lưu được (value_text + value_num float) nhưng báo để biết
        big = int((numf.abs() > INT64_MAX).sum())
        if big:
            issues.append(_issue("INFO", "int_overflow", f"{big} giá trị vượt giới hạn INTEGER 64-bit; "
                                 "đã giữ nguyên dạng chuỗi và lưu thêm dạng số thực", column=c, count=big))
        # Ngoại lai: robust z-score dựa trên median/MAD
        v = numf.dropna()
        if len(v) >= 20:
            med = v.median()
            mad = (v - med).abs().median()
            if mad > 0:
                z = 0.6745 * (v - med).abs() / mad
                n_out = int((z > 6).sum())
                if n_out:
                    issues.append(_issue("WARN", "outlier", f"{n_out} giá trị bất thường (robust z > 6)",
                                         column=c, count=n_out))
    return issues
