"""
消融与经典多目标对比算法（严格对齐论文 Section V-E & V-F）：
- MPEA：去掉模仿学习协同搜索的多种群框架（验证 IL 模块贡献）
- MPEA-S：随机选择 6 大算子的多种群协同搜索（验证 MLP 选算子优于随机选）
- MPEA-VNS：变邻域搜索顺序轮询 6 大算子（论文 Table X-XII 消融对照）
- NSGA-II：经典单种群多目标遗传算法（论文 Table XIII-XV 基准对比）
- MOEA/D：基于切比雪夫分解的多目标进化算法（论文 Table XIII-XV 基准对比）
"""
from __future__ import annotations

import random
import time
from typing import List, Optional, Tuple

from src.algorithms.ilmpea import AlgorithmRunResult, ILMPEAConfig, Individual, run_ilmpea
from src.core.decoder import decode_three_level
from src.core.nondominated import (
    crowding_distance,
    extract_pareto_front,
    fast_nondominated_sort,
    nsga2_environmental_selection,
)
from src.core.operators import pox_crossover, reassign_ms, swap_os, uc_crossover
from src.models.instance import ProblemInstance


def run_mpea(
    instance: ProblemInstance,
    time_budget_sec: Optional[float] = None,
    config: Optional[ILMPEAConfig] = None,
    seed: int = 42,
) -> AlgorithmRunResult:
    """消融变体：无模仿学习精修的多种群框架 MPEA。"""
    return run_ilmpea(
        instance=instance,
        time_budget_sec=time_budget_sec,
        config=config,
        seed=seed,
        search_mode="none",
        algo_label="MPEA",
    )


def run_mpea_random(
    instance: ProblemInstance,
    time_budget_sec: Optional[float] = None,
    config: Optional[ILMPEAConfig] = None,
    seed: int = 42,
) -> AlgorithmRunResult:
    """消融变体：随机选算子的协同搜索 MPEA-S。"""
    return run_ilmpea(
        instance=instance,
        time_budget_sec=time_budget_sec,
        config=config,
        seed=seed,
        search_mode="random",
        algo_label="MPEA-S",
    )


def run_mpea_vns(
    instance: ProblemInstance,
    time_budget_sec: Optional[float] = None,
    config: Optional[ILMPEAConfig] = None,
    seed: int = 42,
) -> AlgorithmRunResult:
    """消融变体（论文 Section V-E）：变邻域搜索轮询 6 大算子 MPEA-VNS。"""
    return run_ilmpea(
        instance=instance,
        time_budget_sec=time_budget_sec,
        config=config,
        seed=seed,
        search_mode="vns",
        algo_label="MPEA-VNS",
    )


def run_nsga2(
    instance: ProblemInstance,
    time_budget_sec: Optional[float] = None,
    population_size: int = 200,
    crossover_prob: float = 0.8,
    mutation_prob: float = 0.15,
    seed: int = 42,
) -> AlgorithmRunResult:
    """经典单种群多目标遗传算法 NSGA-II（3层编码 OS+MS+VS）。"""
    rng = random.Random(seed)
    total_budget = float(time_budget_sec if time_budget_sec is not None else 2.0 * instance.total_ops)
    t_start = time.perf_counter()
    deadline = t_start + total_budget

    base_os = instance.base_os_template()
    pop: List[Individual] = []
    for _ in range(population_size):
        os_v = list(base_os)
        rng.shuffle(os_v)
        ms_v = [rng.randint(1, len(op.options)) for op in instance.all_ops]
        vs_v = [rng.randint(1, instance.num_agvs) for _ in instance.all_ops]
        sch = decode_three_level(instance, os_v, ms_v, vs_v, record_events=False)
        pop.append(Individual(os_v, ms_v, vs_v, sch.cmax, sch.tec))

    checkpoints = [t_start + total_budget * (i / 5.0) for i in range(1, 6)]
    interval_fronts: List[List[Tuple[float, float]]] = []
    next_cp = 0

    gen = 0
    while time.perf_counter() < deadline:
        gen += 1
        objs = [ind.obj for ind in pop]
        fronts = fast_nondominated_sort(objs)
        rank = [0] * len(pop)
        cd = [0.0] * len(pop)
        for r_idx, f in enumerate(fronts):
            cds = crowding_distance(objs, f)
            for pos, i in enumerate(f):
                rank[i] = r_idx
                cd[i] = cds[pos]

        def _tournament() -> Individual:
            a, b = rng.sample(range(len(pop)), 2)
            if rank[a] < rank[b] or (rank[a] == rank[b] and cd[a] >= cd[b]):
                return pop[a]
            return pop[b]

        offspring: List[Individual] = []
        while len(offspring) < population_size:
            if time.perf_counter() >= deadline:
                break
            p1, p2 = _tournament(), _tournament()
            if rng.random() < crossover_prob:
                os1, os2 = pox_crossover(p1.os_vec, p2.os_vec, instance.num_jobs, rng)
                ms1, ms2 = uc_crossover(p1.ms_vec, p2.ms_vec, rng)
                vs1, vs2 = uc_crossover(p1.vs_vec, p2.vs_vec, rng)
            else:
                os1, ms1, vs1 = list(p1.os_vec), list(p1.ms_vec), list(p1.vs_vec)
                os2, ms2, vs2 = list(p2.os_vec), list(p2.ms_vec), list(p2.vs_vec)

            for ov, mv, vv in ((os1, ms1, vs1), (os2, ms2, vs2)):
                if len(offspring) >= population_size:
                    break
                if rng.random() < mutation_prob:
                    ov = swap_os(ov, rng)
                if rng.random() < mutation_prob:
                    mv = reassign_ms(instance, mv, rng)
                if rng.random() < mutation_prob and instance.num_agvs > 1:
                    g = rng.randrange(instance.total_ops)
                    vv = list(vv)
                    vv[g] = rng.randint(1, instance.num_agvs)
                sch = decode_three_level(instance, ov, mv, vv, record_events=False)
                offspring.append(Individual(ov, mv, vv, sch.cmax, sch.tec))

        pop = nsga2_environmental_selection(pop + offspring, get_obj=lambda x: x.obj, target_size=population_size)
        nd_now = extract_pareto_front(pop, get_obj=lambda x: x.obj)

        now = time.perf_counter()
        while next_cp < 5 and now >= checkpoints[next_cp]:
            interval_fronts.append([ind.obj for ind in nd_now])
            next_cp += 1

    nd_final = extract_pareto_front(pop, get_obj=lambda x: x.obj)
    while len(interval_fronts) < 5:
        interval_fronts.append([ind.obj for ind in nd_final])

    return AlgorithmRunResult(
        algorithm="NSGA-II",
        instance_name=instance.name,
        seed=seed,
        runtime_sec=round(time.perf_counter() - t_start, 3),
        generations=gen,
        il_train_sec=0.0,
        pareto_individuals=nd_final,
        pareto_objectives=[ind.obj for ind in nd_final],
        interval_fronts=interval_fronts[:5],
        operator_usage={},
    )


def run_moead(
    instance: ProblemInstance,
    time_budget_sec: Optional[float] = None,
    population_size: int = 200,
    neighborhood_size: int = 20,
    crossover_prob: float = 0.8,
    mutation_prob: float = 0.15,
    seed: int = 42,
) -> AlgorithmRunResult:
    """
    经典分解型多目标进化算法 MOEA/D（对应论文 Section V-F 基准对比）：
    采用归一化切比雪夫聚合函数 + 均匀权重向量 + 邻域协作更新 + 外部非支配档案。
    """
    rng = random.Random(seed)
    total_budget = float(time_budget_sec if time_budget_sec is not None else 2.0 * instance.total_ops)
    t_start = time.perf_counter()
    deadline = t_start + total_budget

    n = max(10, population_size)
    t_nb = max(2, min(neighborhood_size, n))
    # 2D 均匀权重向量 λ_i = (i/(n-1), 1 - i/(n-1))
    weights = [(i / (n - 1), 1.0 - i / (n - 1)) for i in range(n)]
    # 每个子问题的最近 T 个邻居下标
    neighbors: List[List[int]] = []
    for i in range(n):
        dists = sorted(range(n), key=lambda j: abs(weights[i][0] - weights[j][0]))
        neighbors.append(dists[:t_nb])

    base_os = instance.base_os_template()
    pop: List[Individual] = []
    for _ in range(n):
        os_v = list(base_os)
        rng.shuffle(os_v)
        ms_v = [rng.randint(1, len(op.options)) for op in instance.all_ops]
        vs_v = [rng.randint(1, instance.num_agvs) for _ in instance.all_ops]
        sch = decode_three_level(instance, os_v, ms_v, vs_v, record_events=False)
        pop.append(Individual(os_v, ms_v, vs_v, sch.cmax, sch.tec))

    z_min = [min(ind.cmax for ind in pop), min(ind.tec for ind in pop)]
    z_max = [max(ind.cmax for ind in pop), max(ind.tec for ind in pop)]
    archive = extract_pareto_front(pop, get_obj=lambda x: x.obj)

    def _tchebycheff(ind: Individual, w: Tuple[float, float]) -> float:
        s0 = max(1e-6, z_max[0] - z_min[0])
        s1 = max(1e-6, z_max[1] - z_min[1])
        v0 = max(1e-4, w[0]) * abs(ind.cmax - z_min[0]) / s0
        v1 = max(1e-4, w[1]) * abs(ind.tec - z_min[1]) / s1
        return v0 if v0 >= v1 else v1

    checkpoints = [t_start + total_budget * (i / 5.0) for i in range(1, 6)]
    interval_fronts: List[List[Tuple[float, float]]] = []
    next_cp = 0

    gen = 0
    while time.perf_counter() < deadline:
        gen += 1
        new_cands: List[Individual] = []
        for i in range(n):
            if time.perf_counter() >= deadline:
                break
            nb = neighbors[i]
            k1, k2 = rng.sample(nb, 2)
            p1, p2 = pop[k1], pop[k2]
            if rng.random() < crossover_prob:
                o1, _ = pox_crossover(p1.os_vec, p2.os_vec, instance.num_jobs, rng)
                m1, _ = uc_crossover(p1.ms_vec, p2.ms_vec, rng)
                v1, _ = uc_crossover(p1.vs_vec, p2.vs_vec, rng)
            else:
                o1, m1, v1 = list(p1.os_vec), list(p1.ms_vec), list(p1.vs_vec)

            if rng.random() < mutation_prob:
                o1 = swap_os(o1, rng)
            if rng.random() < mutation_prob:
                m1 = reassign_ms(instance, m1, rng)
            if rng.random() < mutation_prob and instance.num_agvs > 1:
                g = rng.randrange(instance.total_ops)
                v1 = list(v1)
                v1[g] = rng.randint(1, instance.num_agvs)

            sch = decode_three_level(instance, o1, m1, v1, record_events=False)
            child = Individual(o1, m1, v1, sch.cmax, sch.tec)
            new_cands.append(child)

            if child.cmax < z_min[0]:
                z_min[0] = child.cmax
            if child.tec < z_min[1]:
                z_min[1] = child.tec
            if child.cmax > z_max[0]:
                z_max[0] = child.cmax
            if child.tec > z_max[1]:
                z_max[1] = child.tec

            # 最多替换邻域内 2 个劣于新解的子问题个体（保持多样性）
            replaced = 0
            for j in nb:
                if _tchebycheff(child, weights[j]) < _tchebycheff(pop[j], weights[j]):
                    pop[j] = child
                    replaced += 1
                    if replaced >= 2:
                        break

        archive = extract_pareto_front(archive + new_cands, get_obj=lambda x: x.obj)

        now = time.perf_counter()
        while next_cp < 5 and now >= checkpoints[next_cp]:
            interval_fronts.append([ind.obj for ind in archive])
            next_cp += 1

    while len(interval_fronts) < 5:
        interval_fronts.append([ind.obj for ind in archive])

    return AlgorithmRunResult(
        algorithm="MOEA/D",
        instance_name=instance.name,
        seed=seed,
        runtime_sec=round(time.perf_counter() - t_start, 3),
        generations=gen,
        il_train_sec=0.0,
        pareto_individuals=archive,
        pareto_objectives=[ind.obj for ind in archive],
        interval_fronts=interval_fronts[:5],
        operator_usage={},
    )
