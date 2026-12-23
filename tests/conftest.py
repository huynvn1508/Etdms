"""Cấu hình chung cho pytest: mọi dữ liệu ghi vào thư mục tạm, không đụng tới data/ thật.
Biến môi trường phải đặt TRƯỚC khi import etdms (config đọc đường dẫn lúc import)."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ["ETDMS_DATA_DIR"] = tempfile.mkdtemp(prefix="etdms_test_")
os.environ["ETDMS_SESSION_FILE"] = os.path.join(os.environ["ETDMS_DATA_DIR"], "cli_session")

import pytest  # noqa: E402

import make_mock_data  # noqa: E402


@pytest.fixture(scope="session")
def mock_dir(tmp_path_factory):
    """Sinh mock data vào thư mục tạm (giống hệt mock_data/ trong repo)."""
    return make_mock_data.make(tmp_path_factory.mktemp("mock") / "mock_data")
