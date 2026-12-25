"""
入口 5：启动纺织节能 FJSP-AGV 智能排产 MES/APS 软件 Web 服务。
默认地址：http://127.0.0.1:8050
局域网平板模式：python scripts/run_dashboard.py --lan
"""
from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


def main() -> None:
    parser = argparse.ArgumentParser(description="启动纺织智能排产 MES / APS 软件")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="监听主机")
    parser.add_argument("--port", type=int, default=8050, help="监听端口")
    parser.add_argument("--lan", action="store_true", help="开放局域网访问并打印平板工位端地址")
    args = parser.parse_args()

    host = "0.0.0.0" if args.lan else args.host
    db_file = ROOT / "data" / "mes_production.db"
    print(f"=== 纺织智能排产 MES / APS 软件已启动: http://127.0.0.1:{args.port} ===")
    if args.lan:
        lan_ip = _detect_lan_ip()
        print(f"  - 局域网平板工位端: http://{lan_ip}:{args.port}/?role=operator&touch=1")
    print(f"  - 持久化数据库: {db_file}")
    print("  - 核心业务: 订单管理 / 齐套拦截 / 实时排产 / 人工改派 / 实产良率报工 / 随工流转卡 / 300 DPI 甘特图导出")
    uvicorn.run("dashboard.server:app", host=host, port=args.port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
