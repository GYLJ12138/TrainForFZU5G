"""
Opcenter Textile APS / MES —— 独立 Windows 原生桌面客户端启动入口（基于 pywebview + Edge WebView2）。
特性：
- 独立操作系统窗口（无 Chrome/Edge 浏览器、无地址栏、无网页标签）；
- 内嵌 FastAPI + SQLite + ILMPEA 求解器，关闭窗口自动回收后台服务，无残留进程；
- 支持 --check 参数仅校验内嵌服务与桌面容器依赖是否就绪（不弹窗）。
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

# PyInstaller --windowed 模式下 sys.stdout / sys.stderr 为 None，避免 uvicorn / print 报 isatty 错误
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import uvicorn

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _pick_free_port(preferred: int = 18050) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _wait_health(port: int, timeout_sec: float = 12.0) -> bool:
    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 Opcenter Textile APS / MES 原生桌面客户端")
    parser.add_argument("--check", action="store_true", help="仅自检内嵌服务与 pywebview 环境，不弹出窗口")
    args = parser.parse_args()

    import webview  # noqa: F401
    from dashboard.server import app as mes_fastapi_app

    port = _pick_free_port(18050)
    config = uvicorn.Config(
        mes_fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        log_config=None if getattr(sys, "frozen", False) else uvicorn.config.LOGGING_CONFIG,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="embedded-mes-api")
    thread.start()

    try:
        ready = _wait_health(port, timeout_sec=12.0)
        if not ready:
            raise RuntimeError(f"内嵌 MES 服务未能在 12 秒内启动 (port={port})")

        if args.check:
            print(f"[CHECK OK] embedded FastAPI ready on 127.0.0.1:{port}; pywebview imported cleanly.")
            return

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.create_window(
            title="纺织智能排产系统",
            url=f"http://127.0.0.1:{port}",
            width=1480,
            height=900,
            min_size=(1180, 720),
            resizable=True,
            background_color="#F5F6F7",
        )
        webview.start(gui="edgechromium")
    finally:
        server.should_exit = True
        thread.join(timeout=3.0)


if __name__ == "__main__":
    main()
