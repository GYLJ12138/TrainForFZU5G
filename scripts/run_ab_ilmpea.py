"""
隔离的 6 算例严格 A/B 实测脚本：对比 MPEA-VNS（原版）/ ILMPEA-Orig（原版复现）/ ILMPEA-V2（方案 B）。
- 绝对不修改或覆盖 data/outputs/benchmark_summary.json、bc_models/ 或 checkpoints/；
- 独立产物保存至 data/outputs/ab_bc_models/ 与 data/outputs/ab_ilmpea_v2_report.json；
- 严格将各算法自身的离线 BC 造样本 + 训练耗时计入总时间预算。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.algorithms.baselines import run_mpea_vns
from src.algorithms.ilmpea import ILMPEAConfig, run_ilmpea
from src.evaluation.metrics import (
    build_reference_front_and_bounds,
    compute_gd,
    compute_hv,
    compute_igd,
    run_anova_and_paired_ttest,
)
from src.imitation.behavior_cloning import load_policy_checkpoint, save_policy_checkpoint, train_policy_network
from src.models.instance import ProblemInstance

DEFAULT_INSTANCES = ["EM01", "EM08", "EM09", "EK01", "EK08", "TX03_染整高能耗"]
ALGOS = ["MPEA-VNS", "ILMPEA-Orig", "ILMPEA-V2"]


def _worker_init() -> None:
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["NUMEXPR_NUM_THREADS"] = "1"
    try:
        import torch

        torch.set_num_threads(1)
    except Exception:
        pass


def _run_one(task: Dict[str, Any]) -> Dict[str, Any]:
    inst = ProblemInstance.load_json(Path(task["inst_path"]))
    algo = task["algo"]
    budget_sec = float(task["budget_sec"])
    run_seed = int(task["run_seed"])
    cfg = ILMPEAConfig(**task["cfg"])

    if algo == "MPEA-VNS":
        res = run_mpea_vns(inst, time_budget_sec=budget_sec, config=cfg, seed=run_seed)
    elif algo == "ILMPEA-Orig":
        bc_model, _ = load_policy_checkpoint(Path(task["ckpt_path"]))
        res = run_ilmpea(
            inst,
            time_budget_sec=budget_sec,
            config=cfg,
            seed=run_seed,
            policy_model=bc_model,
            search_mode="il",
            algo_label="ILMPEA-Orig",
            bc_time_overhead_sec=float(task["bc_overhead"]),
        )
    elif algo == "ILMPEA-V2":
        bc_model, _ = load_policy_checkpoint(Path(task["ckpt_path"]))
        res = run_ilmpea(
            inst,
            time_budget_sec=budget_sec,
            config=cfg,
            seed=run_seed,
            policy_model=bc_model,
            search_mode="il",
            algo_label="ILMPEA-V2",
            bc_time_overhead_sec=float(task["bc_overhead"]),
        )
    else:
        raise ValueError(f"Unknown algo: {algo}")

    return {
        "algo": algo,
        "run_idx": int(task["run_idx"]),
        "runtime_sec": res.runtime_sec,
        "generations": res.generations,
        "il_train_sec": res.il_train_sec,
        "pareto_objectives": [[float(p[0]), float(p[1])] for p in res.pareto_objectives],
        "operator_usage": res.operator_usage,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="6 算例隔离 A/B 对比：MPEA-VNS vs ILMPEA-Orig vs ILMPEA-V2")
    parser.add_argument("--instances", nargs="+", default=DEFAULT_INSTANCES)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--time-scale", type=float, default=1.0)
    parser.add_argument("--min-budget", type=float, default=30.0)
    parser.add_argument("--max-budget", type=float, default=120.0)
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--patience", type=int, default=3)
    parser.add_argument("--v2-epochs", type=int, default=40)
    parser.add_argument("--v2-lr", type=float, default=3e-3)
    parser.add_argument("--v2-batch-size", type=int, default=128)
    parser.add_argument("--v2-trials-per-op", type=int, default=2)
    parser.add_argument("--retrain-v2", action="store_true")
    args = parser.parse_args()

    inst_dir = ROOT / "data" / "instances"
    orig_ckpt_dir = ROOT / "data" / "outputs" / "bc_models"
    ab_ckpt_dir = ROOT / "data" / "outputs" / "ab_bc_models"
    ab_ckpt_dir.mkdir(parents=True, exist_ok=True)
    report_path = ROOT / "data" / "outputs" / "ab_ilmpea_v2_report.json"

    cpu_total = os.cpu_count() or 2
    n_workers = max(1, cpu_total - 1) if args.workers <= 0 else args.workers

    # 在 main 进程锁定单线程并做轻量 PyTorch 预热，避免首算例冷启动抖动
    try:
        import torch

        torch.set_num_threads(1)
        _ = torch.matmul(torch.zeros(4, 4), torch.zeros(4, 4))
    except Exception:
        pass

    print(
        f"=== A/B 实测启动 | instances={len(args.instances)} | runs={args.runs} | "
        f"time_scale={args.time_scale} | workers={n_workers}/{cpu_total}核 ===",
        flush=True,
    )

    gd_table: Dict[str, List[float]] = {a: [] for a in ALGOS}
    igd_table: Dict[str, List[float]] = {a: [] for a in ALGOS}
    hv_table: Dict[str, List[float]] = {a: [] for a in ALGOS}
    per_inst: List[Dict[str, Any]] = []

    t_all0 = time.perf_counter()
    for idx, name in enumerate(args.instances):
        inst_path = inst_dir / f"{name}.json"
        inst = ProblemInstance.load_json(inst_path)
        budget_sec = min(args.max_budget, max(args.min_budget, round(args.time_scale * inst.total_ops, 2)))
        print(f"\n[{idx+1}/{len(args.instances)}] {inst.name} (No={inst.total_ops}, budget={budget_sec:.1f}s)", flush=True)

        # 1) Orig BC 模型（优先复用维度匹配的既有官方权重，不匹配则在 ab_bc_models/ 重训）
        orig_ckpt = orig_ckpt_dir / f"{inst.name}_bc_mlp.pt"
        orig_rep = None
        if orig_ckpt.exists():
            om_chk, rep_chk = load_policy_checkpoint(orig_ckpt)
            if int(om_chk.input_dim) == 3 * inst.total_ops:
                orig_rep = rep_chk
            else:
                print(
                    f"  [WARN] 旧权重 {orig_ckpt.name} 维度 {om_chk.input_dim} != 3*{inst.total_ops}，将在 ab_bc_models/ 重训原版权重",
                    flush=True,
                )
        if orig_rep is None:
            orig_ckpt = ab_ckpt_dir / f"{inst.name}_orig_bc.pt"
            if orig_ckpt.exists():
                om_chk, rep_chk = load_policy_checkpoint(orig_ckpt)
                if int(om_chk.input_dim) == 3 * inst.total_ops:
                    orig_rep = rep_chk
        if orig_rep is None:
            om, orp = train_policy_network(
                ref_instance=inst,
                num_samples=1024,
                batch_size=32,
                epochs=20,
                lr=1e-4,
                seed=args.seed + idx,
            )
            save_policy_checkpoint(om, orp, orig_ckpt)
            orig_rep = orp.__dict__
        orig_bc_t = float(orig_rep.get("data_gen_sec", 0.0)) + float(orig_rep.get("train_sec", 0.0))

        # 2) V2 BC 模型（轻量 (128, 64) + LayerNorm + 软目标，独立落盘 ab_bc_models/）
        v2_ckpt = ab_ckpt_dir / f"{inst.name}_v2_bc.pt"
        if v2_ckpt.exists() and not args.retrain_v2:
            _, v2_rep = load_policy_checkpoint(v2_ckpt)
        else:
            vm, vrp = train_policy_network(
                ref_instance=inst,
                num_samples=1024,
                batch_size=args.v2_batch_size,
                epochs=args.v2_epochs,
                lr=args.v2_lr,
                hidden_dims=(128, 64),
                seed=args.seed + idx,
                use_summary_features=True,
                soft_targets=True,
                use_layernorm=True,
                trials_per_op=args.v2_trials_per_op,
            )
            save_policy_checkpoint(vm, vrp, v2_ckpt)
            v2_rep = vrp.__dict__
        v2_bc_t = float(v2_rep.get("data_gen_sec", 0.0)) + float(v2_rep.get("train_sec", 0.0))

        print(
            f"  BC-Orig: loss={orig_rep.get('final_loss', 0):.3f} acc={orig_rep.get('train_acc', 0):.3f} "
            f"gen={orig_rep.get('data_gen_sec', 0):.2f}s trn={orig_rep.get('train_sec', 0):.2f}s ({orig_bc_t/budget_sec*100:.1f}%)",
            flush=True,
        )
        print(
            f"  BC-V2  : loss={v2_rep.get('final_loss', 0):.3f} top1={v2_rep.get('train_acc', 0):.3f} "
            f"top2={v2_rep.get('top2_acc', 0):.3f} gen={v2_rep.get('data_gen_sec', 0):.2f}s "
            f"trn={v2_rep.get('train_sec', 0):.2f}s ({v2_bc_t/budget_sec*100:.1f}%)",
            flush=True,
        )

        base_cfg = dict(
            population_size=120,
            crossover_prob=0.8,
            fusion_interval=50,
            search_interval=15,
            search_trials=40,
            expert_samples=1024,
            bc_epochs=20,
            bc_batch_size=32,
            bc_lr=1e-4,
        )
        v2_cfg = dict(
            **base_cfg,
            use_enhanced_state=True,
            use_ranked_switching=True,
            switch_patience=args.patience,
            prob_temperature=0.5,
        )

        tasks: List[Dict[str, Any]] = []
        for r in range(args.runs):
            run_seed = args.seed + idx * 100 + r
            tasks.append({"inst_path": str(inst_path), "algo": "MPEA-VNS", "budget_sec": budget_sec, "run_seed": run_seed, "run_idx": r, "cfg": base_cfg})
            tasks.append({"inst_path": str(inst_path), "algo": "ILMPEA-Orig", "budget_sec": budget_sec, "run_seed": run_seed, "run_idx": r, "cfg": base_cfg, "ckpt_path": str(orig_ckpt), "bc_overhead": orig_bc_t})
            tasks.append({"inst_path": str(inst_path), "algo": "ILMPEA-V2", "budget_sec": budget_sec, "run_seed": run_seed, "run_idx": r, "cfg": v2_cfg, "ckpt_path": str(v2_ckpt), "bc_overhead": v2_bc_t})

        results_by_algo: Dict[str, List[Dict[str, Any]]] = {a: [] for a in ALGOS}
        with ProcessPoolExecutor(max_workers=min(n_workers, len(tasks)), initializer=_worker_init) as pool:
            futs = [pool.submit(_run_one, t) for t in tasks]
            for f in as_completed(futs):
                out = f.result()
                results_by_algo[out["algo"]].append(out)

        # 合并所有运行前沿构建严格统一的参考前沿与归一化边界
        all_fronts = [
            [(float(p[0]), float(p[1])) for p in res["pareto_objectives"]]
            for a in ALGOS
            for res in results_by_algo[a]
        ]
        ref_front, mins, maxs = build_reference_front_and_bounds(all_fronts)

        metrics: Dict[str, Dict[str, float]] = {}
        op_usage_v2: Dict[str, int] = {}
        for a in ALGOS:
            gds, igds, hvs, gens = [], [], [], []
            for res in results_by_algo[a]:
                pts = [(float(p[0]), float(p[1])) for p in res["pareto_objectives"]]
                gds.append(compute_gd(pts, ref_front, mins, maxs))
                igds.append(compute_igd(pts, ref_front, mins, maxs))
                hvs.append(compute_hv(pts, mins, maxs))
                gens.append(res["generations"])
                if a == "ILMPEA-V2":
                    for k, v in res["operator_usage"].items():
                        op_usage_v2[k] = op_usage_v2.get(k, 0) + int(v)
            gd_table[a].extend(gds)
            igd_table[a].extend(igds)
            hv_table[a].extend(hvs)
            metrics[a] = {
                "GD": round(sum(gds) / len(gds), 6),
                "IGD": round(sum(igds) / len(igds), 6),
                "HV": round(sum(hvs) / len(hvs), 4),
                "mean_gens": round(sum(gens) / len(gens), 1),
            }

        print(
            f"  HV  : VNS={metrics['MPEA-VNS']['HV']:.4f} | Orig={metrics['ILMPEA-Orig']['HV']:.4f} | "
            f"V2={metrics['ILMPEA-V2']['HV']:.4f} (vs VNS {metrics['ILMPEA-V2']['HV'] - metrics['MPEA-VNS']['HV']:+.4f}, "
            f"vs Orig {metrics['ILMPEA-V2']['HV'] - metrics['ILMPEA-Orig']['HV']:+.4f})",
            flush=True,
        )
        per_inst.append(
            {
                "instance": inst.name,
                "total_ops": inst.total_ops,
                "budget_sec": budget_sec,
                "bc_orig": {
                    "loss": orig_rep.get("final_loss"),
                    "acc": orig_rep.get("train_acc"),
                    "gen_sec": orig_rep.get("data_gen_sec"),
                    "train_sec": orig_rep.get("train_sec"),
                    "pct_budget": round(orig_bc_t / budget_sec * 100.0, 1),
                },
                "bc_v2": {
                    "loss": v2_rep.get("final_loss"),
                    "top1_acc": v2_rep.get("train_acc"),
                    "top2_acc": v2_rep.get("top2_acc"),
                    "gen_sec": v2_rep.get("data_gen_sec"),
                    "train_sec": v2_rep.get("train_sec"),
                    "pct_budget": round(v2_bc_t / budget_sec * 100.0, 1),
                },
                "metrics": metrics,
                "v2_operator_usage": op_usage_v2,
            }
        )

    mean_metrics = {
        a: {
            "GD": round(sum(gd_table[a]) / len(gd_table[a]), 6),
            "IGD": round(sum(igd_table[a]) / len(igd_table[a]), 6),
            "HV": round(sum(hv_table[a]) / len(hv_table[a]), 4),
        }
        for a in ALGOS
    }
    stats = {
        "HV": run_anova_and_paired_ttest(hv_table, primary_algo="ILMPEA-V2"),
        "IGD": run_anova_and_paired_ttest(igd_table, primary_algo="ILMPEA-V2"),
        "GD": run_anova_and_paired_ttest(gd_table, primary_algo="ILMPEA-V2"),
    }

    wins_vns = sum(1 for p in per_inst if p["metrics"]["ILMPEA-V2"]["HV"] > p["metrics"]["MPEA-VNS"]["HV"])
    wins_orig = sum(1 for p in per_inst if p["metrics"]["ILMPEA-V2"]["HV"] > p["metrics"]["ILMPEA-Orig"]["HV"])

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "instances": args.instances,
        "runs": args.runs,
        "time_scale": args.time_scale,
        "patience": args.patience,
        "total_wall_sec": round(time.perf_counter() - t_all0, 2),
        "wins_vs_vns": f"{wins_vns}/{len(per_inst)}",
        "wins_vs_orig": f"{wins_orig}/{len(per_inst)}",
        "mean_metrics": mean_metrics,
        "statistical_tests": stats,
        "per_instance": per_inst,
    }
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== A/B 汇总结果 ===", flush=True)
    print(json.dumps(mean_metrics, ensure_ascii=False, indent=2), flush=True)
    print(f"V2 vs VNS 胜场: {wins_vns}/{len(per_inst)} | V2 vs Orig 胜场: {wins_orig}/{len(per_inst)}", flush=True)
    print("HV paired t-test:", stats["HV"]["paired_ttest_p"], flush=True)
    print("IGD paired t-test:", stats["IGD"]["paired_ttest_p"], flush=True)
    print(f"报告已保存: {report_path} (总耗时 {payload['total_wall_sec']}s)", flush=True)


if __name__ == "__main__":
    main()
