"""
入口 5：启动纺织节能 FJSP-AGV 智能排产 MES/APS 软件 Web 服务。
默认地址：http://127.0.0.1:8050
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser(description="启动纺织智能排产 MES / APS 软件")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="监听主机")
    parser.add_argument("--port", type=int, default=8050, help="监听端口")
    args = parser.parse_args()

    db_file = ROOT / "data" / "mes_production.db"
    print(f"=== 纺织智能排产 MES / APS 软件已启动: http://{args.host}:{args.port} ===")
    print(f"  - 持久化数据库: {db_file}")
    print("  - 核心业务: 订单管理 / 紧急插单 / ILMPEA 实时排产 / 派工报工 / 故障避让重排 / 300 DPI 甘特图导出")
    uvicorn.run("dashboard.server:app", host=args.host, port=args.port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
