"""Chạy ETDMS làm máy chủ cho mạng LAN: một máy giữ DB, các máy khác mở bằng trình duyệt.

    python -m etdms.server                     (mã nguồn; Windows: bấm đúp run_server.bat)
    ETDMS.exe --server                         (bản đóng gói)
    python -m etdms.server --port 9000 --http  (đổi cổng; --http: không mã hóa, chỉ để thử)

Khác với bản một máy (etdms.desktop):
  - Nghe trên mọi địa chỉ của máy, dùng HTTPS với chứng chỉ tự tạo trong data/tls/.
  - Chỉ nhận yêu cầu gửi đúng tới địa chỉ IP hoặc tên của máy chủ này.
  - Tài khoản admin đầu tiên chỉ tạo được khi ngồi tại máy chủ.
  - DB ở chế độ WAL: người khác vẫn đọc được trong lúc admin đang nhập file. WAL không chạy trên ổ mạng,
    nên thư mục dữ liệu bắt buộc nằm trên ổ cứng của máy chủ.
"""
import argparse
import ipaddress
import logging
import os
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__, config

DEFAULT_PORT = 8000
CERT_DAYS = 820                    # macOS từ chối chứng chỉ dài hơn 825 ngày


def lan_ips() -> list[str]:
    """Các địa chỉ IPv4 của máy này, trừ 127.x."""
    ips = set()
    try:
        ips |= {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        pass
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))      # không gửi gói nào, chỉ hỏi hệ điều hành sẽ đi bằng địa chỉ nào
            ips.add(s.getsockname()[0])
        except OSError:
            pass
    return sorted(i for i in ips if not ipaddress.ip_address(i).is_loopback)


def is_network_path(p: Path) -> bool:
    """True nếu p nằm trên ổ mạng (Windows: \\\\may\\thu_muc hoặc ổ đã map)."""
    if sys.platform != "win32":
        return False
    if str(p).startswith("\\\\"):
        return True
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(p.anchor) == 4      # DRIVE_REMOTE


def ensure_cert(folder: Path, hosts: set[str]) -> tuple[Path, Path]:
    """Trả về (cert.pem, key.pem). Dùng lại chứng chỉ cũ nếu còn hạn và còn đúng địa chỉ máy chủ."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    cert_p, key_p = folder / "cert.pem", folder / "key.pem"
    now = datetime.now(timezone.utc)
    if cert_p.exists() and key_p.exists():
        c = x509.load_pem_x509_certificate(cert_p.read_bytes())
        san = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = set(san.get_values_for_type(x509.DNSName)) | {str(i) for i in san.get_values_for_type(x509.IPAddress)}
        if hosts <= have and c.not_valid_after_utc > now + timedelta(days=7):
            return cert_p, key_p

    def general(h):
        try:
            return x509.IPAddress(ipaddress.ip_address(h))
        except ValueError:
            return x509.DNSName(h)

    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ETDMS LAN")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=CERT_DAYS))
            .add_extension(x509.SubjectAlternativeName([general(h) for h in sorted(hosts)]), False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .sign(key, hashes.SHA256()))
    fd = os.open(key_p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_p, key_p


def make_server(port: int = DEFAULT_PORT, tls: bool = True, bind: str = "0.0.0.0"):
    """Dựng máy chủ, chưa chạy. Trả về (server, danh sách URL cho các máy trong LAN)."""
    from cheroot.wsgi import Server

    from .web import app as webapp

    if webapp.ENGINE.dialect.name == "sqlite":
        with webapp.ENGINE.connect() as c:
            mode = c.exec_driver_sql("PRAGMA journal_mode=WAL").scalar()
        if mode != "wal":
            raise RuntimeError(f"Không bật được chế độ WAL cho DB (đang là {mode})")
    ips, name = lan_ips(), socket.gethostname().lower()
    hosts = {"127.0.0.1", "localhost", name, *ips}
    hosts |= {h.strip().lower() for h in os.environ.get("ETDMS_ALLOWED_HOSTS", "").split(",") if h.strip()}
    webapp.ALLOWED_HOSTS |= hosts
    webapp.SERVER_MODE = True
    webapp.app.config["SESSION_COOKIE_SECURE"] = tls
    server = Server((bind, port), webapp.app, numthreads=16, server_name="ETDMS")
    if tls:
        from cheroot.ssl.builtin import BuiltinSSLAdapter
        server.ssl_adapter = BuiltinSSLAdapter(*map(str, ensure_cert(config.DATA_DIR / "tls", hosts)))
    scheme = "https" if tls else "http"
    return server, [f"{scheme}://{h}:{port}/" for h in [*ips, name]]


def main(argv=None) -> None:
    from .desktop import _setup_logging

    ap = argparse.ArgumentParser(prog="etdms.server", description="Máy chủ ETDMS cho mạng LAN")
    ap.add_argument("--port", type=int, default=config.PORT or DEFAULT_PORT)
    ap.add_argument("--bind", default="0.0.0.0", help="Địa chỉ để nghe (mặc định: mọi địa chỉ của máy)")
    ap.add_argument("--http", action="store_true", help="Không mã hóa đường truyền, chỉ để thử")
    a = ap.parse_args(argv)
    _setup_logging()
    log = logging.getLogger("etdms")
    if is_network_path(config.DATA_DIR):
        msg = f"Thư mục dữ liệu {config.DATA_DIR} nằm trên ổ mạng. Chuyển về ổ cứng của máy chủ rồi chạy lại."
        log.error(msg)
        sys.exit(msg)
    server, urls = make_server(a.port, not a.http, a.bind)
    print(f"ETDMS {__version__} - máy chủ LAN\nDữ liệu: {config.DATA_DIR}\nTại máy chủ này: "
          f"{'http' if a.http else 'https'}://localhost:{a.port}/\nMáy khác trong LAN mở:")
    for u in urls:
        print("  ", u)
    print("Nhấn Ctrl+C để tắt.")
    log.info("Máy chủ LAN %s chạy tại %s, dữ liệu: %s", __version__, urls, config.DATA_DIR)
    try:
        server.start()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        from .web import app as webapp
        webapp.flush_audit()
        log.info("Đã tắt máy chủ LAN")


if __name__ == "__main__":
    main()
