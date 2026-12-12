"""
入口 3：运行精确 MILP + ε-约束法（在 Fig.1 与小算例 EM01 上生成真实最优 Pareto 前沿并保存日志）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.exact.milp_epsilon import solve_epsilon_pareto
from src.models.instance import ProblemInstance


def main() -> None:
    parser = argparse.ArgumentParser(description="运行 MILP + ε-约束法精确求 Pareto 前沿")
    parser.add_argument("--instances", nargs="+", default=["FIG1_EXAMPLE", "EM01"], help="要运行的算例名列表")
    parser.add_argument("--time-limit", type=int, default=30, help="单次求解限时（秒）")
    parser.add_argument("--max-points", type=int, default=10, help="每个算例最多扫描 Pareto 点数")
    args = parser.parse_args()

    inst_dir = ROOT / "data" / "instances"
    out_dir = ROOT / "data" / "outputs" / "milp"
    out_dir.mkdir(parents=True, exist_ok=True)

    for name in args.instances:
        path = inst_dir / f"{name}.json"
        if not path.exists():
            print(f"[SKIP] 未找到算例文件: {path}")
            continue
        inst = ProblemInstance.load_json(path)
        print(f"\n=== 正在用 MILP + ε-约束法求解 {inst.name} (jobs={inst.num_jobs}, m={inst.num_machines}, No={inst.total_ops}) ===")
        pts = solve_epsilon_pareto(inst, time_limit_per_solve=args.time_limit, max_points=args.max_points)

        print(f"{'ε':>8s} | {'Cmax':>8s} | {'TEC':>10s} | {'PE':>9s} | {'IE':>8s} | {'TE':>8s} | {'T(s)':>6s} | Status")
        print("-" * 78)
        rows = []
        for p in pts:
            eps_s = f"{p.epsilon:.1f}" if p.epsilon is not None else "--"
            print(
                f"{eps_s:>8s} | {p.cmax:8.2f} | {p.tec:10.2f} | {p.pe:9.2f} | {p.ie:8.2f} | {p.te:8.2f} | {p.solve_time_sec:6.2f} | {p.status}"
            )
            rows.append(
                {
                    "epsilon": p.epsilon,
                    "cmax": p.cmax,
                    "tec": p.tec,
                    "pe": p.pe,
                    "ie": p.ie,
                    "te": p.te,
                    "solve_time_sec": p.solve_time_sec,
                    "status": p.status,
                    "assignments": p.assignments,
                }
            )

        out_path = out_dir / f"{inst.name}_milp_pareto.json"
        out_path.write_text(
            json.dumps({"instance": inst.name, "pareto_solutions": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"已保存 MILP 精确前沿 -> {out_path}")


if __name__ == "__main__":
    main()
