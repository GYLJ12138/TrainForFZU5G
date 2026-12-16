"""
单元测试 3：验证 MILP 模型与 ε-约束法在 Fig. 1 算例上能求出有效且最优的 Pareto 前沿，
并确认其支配或匹配论文 Fig. 1 的 (Cmax=40, TEC=225) 解。
"""
from __future__ import annotations

from src.exact.milp_epsilon import solve_epsilon_pareto, solve_milp_single
from src.models.instance import build_fig1_instance


def test_milp_fig1_optimal_pareto():
    inst = build_fig1_instance()
    # 当 cmax_upper=40 时，存在 (40, 225) 可行解，因此最优 TEC 必 <= 225
    pt40 = solve_milp_single(inst, objective="tec", cmax_upper=40.0, time_limit_sec=20)
    assert pt40 is not None
    assert pt40.status == "Optimal"
    assert pt40.cmax <= 40.0 + 1e-4
    assert pt40.tec <= 225.0 + 1e-4

    # 扫出整条 Pareto 前沿：满足 Cmax 递增、TEC 严格递减
    front = solve_epsilon_pareto(inst, time_limit_per_solve=20, max_points=8)
    assert len(front) >= 1
    for i in range(1, len(front)):
        assert front[i].cmax > front[i - 1].cmax
        assert front[i].tec < front[i - 1].tec


def test_authentic_benchmarks_and_rated_textile_suite():
    from src.models.instance import generate_all_benchmark_instances, generate_textile_suite

    benches = {inst.name: inst for inst in generate_all_benchmark_instances(base_seed=2026)}
    assert len(benches) == 20
    # 校验 Fattahi MFJS01 / MFJS10 与 Brandimarte MK01 / MK06 / MK10 原版规模
    assert (benches["EM01"].num_jobs, benches["EM01"].num_machines, benches["EM01"].total_ops) == (5, 6, 15)
    assert (benches["EM10"].num_jobs, benches["EM10"].num_machines, benches["EM10"].total_ops) == (12, 8, 48)
    assert (benches["EK01"].num_jobs, benches["EK01"].num_machines, benches["EK01"].total_ops) == (10, 6, 55)
    assert (benches["EK06"].num_jobs, benches["EK06"].num_machines, benches["EK06"].total_ops) == (10, 10, 150)
    assert (benches["EK10"].num_jobs, benches["EK10"].num_machines, benches["EK10"].total_ops) == (20, 15, 240)

    # 校验 FAST 6-Machine 官方非对称有向路网 (LU->M1 = 4, M1->LU = 10)
    assert benches["EM01"].transit_time(0, 1) == 4.0
    assert benches["EM01"].transit_time(1, 0) == 10.0

    # 校验 Meng et al. (2023) 机器功率区间规范
    for inst in benches.values():
        for m in inst.machines:
            assert m.idle_power in (1.0, 2.0, 3.0)
        for op in inst.all_ops:
            for _, pt, pwr in op.options:
                assert pt > 0
                assert 4.0 <= pwr <= 8.0

    tx_list = generate_textile_suite(base_seed=8800)
    assert len(tx_list) == 5
    for tx in tx_list:
        assert tx.use_changeover is True
        assert all(m.changeover_time > 0 for m in tx.machines)

