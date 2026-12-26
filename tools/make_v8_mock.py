"""Sinh file giả lập *_V8_Logger_*.txt, mỗi file 18.000 dòng x 203 cột.

    python tools/make_v8_mock.py mock_v8                 # 3 file
    python tools/make_v8_mock.py mock_v8 --rows 500      # file nhỏ để thử nhanh

Ba cột Device_ID, Sensor_ID, Batch_ID: vài byte không phải UTF-8 rồi tới số dài 12 chữ số, nên
pd.read_csv(file) mặc định báo UnicodeDecodeError. Cột Ghi chú là tiếng Việt UTF-8 đúng chuẩn. Cột Counter_ID: số nguyên 10^20, vượt 64-bit của SQLite.
Đây là dữ liệu GIẢ LẬP: tên cột và dạng ba cột mã là phỏng đoán, chưa đối chiếu với file thật.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

N_COLS = 203
ID_COLS = ("Device_ID", "Sensor_ID", "Batch_ID")
# (tên file, dấu phân cách, thời điểm bắt đầu, kiểu ghi thời gian, các byte lạ có thể gặp)
FILES = (
    ("DC32_V8_Logger_001.txt", ",", "2026-01-10 08:00", "%Y-%m-%d %H:%M:%S", b"\xb0\xc3\xe2"),
    ("DC32_V8_Logger_20260205.txt", ";", "2026-02-05 22:00", "%H:%M:%S", bytes(range(0x80, 0x100))),
    ("DC32_V8_Logger_2026-03-15_0930.txt", "\t", "2026-03-15 09:30", "%d/%m/%Y %H:%M:%S", b"\x85\x8d\x90\xff\xfe"),
)


def _raw(text: str) -> str:
    """Chữ UTF-8 viết dưới dạng byte, vì cả file được ghi bằng latin-1 (1 ký tự = 1 byte)."""
    return text.encode("utf-8").decode("latin-1")


def make_file(path: Path, sep: str, start: str, fmt: str, odd: bytes, rows: int, rng) -> None:
    head = ["Time", *ID_COLS, _raw("Ghi chú"), "Counter_ID", "Engine Temp [degC]", "Oil Pressure [bar]", "Speed [rpm]"]
    head += [f"CH{i:03d} [V]" for i in range(N_COLS - len(head))]
    t = pd.date_range(start, periods=rows, freq="s").strftime(fmt)
    odd_chars = np.array([chr(b) for b in odd])                    # latin-1: mỗi ký tự đúng 1 byte
    ids = []
    for _ in ID_COLS:
        prefix = odd_chars[rng.integers(0, len(odd), (rows, 2))]
        digits = rng.integers(10 ** 11, 10 ** 12, rows)            # đúng 12 chữ số
        ids.append([f"{a}{b}{d}" for (a, b), d in zip(prefix, digits)])
    note = [_raw(x) for x in ("chạy ổn định", "tăng tải")]
    n_num = N_COLS - len(ID_COLS) - 3                              # trừ Time, Ghi chú, Counter_ID
    num = np.column_stack([rng.normal(80, 2, rows), rng.normal(4, 0.1, rows), rng.normal(2000, 40, rows),
                           rng.normal(np.arange(n_num - 3) % 10, 1, (rows, n_num - 3))])
    with open(path, "w", encoding="latin-1", newline="\n") as f:
        f.write(sep.join(head) + "\n")
        for i in range(rows):
            f.write(sep.join([t[i], *(c[i] for c in ids), note[i % 2], str(10 ** 20 + i),
                              *("%.3f" % x for x in num[i])]) + "\n")


def make(out, rows: int = 18000) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(32)
    paths = []
    for name, *spec in FILES:
        make_file(out / name, *spec, rows, rng)
        paths.append(out / name)
    return paths


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default="mock_v8")
    ap.add_argument("--rows", type=int, default=18000)
    a = ap.parse_args()
    for p in make(a.out, a.rows):
        print(f"{p}  {p.stat().st_size / 1e6:.1f} MB, {a.rows} dòng x {N_COLS} cột")
