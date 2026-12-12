"""
交叉与局部搜索算子库（对应论文 Section IV-E, IV-F, Fig. 8-11）：
- 基础进化交叉：POX (OS)、UC (MS/VS)
- 模仿学习 6 大动作空间：
  0: JBX (OS 双亲协同交叉)
  1: TPX (MS 两点协同交叉)
  2: MPX (VS 多点协同交叉)
  3: Swap (OS 单亲随机交换)
  4: Reassign (MS 单亲换机器)
  5: Improve (VS 单亲改派最早开工 AGV)
"""
from __future__ import annotations

import random
from typing import List, Optional, Tuple

from src.models.instance import ProblemInstance

OPERATOR_NAMES = ["JBX", "TPX", "MPX", "Swap", "Reassign", "Improve"]


def pox_crossover(
    p1: List[int], p2: List[int], num_jobs: int, rng: random.Random
) -> Tuple[List[int], List[int]]:
    """Fig. 8: Precedence Operation Crossover (POX) 用于 OS 向量。"""
    jobs = list(range(1, num_jobs + 1))
    k = rng.randint(1, max(1, num_jobs - 1))
    jset1 = set(rng.sample(jobs, k))

    n = len(p1)
    o1 = [0] * n
    o2 = [0] * n

    p2_rem = [g for g in p2 if g not in jset1]
    p1_rem = [g for g in p1 if g not in jset1]
    it2 = iter(p2_rem)
    it1 = iter(p1_rem)

    for idx in range(n):
        if p1[idx] in jset1:
            o1[idx] = p1[idx]
        else:
            o1[idx] = next(it2)

        if p2[idx] in jset1:
            o2[idx] = p2[idx]
        else:
            o2[idx] = next(it1)

    return o1, o2


def uc_crossover(p1: List[int], p2: List[int], rng: random.Random) -> Tuple[List[int], List[int]]:
    """Fig. 9: Uniform Crossover (UC) 用于 MS 与 VS 向量。"""
    n = len(p1)
    o1 = [0] * n
    o2 = [0] * n
    for idx in range(n):
        if rng.random() < 0.5:
            o1[idx] = p1[idx]
            o2[idx] = p2[idx]
        else:
            o1[idx] = p2[idx]
            o2[idx] = p1[idx]
    return o1, o2


def jbx_crossover(
    p1: List[int], p2: List[int], num_jobs: int, rng: random.Random
) -> Tuple[List[int], List[int]]:
    """Fig. 10(a): Job-Based Crossover (JBX) 用于 OS 协同搜索。"""
    jobs = list(range(1, num_jobs + 1))
    k = rng.randint(1, max(1, num_jobs - 1))
    jset1 = set(rng.sample(jobs, k))
    jset2 = set(jobs) - jset1

    n = len(p1)
    o1 = [0] * n
    o2 = [0] * n

    rem_for_o1 = iter([g for g in p2 if g not in jset1])
    rem_for_o2 = iter([g for g in p1 if g not in jset2])

    for idx in range(n):
        o1[idx] = p1[idx] if p1[idx] in jset1 else next(rem_for_o1)
        o2[idx] = p2[idx] if p2[idx] in jset2 else next(rem_for_o2)
    return o1, o2


def tpx_crossover(p1: List[int], p2: List[int], rng: random.Random) -> Tuple[List[int], List[int]]:
    """Fig. 10(b): Two-Point Crossover (TPX) 用于 MS 协同搜索。"""
    n = len(p1)
    if n < 2:
        return list(p1), list(p2)
    a, b = sorted(rng.sample(range(n), 2))
    o1 = p2[:a] + p1[a : b + 1] + p2[b + 1 :]
    o2 = p1[:a] + p2[a : b + 1] + p1[b + 1 :]
    return o1, o2


def mpx_crossover(p1: List[int], p2: List[int], rng: random.Random) -> Tuple[List[int], List[int]]:
    """Fig. 10(c): Multipoint Crossover (MPX) 用于 VS 协同搜索。"""
    n = len(p1)
    if n < 2:
        return list(p1), list(p2)
    max_pick = max(1, (n - 1) // 2)
    k = rng.randint(1, max_pick)
    picked = set(rng.sample(range(n), k))
    o1 = [p1[i] if i in picked else p2[i] for i in range(n)]
    o2 = [p2[i] if i in picked else p1[i] for i in range(n)]
    return o1, o2


def swap_os(os_vec: List[int], rng: random.Random) -> List[int]:
    """Fig. 11(a): Swap 随机交换 OS 中两个不同工件的位置。"""
    out = list(os_vec)
    n = len(out)
    if n < 2:
        return out
    for _ in range(10):
        a, b = rng.sample(range(n), 2)
        if out[a] != out[b]:
            out[a], out[b] = out[b], out[a]
            return out
    a, b = rng.sample(range(n), 2)
    out[a], out[b] = out[b], out[a]
    return out


def reassign_ms(instance: ProblemInstance, ms_vec: List[int], rng: random.Random) -> List[int]:
    """Fig. 11(b): Reassign 随机挑一道有多个可选机器的工序更换机器。"""
    out = list(ms_vec)
    flexible_idxs = [op.global_idx for op in instance.all_ops if len(op.options) > 1]
    if not flexible_idxs:
        return out
    gidx = rng.choice(flexible_idxs)
    n_opts = len(instance.all_ops[gidx].options)
    cur = out[gidx]
    candidates = [c for c in range(1, n_opts + 1) if c != cur]
    out[gidx] = rng.choice(candidates)
    return out


def improve_vs(
    instance: ProblemInstance,
    os_vec: List[int],
    ms_vec: List[int],
    vs_vec: List[int],
    rng: random.Random,
) -> List[int]:
    """Section IV-F-2: Improve 算子——单遍轻量级追踪前序 AGV 位置，挑选工序改派最早送达的 AGV。"""
    out = list(vs_vec)
    n_agvs = instance.num_agvs
    if n_agvs <= 1:
        return out

    target_pos = rng.randrange(len(os_vec))
    job_op_cnt = {o.job_id: 0 for o in instance.orders}
    job_last_loc = {o.job_id: 0 for o in instance.orders}
    job_last_end = {o.job_id: 0.0 for o in instance.orders}
    agv_loc = {a.agv_id: 0 for a in instance.agvs}
    agv_free = {a.agv_id: 0.0 for a in instance.agvs}

    for pos, jid in enumerate(os_vec):
        job_op_cnt[jid] += 1
        op = instance.get_op(jid, job_op_cnt[jid])
        gidx = op.global_idx
        mid, pt, _ = op.get_option_by_choice(ms_vec[gidx])
        prev_loc = job_last_loc[jid]
        prev_end = job_last_end[jid]
        same_m = (job_op_cnt[jid] > 1 and prev_loc == mid)

        if pos == target_pos:
            if not same_m:
                best_v = out[gidx]
                best_arr = float("inf")
                for a in instance.agvs:
                    aid = a.agv_id
                    empty_arr = agv_free[aid] + instance.transit_time(agv_loc[aid], prev_loc)
                    arr = max(empty_arr, prev_end) + instance.transit_time(prev_loc, mid)
                    if arr < best_arr:
                        best_arr = arr
                        best_v = aid
                if best_v == out[gidx]:
                    best_v = rng.choice([v for v in range(1, n_agvs + 1) if v != out[gidx]])
                out[gidx] = best_v
            else:
                # 若恰好抽到同机免搬运工序，改派随机另一道工序的 AGV 以保证有效扰动
                alt = rng.randrange(instance.total_ops)
                out[alt] = rng.choice([v for v in range(1, n_agvs + 1) if v != out[alt]]) or 1
            return out

        if same_m:
            arr = prev_end
        else:
            aid = max(1, min(n_agvs, out[gidx]))
            empty_arr = agv_free[aid] + instance.transit_time(agv_loc[aid], prev_loc)
            arr = max(empty_arr, prev_end) + instance.transit_time(prev_loc, mid)
            agv_loc[aid] = mid
            agv_free[aid] = arr
        job_last_loc[jid] = mid
        job_last_end[jid] = arr + pt

    return out


def apply_il_operator(
    op_idx: int,
    instance: ProblemInstance,
    ind_a: Tuple[List[int], List[int], List[int]],
    ind_b: Optional[Tuple[List[int], List[int], List[int]]],
    rng: random.Random,
) -> Tuple[List[int], List[int], List[int]]:
    """
    统一执行模仿学习选出的第 op_idx (0..5) 号算子，返回新个体 (OS, MS, VS)。
    双亲算子 (0, 1, 2) 若缺少 ind_b，自动构造随机扰动伙伴兜底。
    """
    os_a, ms_a, vs_a = ind_a
    if ind_b is None:
        os_b = swap_os(os_a, rng)
        ms_b = reassign_ms(instance, ms_a, rng)
        vs_b = [rng.randint(1, instance.num_agvs) for _ in vs_a]
    else:
        os_b, ms_b, vs_b = ind_b

    if op_idx == 0:  # JBX on OS
        o1, o2 = jbx_crossover(os_a, os_b, instance.num_jobs, rng)
        return (o1 if rng.random() < 0.5 else o2), list(ms_a), list(vs_a)
    if op_idx == 1:  # TPX on MS
        m1, m2 = tpx_crossover(ms_a, ms_b, rng)
        return list(os_a), (m1 if rng.random() < 0.5 else m2), list(vs_a)
    if op_idx == 2:  # MPX on VS
        v1, v2 = mpx_crossover(vs_a, vs_b, rng)
        return list(os_a), list(ms_a), (v1 if rng.random() < 0.5 else v2)
    if op_idx == 3:  # Swap on OS
        return swap_os(os_a, rng), list(ms_a), list(vs_a)
    if op_idx == 4:  # Reassign on MS
        return list(os_a), reassign_ms(instance, ms_a, rng), list(vs_a)
    if op_idx == 5:  # Improve on VS
        return list(os_a), list(ms_a), improve_vs(instance, os_a, ms_a, vs_a, rng)
    raise ValueError(f"Invalid operator index: {op_idx}")
