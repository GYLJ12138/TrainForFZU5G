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
