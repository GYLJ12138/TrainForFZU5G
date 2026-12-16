"""
精确数学规划模块（对应论文 Section III-E ~ III-G, Eq. 1-23）：
- 使用开源高速求解器 PuLP + HiGHS 实现 8 类决策变量与 18 组约束；
- 对 Eq. (4) 中的 0-1 双线性乘积项引入辅助变量 Z 与 3 条 McCormick 线性约束严格线性化；
- 修复原文 Eq. (10) 漏写的机器指示权重与 Eq. (2)(3) 虚拟 AGV0 求和边界；
- 实现增强型 ε-约束法（自动跳台阶 eps = prev_cmax - 1），扫描小算例精确最优 Pareto 前沿。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import pulp

from src.models.instance import ProblemInstance


@dataclass
class MILPSolutionPoint:
    epsilon: Optional[float]
    cmax: float
    tec: float
    pe: float
    ie: float
    te: float
    solve_time_sec: float
    status: str
    assignments: Dict[str, Any]


import os


def _get_solver(time_limit_sec: int) -> pulp.LpSolver:
    n_threads = max(1, os.cpu_count() or 1)
    try:
        solver = pulp.HiGHS(msg=False, timeLimit=time_limit_sec, threads=n_threads)
        if solver.available():
            return solver
    except Exception:
        pass
    return pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit_sec, threads=n_threads)


def solve_milp_single(
    instance: ProblemInstance,
    objective: str = "tec",  # "cmax" | "tec"
    cmax_upper: Optional[float] = None,
    time_limit_sec: int = 60,
    tiebreak_eps: float = 1e-5,
) -> Optional[MILPSolutionPoint]:
    """
    求解单次 MILP（单目标 min Cmax，或 ε-约束单目标 min TEC + tiebreak * Cmax s.t. Cmax <= cmax_upper）。
    """
    t0 = time.perf_counter()
    prob = pulp.LpProblem(f"EFJSP_AGV_{instance.name}_{objective}", pulp.LpMinimize)

    I = [o.job_id for o in instance.orders]
    M_set = [m.machine_id for m in instance.machines]
    V_real = [a.agv_id for a in instance.agvs]
    V0 = [0] + V_real

    # 紧凑大 M 估计（比瞎写 1e9 数值稳定性高得多！）
    max_pt_sum = sum(max(opt[1] for opt in op.options) for op in instance.all_ops)
    max_tr = max(max(row) for row in instance.transit_matrix)
    BIG_M = float(max_pt_sum + instance.total_ops * 2.0 * max_tr + 100.0)

    # ---------- 1. 决策变量（对应论文 Table V） ----------
    # X[i, j, k, v]: 0-1 变量
    X: Dict[Tuple[int, int, int, int], pulp.LpVariable] = {}
    # M_assign[i, j, k] = sum_{v in V0} X[i, j, k, v]（等价辅助表达式，大幅加速求解）
    M_assign: Dict[Tuple[int, int, int], pulp.LpAffineExpression] = {}

    for order in instance.orders:
        i = order.job_id
        # 虚拟第 0 道工序 O_{i,0} 固定在位置 0 (LU), Eq. (13)
        X[(i, 0, 0, 1)] = pulp.LpVariable(f"X_{i}_0_0_1", cat="Binary")
        prob += X[(i, 0, 0, 1)] == 1, f"Eq13_virtual_{i}"
        M_assign[(i, 0, 0)] = X[(i, 0, 0, 1)]

        for op in order.operations:
            j = op.op_index
            for mid, _, _ in op.options:
                # 第 1 道工序必须从 LU 出发，只能用真实 AGV；后续工序可用 V0（同机免搬运）
                v_list = V_real if j == 1 else V0
                for v in v_list:
                    X[(i, j, mid, v)] = pulp.LpVariable(f"X_{i}_{j}_{mid}_{v}", cat="Binary")
                M_assign[(i, j, mid)] = pulp.lpSum(X[(i, j, mid, v)] for v in v_list)

    # 连续时间变量：S, SA, LM, LA, Cmax (Eq. 6, 20, 21)
    S: Dict[Tuple[int, int], pulp.LpVariable] = {}
    SA: Dict[Tuple[int, int, int], pulp.LpVariable] = {}
    for order in instance.orders:
        i = order.job_id
        for op in order.operations:
            j = op.op_index
            S[(i, j)] = pulp.LpVariable(f"S_{i}_{j}", lowBound=0)
            v_list = V_real if j == 1 else V0
            for v in v_list:
                SA[(i, j, v)] = pulp.LpVariable(f"SA_{i}_{j}_{v}", lowBound=0)

    LM = {k: pulp.LpVariable(f"LM_{k}", lowBound=0) for k in M_set}
    LA = {v: pulp.LpVariable(f"LA_{v}", lowBound=0) for v in V_real}
    Cmax = pulp.LpVariable("Cmax", lowBound=0)

    # ---------- 2. 唯一分配约束 Eq. (12) ----------
    for op in instance.all_ops:
        i, j = op.job_id, op.op_index
        v_list = V_real if j == 1 else V0
        prob += (
            pulp.lpSum(X[(i, j, mid, v)] for mid, _, _ in op.options for v in v_list) == 1,
            f"Eq12_assign_{i}_{j}",
        )

    # ---------- 3. Eq. (5), (7), (8), (9), (11), (22) ----------
    for order in instance.orders:
        i = order.job_id
        n_i = len(order.operations)
        for op in order.operations:
            j = op.op_index
            v_list = V_real if j == 1 else V0

            # Eq. (5): 机器关机时刻
            for mid, pt, _ in op.options:
                prob += (
                    S[(i, j)] + pt <= LM[mid] + BIG_M * (1 - M_assign[(i, j, mid)]),
                    f"Eq5_LM_{i}_{j}_{mid}",
                )

            # Eq. (7) & Eq. (22): AGV 收工时刻 & 未选中 AGV 的 SA 归零
            for v in v_list:
                if v in V_real:
                    prob += SA[(i, j, v)] <= LA[v], f"Eq7_LA_{i}_{j}_{v}"
                prob += (
                    SA[(i, j, v)] <= BIG_M * pulp.lpSum(X[(i, j, mid, v)] for mid, _, _ in op.options),
                    f"Eq22_SA_zero_{i}_{j}_{v}",
                )

            # Eq. (9): 货到才能开工
            prob += S[(i, j)] >= pulp.lpSum(SA[(i, j, v)] for v in v_list), f"Eq9_start_{i}_{j}"

            # Eq. (11): 第 1 道工序从 LU(0) 出发
            if j == 1:
                for v in V_real:
                    prob += (
                        SA[(i, 1, v)]
                        >= pulp.lpSum(instance.transit_time(0, mid) * X[(i, 1, mid, v)] for mid, _, _ in op.options),
                        f"Eq11_first_tr_{i}_{v}",
                    )

        # Eq. (8): 最大完工时间 Cmax
        last_op = order.operations[-1]
        v_last = V_real if n_i == 1 else V0
        prob += (
            S[(i, n_i)]
            + pulp.lpSum(pt * X[(i, n_i, mid, v)] for mid, pt, _ in last_op.options for v in v_last)
            <= Cmax,
            f"Eq8_Cmax_{i}",
        )

    # ---------- 4. 相邻工序衔接 Eq. (10) 与同机免搬运 Eq. (18)-(19) ----------
    for order in instance.orders:
        i = order.job_id
        for j in range(1, len(order.operations)):
            op_cur = order.operations[j - 1]
            op_nxt = order.operations[j]
            v_nxt = V0

            # Eq. (10)（修复原文右端漏乘 M_assign 权重）
            for k_prime, _, _ in op_nxt.options:
                prob += (
                    pulp.lpSum(SA[(i, j + 1, v)] for v in v_nxt) + BIG_M * (1 - M_assign[(i, j + 1, k_prime)])
                    >= S[(i, j)]
                    + pulp.lpSum(
                        (pt + instance.transit_time(k, k_prime)) * M_assign[(i, j, k)]
                        for k, pt, _ in op_cur.options
                    ),
                    f"Eq10_prec_{i}_{j}_{k_prime}",
                )

            # Eq. (18): 同机相邻工序必须交给虚拟 AGV0
            cur_mids = {k for k, _, _ in op_cur.options}
            nxt_mids = {k for k, _, _ in op_nxt.options}
            for k in cur_mids & nxt_mids:
                prob += (
                    1 - BIG_M * (2 - M_assign[(i, j, k)] - M_assign[(i, j + 1, k)]) <= X[(i, j + 1, k, 0)],
                    f"Eq18_agv0_{i}_{j}_{k}",
                )

            # Eq. (19): 跨机器相邻工序必须派真实 AGV
            for k in cur_mids:
                for k_prime in nxt_mids:
                    if k == k_prime:
                        continue
                    prob += (
                        1 - BIG_M * (2 - M_assign[(i, j, k)] - M_assign[(i, j + 1, k_prime)])
                        <= pulp.lpSum(X[(i, j + 1, k_prime, v)] for v in V_real),
                        f"Eq19_real_agv_{i}_{j}_{k}_{k_prime}",
                    )

    # ---------- 5. 同机器防撞车双约束 Eq. (14)-(15) ----------
    all_ops = instance.all_ops
    YM: Dict[Tuple[int, int, int, int], pulp.LpVariable] = {}
    for a_idx in range(len(all_ops)):
        op_a = all_ops[a_idx]
        for b_idx in range(a_idx + 1, len(all_ops)):
            op_b = all_ops[b_idx]
            if op_a.job_id == op_b.job_id:
                continue  # 同工件先后已由 Eq. (10) 保障
            common_ms = set(op_a.machine_ids()) & set(op_b.machine_ids())
            if not common_ms:
                continue
            key = (op_a.job_id, op_a.op_index, op_b.job_id, op_b.op_index)
            YM[key] = pulp.LpVariable(f"YM_{key[0]}_{key[1]}_{key[2]}_{key[3]}", cat="Binary")
            for k in common_ms:
                pt_a = op_a.get_option_by_machine(k)[1]
                pt_b = op_b.get_option_by_machine(k)[1]
                # Eq. (14)
                prob += (
                    S[(op_a.job_id, op_a.op_index)] + pt_a * M_assign[(op_a.job_id, op_a.op_index, k)]
                    <= S[(op_b.job_id, op_b.op_index)]
                    + BIG_M * (3 - YM[key] - M_assign[(op_a.job_id, op_a.op_index, k)] - M_assign[(op_b.job_id, op_b.op_index, k)]),
                    f"Eq14_m_{key}_{k}",
                )
                # Eq. (15)
                prob += (
                    S[(op_b.job_id, op_b.op_index)] + pt_b * M_assign[(op_b.job_id, op_b.op_index, k)]
                    <= S[(op_a.job_id, op_a.op_index)]
                    + BIG_M * (2 + YM[key] - M_assign[(op_a.job_id, op_a.op_index, k)] - M_assign[(op_b.job_id, op_b.op_index, k)]),
                    f"Eq15_m_{key}_{k}",
                )

    # ---------- 6. 同 AGV 防撞车双约束 Eq. (16)-(17) ----------
    YA: Dict[Tuple[int, int, int, int], pulp.LpVariable] = {}
    for a_idx in range(len(all_ops)):
        op_a = all_ops[a_idx]
        for b_idx in range(a_idx + 1, len(all_ops)):
            op_b = all_ops[b_idx]
            ka = (op_a.job_id, op_a.op_index, op_b.job_id, op_b.op_index)
            kb = (op_b.job_id, op_b.op_index, op_a.job_id, op_a.op_index)
            YA[ka] = pulp.LpVariable(f"YA_{ka[0]}_{ka[1]}_{ka[2]}_{ka[3]}", cat="Binary")
            YA[kb] = pulp.LpVariable(f"YA_{kb[0]}_{kb[1]}_{kb[2]}_{kb[3]}", cat="Binary")
            # Eq. (17)
            prob += YA[ka] + YA[kb] == 1, f"Eq17_ya_{ka}"

            for first_op, second_op, y_var in [(op_a, op_b, YA[ka]), (op_b, op_a, YA[kb])]:
                i1, j1 = first_op.job_id, first_op.op_index
                i2, j2 = second_op.job_id, second_op.op_index
                prev2_mids = [0] if j2 == 1 else instance.get_op(i2, j2 - 1).machine_ids()
                for k in first_op.machine_ids():
                    for k_prime in second_op.machine_ids():
                        trip_expr = pulp.lpSum(
                            M_assign[(i2, j2 - 1, k2)]
                            * (instance.transit_time(k, k2) + instance.transit_time(k2, k_prime))
                            for k2 in prev2_mids
                        )
                        for v in V_real:
                            prob += (
                                SA[(i1, j1, v)] + trip_expr
                                <= SA[(i2, j2, v)] + BIG_M * (3 - y_var - X[(i1, j1, k, v)] - X[(i2, j2, k_prime, v)]),
                                f"Eq16_agv_{i1}_{j1}_{i2}_{j2}_{k}_{k_prime}_{v}",
                            )

    # ---------- 7. 能耗表达式 Eq. (1)-(4) 与 Eq. (4) 严格线性化 ----------
    # PE (Eq. 2, 包含 V0)
    PE_expr = pulp.lpSum(
        pwr * pt * X[(op.job_id, op.op_index, mid, v)]
        for op in all_ops
        for mid, pt, pwr in op.options
        for v in (V_real if op.op_index == 1 else V0)
    )

    # IE (Eq. 3, 包含 V0)
    IE_expr = pulp.lpSum(
        (
            LM[m.machine_id]
            - pulp.lpSum(
                pt * X[(op.job_id, op.op_index, m.machine_id, v)]
                for op in all_ops
                for mid, pt, _ in op.options
                if mid == m.machine_id
                for v in (V_real if op.op_index == 1 else V0)
            )
        )
        * m.idle_power
        for m in instance.machines
    )

    # TE (Eq. 4): 对 M_assign[i, j-1, k] * X[i, j, k', v] 引入线性化辅助变量 Z
    te_load_terms = []
    for op in all_ops:
        i, j = op.job_id, op.op_index
        prev_mids = [0] if j == 1 else instance.get_op(i, j - 1).machine_ids()
        for k in prev_mids:
            for k_prime, _, _ in op.options:
                tr_val = instance.transit_time(k, k_prime)
                if tr_val <= 0:
                    continue
                for a in instance.agvs:
                    v = a.agv_id
                    if j == 1:
                        # 前道固定在 LU(0)，M_assign[(i,0,0)] == 1，天然已是线性！
                        te_load_terms.append(tr_val * (a.load_power - a.idle_power) * X[(i, 1, k_prime, v)])
                    else:
                        z = pulp.LpVariable(f"Z_{i}_{j}_{k}_{k_prime}_{v}", cat="Binary")
                        x1 = M_assign[(i, j - 1, k)]
                        x2 = X[(i, j, k_prime, v)]
                        prob += z <= x1, f"Lin1_{i}_{j}_{k}_{k_prime}_{v}"
                        prob += z <= x2, f"Lin2_{i}_{j}_{k}_{k_prime}_{v}"
                        prob += z >= x1 + x2 - 1, f"Lin3_{i}_{j}_{k}_{k_prime}_{v}"
                        te_load_terms.append(tr_val * (a.load_power - a.idle_power) * z)

    TE_expr = pulp.lpSum(te_load_terms) + pulp.lpSum(LA[a.agv_id] * a.idle_power for a in instance.agvs)
    TEC_expr = PE_expr + IE_expr + TE_expr

    # ---------- 8. Eq. (23) ε-约束与目标函数 ----------
    if cmax_upper is not None:
        prob += Cmax <= cmax_upper, "Eq23_epsilon_bound"

    if objective == "cmax":
        prob += Cmax + tiebreak_eps * TEC_expr
    else:
        prob += TEC_expr + tiebreak_eps * Cmax

    solver = _get_solver(time_limit_sec)
    prob.solve(solver)
    elapsed = round(time.perf_counter() - t0, 3)
    status = pulp.LpStatus[prob.status]
    # PuLP 的 HiGHS 接口在触发 timeLimit 且存在可行解时也会映射为 Optimal，显式标记为限时可行解避免误当精确最优
    if status == "Optimal" and elapsed >= time_limit_sec - 0.15:
        status = "TimeLimit_Feasible"

    if status not in ("Optimal", "TimeLimit_Feasible", "Not Solved") or pulp.value(Cmax) is None:
        return None
    if status not in ("Optimal", "TimeLimit_Feasible") and pulp.value(TEC_expr) is None:
        return None

    # 提取决策变量明细
    assign_out: Dict[str, Any] = {"operations": [], "LM": {}, "LA": {}}
    for op in all_ops:
        i, j = op.job_id, op.op_index
        v_list = V_real if j == 1 else V0
        chosen_m, chosen_v = None, None
        for mid, _, _ in op.options:
            for v in v_list:
                val = pulp.value(X[(i, j, mid, v)])
                if val is not None and val > 0.5:
                    chosen_m, chosen_v = mid, v
                    break
        assign_out["operations"].append(
            {
                "job_id": i,
                "op_index": j,
                "machine_id": chosen_m,
                "agv_id": chosen_v,
                "start_time": round(float(pulp.value(S[(i, j)]) or 0.0), 3),
                "arrive_time": round(float(pulp.value(SA[(i, j, chosen_v)]) or 0.0), 3) if chosen_v is not None else 0.0,
            }
        )
    for k in M_set:
        assign_out["LM"][k] = round(float(pulp.value(LM[k]) or 0.0), 3)
    for v in V_real:
        assign_out["LA"][v] = round(float(pulp.value(LA[v]) or 0.0), 3)

    return MILPSolutionPoint(
        epsilon=cmax_upper,
        cmax=round(float(pulp.value(Cmax)), 4),
        tec=round(float(pulp.value(TEC_expr)), 4),
        pe=round(float(pulp.value(PE_expr)), 4),
        ie=round(float(pulp.value(IE_expr)), 4),
        te=round(float(pulp.value(TE_expr)), 4),
        solve_time_sec=elapsed,
        status=status,
        assignments=assign_out,
    )


def solve_epsilon_pareto(
    instance: ProblemInstance,
    time_limit_per_solve: int = 45,
    max_points: int = 12,
) -> List[MILPSolutionPoint]:
    """
    完整 ε-约束法扫线：
    1. 求最小可能 Cmax (左极端) 与最小 TEC (右极端)；
    2. 从右极端出发，令 eps = prev_cmax - 1 自动跳台阶扫描全部精确 Pareto 拐点；
    3. 按 Cmax 升序去重返回。
    """
    left_pt = solve_milp_single(
        instance, objective="cmax", time_limit_sec=max(60, time_limit_per_solve), tiebreak_eps=0.0
    )
    if left_pt is None:
        return []
    c_min = left_pt.cmax
    left_tight = solve_milp_single(
        instance, objective="tec", cmax_upper=c_min, time_limit_sec=time_limit_per_solve
    )

    right_pt = solve_milp_single(instance, objective="tec", time_limit_sec=time_limit_per_solve)
    if right_pt is None:
        return [left_tight or left_pt]

    right_pt.epsilon = right_pt.cmax
    points: List[MILPSolutionPoint] = [right_pt]
    if left_tight is not None:
        points.append(left_tight)
    else:
        left_pt.epsilon = c_min
        points.append(left_pt)
    cur_eps = right_pt.cmax - 1.0

    while cur_eps >= c_min - 1e-6 and len(points) < max_points:
        pt = solve_milp_single(
            instance,
            objective="tec",
            cmax_upper=cur_eps,
            time_limit_sec=time_limit_per_solve,
        )
        if pt is None:
            break
        points.append(pt)
        if pt.cmax <= c_min + 1e-6:
            break
        cur_eps = pt.cmax - 1.0

    # 按 Cmax 升序整理并剔除弱支配点
    points.sort(key=lambda p: (p.cmax, p.tec))
    pareto: List[MILPSolutionPoint] = []
    for p in points:
        if not pareto:
            pareto.append(p)
        else:
            prev = pareto[-1]
            if abs(p.cmax - prev.cmax) < 1e-4:
                if p.tec < prev.tec - 1e-4:
                    pareto[-1] = p
            elif p.tec < prev.tec - 1e-4:
                pareto.append(p)
    return pareto
