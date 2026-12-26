"""Nạp thử mọi file *_V8_Logger_*.txt trong một thư mục vào một CSDL thử riêng.

    python tools/nap_v8_logger.py D:\\LOG\\DC32                       # mã linh kiện DC32
    python tools/nap_v8_logger.py D:\\LOG\\DC33 --ma DC33 --db thu.db

Không đụng tới CSDL của phần mềm. Khi kết quả đã đúng, nhập file thật ở mục Nhập file.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from sqlalchemy import select  # noqa: E402

from etdms import config, models  # noqa: E402
from etdms.filetime import start_time  # noqa: E402
from etdms.models import SourceFile, TestSession  # noqa: E402
from etdms.parsers import parse_file  # noqa: E402
from etdms.pipeline import import_file, new_session_code, sha256_of  # noqa: E402
from etdms.scan import session_code_for  # noqa: E402

PATTERN = "*_V8_Logger_*.txt"


def load_folder(folder, code, engine, SF, pattern=PATTERN) -> pd.DataFrame:
    """Mỗi file là một lần thử. File lỗi chỉ được ghi lại lý do, các file sau vẫn chạy tiếp."""
    out = []
    for file in sorted(Path(folder).glob(pattern)):
        row = {"file": file.name, "ket_qua": "bỏ qua", "ly_do": "đã có trong CSDL"}
        out.append(row)
        try:
            with SF() as db:
                if db.scalar(select(SourceFile.id).where(SourceFile.sha256 == sha256_of(file))):
                    continue
                # parse_file = pd.read_csv(dtype=str) + tự nhận dấu phân cách, tách đơn vị, tìm cột thời gian
                pt = parse_file(file)
                start, src = start_time(pt, file.stem)
                sess = new_session_code(db, session_code_for(file, code), start)
            # Chuẩn hóa rồi ghi vào SQLite. Số vượt 64-bit được giữ dạng chuỗi nên không bị tràn
            r = import_file(engine, SF, file, sess, code, "test", "nap_v8_logger", auto_params=True, start=start)
            row |= {"ket_qua": "đã lưu" if r["status"] == "imported" else r["status"], "ly_do": r.get("reason", ""),
                    "lan_thu": sess, "bat_dau": start, "nguon_ngay": src, "dong": r.get("rows"),
                    "cot": r.get("columns"), "gia_tri": r.get("measurements"),
                    "canh_bao": sum(i["level"] != "INFO" for i in r.get("issues", []))}
        except Exception as e:  # noqa: BLE001
            row |= {"ket_qua": "LỖI", "ly_do": str(e)}
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default=".")
    ap.add_argument("--ma", default="DC32", help="mã linh kiện (mặc định DC32)")
    ap.add_argument("--db", default="v8_logger_thu.db", help="file CSDL thử")
    a = ap.parse_args()
    config.ARCHIVE_DIR = ""                        # chạy thử: không chép file gốc vào kho của phần mềm
    eng = models.get_engine(f"sqlite:///{Path(a.db).resolve().as_posix()}")
    models.init_db(eng)
    df = load_folder(a.folder, a.ma.strip().upper(), eng, models.make_session_factory(eng))
    if df.empty:
        sys.exit(f"Không có file {PATTERN} trong {Path(a.folder).resolve()}")
    print(df.astype(object).where(df.notna(), "").to_string(index=False))
    # Kiểm tra lại bằng cách đọc ngược từ CSDL
    print("\nTrong CSDL:")
    print(pd.read_sql(select(TestSession.code, TestSession.started_at, TestSession.ended_at), eng).to_string(index=False))
    print(f"\nCSDL thử: {Path(a.db).resolve()}")


if __name__ == "__main__":
    main()
