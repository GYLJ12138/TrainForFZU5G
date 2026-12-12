"""
入口 5：启动纺织节能 FJSP-AGV 双视图 MES 看板 Web 服务。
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
    parser = argparse.ArgumentParser(description="启动纺织节能 FJSP-AGV 双视图 MES 看板")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="监听主机")
    parser.add_argument("--port", type=int, default=8050, help="监听端口")
    args = parser.parse_args()

    data_file = ROOT / "data" / "outputs" / "dashboard_data.json"
    if not data_file.exists():
        print(f"[WARN] 未检测到 {data_file}，请先运行: python scripts/run_benchmark.py --preset quick")
    else:
        print(f"[OK] 已关联算法同源数据: {data_file}")

    print(f"=== 纺织智能排产双视图 MES 看板已启动: http://{args.host}:{args.port} ===")
    print("  - 视图 1：车间现场大屏（设备实时状态 / AGV 载货空驶 / 瓶颈停台 / 动态甘特图）")
    print("  - 视图 2：管理端分析视图（Pareto 交期-能耗权衡 / 电费拆解 / 订单明细 / 算法统计检验）")
    uvicorn.run("dashboard.server:app", host=args.host, port=args.port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
