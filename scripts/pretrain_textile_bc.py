"""
为真实纺织车间 MES 固定布局场景（TX01–TX05）一次性离线预训 ILMPEA V2-R1 策略网络，
并在 TX01 / TX02 / TX03 上运行「工厂固定布局复用 vs 学术严格扣 bc_t vs MPEA-VNS」对照实验。

注意：
- 严格只在独立扰动训练算例上采集专家样本，绝不接触测试算例；
- 不修改 configs/default_config.json 中 count_bc_time_in_budget=true 的学术公平基准口径；
- 对照报告输出至 data/outputs/factory_reuse_ablation.json。
"""
from __future__ import annotations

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
from src.evaluation.metrics import build_reference_front_and_bounds, compute_hv, compute_igd
from src.imitation.behavior_cloning import load_policy_checkpoint, save_policy_checkpoint, train_policy_network
from src.models.instance import ProblemInstance

TX_ALL = [
    "TX01_小批量快反",
    "TX02_多款式混产",
    "TX03_染整高能耗",
    "TX04_旺季急单压期",
    "TX05_全工序大规模",
]
TX_COMPARE = ["TX01_小批量快反", "TX02_多款式混产", "TX03_染整高能耗"]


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


def _run_task(task: Dict[str, Any]) -> Dict[str, Any]:
    inst = ProblemInstance.load_json(Path(task["inst_path"]))
    cfg = ILMPEAConfig(**task["cfg"])
    algo = task["algo"]
    budget = float(task["budget_sec"])
    seed = int(task["seed"])

    if algo == "MPEA-VNS":
        res = run_mpea_vns(inst, time_budget_sec=budget, config=cfg, seed=seed)
    else:
        model, _ = load_policy_checkpoint(Path(task["ckpt_path"]))
        res = run_ilmpea(
            inst,
            time_budget_sec=budget,
            config=cfg,
            seed=seed,
            policy_model=model,
            search_mode="il",
            algo_label=algo,
            bc_time_overhead_sec=float(task["bc_overhead"]),
        )
    return {
        "algo": algo,
        "generations": res.generations,
        "objs": [[float(p[0]), float(p[1])] for p in res.pareto_objectives],
    }


def main() -> None:
    try:
        import torch

        torch.set_num_threads(1)
        _ = torch.matmul(torch.zeros(4, 4), torch.zeros(4, 4))
    except Exception:
        pass

    cfg_raw = json.loads((ROOT / "configs" / "default_config.json").read_text(encoding="utf-8"))
    il_raw = cfg_raw["imitation_learning"]
    ilm_raw = cfg_raw["ilmpea"]
    inst_dir = ROOT / "data" / "instances"
    ckpt_dir = ROOT / "data" / "outputs" / "bc_models"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    print("=== Step 1: 预训 TX01–TX05 V2-R1 策略网络权重 ===", flush=True)
    pretrained_info: Dict[str, Dict[str, Any]] = {}
    for idx, name in enumerate(TX_ALL):
        inst_path = inst_dir / f"{name}.json"
        if not inst_path.exists():
            print(f"  [SKIP] 缺少算例 {inst_path.name}", flush=True)
            continue
        inst = ProblemInstance.load_json(inst_path)
        ckpt_path = ckpt_dir / f"{inst.name}_bc_mlp.pt"
        model, rep = train_policy_network(
            ref_instance=inst,
            num_samples=int(il_raw["expert_samples"]),
            batch_size=int(il_raw["batch_size"]),
            epochs=int(il_raw["epochs"]),
            lr=float(il_raw["learning_rate"]),
            hidden_dims=tuple(int(x) for x in il_raw["hidden_dims"]),
            seed=42 + idx,
            use_summary_features=bool(il_raw["use_summary_features"]),
            soft_targets=bool(il_raw["soft_targets"]),
            use_layernorm=bool(il_raw["use_layernorm"]),
            trials_per_op=int(il_raw["trials_per_op"]),
        )
        save_policy_checkpoint(model, rep, ckpt_path)
        bc_t = round(rep.data_gen_sec + rep.train_sec, 3)
        pretrained_info[name] = {
            "ckpt": str(ckpt_path.relative_to(ROOT)).replace("\\", "/"),
            "input_dim": rep.input_dim,
            "loss": rep.final_loss,
            "top1_acc": rep.train_acc,
            "top2_acc": rep.top2_acc,
            "data_gen_sec": rep.data_gen_sec,
            "train_sec": rep.train_sec,
            "bc_t_sec": bc_t,
        }
        print(
            f"  [OK] {name:<16} dim={rep.input_dim:3d} loss={rep.final_loss:.3f} "
            f"top1={rep.train_acc:.3f} top2={rep.top2_acc:.3f} bc_t={bc_t:.2f}s",
            flush=True,
        )

    print("\n=== Step 2: 工厂固定布局复用 vs 实时扣 bc_t vs MPEA-VNS 对照（MES 短预算 8s × 5 次）===", flush=True)
    # 采用贴近真实车间 MES 交互排产的 8s 短预算，直观呈现工厂预训复用的实战增益
    n_runs = 5
    budget_sec = 8.0
    run_cfg = dict(
        population_size=100,
        crossover_prob=float(ilm_raw["crossover_prob"]),
        fusion_interval=40,
        search_interval=15,
        search_trials=40,
        use_enhanced_state=bool(ilm_raw["use_enhanced_state"]),
        use_ranked_switching=bool(ilm_raw["use_ranked_switching"]),
        switch_patience=int(ilm_raw["switch_patience"]),
        prob_temperature=float(ilm_raw["prob_temperature"]),
    )
    algos = ["MPEA-VNS", "ILMPEA(扣bc_t)", "ILMPEA(预训复用)"]
    n_workers = max(1, (os.cpu_count() or 2) - 1)
    ablation_rows: List[Dict[str, Any]] = []

    for idx, name in enumerate(TX_COMPARE):
        if name not in pretrained_info:
            continue
        inst_path = inst_dir / f"{name}.json"
        ckpt_path = ckpt_dir / f"{name}_bc_mlp.pt"
        bc_t = float(pretrained_info[name]["bc_t_sec"])
        tasks: List[Dict[str, Any]] = []
        for r in range(n_runs):
            seed = 1000 + idx * 100 + r
            tasks.append({"inst_path": str(inst_path), "algo": "MPEA-VNS", "budget_sec": budget_sec, "seed": seed, "cfg": run_cfg})
            tasks.append({"inst_path": str(inst_path), "algo": "ILMPEA(扣bc_t)", "budget_sec": budget_sec, "seed": seed, "cfg": run_cfg, "ckpt_path": str(ckpt_path), "bc_overhead": bc_t})
            tasks.append({"inst_path": str(inst_path), "algo": "ILMPEA(预训复用)", "budget_sec": budget_sec, "seed": seed, "cfg": run_cfg, "ckpt_path": str(ckpt_path), "bc_overhead": 0.0})

        grouped: Dict[str, List[Dict[str, Any]]] = {a: [] for a in algos}
        with ProcessPoolExecutor(max_workers=min(n_workers, len(tasks)), initializer=_worker_init) as pool:
            for fut in as_completed([pool.submit(_run_task, t) for t in tasks]):
                out = fut.result()
                grouped[out["algo"]].append(out)

        all_fronts = [[(p[0], p[1]) for p in item["objs"]] for a in algos for item in grouped[a]]
        ref_f, mins, maxs = build_reference_front_and_bounds(all_fronts)
        metrics: Dict[str, Dict[str, float]] = {}
        for a in algos:
            hvs = [compute_hv([(p[0], p[1]) for p in x["objs"]], mins, maxs) for x in grouped[a]]
            igds = [compute_igd([(p[0], p[1]) for p in x["objs"]], ref_f, mins, maxs) for x in grouped[a]]
            gens = [x["generations"] for x in grouped[a]]
            metrics[a] = {
                "HV": round(sum(hvs) / len(hvs), 4),
                "IGD": round(sum(igds) / len(igds), 4),
                "mean_gens": round(sum(gens) / len(gens), 1),
            }
        print(
            f"  {name:<16} (bc_t={bc_t:.2f}s / {budget_sec:.0f}s={bc_t/budget_sec*100:.0f}%) | "
            f"VNS={metrics['MPEA-VNS']['HV']:.4f} | "
            f"扣bc_t={metrics['ILMPEA(扣bc_t)']['HV']:.4f} ({metrics['ILMPEA(扣bc_t)']['mean_gens']:.0f}代) | "
            f"复用={metrics['ILMPEA(预训复用)']['HV']:.4f} ({metrics['ILMPEA(预训复用)']['mean_gens']:.0f}代)",
            flush=True,
        )
        ablation_rows.append({"instance": name, "budget_sec": budget_sec, "bc_t_sec": bc_t, "metrics": metrics})

    out_path = ROOT / "data" / "outputs" / "factory_reuse_ablation.json"
    out_path.write_text(
        json.dumps(
            {
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "budget_sec": budget_sec,
                "runs_per_instance": n_runs,
                "pretrained_models": pretrained_info,
                "ablation": ablation_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n=== 已保存工厂复用对照报告: {out_path} ===", flush=True)


if __name__ == "__main__":
    main()
