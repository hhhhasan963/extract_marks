"""تشغيل التطبيق المحلي: خادم FastAPI يقدّم frontend/dist الجاهز (لا يلزم Node ولا الإنترنت).

  python3 start.py [--port 8000] [--no-browser]      (أو متغير البيئة WEB_PORT)
للتطوير فقط (Node مطلوب): cd frontend && npm run dev  — في نافذة منفصلة مع تشغيل الخادم.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"


def find_free_port(preferred: int, tries: int = 50) -> int:
    """أول منفذ حر ابتداءً من المفضّل (يتخطى المشغول بدل أن يفشل)."""
    for port in range(preferred, preferred + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((HOST, port))
                return port
            except OSError:
                continue
    raise SystemExit(f"لم يُعثر على منفذ حر بين {preferred} و{preferred + tries - 1}.")


def wait_for_health(url: str, timeout: float = 30.0) -> bool:
    """ينتظر نجاح GET /api/health (بدل sleep ثابت)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=1) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(0.2)
    return False


def _open_when_ready(url: str):
    if wait_for_health(url):
        webbrowser.open(url)
    else:
        print(f"تعذّر التأكد من جاهزية الخادم؛ افتح {url} يدوياً.")


def main(argv=None) -> int:
    if sys.version_info < (3, 12):
        print(f"يلزم Python 3.12 أو أحدث (الحالي {sys.version_info.major}.{sys.version_info.minor}).")
        return 1
    ap = argparse.ArgumentParser(description="تشغيل مستخرج العلامات المحلي")
    ap.add_argument("--port", type=int, default=int(os.environ.get("WEB_PORT", "8000")))
    ap.add_argument("--no-browser", action="store_true", help="لا تفتح المتصفح تلقائياً")
    args = ap.parse_args(argv)

    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        print("الواجهة الجاهزة غير موجودة (frontend/dist). ابنِها مرة واحدة على جهاز فيه Node.js:\n"
              "    cd frontend && npm install && npm run build\n"
              "ثم انسخ مجلد frontend/dist إلى هذا الجهاز.")
        return 1
    try:
        import uvicorn
    except ImportError:
        print("المتطلبات غير مثبتة. شغّل install.sh أو install.bat أولاً.")
        return 1

    os.chdir(ROOT)
    port = find_free_port(args.port)
    if port != args.port:
        print(f"المنفذ {args.port} مشغول؛ سيعمل التطبيق على {port}.")
    url = f"http://{HOST}:{port}"
    if not args.no_browser:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    print(f"التطبيق على {url} — أغلق هذه النافذة لإيقافه.")
    uvicorn.run("backend.main:app", host=HOST, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
