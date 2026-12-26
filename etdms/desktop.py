"""Khởi động phần mềm ETDMS Bản 1 dạng ứng dụng desktop.

    python -m etdms.desktop        (khi chạy mã nguồn)
    ETDMS.exe                      (sau khi đóng gói bằng PyInstaller, xem build_exe.bat)

Các bước:
  1. Ghi nhật ký vào data/etdms.log (exe không có cửa sổ console nên stdout/stderr là None).
  2. Chạy máy chủ Flask trong một luồng nền, chỉ nghe 127.0.0.1, cổng trống tự chọn.
  3. Mở cửa sổ ứng dụng bằng pywebview (Windows: Edge WebView2 có sẵn trên Windows 10/11; macOS: WebKit có sẵn).
     Không có pywebview, hoặc cửa sổ lỗi (vd .NET/pythonnet không nạp được trên Windows), thì mở bằng
     Microsoft Edge dạng cửa sổ ứng dụng (--app) hoặc trình duyệt mặc định.
  4. Đóng cửa sổ là tắt máy chủ và thoát. Ở chế độ trình duyệt, trang gửi tín hiệu /api/ping định kỳ;
     mất tín hiệu một lúc (đã đóng trang) thì chương trình tự thoát.
"""
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__, config


def _setup_logging() -> None:
    config.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:          # exe dạng cửa sổ (console=False)
        f = open(config.LOG_FILE, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f
    logging.basicConfig(filename=config.LOG_FILE, level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _free_port() -> int:
    if config.PORT:
        return config.PORT
    with socket.socket() as s:
        s.bind((config.HOST, 0))
        return s.getsockname()[1]


def _open_edge_app(url: str) -> bool:
    """Windows: mở Edge dạng cửa sổ ứng dụng (không thanh địa chỉ, không tab). Trả về False nếu không có Edge."""
    if sys.platform != "win32":
        return False
    cands = [shutil.which("msedge")] + [Path(os.environ.get(v, "")) / "Microsoft/Edge/Application/msedge.exe"
                                         for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for c in cands:
        if c and Path(c).is_file():
            subprocess.Popen([str(c), f"--app={url}", "--new-window"])
            return True
    return False


def _run_in_browser(url: str, server, webapp, log) -> None:
    """Chế độ dự phòng: mở trang bằng Edge --app hoặc trình duyệt mặc định, chạy tới khi trang đóng."""
    if not _open_edge_app(url):
        webbrowser.open(url)
    print(f"ETDMS đang chạy tại {url}\nDữ liệu: {config.DATA_DIR}")
    log.info("Chạy ở chế độ trình duyệt: %s", url)
    start = time.monotonic()
    try:
        while True:
            time.sleep(5)
            last = webapp.LAST_PING
            # Trang ping mỗi 15 giây. Đã từng ping mà im lặng 90 giây, hoặc 5 phút không ai mở: thoát.
            if (last and time.monotonic() - last > 90) or (not last and time.monotonic() - start > 300):
                log.info("Không còn trang nào mở, thoát")
                break
    except KeyboardInterrupt:
        pass
    server.shutdown()
    webapp.flush_audit()


def main() -> None:
    _setup_logging()
    log = logging.getLogger("etdms")
    from werkzeug.serving import make_server

    from .web import app as webapp       # import sau khi có logging: tạo DB nếu chưa có

    port = _free_port()
    server = make_server(config.HOST, port, webapp.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://{config.HOST}:{port}/"
    log.info("ETDMS %s chạy tại %s, dữ liệu: %s", __version__, url, config.DATA_DIR)

    try:
        import webview                   # pywebview
    except ImportError:
        webview = None

    if webview is None or os.environ.get("ETDMS_BROWSER"):      # ETDMS_BROWSER=1: luôn dùng trình duyệt
        _run_in_browser(url, server, webapp, log)
        return

    try:
        window = webview.create_window(f"ETDMS {__version__} - Quản lý dữ liệu thử nghiệm", url,
                                       width=1366, height=860, min_size=(1024, 640))

        def pick_folder() -> str | None:
            """Hộp thoại chọn thư mục của hệ điều hành (Windows hoặc macOS), gọi từ API /api/pick_folder."""
            r = window.create_file_dialog(webview.FOLDER_DIALOG)
            return r[0] if r else None

        webapp.PICK_FOLDER = pick_folder
        webview.start()                  # chặn tới khi đóng cửa sổ
    except Exception:                    # noqa: BLE001 - vd Windows không nạp được .NET (pythonnet/clr_loader)
        log.exception("Không mở được cửa sổ ứng dụng, chuyển sang trình duyệt")
        webapp.PICK_FOLDER = None
        _run_in_browser(url, server, webapp, log)
        return
    server.shutdown()
    webapp.flush_audit()
    log.info("Đã đóng ETDMS")


if __name__ == "__main__":
    main()
