"""Nạp dữ liệu mẫu để mở phần mềm là có sẵn data (chỉ dùng khi chạy thử).

    python tools/nap_du_lieu_mau.py          # ghi vào data/ (cùng chỗ với python -m etdms.desktop)

Tạo:
  - 3 tài khoản mẫu: admin / admin123, kythuat1 / kythuat123, xem1 (viewer, vào không cần mật khẩu). ĐỔI MẬT KHẨU khi dùng thật
  - cấu hình lắp ghép trong mock_data/lap_ghep.csv
  - nhập các file hợp lệ của DC32 và DC33, chừa lại vài file để bạn tự thử nút Update
Chỉ chạy được trên CSDL chưa có tài khoản nào, để không ghi đè dữ liệu thật.
"""
import csv
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etdms import assembly, auth, config, models  # noqa: E402
from etdms.models import AppUser  # noqa: E402
from etdms.pipeline import import_file  # noqa: E402
from etdms.scan import scan_folder, session_code_for  # noqa: E402

MOCK = ROOT / "mock_data"
USERS = [("admin", "Quản trị", "admin", "admin123"), ("kythuat1", "Kỹ thuật 1", "engineer", "kythuat123"),
         ("xem1", "Người xem 1", "viewer", "xem12345")]
# Chừa lại để tự thử Update trên giao diện
LEAVE = ("2026-12-01_DC32_tong_hop.xlsx", "2026-11-12_DC32_203_cot.csv")


def main():
    if not MOCK.exists():
        sys.exit("Chưa có mock_data/. Chạy trước: python tools/make_mock_data.py")
    eng = models.get_engine()
    models.init_db(eng)
    SF = models.make_session_factory(eng)
    with SF() as db, db.begin():
        if auth.has_users(db):
            sys.exit(f"CSDL {config.DB_URL} đã có tài khoản. Dừng lại để không ghi đè dữ liệu thật.")
        for u, name, role, pw in USERS:
            db.add(AppUser(username=u, full_name=name, role=role, password_hash=auth.hash_password(pw)))
        for row in csv.DictReader(open(MOCK / "lap_ghep.csv", encoding="utf-8")):
            assembly.set_parent(db, row["thanh_phan"], row["lap_vao"],
                                datetime.strptime(row["tu_ngay"], "%Y-%m-%d"), "admin")
    for engine_code in ("DC32", "DC33"):
        with SF() as db:
            rows = scan_folder(db, MOCK / "LOG", engine_code)
        for r in rows:
            if r.status != "pending" or r.conflict or r.path.name in LEAVE:
                continue
            res = import_file(eng, SF, r.path, session_code_for(r.path, engine_code), engine_code, "test",
                              "kythuat1", auto_params=True, source_path=r.path.resolve())
            print(f"[{res['status']}] {r.rel} -> {engine_code}")
    print(f"\nXong. CSDL: {config.DB_FILE}")
    print("Mở phần mềm: python -m etdms.desktop  rồi đăng nhập admin / admin123")


if __name__ == "__main__":
    main()
