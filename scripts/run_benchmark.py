"""
入口 4：多核并行批量对比与消融实验、断点续跑、统计检验、300 DPI 汇报成图与双视图看板数据导出。

严格对齐 IEEE TEVC 2026 论文标准：
- --preset quick     ：快速端到端验证模式（7 代表算例 × 3 次运行）
- --preset full      ：论文全量标准模式（20 个 EM/EK + 3 个 TX 算例 × 10 次独立运行 × 2*No 秒 × Np=200）
- --suite core       ：4 核心算法（NSGA-II, MPEA, MPEA-S, ILMPEA）
- --suite paper_full ：6 算法全套对比与消融（NSGA-II, MOEA/D, MPEA, MPEA-S, MPEA-VNS, ILMPEA）
- --workers N        ：多进程并行核数（默认 auto 自动吃满云服务器多核；子进程强制单线程防抢核）
- --resume           ：算例级断点续跑（默认开启，每完 1 个算例落盘 checkpoints/，断线零浪费）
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
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.algorithms.baselines import run_moead, run_mpea, run_mpea_random, run_mpea_vns, run_nsga2
from src.algorithms.ilmpea import ILMPEAConfig, Individual, run_ilmpea
from src.core.decoder import decode_three_level
from src.core.nondominated import extract_pareto_front
from src.evaluation.metrics import (
    build_reference_front_and_bounds,
    compute_gd,
    compute_hv,
    compute_igd,
    compute_rpi_table,
    run_anova_and_paired_ttest,
)
from src.imitation.behavior_cloning import load_policy_checkpoint, save_policy_checkpoint, train_policy_network
from src.models.instance import ProblemInstance
from src.visualization.plots import (
    plot_anova_boxplots,
    plot_hv_convergence,
    plot_overall_gantt,
    plot_pareto_comparison,
    plot_single_machine_gantt,
    plot_single_order_gantt,
)

SUITES: Dict[str, List[str]] = {
    "core": ["NSGA-II", "MPEA", "MPEA-S", "ILMPEA"],
    "paper_full": ["NSGA-II", "MOEA/D", "MPEA", "MPEA-S", "MPEA-VNS", "ILMPEA"],
}


def _load_config() -> Dict[str, Any]:
    return json.loads((ROOT / "configs" / "default_config.json").read_text(encoding="utf-8"))


def _worker_init() -> None:
    """强制每个并行子进程锁定单线程，保证云端 16/32 核满载时 2*No 秒停机计时严格公平。"""
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["NUMEXPR_NUM_THREADS"] = "1"
    try:
        import torch

        torch.set_num_threads(1)
    except Exception:
        pass


def _execute_single_run(task: Dict[str, Any]) -> Dict[str, Any]:
    """独立可序列化子进程任务：执行单次 (算例, 算法, seed) 运行并返回紧凑 JSON 兼容字典。"""
    inst = ProblemInstance.load_json(Path(task["inst_path"]))
    algo = task["algo"]
    budget_sec = float(task["budget_sec"])
    run_seed = int(task["run_seed"])
    cfg_d = task["ilm_cfg"]
    ilm_cfg = ILMPEAConfig(**cfg_d)

    if algo == "NSGA-II":
        res = run_nsga2(
            inst,
            time_budget_sec=budget_sec,
            population_size=ilm_cfg.population_size,
            crossover_prob=ilm_cfg.crossover_prob,
            seed=run_seed,
        )
    elif algo == "MOEA/D":
        res = run_moead(
            inst,
            time_budget_sec=budget_sec,
            population_size=ilm_cfg.population_size,
            crossover_prob=ilm_cfg.crossover_prob,
            seed=run_seed,
        )
    elif algo == "MPEA":
        res = run_mpea(inst, time_budget_sec=budget_sec, config=ilm_cfg, seed=run_seed)
    elif algo == "MPEA-S":
        res = run_mpea_random(inst, time_budget_sec=budget_sec, config=ilm_cfg, seed=run_seed)
    elif algo == "MPEA-VNS":
        res = run_mpea_vns(inst, time_budget_sec=budget_sec, config=ilm_cfg, seed=run_seed)
    elif algo == "ILMPEA":
        bc_model, _ = load_policy_checkpoint(Path(task["ckpt_path"]))
        res = run_ilmpea(
            inst,
            time_budget_sec=budget_sec,
            config=ilm_cfg,
            seed=run_seed,
            policy_model=bc_model,
            search_mode="il",
            bc_time_overhead_sec=float(task.get("bc_time_overhead_sec", 0.0)),
        )
    else:
        raise ValueError(f"Unknown algorithm: {algo}")

    out: Dict[str, Any] = {
        "algo": algo,
        "run_idx": int(task["run_idx"]),
        "seed": run_seed,
        "runtime_sec": res.runtime_sec,
        "generations": res.generations,
        "il_train_sec": res.il_train_sec,
        "pareto_objectives": [[float(p[0]), float(p[1])] for p in res.pareto_objectives],
        "interval_fronts": [[[float(p[0]), float(p[1])] for p in f] for f in res.interval_fronts],
    }
    if algo == "ILMPEA":
        out["pareto_chromosomes"] = [
            {
                "os_vec": ind.os_vec,
                "ms_vec": ind.ms_vec,
                "vs_vec": ind.vs_vec,
                "cmax": float(ind.cmax),
                "tec": float(ind.tec),
            }
            for ind in res.pareto_individuals
        ]
    return out


def _pick_representative_chromosomes(chroms: List[Dict[str, Any]], max_k: int = 5) -> List[Dict[str, Any]]:
    if not chroms:
        return []
    front = extract_pareto_front(chroms, get_obj=lambda c: (c["cmax"], c["tec"]))
    if len(front) <= max_k:
        return front
    idxs = sorted({0, len(front) // 4, len(front) // 2, (3 * len(front)) // 4, len(front) - 1})
    return [front[i] for i in idxs]


def main() -> None:
    parser = argparse.ArgumentParser(description="多核并行运行 ILMPEA 对比实验、统计检验、出图并生成看板数据")
    parser.add_argument("--preset", choices=["quick", "full"], default="quick", help="quick=快速验证 / full=论文全量20+3算例×10次×2*No秒")
    parser.add_argument("--suite", choices=list(SUITES.keys()), default="paper_full", help="core=4算法 / paper_full=6算法(含MOEA/D与MPEA-VNS)")
    parser.add_argument("--instances", nargs="+", default=None, help="可选：只运行指定算例列表，如 EM01 EK01 TX01_小批量快反")
    parser.add_argument("--runs", type=int, default=None, help="覆盖每算例独立运行次数")
    parser.add_argument("--time-scale", type=float, default=None, help="覆盖停机时间倍率（论文标准 2.0，quick 默认 0.08）")
    parser.add_argument("--workers", type=int, default=0, help="并行 CPU 进程数（0=自动检测核数-1；1=单进程串行）")
    parser.add_argument("--seed", type=int, default=42, help="基础随机种子")
    parser.add_argument("--retrain-bc", action="store_true", help="忽略已有 .pt 缓存，重新离线训练行为克隆策略网络")
    parser.add_argument("--no-resume", action="store_true", help="忽略 checkpoints 断点，全部重头跑")
    args = parser.parse_args()

    cfg_raw = _load_config()
    algo_order = SUITES[args.suite]
    inst_dir = ROOT / "data" / "instances"
    out_dir = ROOT / "data" / "outputs"
    fig_dir = out_dir / "figures"
    ckpt_dir = out_dir / "bc_models"
    milp_dir = out_dir / "milp"
    resume_dir = out_dir / "checkpoints"
    for d in (out_dir, fig_dir, ckpt_dir, resume_dir):
        d.mkdir(parents=True, exist_ok=True)

    if args.instances:
        inst_names = list(args.instances)
    elif args.preset == "full":
        inst_names = (
            [f"EM{i:02d}" for i in range(1, 11)]
            + [f"EK{i:02d}" for i in range(1, 11)]
            + ["TX01_小批量快反", "TX02_多款式混产", "TX03_染整高能耗"]
        )
    else:
        inst_names = ["EM01", "EM03", "EM06", "EK01", "EK03", "TX01_小批量快反", "TX02_多款式混产"]

    if args.preset == "full":
        n_runs = args.runs or int(cfg_raw["benchmark"]["runs_per_instance"])
        time_mult = args.time_scale if args.time_scale is not None else float(cfg_raw["benchmark"]["stop_time_multiplier_per_op"])
        pop_size = int(cfg_raw["ilmpea"]["population_size"])
        expert_samples = int(cfg_raw["imitation_learning"]["expert_samples"])
        fusion_int = int(cfg_raw["ilmpea"]["fusion_interval"])
        search_int = int(cfg_raw["ilmpea"]["search_interval"])
        search_trials = int(cfg_raw["ilmpea"]["search_trials"])
        min_budget = 2.0
    else:
        n_runs = args.runs or 3
        time_mult = args.time_scale if args.time_scale is not None else 0.08
        pop_size = 60
        expert_samples = 640
        fusion_int = 15
        search_int = 5
        search_trials = 20
        min_budget = 2.0

    count_bc_budget = bool(cfg_raw["benchmark"].get("count_bc_time_in_budget", True))
    il_cfg = cfg_raw["imitation_learning"]
    bc_dropout = float(il_cfg.get("dropout", 0.0))
    bc_hidden_dims = tuple(int(x) for x in il_cfg.get("hidden_dims", [512, 256, 128, 64]))
    bc_use_summary = bool(il_cfg.get("use_summary_features", False))
    bc_soft_targets = bool(il_cfg.get("soft_targets", False))
    bc_use_layernorm = bool(il_cfg.get("use_layernorm", False))
    bc_trials_per_op = int(il_cfg.get("trials_per_op", 3))

    ilm_raw = cfg_raw["ilmpea"]
    ilm_cfg = ILMPEAConfig(
        population_size=pop_size,
        crossover_prob=float(ilm_raw["crossover_prob"]),
        fusion_interval=fusion_int,
        search_interval=search_int,
        search_trials=search_trials,
        expert_samples=expert_samples,
        bc_epochs=int(il_cfg["epochs"]),
        bc_batch_size=int(il_cfg["batch_size"]),
        bc_lr=float(il_cfg["learning_rate"]),
        use_enhanced_state=bool(ilm_raw.get("use_enhanced_state", False)),
        use_ranked_switching=bool(ilm_raw.get("use_ranked_switching", False)),
        switch_patience=int(ilm_raw.get("switch_patience", 3)),
        prob_temperature=float(ilm_raw.get("prob_temperature", 0.67)),
    )

    # 主进程锁定单线程并预热 PyTorch，消除首算例冷启动抖动
    try:
        import torch

        torch.set_num_threads(1)
        _ = torch.matmul(torch.zeros(4, 4), torch.zeros(4, 4))
    except Exception:
        pass

    cpu_total = os.cpu_count() or 2
    n_workers = max(1, cpu_total - 1) if args.workers <= 0 else args.workers

    elec_price = float(cfg_raw["textile_cost"]["electricity_price_rmb_per_kwh"])
    e_to_kwh = float(cfg_raw["textile_cost"]["energy_unit_to_kwh"])

    gd_table: Dict[str, List[float]] = {a: [] for a in algo_order}
    igd_table: Dict[str, List[float]] = {a: [] for a in algo_order}
    hv_table: Dict[str, List[float]] = {a: [] for a in algo_order}
    per_instance_records: List[Dict[str, Any]] = []
    dashboard_instances: Dict[str, Any] = {}

    t_all0 = time.perf_counter()
    print(
        f"=== 启动实验 preset={args.preset} | suite={args.suite}({len(algo_order)}算法) | "
        f"instances={len(inst_names)} | runs={n_runs} | time_mult={time_mult} | workers={n_workers}/{cpu_total}核 ===",
        flush=True,
    )

    canonical_order = (
        [f"EM{i:02d}" for i in range(1, 11)]
        + [f"EK{i:02d}" for i in range(1, 11)]
        + ["TX01_小批量快反", "TX02_多款式混产", "TX03_染整高能耗"]
    )
    bc_reports_all: List[Dict[str, Any]] = []

    for inst_idx, name in enumerate(inst_names):
        seed_idx = canonical_order.index(name) if name in canonical_order else inst_idx
        inst_path = inst_dir / f"{name}.json"
        if not inst_path.exists():
            print(f"[WARN] 跳过缺失算例: {inst_path}", flush=True)
            continue
        inst = ProblemInstance.load_json(inst_path)
        budget_sec = max(min_budget, round(time_mult * inst.total_ops, 2))
        cp_file = resume_dir / f"{args.preset}_{args.suite}_{inst.name}.json"

        # 若存在断点文件且未禁续跑，直接加载跳过重算
        if cp_file.exists() and not args.no_resume:
            cp_data = json.loads(cp_file.read_text(encoding="utf-8"))
            if (
                cp_data.get("runs") == n_runs
                and cp_data.get("algorithms") == algo_order
                and abs(float(cp_data.get("budget_sec", -1)) - budget_sec) < 1e-6
            ):
                print(
                    f"\n[{inst_idx+1}/{len(inst_names)}] {inst.name} [命中断点直接加载] "
                    + " | ".join(f"{a}={cp_data['metrics'][a]['HV']:.3f}" for a in algo_order),
                    flush=True,
                )
                inst_metrics = cp_data["metrics"]
                hv_curves = cp_data["hv_curves"]
                merged_fronts_for_plot = {
                    k: [(float(p[0]), float(p[1])) for p in v]
                    for k, v in cp_data["pareto_fronts_by_algo"].items()
                }
                rep_chroms = cp_data["ilmpea_rep_chromosomes"]
                bc_rep = cp_data.get("bc_report", {})
            else:
                cp_data = None
        else:
            cp_data = None

        if cp_data is None:
            t_inst0 = time.perf_counter()
            print(
                f"\n[{inst_idx+1}/{len(inst_names)}] {inst.name} "
                f"(No={inst.total_ops}, m={inst.num_machines}, budget={budget_sec}s × {n_runs} runs × {len(algo_order)} algos)",
                flush=True,
            )

            # 1) 独立离线行为克隆训练（严格在扰动练习卷上完成，校验维度与架构防脏缓存！）
            ckpt_path = ckpt_dir / f"{inst.name}_bc_mlp.pt"
            expected_dim = 3 * inst.total_ops + (10 if bc_use_summary else 0)
            bc_rep = None
            if ckpt_path.exists() and not args.retrain_bc:
                bc_loaded, rep_chk = load_policy_checkpoint(ckpt_path)
                if (
                    int(bc_loaded.input_dim) == expected_dim
                    and bool(bc_loaded.use_layernorm) == bc_use_layernorm
                    and bool(rep_chk.get("use_summary_features", False)) == bc_use_summary
                ):
                    bc_rep = rep_chk
                else:
                    print(
                        f"  [WARN] 旧权重 {ckpt_path.name} 与当前配置不匹配"
                        f"（dim={bc_loaded.input_dim}/{expected_dim}, ln={bc_loaded.use_layernorm}/{bc_use_layernorm}），自动重训",
                        flush=True,
                    )
            if bc_rep is None:
                bc_model, rep_obj = train_policy_network(
                    ref_instance=inst,
                    num_samples=ilm_cfg.expert_samples,
                    batch_size=ilm_cfg.bc_batch_size,
                    epochs=ilm_cfg.bc_epochs,
                    lr=ilm_cfg.bc_lr,
                    hidden_dims=bc_hidden_dims,
                    dropout=bc_dropout,
                    seed=args.seed + seed_idx,
                    use_summary_features=bc_use_summary,
                    soft_targets=bc_soft_targets,
                    use_layernorm=bc_use_layernorm,
                    trials_per_op=bc_trials_per_op,
                )
                save_policy_checkpoint(bc_model, rep_obj, ckpt_path)
                bc_rep = rep_obj.__dict__

            bc_t_total = float(bc_rep.get("data_gen_sec", 0.0)) + float(bc_rep.get("train_sec", 0.0))
            print(
                f"  BC: loss={bc_rep.get('final_loss', 0):.3f} top1={bc_rep.get('train_acc', 0):.3f} "
                f"top2={bc_rep.get('top2_acc', 0):.3f} gen={bc_rep.get('data_gen_sec', 0):.2f}s "
                f"trn={bc_rep.get('train_sec', 0):.2f}s ({bc_t_total / budget_sec * 100:.1f}%)",
                flush=True,
            )

            bc_overhead = bc_t_total if count_bc_budget else 0.0

            # 2) 构建全部 (algo, run_idx) 并行任务并提交给多进程池
            tasks: List[Dict[str, Any]] = []
            for r in range(n_runs):
                run_seed = args.seed + seed_idx * 100 + r
                for a in algo_order:
                    tasks.append(
                        {
                            "inst_path": str(inst_path),
                            "algo": a,
                            "run_idx": r,
                            "run_seed": run_seed,
                            "budget_sec": budget_sec,
                            "ilm_cfg": ilm_cfg.__dict__,
                            "ckpt_path": str(ckpt_path),
                            "bc_time_overhead_sec": bc_overhead if a == "ILMPEA" else 0.0,
                        }
                    )

            algo_runs: Dict[str, List[Dict[str, Any]]] = {a: [] for a in algo_order}
            if n_workers == 1:
                _worker_init()
                for t in tasks:
                    res_d = _execute_single_run(t)
                    algo_runs[res_d["algo"]].append(res_d)
            else:
                with ProcessPoolExecutor(
                    max_workers=min(n_workers, len(tasks)), initializer=_worker_init
                ) as pool:
                    futs = [pool.submit(_execute_single_run, t) for t in tasks]
                    for fut in as_completed(futs):
                        res_d = fut.result()
                        algo_runs[res_d["algo"]].append(res_d)

            # 按 run_idx 排序保证确定性
            for a in algo_order:
                algo_runs[a].sort(key=lambda x: x["run_idx"])

            # 3) 构建该算例的统一参考真前沿 PF* 与归一化上下界
            all_fronts_union: List[List[Tuple[float, float]]] = []
            for a in algo_order:
                for res_d in algo_runs[a]:
                    all_fronts_union.append([(p[0], p[1]) for p in res_d["pareto_objectives"]])
            ref_front, mins, maxs = build_reference_front_and_bounds(all_fronts_union)

            inst_metrics = {}
            merged_fronts_for_plot = {}
            hv_curves = {}

            for a in algo_order:
                runs_a = algo_runs[a]
                gds = [compute_gd([(p[0], p[1]) for p in r["pareto_objectives"]], ref_front, mins, maxs) for r in runs_a]
                igds = [compute_igd([(p[0], p[1]) for p in r["pareto_objectives"]], ref_front, mins, maxs) for r in runs_a]
                hvs = [compute_hv([(p[0], p[1]) for p in r["pareto_objectives"]], mins, maxs) for r in runs_a]

                inst_metrics[a] = {
                    "GD": round(sum(gds) / len(gds), 6),
                    "IGD": round(sum(igds) / len(igds), 6),
                    "HV": round(sum(hvs) / len(hvs), 4),
                    "HV_std": round(
                        (sum((v - sum(hvs) / len(hvs)) ** 2 for v in hvs) / max(1, len(hvs))) ** 0.5, 4
                    ),
                }

                pooled_a = [(p[0], p[1]) for r in runs_a for p in r["pareto_objectives"]]
                merged_fronts_for_plot[a] = extract_pareto_front(pooled_a, get_obj=lambda p: p)

                curve = []
                for t_idx in range(5):
                    step_hvs = [
                        compute_hv([(p[0], p[1]) for p in r["interval_fronts"][t_idx]], mins, maxs)
                        for r in runs_a
                    ]
                    curve.append(round(sum(step_hvs) / len(step_hvs), 4))
                hv_curves[a] = curve

            # 叠加经验证 Optimal 的 MILP 精确前沿
            milp_file = milp_dir / f"{inst.name}_milp_pareto.json"
            if milp_file.exists():
                m_data = json.loads(milp_file.read_text(encoding="utf-8"))
                opt_pts = [
                    (float(p["cmax"]), float(p["tec"]))
                    for p in m_data.get("pareto_solutions", [])
                    if p.get("status") == "Optimal"
                ]
                if opt_pts:
                    merged_fronts_for_plot["MILP(精确)"] = opt_pts

            ilm_all_chroms = [c for r in algo_runs["ILMPEA"] for c in r.get("pareto_chromosomes", [])]
            rep_chroms = _pick_representative_chromosomes(ilm_all_chroms, max_k=5)

            # 立刻写入该算例断点文件，防止云端断线白跑
            cp_payload = {
                "instance": inst.name,
                "preset": args.preset,
                "suite": args.suite,
                "algorithms": algo_order,
                "runs": n_runs,
                "budget_sec": budget_sec,
                "bc_report": bc_rep,
                "metrics": inst_metrics,
                "hv_curves": hv_curves,
                "pareto_fronts_by_algo": {
                    k: [[round(x, 2), round(y, 2)] for x, y in v] for k, v in merged_fronts_for_plot.items()
                },
                "ilmpea_rep_chromosomes": rep_chroms,
            }
            cp_file.write_text(json.dumps(cp_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            inst_wall = round(time.perf_counter() - t_inst0, 1)
            print(
                f"  HV ({inst_wall}s): "
                + " | ".join(f"{a}={inst_metrics[a]['HV']:.3f}" for a in algo_order)
                + f"  (BC acc={bc_rep.get('train_acc', 0)*100:.1f}%, bc_t={bc_overhead:.2f}s)",
                flush=True,
            )

        if bc_rep:
            bc_reports_all.append(bc_rep)

        # 刷新叠加最新 MILP 前沿（兼容并行分片先跑完、汇总阶段合入 MILP 结果的场景）
        milp_file = milp_dir / f"{inst.name}_milp_pareto.json"
        if milp_file.exists():
            m_data = json.loads(milp_file.read_text(encoding="utf-8"))
            opt_pts = [
                (float(p["cmax"]), float(p["tec"]))
                for p in m_data.get("pareto_solutions", [])
                if p.get("status") in ("Optimal", "TimeLimit_Feasible")
            ]
            if opt_pts:
                merged_fronts_for_plot["MILP(精确)"] = opt_pts

        # 汇总全局指标表
        for a in algo_order:
            gd_table[a].append(inst_metrics[a]["GD"])
            igd_table[a].append(inst_metrics[a]["IGD"])
            hv_table[a].append(inst_metrics[a]["HV"])

        # 生成该算例的 Pareto 对比图 & HV 收敛曲线图
        plot_pareto_comparison(inst.name, merged_fronts_for_plot, fig_dir / f"pareto_{inst.name}")
        plot_hv_convergence(inst.name, hv_curves, fig_dir / f"convergence_{inst.name}")

        # 对 ILMPEA 代表 Pareto 解完整解码导出看板与甘特图
        exported_solutions = []
        for s_idx, ch in enumerate(rep_chroms):
            sch = decode_three_level(inst, ch["os_vec"], ch["ms_vec"], ch["vs_vec"], record_events=True)
            exp = sch.to_export_dict(inst, elec_price=elec_price, energy_to_kwh=e_to_kwh)
            if s_idx == 0:
                exp["plan_label"] = "极速交期优先"
            elif s_idx == len(rep_chroms) - 1 and len(rep_chroms) > 1:
                exp["plan_label"] = "极限节能优先"
            else:
                exp["plan_label"] = f"均衡折衷方案 #{s_idx + 1}"
            exported_solutions.append(exp)

        if exported_solutions and inst.name in ("EM01", "EK01", "TX01_小批量快反", "TX02_多款式混产", "TX03_染整高能耗"):
            mid_sol = exported_solutions[len(exported_solutions) // 2]
            plot_overall_gantt(mid_sol, fig_dir / f"gantt_overall_{inst.name}")
            plot_single_machine_gantt(mid_sol, fig_dir / f"gantt_machine_{inst.name}")
            plot_single_order_gantt(mid_sol, fig_dir / f"gantt_order1_{inst.name}", job_id=1)

        per_instance_records.append(
            {
                "instance": inst.name,
                "suite": inst.source_suite,
                "num_jobs": inst.num_jobs,
                "num_machines": inst.num_machines,
                "total_ops": inst.total_ops,
                "budget_sec": budget_sec,
                "metrics": inst_metrics,
                "hv_curves": hv_curves,
            }
        )
        dashboard_instances[inst.name] = {
            "meta": inst.to_dict()["summary"]
            | {
                "name": inst.name,
                "suite": inst.source_suite,
                "description": inst.description,
                "use_changeover": inst.use_changeover,
            },
            "metrics": inst_metrics,
            "hv_curves": hv_curves,
            "pareto_fronts_by_algo": {
                k: [[round(x, 2), round(y, 2)] for x, y in v] for k, v in merged_fronts_for_plot.items()
            },
            "solutions": exported_solutions,
        }

    if len(bc_reports_all) >= 2:
        (ckpt_dir / "bc_training_summary.json").write_text(
            json.dumps(bc_reports_all, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # 全局 RPI 与 ANOVA + 配对 t 检验
    rpi_gd = compute_rpi_table(gd_table)
    rpi_igd = compute_rpi_table(igd_table)
    rpi_hv = compute_rpi_table(hv_table)
    stats_summary = {
        "GD": run_anova_and_paired_ttest(rpi_gd, primary_algo="ILMPEA"),
        "IGD": run_anova_and_paired_ttest(rpi_igd, primary_algo="ILMPEA"),
        "HV": run_anova_and_paired_ttest(rpi_hv, primary_algo="ILMPEA"),
    }

    plot_anova_boxplots(rpi_gd, rpi_igd, rpi_hv, stats_summary, fig_dir / "anova_rpi_comparison")

    mean_summary = {
        a: {
            "GD": round(sum(gd_table[a]) / max(1, len(gd_table[a])), 6),
            "IGD": round(sum(igd_table[a]) / max(1, len(igd_table[a])), 6),
            "HV": round(sum(hv_table[a]) / max(1, len(hv_table[a])), 4),
        }
        for a in algo_order
    }

    summary_payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "preset": args.preset,
        "suite": args.suite,
        "runs_per_instance": n_runs,
        "time_scale": time_mult,
        "workers": n_workers,
        "seed": args.seed,
        "algorithms": algo_order,
        "total_wall_sec": round(time.perf_counter() - t_all0, 2),
        "mean_metrics": mean_summary,
        "statistical_tests": stats_summary,
        "per_instance": per_instance_records,
    }

    (out_dir / "benchmark_summary.json").write_text(
        json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "dashboard_data.json").write_text(
        json.dumps(
            {
                "generated_at": summary_payload["generated_at"],
                "preset": args.preset,
                "suite": args.suite,
                "runs_per_instance": n_runs,
                "mean_metrics": mean_summary,
                "statistical_tests": stats_summary,
                "instance_names": list(dashboard_instances.keys()),
                "instances": dashboard_instances,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(f"\n================ 实验均值汇总（总耗时 {summary_payload['total_wall_sec']}s）================", flush=True)
    for a in algo_order:
        m = mean_summary[a]
        print(f"  {a:10s} | GD={m['GD']:.4e} | IGD={m['IGD']:.4e} | HV={m['HV']:.4f}", flush=True)
    print("\nANOVA p-values:", {k: round(v["anova_p"], 6) for k, v in stats_summary.items()}, flush=True)
    print("Paired t-test (HV):", stats_summary["HV"]["paired_ttest_p"], flush=True)
    print(f"全部图表已导出至: {fig_dir}", flush=True)
    print(f"看板同源数据已导出至: {out_dir / 'dashboard_data.json'}", flush=True)


if __name__ == "__main__":
    main()
