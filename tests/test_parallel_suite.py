"""
验证全套 6 算法（NSGA-II, MOEA/D, MPEA, MPEA-S, MPEA-VNS, ILMPEA）
及多核并行执行入口 _execute_single_run 的合法性与稳定性。
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from scripts.run_benchmark import SUITES, _execute_single_run, _worker_init
from src.algorithms.ilmpea import ILMPEAConfig
from src.imitation.behavior_cloning import save_policy_checkpoint, train_policy_network
from src.models.instance import ProblemInstance


def test_all_six_paper_algorithms_parallel_smoke(tmp_path: Path) -> None:
    inst_path = Path(__file__).resolve().parent.parent / "data" / "instances" / "EM01.json"
    inst = ProblemInstance.load_json(inst_path)

    # 在临时目录训练一个轻量 BC 权重用于验证并行加载与推理
    model, rep = train_policy_network(
        ref_instance=inst,
        num_samples=64,
        batch_size=16,
        epochs=2,
        lr=1e-4,
        dropout=0.0,
        seed=42,
    )
    ckpt = tmp_path / "EM01_test_bc.pt"
    save_policy_checkpoint(model, rep, ckpt)

    cfg = ILMPEAConfig(
        population_size=16,
        crossover_prob=0.8,
        fusion_interval=5,
        search_interval=3,
        search_trials=6,
    )

    tasks = [
        {
            "inst_path": str(inst_path),
            "algo": algo,
            "run_idx": 0,
            "run_seed": 42,
            "budget_sec": 0.4,
            "ilm_cfg": cfg.__dict__,
            "ckpt_path": str(ckpt),
            "bc_time_overhead_sec": 0.05 if algo == "ILMPEA" else 0.0,
        }
        for algo in SUITES["paper_full"]
    ]

    with ProcessPoolExecutor(max_workers=3, initializer=_worker_init) as pool:
        results = list(pool.map(_execute_single_run, tasks))

    assert len(results) == 6
    returned_algos = {r["algo"] for r in results}
    assert returned_algos == set(SUITES["paper_full"])
    for r in results:
        assert len(r["pareto_objectives"]) >= 1
        assert len(r["interval_fronts"]) == 5
        assert r["generations"] >= 1
        if r["algo"] == "ILMPEA":
            assert len(r["pareto_chromosomes"]) >= 1
            assert r["il_train_sec"] >= 0.05
