"""Sinh bộ dữ liệu log giả (mock data) để thử mọi nhánh trong flowchart quét động cơ.

    python tools/make_mock_data.py               # ghi vào mock_data/
    python tools/make_mock_data.py D:\\thu_muc   # ghi vào thư mục khác

Dữ liệu cố định (seed cố định): chạy lại luôn ra đúng các file như nhau.
Xem mock_data/MO_TA.md (tự sinh) để biết mỗi file dùng thử nhánh nào và kết quả mong đợi.
"""
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 2026
BIG = 10 ** 20            # số nguyên vượt 64-bit, để thử lỗi "Python int too large to convert to SQLite INTEGER"

# Cấu hình lắp ghép mẫu: (thành phần, lắp vào, từ ngày). DC32 chuyển từ LK5 sang LK6 ngày 21/05/2026.
ASSEMBLY = [
    ("LK5", "TP4", "2026-01-01"),
    ("LK6", "TP3", "2026-01-01"),
    ("LK7", "TP3", "2026-01-01"),
    ("DC32", "LK5", "2026-01-01"),
    ("DC32", "LK6", "2026-05-21"),
    ("DC33", "LK7", "2026-01-01"),
    ("DC33", "LK5", "2026-05-25"),
]

# Mô tả từng file: đường dẫn -> (nhánh thử, kết quả mong đợi khi quét DC32 hoặc DC33)
EXPECT: dict[str, tuple[str, str]] = {}


def _frame(rng, start, n, temp_base, extra_cols=8, freq="1s", temp_col="Engine Temp [degC]"):
    """Bảng log cơ bản: thời gian, nhiệt độ, áp suất dầu, tốc độ, bộ đếm lớn, trạng thái, các kênh CHxxx."""
    t = pd.date_range(start, periods=n, freq=freq)
    df = pd.DataFrame({"Timestamp": t.strftime("%Y-%m-%d %H:%M:%S")})
    df[temp_col] = (temp_base + np.cumsum(rng.normal(0, 0.05, n)) + rng.normal(0, 0.3, n)).round(3)
    df["Oil Pressure (bar)"] = (4 + rng.normal(0, 0.08, n)).round(4)
    df["Speed [rpm]"] = rng.integers(1800, 2200, n).astype(object)
    df["Counter_ID"] = [str(BIG + 65536 * i) for i in range(n)]       # bộ đếm cỡ 10^20
    df["Status"] = rng.choice(["RUN", "IDLE"], n, p=[0.9, 0.1])
    ch = {f"CH{i:03d} [V]": rng.normal(i % 10, 1, n).round(4) for i in range(extra_cols)}
    return pd.concat([df, pd.DataFrame(ch, index=df.index)], axis=1)     # ghép một lần cho nhanh


def _write_csv(df, path, sep=",", comments=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(f"# {c}\n" for c in comments) + df.to_csv(index=False, sep=sep, lineterminator="\n")
    path.write_text(text, encoding="utf-8")


def make(out: Path) -> Path:
    rng = np.random.default_rng(SEED)
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    L = out / "LOG"

    def add(rel, branch, expect):
        EXPECT[rel] = (branch, expect)

    # ---------- DC32: file hợp lệ ----------
    f = "DC32/2026-01-10_DC32_chay_thu.csv"
    df = _frame(rng, "2026-01-10 08:00", 1800, 75)
    df.loc[100, "Engine Temp [degC]"] = 250.0                          # ngoại lai -> cảnh báo outlier
    df.loc[200, "Oil Pressure (bar)"] = np.nan                         # thiếu giá trị
    df.loc[300, "Speed [rpm]"] = "ERR"                                 # không phải số -> quality 2
    df = pd.concat([df, df.iloc[[50]]])                                # dòng trùng -> cảnh báo
    _write_csv(df, L / f)
    add(f, "Hợp lệ, phân cách dấu phẩy, có ngoại lai, ô trống, chữ 'ERR', dòng trùng",
        "Chờ Update; cấu hình lúc thử DC32 → LK5 → TP4")

    f = "DC32/2026-03-15_DC32_chay_thu.txt"
    _write_csv(_frame(rng, "2026-03-15 08:00", 1800, 77), L / f, sep="\t")
    add(f, "Hợp lệ, phân cách tab (.txt)", "Chờ Update; DC32 → LK5 → TP4")

    f = "DC32/2026-06-01_DC32_sau_bao_duong.csv"
    _write_csv(_frame(rng, "2026-06-01 08:00", 1800, 79), L / f, sep=";")
    add(f, "Hợp lệ, phân cách dấu chấm phẩy, sau khi chuyển sang LK6", "Chờ Update; DC32 → LK6 → TP3")

    f = "DC32/2026-09-20_DC32_kiem_tra.dat"
    d = _frame(rng, "2026-09-20 08:00", 1200, 80, extra_cols=4).drop(columns=["Status"])
    d["Timestamp"] = pd.date_range("2026-09-20 08:00", periods=len(d), freq="1s").strftime("%Y-%m-%dT%H:%M:%S")
    d.columns = [c.replace(" [", "[").replace(" (", "(").replace(" ", "_") for c in d.columns]
    (L / f).write_text("; DAT log may thu 2\n" + d.to_string(index=False), encoding="utf-8")
    add(f, "Hợp lệ, file .DAT cột cách nhau bằng khoảng trắng", "Chờ Update; DC32 → LK6 → TP3")

    f = "DC32/2026-10-05_DC32_nhiet_do_F.csv"
    d = _frame(rng, "2026-10-05 08:00", 1200, 0, temp_col="Engine Temp [degF]")
    d["Engine Temp [degF]"] = (80 * 9 / 5 + 32 + rng.normal(0, 0.5, len(d))).round(2)   # ~176 degF = 80 degC
    _write_csv(d, L / f)
    add(f, "Nhiệt độ ghi bằng degF", "Chờ Update; khi lưu đổi sang degC (~80 degC)")

    f = "DC32/2026-11-12_DC32_203_cot.csv"
    _write_csv(_frame(rng, "2026-11-12 08:00", 2000, 81, extra_cols=203 - 6), L / f)
    add(f, "Bảng rộng 203 cột x 2000 dòng, có số 10^20", "Chờ Update; không lỗi tràn số nguyên")

    f = "DC32/2026-12-01_DC32_tong_hop.xlsx"
    (L / f).parent.mkdir(parents=True, exist_ok=True)
    _frame(rng, "2026-12-01 08:00", 600, 82).to_excel(L / f, index=False)
    add(f, "File Excel .xlsx", "Chờ Update")

    # ---------- DC32: nhánh đặc biệt ----------
    f = "DC32/sao_chep/2026-01-10_DC32_chay_thu_ban_sao.csv"
    (L / f).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(L / "DC32/2026-01-10_DC32_chay_thu.csv", L / f)
    add(f, "Trùng nội dung (SHA-256) với file 2026-01-10", "Sau khi Update file gốc: 'Đã có trong DB', không lưu lần hai")

    f = "DC32/DC33_chay_thu_de_nham.csv"
    _write_csv(_frame(rng, "2026-07-01 08:00", 900, 70), L / f)
    add(f, "Path có cả DC32 (thư mục) và DC33 (tên file)", "Xung đột tag: phải chọn tag trước khi Update")

    f = "DC32/2026-08-01_DC32_dau_file_ghi_DC33.csv"
    _write_csv(_frame(rng, "2026-08-01 08:00", 900, 71), L / f, comments=["Engine: DC33", "Test bench: TB-02"])
    add(f, "Dòng chú thích đầu file ghi DC33", "Xung đột tag")

    f = "DC32/2026-07-07_DC32_don_vi_la.csv"
    d = _frame(rng, "2026-07-07 08:00", 900, 0, temp_col="Engine Temp [xyz]")
    d["Engine Temp [xyz]"] = rng.normal(1.5, 0.1, len(d)).round(3)
    _write_csv(d, L / f)
    add(f, "Đơn vị lạ 'xyz' không có quy tắc đổi", "Chờ Update; khi lưu: lỗi đơn vị, giá trị bị loại khỏi so sánh")

    # ---------- DC32: file không đạt điều kiện ----------
    (L / "DC32/loi").mkdir(parents=True, exist_ok=True)
    (L / "DC32/loi/DC32_rong.csv").write_text("", encoding="utf-8")
    add("DC32/loi/DC32_rong.csv", "File rỗng", "Không đạt, vào báo cáo lỗi")
    (L / "DC32/loi/DC32_khong_co_thoi_gian.csv").write_text("a,b,c\n1,2,3\n4,5,6\n", encoding="utf-8")
    add("DC32/loi/DC32_khong_co_thoi_gian.csv", "Không có cột thời gian", "Không đạt")
    (L / "DC32/loi/DC32_thoi_gian_hong.csv").write_text(
        "Timestamp,Engine Temp [degC]\n" + "".join(f"khong-phai-ngay-{i},{70 + i}\n" for i in range(20)), encoding="utf-8")
    add("DC32/loi/DC32_thoi_gian_hong.csv", "Cột thời gian không đọc được", "Không đạt")
    (L / "DC32/loi/DC32_chi_co_chu.csv").write_text(
        "Timestamp,Ghi chu\n" + "".join(f"2026-04-01 08:00:{i:02d},ok\n" for i in range(20)), encoding="utf-8")
    add("DC32/loi/DC32_chi_co_chu.csv", "Không có cột số", "Không đạt")
    (L / "DC32/loi/DC32_bien_ban.docx").write_bytes(b"PK\x03\x04 gia lap file Word")
    add("DC32/loi/DC32_bien_ban.docx", "Định dạng không hỗ trợ", "Không đạt")

    # ---------- DC33 ----------
    f = "DC33/2026-02-01_DC33_chay_thu.csv"
    _write_csv(_frame(rng, "2026-02-01 08:00", 1800, 70), L / f)
    add(f, "DC33 hợp lệ", "Quét DC33: chờ Update; DC33 → LK7 → TP3")
    f = "DC33/2026-06-10_DC33_chay_thu.csv"
    _write_csv(_frame(rng, "2026-06-10 08:00", 1800, 72), L / f)
    add(f, "DC33 sau khi chuyển sang LK5", "Quét DC33: chờ Update; DC33 → LK5 → TP4")

    # ---------- DC320: mã gần giống ----------
    f = "DC320/2026-02-01_DC320_chay_thu.csv"
    _write_csv(_frame(rng, "2026-02-01 08:00", 300, 60), L / f)
    add(f, "Mã DC320 (gần giống DC32)", "Quét DC32: KHÔNG được lấy")

    # ---------- Lắp ghép và mô tả ----------
    pd.DataFrame(ASSEMBLY, columns=["thanh_phan", "lap_vao", "tu_ngay"]).to_csv(out / "lap_ghep.csv", index=False)
    lines = ["# Mô tả mock data (tự sinh bởi tools/make_mock_data.py)", "",
             "Quét thư mục `mock_data/LOG` với số động cơ DC32 hoặc DC33.", "",
             "| File | Nhánh thử | Kết quả mong đợi |", "|---|---|---|"]
    lines += [f"| `LOG/{k}` | {b} | {e} |" for k, (b, e) in EXPECT.items()]
    lines += ["", "Lắp ghép (`lap_ghep.csv`):", ""] + [f"- {c} lắp vào {p} từ {d}" for c, p, d in ASSEMBLY]
    (out / "MO_TA.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Danh sách file cho trang preview HTML (nút "Quét mock_data trong repo")
    files = sorted(p.relative_to(out).as_posix() for p in (out / "LOG").rglob("*") if p.is_file())
    import json
    (out / "manifest.json").write_text(json.dumps({"files": files}, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    o = make(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "mock_data")
    n = sum(1 for p in o.rglob("*") if p.is_file())
    print(f"Đã sinh {n} file trong {o}")
