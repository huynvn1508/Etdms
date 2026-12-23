"""Reporting: xuất Excel (nhiều sheet) / CSV. PDF và biểu đồ: giai đoạn 2."""
from pathlib import Path

import pandas as pd


def export(frames: dict[str, pd.DataFrame], out_path: str | Path) -> Path:
    out = Path(out_path)
    if out.suffix.lower() == ".xlsx":
        with pd.ExcelWriter(out, engine="openpyxl") as xw:
            for name, df in frames.items():
                df = df.copy()
                # Excel không nhận datetime có múi giờ
                for c in df.select_dtypes(include=["datetimetz"]).columns:
                    df[c] = df[c].dt.tz_localize(None)
                df.to_excel(xw, sheet_name=name[:31], index=False)
    elif out.suffix.lower() == ".csv":
        if len(frames) == 1:
            next(iter(frames.values())).to_csv(out, index=False, encoding="utf-8-sig")
        else:   # nhiều bảng -> nhiều file CSV cùng tiền tố
            for name, df in frames.items():
                df.to_csv(out.with_name(f"{out.stem}_{name}.csv"), index=False, encoding="utf-8-sig")
    else:
        raise ValueError("Chỉ hỗ trợ .xlsx hoặc .csv")
    return out
