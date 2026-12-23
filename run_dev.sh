#!/bin/sh
# Chạy ETDMS từ mã nguồn trên macOS hoặc Linux, dữ liệu ghi vào thư mục data/ ở đây.
# Lần đầu: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd "$(dirname "$0")" || exit 1
if [ -f .venv/bin/activate ]; then . .venv/bin/activate; fi
exec python3 -m etdms.desktop
