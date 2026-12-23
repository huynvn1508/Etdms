"""Sinh file mẫu để chạy thử: python tests/make_sample.py sample_data"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

out = Path(sys.argv[1] if len(sys.argv) > 1 else "sample_data")
out.mkdir(exist_ok=True)
rng = np.random.default_rng(0)


def make(n_rows, n_cols, shift, start):
    t = pd.date_range(start, periods=n_rows, freq="1s")
    data = {"Timestamp": t.strftime("%Y-%m-%d %H:%M:%S")}
    data["Engine Temp [degF]"] = (180 + shift + rng.normal(0, 3, n_rows)).round(2)
    data["Oil Pressure (bar)"] = (4 + shift / 50 + rng.normal(0, 0.1, n_rows)).round(3)
    data["Speed [rpm]"] = (3000 + rng.normal(0, 50, n_rows)).round(0)
    data["Counter_ID"] = [str(10**20 + i) for i in range(n_rows)]   # vượt 64-bit
    data["Status"] = rng.choice(["RUN", "IDLE"], n_rows)
    for i in range(n_cols - 6):
        data[f"CH{i:03d} [V]"] = rng.normal(i % 10, 1, n_rows).round(4)
    df = pd.DataFrame(data)
    df.loc[100, "Engine Temp [degF]"] = 999.0          # ngoại lai
    df.loc[200, "Oil Pressure (bar)"] = np.nan          # thiếu
    df["Speed [rpm]"] = df["Speed [rpm]"].astype(object)
    df.loc[300, "Speed [rpm]"] = "ERR"                  # không phải số
    df = pd.concat([df, df.iloc[[50]]])                 # dòng trùng
    return df


make(18000, 203, 0, "2026-01-10 08:00").to_csv(out / "run1_2026-01-10.csv", sep=";", index=False)
make(18000, 203, 5, "2026-03-15 09:00").to_csv(out / "run2_2026-03-15.txt", sep="\t", index=False)
make(500, 20, 10, "2026-06-01 10:00").to_excel(out / "run3_2026-06-01.xlsx", index=False)
print("Đã tạo file mẫu trong", out)
