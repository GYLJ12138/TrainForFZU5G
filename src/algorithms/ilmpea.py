"""
论文核心算法 ILMPEA（Imitation Learning-Assisted Multipopulation Evolutionary Algorithm）
严格对应 Section IV-B (Step 1-7), Fig. 4, Fig. 7, Algorithm 1-3：
- Makespan 种群（1层 OS，Algorithm 1 贪心解码，二元锦标赛更新）
- TEC 种群（1层 OS，Algorithm 1 贪心解码，二元锦标赛更新）
- Knowledge 种群（3层 OS+MS+VS，每 Ft 代知识融合，Algorithm 2 解码，快速非支配排序更新）
- 知识迁移合并提取精英前沿 + 每 St 代触发 Algorithm 3（MLP 选 6 大算子，连续作用 T 次）
- 严格遵守停机准则（含离线行为克隆耗时计入总时间），并按 5 等分时间节点记录前沿轨迹以绘制收敛曲线。
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from src.core.decoder import DecodedSchedule, decode_one_level, decode_three_level
from src.core.nondominated import (
    crowding_distance,
    dominates,
    extract_pareto_front,
    fast_nondominated_sort,
    nsga2_environmental_selection,
)
from src.core.operators import OPERATOR_NAMES, apply_il_operator, pox_crossover, reassign_ms, swap_os, uc_crossover
from src.imitation.behavior_cloning import encode_state_vector, train_policy_network
from src.imitation.policy_net import OperatorPolicyMLP
from src.models.instance import ProblemInstance


@dataclass
class ILMPEAConfig:
    population_size: int = 200   # Np
    crossover_prob: float = 0.8  # Pc
    fusion_interval: int = 100   # Ft
    search_interval: int = 20    # St
    search_trials: int = 40      # T
    expert_samples: int = 1024
    bc_epochs: int = 20
    bc_batch_size: int = 32
    bc_lr: float = 1e-4
    # V2 改进开关（默认 False 保持与原版论文复现 100% 兼容）
    use_enhanced_state: bool = False
    use_ranked_switching: bool = False
    switch_patience: int = 3
    prob_temperature: float = 0.67


@dataclass
class Individual:
    os_vec: List[int]
    ms_vec: List[int]
    vs_vec: List[int]
    cmax: float
    tec: float

    @property
    def obj(self) -> Tuple[float, float]:
        return (self.cmax, self.tec)


@dataclass
class AlgorithmRunResult:
    algorithm: str
    instance_name: str
    seed: int
    runtime_sec: float
    generations: int
    il_train_sec: float
    pareto_individuals: List[Individual]
    pareto_objectives: List[Tuple[float, float]]
    # 5 个时间节点（1/5..5/5）记录的当时非支配目标点集合，用于复现 Fig. 19 收敛曲线
    interval_fronts: List[List[Tuple[float, float]]] = field(default_factory=list)
    operator_usage: Dict[str, int] = field(default_factory=dict)


def _init_one_level_pop(
    instance: ProblemInstance, size: int, mode: str, rng: random.Random
) -> List[Individual]:
    base = instance.base_os_template()
    pop: List[Individual] = []
    for _ in range(size):
        os_v = list(base)
        rng.shuffle(os_v)
        sch = decode_one_level(instance, os_v, objective_mode=mode, record_events=False)
        pop.append(Individual(sch.os_vec, sch.ms_vec, sch.vs_vec, sch.cmax, sch.tec))
    return pop


def _knowledge_fusion(
    instance: ProblemInstance,
    pop_m: List[Individual],
    pop_t: List[Individual],
    target_size: int,
    rng: random.Random,
) -> List[Individual]:
    """论文 Section IV-D & Fig. 7：从 Makespan 与 TEC 种群各随机抽 1 人，POX+UC 融合生成 Knowledge 种群。"""
    k_pop: List[Individual] = []
    while len(k_pop) < target_size:
        p1 = rng.choice(pop_m)
        p2 = rng.choice(pop_t)
        os1, os2 = pox_crossover(p1.os_vec, p2.os_vec, instance.num_jobs, rng)
        ms1, ms2 = uc_crossover(p1.ms_vec, p2.ms_vec, rng)
        vs1, vs2 = uc_crossover(p1.vs_vec, p2.vs_vec, rng)
        sch1 = decode_three_level(instance, os1, ms1, vs1, record_events=False)
        k_pop.append(Individual(os1, ms1, vs1, sch1.cmax, sch1.tec))
        if len(k_pop) < target_size:
            sch2 = decode_three_level(instance, os2, ms2, vs2, record_events=False)
            k_pop.append(Individual(os2, ms2, vs2, sch2.cmax, sch2.tec))
    return k_pop


def _evolve_single_obj_pop(
    instance: ProblemInstance,
    pop: List[Individual],
    mode: str,
    pc: float,
    rng: random.Random,
    deadline: float,
) -> List[Individual]:
    """Step 3 & 4：单目标种群（Makespan/TEC）做 POX 交叉 + 轻量变异 + Algorithm 1 解码 + 二元锦标赛更新。"""
    n = len(pop)
    key_fn = (lambda ind: ind.cmax) if mode == "makespan" else (lambda ind: ind.tec)

    def _pick_parent() -> Individual:
        a, b = rng.sample(pop, 2)
        return a if key_fn(a) <= key_fn(b) else b

    offspring: List[Individual] = []
    while len(offspring) < n:
        if time.perf_counter() >= deadline:
            break
        p1, p2 = _pick_parent(), _pick_parent()
        if rng.random() < pc:
            o1, o2 = pox_crossover(p1.os_vec, p2.os_vec, instance.num_jobs, rng)
        else:
            o1, o2 = list(p1.os_vec), list(p2.os_vec)
        if rng.random() < 0.15:
            o1 = swap_os(o1, rng)
        s1 = decode_one_level(instance, o1, objective_mode=mode, record_events=False)
        offspring.append(Individual(s1.os_vec, s1.ms_vec, s1.vs_vec, s1.cmax, s1.tec))
        if len(offspring) < n and time.perf_counter() < deadline:
            if rng.random() < 0.15:
                o2 = swap_os(o2, rng)
            s2 = decode_one_level(instance, o2, objective_mode=mode, record_events=False)
            offspring.append(Individual(s2.os_vec, s2.ms_vec, s2.vs_vec, s2.cmax, s2.tec))

    combined = pop + offspring
    # 精英保留最优 2 个 + 二元锦标赛填满剩余位置
    combined_sorted = sorted(combined, key=key_fn)
    updated = combined_sorted[: min(2, n)]
    while len(updated) < n:
        a, b = rng.sample(combined, 2)
        updated.append(a if key_fn(a) <= key_fn(b) else b)
    return updated


def _evolve_knowledge_pop(
    instance: ProblemInstance,
    pop_k: List[Individual],
    pc: float,
    rng: random.Random,
    deadline: float,
) -> List[Individual]:
    """Step 3 & 4：Knowledge 种群做非支配秩+拥挤度锦标赛选父代 + POX+UC 交叉 + 三层变异 + 非支配环境选择。"""
    n = len(pop_k)
    objs = [ind.obj for ind in pop_k]
    fronts = fast_nondominated_sort(objs)
    rank = [0] * n
    cd = [0.0] * n
    for r_idx, f in enumerate(fronts):
        cds = crowding_distance(objs, f)
        for pos, i in enumerate(f):
            rank[i] = r_idx
            cd[i] = cds[pos]

    def _pick_parent() -> Individual:
        a, b = rng.sample(range(n), 2)
        if rank[a] < rank[b] or (rank[a] == rank[b] and cd[a] >= cd[b]):
            return pop_k[a]
        return pop_k[b]

    offspring: List[Individual] = []
    while len(offspring) < n:
        if time.perf_counter() >= deadline:
            break
        p1, p2 = _pick_parent(), _pick_parent()
        if rng.random() < pc:
            os1, os2 = pox_crossover(p1.os_vec, p2.os_vec, instance.num_jobs, rng)
            ms1, ms2 = uc_crossover(p1.ms_vec, p2.ms_vec, rng)
            vs1, vs2 = uc_crossover(p1.vs_vec, p2.vs_vec, rng)
        else:
            os1, ms1, vs1 = list(p1.os_vec), list(p1.ms_vec), list(p1.vs_vec)
            os2, ms2, vs2 = list(p2.os_vec), list(p2.ms_vec), list(p2.vs_vec)

        for ov, mv, vv in ((os1, ms1, vs1), (os2, ms2, vs2)):
            if len(offspring) >= n or time.perf_counter() >= deadline:
                break
            if rng.random() < 0.15:
                ov = swap_os(ov, rng)
            if rng.random() < 0.18:
                mv = reassign_ms(instance, mv, rng)
            if rng.random() < 0.12 and instance.num_agvs > 1:
                g = rng.randrange(instance.total_ops)
                vv = list(vv)
                vv[g] = rng.randint(1, instance.num_agvs)
            s = decode_three_level(instance, ov, mv, vv, record_events=False)
            offspring.append(Individual(ov, mv, vv, s.cmax, s.tec))

    return nsga2_environmental_selection(pop_k + offspring, get_obj=lambda x: x.obj, target_size=n)


def _sample_ranked_ops(probs: List[float], temperature: float, rng: random.Random) -> List[int]:
    """按 Softmax 概率锐化权重（probs^(1/T)）无放回加权排序生成 6 大算子优先级。"""
    inv_t = 1.0 / max(1e-6, float(temperature))
    remaining = list(range(len(probs)))
    weights = [max(1e-9, float(p)) ** inv_t for p in probs]
    ranked: List[int] = []
    while remaining:
        pick_pos = rng.choices(range(len(remaining)), weights=weights, k=1)[0]
        ranked.append(remaining.pop(pick_pos))
        weights.pop(pick_pos)
    return ranked


def _cooperative_search(
    instance: ProblemInstance,
    nd_pop: List[Individual],
    search_mode: str,  # "il" | "random" | "vns"
    policy_model: Optional[OperatorPolicyMLP],
    trials: int,
    deadline: float,
    rng: random.Random,
    op_usage: Dict[str, int],
    *,
    use_enhanced_state: bool = False,
    use_ranked_switching: bool = False,
    switch_patience: int = 3,
    prob_temperature: float = 0.67,
) -> List[Individual]:
    """
    严格对齐论文 Algorithm 3（支持 ILMPEA / MPEA-S / MPEA-VNS 三种算子选择模式）：
    对当前非支配解集两两配对，选定搜索算子并对每个个体连续执行 T 次（论文 T=40），最后合并提取非支配前沿。
    V2 模式（use_ranked_switching=True）仅在 search_mode == "il" 下启用，绝不改变 vns / random 对照分支。
    """
    if not nd_pop:
        return nd_pop

    k = len(nd_pop)
    cs = [ind.cmax for ind in nd_pop]
    ts = [ind.tec for ind in nd_pop]
    front_bounds = (min(cs), max(cs), min(ts), max(ts))
    archive_objs: List[Tuple[float, float]] = [ind.obj for ind in nd_pop]
    enhanced_flag = bool(
        use_enhanced_state
        or (policy_model is not None and int(policy_model.input_dim) == 3 * instance.total_ops + 10)
    )

    batch_probs: Optional[List[List[float]]] = None
    if search_mode == "il" and policy_model is not None and not use_ranked_switching:
        state_mat = [
            encode_state_vector(
                instance,
                ind.os_vec,
                ind.ms_vec,
                ind.vs_vec,
                use_summary_features=enhanced_flag,
                obj=ind.obj,
                front_bounds=front_bounds,
            )
            for ind in nd_pop
        ]
        batch_probs = policy_model.predict_batch_probs(state_mat).tolist()

    pairs: List[Tuple[int, int]] = []
    if k == 1:
        pairs = [(0, 0)]
    else:
        for i in range(k):
            for j in range(i + 1, k):
                pairs.append((i, j))
        rng.shuffle(pairs)
        pairs = pairs[: min(len(pairs), 24)]

    def _rank_ops(ind: Individual, partner_tuple: Optional[Tuple[List[int], List[int], List[int]]]) -> List[int]:
        if policy_model is None:
            order = list(range(len(OPERATOR_NAMES)))
            rng.shuffle(order)
            return order
        st_vec = encode_state_vector(
            instance,
            ind.os_vec,
            ind.ms_vec,
            ind.vs_vec,
            use_summary_features=enhanced_flag,
            obj=ind.obj,
            front_bounds=front_bounds,
            partner=partner_tuple,
        )
        probs = policy_model.predict_batch_probs([st_vec])[0].tolist()
        return _sample_ranked_ops(probs, prob_temperature, rng)

    generated: List[Individual] = []
    patience = max(1, int(switch_patience))
    for idx1, idx2 in pairs:
        if time.perf_counter() >= deadline:
            break
        for cur_idx, part_idx in ((idx1, idx2), (idx2, idx1)):
            if time.perf_counter() >= deadline:
                break
            cur = nd_pop[cur_idx]
            partner = nd_pop[part_idx]
            b_tuple = (partner.os_vec, partner.ms_vec, partner.vs_vec) if partner is not cur else None

            if search_mode == "vns":
                # 论文 Section V-E 消融对照 MPEA-VNS：按 6 大邻域顺序轮询，改进则重置回 k=0，否则进下一邻域
                active = cur
                nb_idx = 0
                for _ in range(trials):
                    if time.perf_counter() >= deadline:
                        break
                    op_usage[OPERATOR_NAMES[nb_idx]] += 1
                    a_tuple = (active.os_vec, active.ms_vec, active.vs_vec)
                    no, nm, nv = apply_il_operator(nb_idx, instance, a_tuple, b_tuple, rng)
                    sch = decode_three_level(instance, no, nm, nv, record_events=False)
                    cand = Individual(no, nm, nv, sch.cmax, sch.tec)
                    generated.append(cand)
                    if dominates(cand.obj, active.obj):
                        active = cand
                        nb_idx = 0
                    else:
                        nb_idx = (nb_idx + 1) % len(OPERATOR_NAMES)
                continue

            if search_mode == "il" and use_ranked_switching and policy_model is not None:
                # V2-R1 改进：按 MLP 输出概率无放回加权排序；连续 patience 次无改进顺延切换下一算子
                # （既优先试探高置信算子，又保证停滞时覆盖全部 6 邻域不饿死交叉算子）；支配改进时刷新优先级。
                active = cur
                ranked_ops = _rank_ops(active, b_tuple)
                rank_pos = 0
                stag = 0
                n_ops = len(OPERATOR_NAMES)
                for _ in range(trials):
                    if time.perf_counter() >= deadline:
                        break
                    op_idx = ranked_ops[rank_pos]
                    op_usage[OPERATOR_NAMES[op_idx]] += 1
                    a_tuple = (active.os_vec, active.ms_vec, active.vs_vec)
                    no, nm, nv = apply_il_operator(op_idx, instance, a_tuple, b_tuple, rng)
                    sch = decode_three_level(instance, no, nm, nv, record_events=False)
                    cand = Individual(no, nm, nv, sch.cmax, sch.tec)
                    generated.append(cand)
                    c_obj = cand.obj
                    if dominates(c_obj, active.obj):
                        active = cand
                        archive_objs = [ao for ao in archive_objs if not dominates(c_obj, ao)]
                        archive_objs.append(c_obj)
                        ranked_ops = _rank_ops(active, b_tuple)
                        rank_pos = 0
                        stag = 0
                    else:
                        is_new_nd = (not any(dominates(ao, c_obj) for ao in archive_objs)) and (
                            c_obj not in archive_objs
                        )
                        if is_new_nd:
                            archive_objs = [ao for ao in archive_objs if not dominates(c_obj, ao)]
                            archive_objs.append(c_obj)
                            if len(archive_objs) > 120:
                                archive_objs = archive_objs[-120:]
                            stag = 0
                        else:
                            stag += 1
                            if stag >= patience:
                                rank_pos = (rank_pos + 1) % n_ops
                                stag = 0
                continue

            if search_mode == "il" and batch_probs is not None:
                # 论文 Fig. 12 & Algorithm 3 Line 4：按预训练 MLP 输出的 Softmax 概率分布选择 1 个搜索算子
                probs = batch_probs[cur_idx]
                op_idx = rng.choices(range(len(OPERATOR_NAMES)), weights=probs, k=1)[0]
            else:
                # 论文 Section V-E 消融对照 MPEA-S：均匀随机选择 1 个算子
                op_idx = rng.randrange(len(OPERATOR_NAMES))

            op_usage[OPERATOR_NAMES[op_idx]] += 1
            active = cur
            for _ in range(trials):
                if time.perf_counter() >= deadline:
                    break
                a_tuple = (active.os_vec, active.ms_vec, active.vs_vec)
                no, nm, nv = apply_il_operator(op_idx, instance, a_tuple, b_tuple, rng)
                sch = decode_three_level(instance, no, nm, nv, record_events=False)
                cand = Individual(no, nm, nv, sch.cmax, sch.tec)
                generated.append(cand)
                if dominates(cand.obj, active.obj):
                    active = cand

    return extract_pareto_front(nd_pop + generated, get_obj=lambda x: x.obj)


def run_ilmpea(
    instance: ProblemInstance,
    time_budget_sec: Optional[float] = None,
    config: Optional[ILMPEAConfig] = None,
    seed: int = 42,
    policy_model: Optional[OperatorPolicyMLP] = None,
    search_mode: str = "il",  # "il" (ILMPEA) | "random" (MPEA-S) | "vns" (MPEA-VNS) | "none" (MPEA)
    algo_label: Optional[str] = None,
    bc_time_overhead_sec: float = 0.0,
) -> AlgorithmRunResult:
    """
    严格对齐论文 Section IV-B 的 ILMPEA（及消融变体 MPEA / MPEA-S / MPEA-VNS）：
    - Makespan / TEC / Knowledge 三种群均维持完整 Np 规模并每代同步进化
    - 若未传入预训练权重，则在独立扰动算例上自动离线训练并计入总时间预算；
      若传入预加载权重与 bc_time_overhead_sec，亦严格从总时间预算中扣除离线训练开销保证对比公平！
    """
    cfg = config or ILMPEAConfig()
    rng = random.Random(seed)
    total_budget = float(time_budget_sec if time_budget_sec is not None else 2.0 * instance.total_ops)

    t_start = time.perf_counter()
    il_train_sec = 0.0

    # 离线行为克隆训练（若未预先加载 checkpoint）
    if search_mode == "il" and policy_model is None:
        t_il0 = time.perf_counter()
        policy_model, _ = train_policy_network(
            ref_instance=instance,
            num_samples=cfg.expert_samples,
            batch_size=cfg.bc_batch_size,
            epochs=cfg.bc_epochs,
            lr=cfg.bc_lr,
            seed=seed,
        )
        il_train_sec = round(time.perf_counter() - t_il0, 3)
        effective_budget = total_budget
    elif search_mode == "il" and bc_time_overhead_sec > 0.0:
        # 严格对齐论文公平口径：将离线造样本 + 训练耗时计入总时间预算（至少保留 30% 时间执行进化）
        il_train_sec = round(bc_time_overhead_sec, 3)
        effective_budget = max(total_budget * 0.30, total_budget - bc_time_overhead_sec)
    else:
        effective_budget = total_budget

    deadline = t_start + effective_budget

    # Step 1: 初始化 Makespan & TEC 种群（各 Np），并首次融合生成 Knowledge 种群（Np）
    pop_m = _init_one_level_pop(instance, cfg.population_size, "makespan", rng)
    pop_t = _init_one_level_pop(instance, cfg.population_size, "tec", rng)
    fused_init = _knowledge_fusion(instance, pop_m, pop_t, cfg.population_size, rng)
    pop_k = nsga2_environmental_selection(
        fused_init + pop_m + pop_t, get_obj=lambda x: x.obj, target_size=cfg.population_size
    )

    nd_pop = extract_pareto_front(pop_m + pop_t + pop_k, get_obj=lambda x: x.obj)
    op_usage = {name: 0 for name in OPERATOR_NAMES}

    # 5 等分时间节点快照（复现论文 Fig. 19 收敛曲线）
    checkpoints = [t_start + effective_budget * (i / 5.0) for i in range(1, 6)]
    interval_fronts: List[List[Tuple[float, float]]] = []
    next_cp = 0

    gen = 0
    while time.perf_counter() < deadline:
        gen += 1

        # Step 2: Knowledge Fusion (每 Ft 代保留精英并融合两端最新知识)
        if gen % cfg.fusion_interval == 0:
            fused = _knowledge_fusion(instance, pop_m, pop_t, cfg.population_size, rng)
            pop_k = nsga2_environmental_selection(
                pop_k + fused + nd_pop, get_obj=lambda x: x.obj, target_size=cfg.population_size
            )

        # Step 3 & 4: 三座岛严格按论文每代同步进化
        pop_m = _evolve_single_obj_pop(instance, pop_m, "makespan", cfg.crossover_prob, rng, deadline)
        if time.perf_counter() >= deadline:
            break
        pop_t = _evolve_single_obj_pop(instance, pop_t, "tec", cfg.crossover_prob, rng, deadline)
        if time.perf_counter() >= deadline:
            break
        pop_k = _evolve_knowledge_pop(instance, pop_k, cfg.crossover_prob, rng, deadline)

        # Step 5: Knowledge Transfer (合并三岛更新精英库)
        nd_pop = extract_pareto_front(nd_pop + pop_m + pop_t + pop_k, get_obj=lambda x: x.obj)

        # Step 6: IL-Assisted Cooperative Search (每 St 代)
        if search_mode in ("il", "random", "vns") and gen % cfg.search_interval == 0 and time.perf_counter() < deadline:
            nd_pop = _cooperative_search(
                instance=instance,
                nd_pop=nd_pop,
                search_mode=search_mode,
                policy_model=policy_model,
                trials=cfg.search_trials,
                deadline=deadline,
                rng=rng,
                op_usage=op_usage,
                use_enhanced_state=cfg.use_enhanced_state,
                use_ranked_switching=cfg.use_ranked_switching,
                switch_patience=cfg.switch_patience,
                prob_temperature=cfg.prob_temperature,
            )
            pop_k = nsga2_environmental_selection(
                pop_k + nd_pop, get_obj=lambda x: x.obj, target_size=cfg.population_size
            )

        # 记录经过的时间节点快照
        now = time.perf_counter()
        while next_cp < 5 and now >= checkpoints[next_cp]:
            interval_fronts.append([ind.obj for ind in nd_pop])
            next_cp += 1

    # 补齐剩余时间快照（确保恒为 5 个区间）
    while len(interval_fronts) < 5:
        interval_fronts.append([ind.obj for ind in nd_pop])

    label = algo_label or {"il": "ILMPEA", "random": "MPEA-S", "vns": "MPEA-VNS", "none": "MPEA"}[search_mode]
    return AlgorithmRunResult(
        algorithm=label,
        instance_name=instance.name,
        seed=seed,
        runtime_sec=round(time.perf_counter() - t_start, 3),
        generations=gen,
        il_train_sec=il_train_sec,
        pareto_individuals=nd_pop,
        pareto_objectives=[ind.obj for ind in nd_pop],
        interval_fronts=interval_fronts[:5],
        operator_usage=op_usage,
    )
