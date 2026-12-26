"""Điểm vào cho PyInstaller (file exe).
ETDMS.exe           mở phần mềm trên máy này (python -m etdms.desktop)
ETDMS.exe --server  chạy máy chủ cho mạng LAN (python -m etdms.server)"""
import sys

if __name__ == "__main__":
    if "--server" in sys.argv[1:]:
        from etdms.server import main
        main([a for a in sys.argv[1:] if a != "--server"])
    else:
        from etdms.desktop import main
        main()
