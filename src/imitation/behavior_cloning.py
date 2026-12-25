"""
行为克隆（Behavior Cloning）离线专家数据生成与模型训练模块（对应论文 Section IV-F-3, Fig. 12）。

严格防作弊机制：
- 对每个测试算例，调用 generate_perturbed_training_instance() 扰动可选机器与加工时间，
  只在独立的“模拟训练算例”上通过局部搜索收集 (state, expert_action) 样本，
  绝不使用测试算例本身做监督训练！

向后兼容说明：
- 默认参数完全对齐原版（3*No 输入、hard label、DataLoader、Adam lr=1e-4、20 epochs）；
- V2 改进开关（use_summary_features=True, soft_targets=True, use_layernorm=True）
  在原 3*No 后拼接 10 维轻量级解状态摘要特征，构造软目标增益分布，并用零 DataLoader
  内存张量切片 + AdamW + CosineAnnealingLR 加速收敛。
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, TensorDataset

from src.core.decoder import decode_one_level, decode_three_level
from src.core.nondominated import dominates
from src.core.operators import OPERATOR_NAMES, apply_il_operator, pox_crossover, uc_crossover
from src.imitation.policy_net import OperatorPolicyMLP
from src.models.instance import ProblemInstance, generate_perturbed_training_instance

SUMMARY_FEATURE_DIM = 10

_PROFILE_CACHE: Dict[int, Dict[str, object]] = {}


def _get_op_choice_profiles(instance: ProblemInstance) -> Dict[str, object]:
    """缓存每个工序的最快/最省电机台选择与选项 (mid, pt)，避免状态编码重复扫描。"""
    key = id(instance)
    cached = _PROFILE_CACHE.get(key)
    if cached is not None and cached.get("total_ops") == instance.total_ops and cached.get("name") == instance.name:
        return cached

    fastest_choices: List[int] = []
    greenest_choices: List[int] = []
    is_flex: List[bool] = []
    opt_mid_pt: List[List[Tuple[int, float]]] = []
    machine_idx_map = {m.machine_id: idx for idx, m in enumerate(instance.machines)}

    for op in instance.all_ops:
        opts = op.options
        is_flex.append(len(opts) > 1)
        f_idx = min(range(len(opts)), key=lambda i: opts[i][1]) + 1
        g_idx = min(range(len(opts)), key=lambda i: opts[i][1] * opts[i][2]) + 1
        fastest_choices.append(f_idx)
        greenest_choices.append(g_idx)
        opt_mid_pt.append([(machine_idx_map.get(o[0], 0), float(o[1])) for o in opts])

    profile: Dict[str, object] = {
        "name": instance.name,
        "total_ops": instance.total_ops,
        "n_flex": max(1, sum(1 for x in is_flex if x)),
        "is_flex": is_flex,
        "fastest": fastest_choices,
        "greenest": greenest_choices,
        "opt_mid_pt": opt_mid_pt,
        "n_machines": max(1, len(instance.machines)),
        "n_agvs": max(1, instance.num_agvs),
    }
    if len(_PROFILE_CACHE) > 64:
        _PROFILE_CACHE.clear()
    _PROFILE_CACHE[key] = profile
    return profile


@dataclass
class BCTrainReport:
    instance_name: str
    train_instance_name: str
    num_samples: int
    input_dim: int
    epochs: int
    final_loss: float
    train_acc: float
    action_counts: Dict[str, int]
    data_gen_sec: float
    train_sec: float
    top2_acc: float = 0.0
    use_summary_features: bool = False
    soft_targets: bool = False
    use_layernorm: bool = False


def encode_state_vector(
    instance: ProblemInstance,
    os_vec: Sequence[int],
    ms_vec: Sequence[int],
    vs_vec: Sequence[int],
    *,
    use_summary_features: bool = False,
    obj: Optional[Tuple[float, float]] = None,
    front_bounds: Optional[Tuple[float, float, float, float]] = None,
    partner: Optional[Tuple[Sequence[int], Sequence[int], Sequence[int]]] = None,
) -> List[float]:
    """
    将 OS + MS + VS 拼接并归一化到 [0, 1]；
    当 use_summary_features=True 时追加 10 维领域摘要特征（全部归一化到 [0, 1]）。
    """
    max_j = float(max(1, instance.num_jobs))
    max_v = float(max(1, instance.num_agvs))
    total_ops = instance.total_ops
    norm_os = [x / max_j for x in os_vec]
    norm_ms = [
        ms_vec[g] / float(max(1, len(instance.all_ops[g].options)))
        for g in range(total_ops)
    ]
    norm_vs = [x / max_v for x in vs_vec]
    base = norm_os + norm_ms + norm_vs
    if not use_summary_features:
        return base

    # 1-3: 当前解在前沿中的相对目标位置与快慢/能耗偏向
    if obj is not None and front_bounds is not None:
        c_min, c_max, t_min, t_max = front_bounds
        norm_c = min(1.0, max(0.0, (float(obj[0]) - c_min) / max(1e-6, c_max - c_min)))
        norm_t = min(1.0, max(0.0, (float(obj[1]) - t_min) / max(1e-6, t_max - t_min)))
    else:
        norm_c, norm_t = 0.5, 0.5
    tradeoff_bias = min(1.0, max(0.0, 0.5 + 0.5 * (norm_c - norm_t)))

    # 4-7: 机台选择偏向、机台负荷 CV、AGV 分配 CV
    prof = _get_op_choice_profiles(instance)
    is_flex = prof["is_flex"]  # type: ignore[assignment]
    fastest = prof["fastest"]  # type: ignore[assignment]
    greenest = prof["greenest"]  # type: ignore[assignment]
    opt_mid_pt = prof["opt_mid_pt"]  # type: ignore[assignment]
    n_flex = int(prof["n_flex"])  # type: ignore[arg-type]
    n_machines = int(prof["n_machines"])  # type: ignore[arg-type]
    n_agvs = int(prof["n_agvs"])  # type: ignore[arg-type]

    fast_cnt = 0
    eco_cnt = 0
    m_loads = [0.0] * n_machines
    a_counts = [0.0] * n_agvs

    for g in range(total_ops):
        ch = int(ms_vec[g])
        if is_flex[g]:
            if ch == fastest[g]:
                fast_cnt += 1
            if ch == greenest[g]:
                eco_cnt += 1
        opts = opt_mid_pt[g]
        c_idx = max(0, min(len(opts) - 1, ch - 1))
        m_i, pt = opts[c_idx]
        m_loads[m_i] += pt
        a_i = max(0, min(n_agvs - 1, int(vs_vec[g]) - 1))
        a_counts[a_i] += 1.0

    fast_ms_ratio = fast_cnt / float(n_flex)
    eco_ms_ratio = eco_cnt / float(n_flex)

    m_mean = sum(m_loads) / float(n_machines)
    m_var = sum((x - m_mean) ** 2 for x in m_loads) / float(n_machines)
    machine_load_cv = min(1.0, math.sqrt(m_var) / max(1e-6, m_mean))

    if n_agvs > 1:
        a_mean = sum(a_counts) / float(n_agvs)
        a_var = sum((x - a_mean) ** 2 for x in a_counts) / float(n_agvs)
        agv_load_cv = min(1.0, math.sqrt(a_var) / max(1e-6, a_mean))
    else:
        agv_load_cv = 0.0

    # 8-10: 与伙伴解的 OS/MS/VS 差异率
    if partner is not None and total_ops > 0:
        p_os, p_ms, p_vs = partner
        denom = float(total_ops)
        os_diff = sum(1 for i in range(total_ops) if os_vec[i] != p_os[i]) / denom
        ms_diff = sum(1 for i in range(total_ops) if ms_vec[i] != p_ms[i]) / denom
        vs_diff = sum(1 for i in range(total_ops) if vs_vec[i] != p_vs[i]) / denom
    else:
        os_diff, ms_diff, vs_diff = 0.5, 0.5, 0.5

    return base + [
        norm_c,
        norm_t,
        tradeoff_bias,
        fast_ms_ratio,
        eco_ms_ratio,
        machine_load_cv,
        agv_load_cv,
        os_diff,
        ms_diff,
        vs_diff,
    ]


def _pool_front_bounds(pool: Sequence[Tuple[List[int], List[int], List[int], Tuple[float, float]]]) -> Tuple[float, float, float, float]:
    cs = [p[3][0] for p in pool]
    ts = [p[3][1] for p in pool]
    return (min(cs), max(cs), min(ts), max(ts))


def _build_soft_target(op_gains: Sequence[float], temperature: float = 0.25, smooth_eps: float = 0.02) -> List[float]:
    """将 6 个算子的正增益归一化为软概率标签，消除硬 one-hot 标签噪声。"""
    n_ops = len(op_gains)
    max_g = max(op_gains)
    if max_g <= 0.0:
        return [1.0 / n_ops] * n_ops
    exps = [
        math.exp((g / max_g) / max(1e-6, temperature)) if g > 0.0 else 0.0
        for g in op_gains
    ]
    total = sum(exps)
    if total <= 0.0:
        return [1.0 / n_ops] * n_ops
    u = smooth_eps / n_ops
    return [(1.0 - smooth_eps) * (v / total) + u for v in exps]


def generate_expert_dataset(
    ref_instance: ProblemInstance,
    num_samples: int = 1024,
    seed: int = 42,
    max_attempts: int = 12000,
    *,
    use_summary_features: bool = False,
    soft_targets: bool = False,
    trials_per_op: int = 3,
) -> Tuple[np.ndarray, np.ndarray, str, Dict[str, int], float]:
    """
    论文 Step 1 (Expert Knowledge Generation)：
    在微调后的独立训练算例上，通过局部搜索收集 num_samples=1024 条成功 (state, action) 样本。
    """
    t0 = time.perf_counter()
    rng = random.Random(seed)
    train_inst = generate_perturbed_training_instance(ref_instance, seed=seed + 777)

    states: List[List[float]] = []
    actions_hard: List[int] = []
    actions_soft: List[List[float]] = []
    action_counts = {name: 0 for name in OPERATOR_NAMES}

    pool_size = 30
    pool: List[Tuple[List[int], List[int], List[int], Tuple[float, float]]] = []
    base_os = train_inst.base_os_template()
    for i in range(pool_size):
        os_v = list(base_os)
        rng.shuffle(os_v)
        if i < 10:
            sch = decode_one_level(train_inst, os_v, objective_mode="makespan", record_events=False)
            pool.append((sch.os_vec, sch.ms_vec, sch.vs_vec, (sch.cmax, sch.tec)))
        elif i < 20:
            sch = decode_one_level(train_inst, os_v, objective_mode="tec", record_events=False)
            pool.append((sch.os_vec, sch.ms_vec, sch.vs_vec, (sch.cmax, sch.tec)))
        else:
            p1, p2 = pool[rng.randrange(10)], pool[10 + rng.randrange(10)]
            o1, _ = pox_crossover(p1[0], p2[0], train_inst.num_jobs, rng)
            m1, _ = uc_crossover(p1[1], p2[1], rng)
            v1, _ = uc_crossover(p1[2], p2[2], rng)
            sch = decode_three_level(train_inst, o1, m1, v1, record_events=False)
            pool.append((o1, m1, v1, (sch.cmax, sch.tec)))

    archive_objs: List[Tuple[float, float]] = [p[3] for p in pool]
    n_ops = len(OPERATOR_NAMES)
    k_trials = max(1, int(trials_per_op))

    attempts = 0
    while len(states) < num_samples and attempts < max_attempts:
        attempts += 1
        idx_a = rng.randrange(len(pool))
        idx_b = rng.randrange(len(pool))
        if idx_b == idx_a and len(pool) > 1:
            idx_b = (idx_a + 1) % len(pool)

        os_a, ms_a, vs_a, obj_a = pool[idx_a]
        os_b, ms_b, vs_b, _ = pool[idx_b]

        best_op = -1
        best_gain = 0.0
        best_cand = None
        op_gains = [0.0] * n_ops

        c_a, t_a = obj_a
        for op_idx in range(n_ops):
            for _ in range(k_trials):
                no, nm, nv = apply_il_operator(op_idx, train_inst, (os_a, ms_a, vs_a), (os_b, ms_b, vs_b), rng)
                sch_new = decode_three_level(train_inst, no, nm, nv, record_events=False)
                obj_new = (sch_new.cmax, sch_new.tec)

                is_dom = dominates(obj_new, obj_a)
                is_new_nd = (not any(dominates(ao, obj_new) for ao in archive_objs)) and (
                    obj_new not in archive_objs
                )
                if is_dom or is_new_nd:
                    rel_c = (c_a - obj_new[0]) / max(1.0, c_a)
                    rel_t = (t_a - obj_new[1]) / max(1.0, t_a)
                    gain = rel_c + rel_t + (0.10 if is_dom else 0.01)
                    if gain > op_gains[op_idx]:
                        op_gains[op_idx] = gain
                    if gain > best_gain:
                        best_gain = gain
                        best_op = op_idx
                        best_cand = (no, nm, nv, obj_new, is_new_nd)

        if best_op >= 0 and best_cand is not None:
            no, nm, nv, obj_new, is_new_nd = best_cand
            bounds = _pool_front_bounds(pool) if use_summary_features else None
            states.append(
                encode_state_vector(
                    train_inst,
                    os_a,
                    ms_a,
                    vs_a,
                    use_summary_features=use_summary_features,
                    obj=obj_a,
                    front_bounds=bounds,
                    partner=(os_b, ms_b, vs_b) if use_summary_features else None,
                )
            )
            if soft_targets:
                actions_soft.append(_build_soft_target(op_gains))
            else:
                actions_hard.append(best_op)
            action_counts[OPERATOR_NAMES[best_op]] += 1
            pool[idx_a] = (no, nm, nv, obj_new)
            if is_new_nd:
                archive_objs = [ao for ao in archive_objs if not dominates(obj_new, ao)]
                archive_objs.append(obj_new)
                if len(archive_objs) > 60:
                    archive_objs = archive_objs[-60:]
            improved = True
        else:
            improved = False

        if not improved and attempts % 25 == 0:
            os_v = list(base_os)
            rng.shuffle(os_v)
            m_mode = "makespan" if rng.random() < 0.5 else "tec"
            sch = decode_one_level(train_inst, os_v, objective_mode=m_mode, record_events=False)
            pool[rng.randrange(len(pool))] = (sch.os_vec, sch.ms_vec, sch.vs_vec, (sch.cmax, sch.tec))

    while len(states) < num_samples and states:
        pick = rng.randrange(len(states))
        states.append(states[pick])
        if soft_targets:
            actions_soft.append(actions_soft[pick])
        else:
            actions_hard.append(actions_hard[pick])

    elapsed = round(time.perf_counter() - t0, 3)
    y_arr = (
        np.asarray(actions_soft, dtype=np.float32)
        if soft_targets
        else np.asarray(actions_hard, dtype=np.int64)
    )
    return (
        np.asarray(states, dtype=np.float32),
        y_arr,
        train_inst.name,
        action_counts,
        elapsed,
    )


def train_policy_network(
    ref_instance: ProblemInstance,
    num_samples: int = 1024,
    batch_size: int = 32,
    epochs: int = 20,
    lr: float = 1e-4,
    hidden_dims: Sequence[int] = (512, 256, 128, 64),
    dropout: float = 0.0,
    seed: int = 42,
    *,
    use_summary_features: bool = False,
    soft_targets: bool = False,
    use_layernorm: bool = False,
    trials_per_op: int = 3,
) -> Tuple[OperatorPolicyMLP, BCTrainReport]:
    """
    离线行为克隆训练：
    - 默认模式严格对齐原论文（3*No 输入、hard label、DataLoader、Adam lr=1e-4、20 epochs）
    - V2 模式（soft_targets=True）去掉 DataLoader 调度开销，使用内存张量切片 + AdamW + CosineAnnealingLR。
    """
    torch.manual_seed(seed)
    np.random.seed(seed)

    X_np, y_np, train_name, action_counts, gen_sec = generate_expert_dataset(
        ref_instance=ref_instance,
        num_samples=num_samples,
        seed=seed,
        use_summary_features=use_summary_features,
        soft_targets=soft_targets,
        trials_per_op=trials_per_op,
    )

    t0 = time.perf_counter()
    input_dim = X_np.shape[1]
    model = OperatorPolicyMLP(
        input_dim=input_dim,
        num_actions=len(OPERATOR_NAMES),
        hidden_dims=hidden_dims,
        dropout=dropout,
        use_layernorm=use_layernorm,
    )

    X_all = torch.from_numpy(X_np)
    y_all = torch.from_numpy(y_np)
    n_total = len(y_np)
    final_loss = 0.0

    if soft_targets:
        optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, epochs))
        model.train()
        for _ in range(epochs):
            perm = torch.randperm(n_total)
            epoch_loss = 0.0
            for start in range(0, n_total, batch_size):
                idx = perm[start : start + batch_size]
                bx = X_all[idx]
                by = y_all[idx]
                optimizer.zero_grad(set_to_none=True)
                log_p = F.log_softmax(model(bx), dim=-1)
                loss = -(by * log_p).sum(dim=-1).mean()
                loss.backward()
                optimizer.step()
                epoch_loss += float(loss.item()) * bx.size(0)
            scheduler.step()
            final_loss = epoch_loss / max(1, n_total)
    else:
        optimizer = torch.optim.Adam(model.parameters(), lr=lr)
        criterion = nn.CrossEntropyLoss()
        loader = DataLoader(TensorDataset(X_all, y_all), batch_size=batch_size, shuffle=True)
        model.train()
        for _ in range(epochs):
            epoch_loss = 0.0
            for bx, by in loader:
                optimizer.zero_grad()
                logits = model(bx)
                loss = criterion(logits, by)
                loss.backward()
                optimizer.step()
                epoch_loss += float(loss.item()) * bx.size(0)
            final_loss = epoch_loss / max(1, n_total)

    model.eval()
    model.invalidate_np_cache()
    with torch.no_grad():
        logits_all = model(X_all).numpy()
        y_true = y_np.argmax(axis=-1) if soft_targets else y_np
        preds_top1 = logits_all.argmax(axis=-1)
        acc = float((preds_top1 == y_true).mean())
        top2 = np.argpartition(logits_all, -2, axis=-1)[:, -2:]
        top2_acc = float(np.any(top2 == y_true[:, None], axis=-1).mean())

    train_sec = round(time.perf_counter() - t0, 3)
    report = BCTrainReport(
        instance_name=ref_instance.name,
        train_instance_name=train_name,
        num_samples=int(n_total),
        input_dim=int(input_dim),
        epochs=epochs,
        final_loss=round(final_loss, 4),
        train_acc=round(acc, 4),
        action_counts=action_counts,
        data_gen_sec=gen_sec,
        train_sec=train_sec,
        top2_acc=round(top2_acc, 4),
        use_summary_features=bool(use_summary_features),
        soft_targets=bool(soft_targets),
        use_layernorm=bool(use_layernorm),
    )
    return model, report


def save_policy_checkpoint(model: OperatorPolicyMLP, report: BCTrainReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "input_dim": model.input_dim,
            "num_actions": model.num_actions,
            "hidden_dims": model.hidden_dims,
            "dropout": model.dropout_rate,
            "use_layernorm": model.use_layernorm,
            "use_summary_features": report.use_summary_features,
            "state_dict": model.state_dict(),
            "report": report.__dict__,
        },
        str(path),
    )


def load_policy_checkpoint(path: Path) -> Tuple[OperatorPolicyMLP, Dict]:
    ckpt = torch.load(str(path), map_location="cpu", weights_only=False)
    model = OperatorPolicyMLP(
        input_dim=ckpt["input_dim"],
        num_actions=ckpt["num_actions"],
        hidden_dims=ckpt["hidden_dims"],
        dropout=ckpt.get("dropout", 0.0),
        use_layernorm=bool(ckpt.get("use_layernorm", False)),
    )
    model.load_state_dict(ckpt["state_dict"])
    model.eval()
    model.invalidate_np_cache()
    report = dict(ckpt.get("report", {}))
    report.setdefault("use_summary_features", bool(ckpt.get("use_summary_features", False)))
    return model, report
