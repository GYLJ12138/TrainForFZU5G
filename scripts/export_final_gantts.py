"""
从最新云端同步的真实求解结果 data/outputs/dashboard_data.json 直出三类 300 DPI 汇报级甘特图（PNG + SVG）。
- 100% 源自真实求解器输出，零手工填表；
- 输出至 data/outputs/final_gantts_300dpi/，并同步刷新 data/outputs/figures/ 中 TX03 甘特图。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.visualization.plots import (
    plot_overall_gantt,
    plot_single_machine_gantt,
    plot_single_order_gantt,
)


def main() -> None:
    dash_path = ROOT / "data" / "outputs" / "dashboard_data.json"
    data = json.loads(dash_path.read_text(encoding="utf-8"))
    inst_name = "TX03_染整高能耗"
    sols = data["instances"][inst_name]["solutions"]
    assert sols, f"{inst_name} 缺少已导出代表解"

    # 优先选「均衡折衷」代表解，找不到取中间解
    sol = next(
        (s for s in sols if s.get("strategy_role") == "均衡折衷"),
        sols[len(sols) // 2],
    )
    bn_mid = sol.get("bottleneck_machine_id") or sol["machine_stats"][0]["machine_id"]
    # 选含最多工序且至少有 1 段 AGV 搬运的代表订单，展示完整跨机台链路
    target_jid = max(
        sol["order_stats"],
        key=lambda o: (
            sum(1 for g in sol["agv_events"] if g["job_id"] == o["job_id"] and g["leg_type"] == "loaded"),
            sum(1 for e in sol["op_events"] if e["job_id"] == o["job_id"]),
        ),
    )["job_id"]

    out_dir = ROOT / "data" / "outputs" / "final_gantts_300dpi"
    fig_dir = ROOT / "data" / "outputs" / "figures"
    out_dir.mkdir(parents=True, exist_ok=True)
    fig_dir.mkdir(parents=True, exist_ok=True)

    p1 = plot_overall_gantt(sol, out_dir / "01_overall_gantt_TX03", title_prefix="[ILMPEA] ")
    p2 = plot_single_machine_gantt(sol, out_dir / "02_single_machine_gantt_TX03", machine_id=bn_mid)
    p3 = plot_single_order_gantt(sol, out_dir / "03_single_order_gantt_TX03", job_id=target_jid)

    # 同步刷新 figures/ 下的 TX03 三类甘特图
    plot_overall_gantt(sol, fig_dir / f"gantt_overall_{inst_name}", title_prefix="[ILMPEA] ")
    plot_single_machine_gantt(sol, fig_dir / f"gantt_machine_{inst_name}_M{bn_mid}", machine_id=bn_mid)
    plot_single_order_gantt(sol, fig_dir / f"gantt_order_{inst_name}_J{target_jid}", job_id=target_jid)

    print(
        f"导出完成！数据时间: {data.get('generated_at')} | 代表解: {sol.get('strategy_role', '均衡')} "
        f"(Cmax={sol['cmax']}, TEC={sol['tec']}, 瓶颈=M{bn_mid}, 订单=J{target_jid})"
    )
    for p in p1 + p2 + p3:
        print("  -", p)


if __name__ == "__main__":
    main()
