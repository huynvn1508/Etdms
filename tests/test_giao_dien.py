"""Chặn việc chép nhầm bản xem trước (demo) đè lên giao diện thật."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "etdms/web/static/index.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("api", ["/api/ping", "/api/me", "/api/login", "/api/setup", "/api/import"])
def test_giao_dien_that_goi_may_chu(api):
    assert api in APP, f"Giao diện phần mềm không gọi {api}: có thể đã bị chép đè bằng demo/index.html"


def test_giao_dien_that_khong_chua_tai_khoan_mau():
    assert "const USERS = [" not in APP
