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


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_mau_hien_tren_trinh_duyet_cu(path):
    """light-dark() cần Chrome/Edge 123 trở lên; bản cũ hơn mất hết màu, viền và nền."""
    assert "light-dark(#" not in (ROOT / path).read_text(encoding="utf-8")


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_them_file_nam_trong_trang_quet(path):
    """Nhập file không còn là mục riêng, mà là khung "Thêm file thủ công" trong trang quét."""
    html = (ROOT / path).read_text(encoding="utf-8")
    quet = html.split('<section data-v="quet">')[1].split("</section>")[0]
    assert 'data-v="nhap"' not in html and 'href="#nhap"' not in html
    for el in ("bAdd", "addBox", "drop", "bImp", "sessTbl"):
        assert f'id="{el}"' in quet


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_cai_dat_o_goc_duoi_trai(path):
    """Thông số chuẩn, Sao lưu, Nhật ký và tài khoản nằm trong nút Cài đặt, không ở menu chính hay thanh tiêu đề."""
    html = (ROOT / path).read_text(encoding="utf-8")
    menu = html.split('<div class="setw">')[1].split('id="bSet"')[0]
    chinh = html.split('<nav id="nav">')[1].split("</nav>")[0]
    for h in ("#thongso", "#saoluu", "#nhatky"):
        assert f'href="{h}"' in menu and f'href="{h}"' not in chinh
    assert 'id="uMenuHead"' in menu and "Đăng xuất" in menu
    assert 'class="usr"' not in html


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_tra_cuu_co_4_do_thi_o_ca_phan_mem_va_demo(path):
    html = (ROOT / path).read_text(encoding="utf-8")
    assert "N_PLOT = 4" in html and 'id="qPlots"' in html
    assert "panBy(h.i, e)" in html and "Alt + lăn chuột" in html      # trượt trái, phải khi đã phóng to


def test_ket_noi_may_chu_nam_trong_cai_dat():
    """Mục riêng của Bản 2 (chỉ có trong demo) nằm trong menu Cài đặt."""
    html = (ROOT / "demo/index.html").read_text(encoding="utf-8")
    assert 'href="#ketnoi"' in html.split('<div class="setw">')[1].split('id="bSet"')[0]
    assert 'href="#ketnoi"' not in html.split('<nav id="nav">')[1].split("</nav>")[0]


@pytest.mark.parametrize("path", ["etdms/web/static/index.html", "demo/index.html"])
def test_bam_viewer_la_vao_thang(path):
    """Viewer không có mật khẩu nên không còn nút Đăng nhập riêng: chọn tài khoản là vào luôn."""
    html = (ROOT / path).read_text(encoding="utf-8")
    assert "lggo" not in html
    chon = html.split("function pickUser(u) {")[1].split("\n}\n")[0]
    assert "return doLogin()" in chon or "return enterApp()" in chon
