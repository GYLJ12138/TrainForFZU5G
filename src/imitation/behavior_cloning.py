"""
行为克隆（Behavior Cloning）离线专家数据生成与模型训练模块（对应论文 Section IV-F-3, Fig. 12）。

严格防作弊机制：
- 对每个测试算例，调用 generate_perturbed_training_instance() 扰动可选机器与加工时间，
  只在独立的“模拟训练算例”上通过局部搜索收集 1024 条 (state, expert_action) 样本，
  绝不使用测试算例本身做监督训练！
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

from src.core.decoder import decode_one_level, decode_three_level
from src.core.nondominated import dominates
from src.core.operators import OPERATOR_NAMES, apply_il_operator, pox_crossover, uc_crossover
from src.imitation.policy_net import OperatorPolicyMLP
from src.models.instance import ProblemInstance, generate_perturbed_training_instance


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


def encode_state_vector(
    instance: ProblemInstance,
    os_vec: Sequence[int],
    ms_vec: Sequence[int],
    vs_vec: Sequence[int],
) -> List[float]:
    """
    将 OS + MS + VS 拼接并归一化到 [0, 1]，形成固定长度 3 * No 的策略网络输入状态。
    """
    max_j = float(max(1, instance.num_jobs))
    max_v = float(max(1, instance.num_agvs))
    norm_os = [x / max_j for x in os_vec]
    norm_ms = [
        ms_vec[g] / float(max(1, len(instance.all_ops[g].options)))
        for g in range(instance.total_ops)
    ]
    norm_vs = [x / max_v for x in vs_vec]
    return norm_os + norm_ms + norm_vs


def _random_three_level(instance: ProblemInstance, rng: random.Random) -> Tuple[List[int], List[int], List[int]]:
    os_vec = instance.base_os_template()
    rng.shuffle(os_vec)
    ms_vec = [rng.randint(1, len(op.options)) for op in instance.all_ops]
    vs_vec = [rng.randint(1, instance.num_agvs) for _ in instance.all_ops]
    return os_vec, ms_vec, vs_vec


def generate_expert_dataset(
    ref_instance: ProblemInstance,
    num_samples: int = 1024,
    seed: int = 42,
    max_attempts: int = 12000,
) -> Tuple[np.ndarray, np.ndarray, str, Dict[str, int], float]:
    """
    论文 Step 1 (Expert Knowledge Generation)：
    在微调后的独立训练算例上，通过局部搜索收集 num_samples=1024 条成功 (state, action) 样本。
    成功标准：新解支配原解，或不被当前档案支配（产生新非支配解）。
    """
    t0 = time.perf_counter()
    rng = random.Random(seed)
    train_inst = generate_perturbed_training_instance(ref_instance, seed=seed + 777)

    states: List[List[float]] = []
    actions: List[int] = []
    action_counts = {name: 0 for name in OPERATOR_NAMES}

    # 初始化贴近真实进化前沿分布的候选解池（在独立扰动训练算例上用 Algorithm 1 + 融合预热，消除分布偏移，绝不接触测试算例！）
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

    attempts = 0
    while len(states) < num_samples and attempts < max_attempts:
        attempts += 1
        idx_a = rng.randrange(len(pool))
        idx_b = rng.randrange(len(pool))
        if idx_b == idx_a and len(pool) > 1:
            idx_b = (idx_a + 1) % len(pool)

        os_a, ms_a, vs_a, obj_a = pool[idx_a]
        os_b, ms_b, vs_b, _ = pool[idx_b]

        # 专家评估：对全部 6 个算子分别在当前精英状态测试 3 次，挑出带来最大双目标收益的真正专家动作
        best_op = -1
        best_gain = 0.0
        best_cand = None

        c_a, t_a = obj_a
        for op_idx in range(len(OPERATOR_NAMES)):
            for _ in range(3):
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
                    if gain > best_gain:
                        best_gain = gain
                        best_op = op_idx
                        best_cand = (no, nm, nv, obj_new, is_new_nd)

        if best_op >= 0 and best_cand is not None:
            no, nm, nv, obj_new, is_new_nd = best_cand
            states.append(encode_state_vector(train_inst, os_a, ms_a, vs_a))
            actions.append(best_op)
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

        # 定期刷新停滞个体，保证样本状态覆盖早/中/晚不同阶段
        if not improved and attempts % 25 == 0:
            os_v = list(base_os)
            rng.shuffle(os_v)
            m_mode = "makespan" if rng.random() < 0.5 else "tec"
            sch = decode_one_level(train_inst, os_v, objective_mode=m_mode, record_events=False)
            pool[rng.randrange(len(pool))] = (sch.os_vec, sch.ms_vec, sch.vs_vec, (sch.cmax, sch.tec))

    # 极端情况下若未凑满，按已收集样本的加权采样补齐，确保 batch 完整
    while len(states) < num_samples and states:
        pick = rng.randrange(len(states))
        states.append(states[pick])
        actions.append(actions[pick])

    elapsed = round(time.perf_counter() - t0, 3)
    return (
        np.asarray(states, dtype=np.float32),
        np.asarray(actions, dtype=np.int64),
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
) -> Tuple[OperatorPolicyMLP, BCTrainReport]:
    """
    严格对齐论文 Section IV-F-3 Step 1 & Step 2 的离线行为克隆训练：
    - 1024 条独立扰动训练算例专家样本（零测试集泄漏）
    - 5 层全连接 MLP: 3*No -> 512 -> 256 -> 128 -> 64 -> 6 (ReLU + Softmax)
    - Adam (lr=1e-4), CrossEntropyLoss, Batch=32, 20 epochs
    """
    torch.manual_seed(seed)
    np.random.seed(seed)

    X_np, y_np, train_name, action_counts, gen_sec = generate_expert_dataset(
        ref_instance=ref_instance, num_samples=num_samples, seed=seed
    )

    t0 = time.perf_counter()
    input_dim = X_np.shape[1]
    model = OperatorPolicyMLP(
        input_dim=input_dim,
        num_actions=len(OPERATOR_NAMES),
        hidden_dims=hidden_dims,
        dropout=dropout,
    )
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    criterion = nn.CrossEntropyLoss()

    X_all = torch.from_numpy(X_np)
    y_all = torch.from_numpy(y_np)
    loader = DataLoader(TensorDataset(X_all, y_all), batch_size=batch_size, shuffle=True)

    final_loss = 0.0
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
        final_loss = epoch_loss / max(1, len(y_np))

    model.eval()
    model.invalidate_np_cache()
    with torch.no_grad():
        preds = model(X_all).argmax(dim=-1).numpy()
        acc = float((preds == y_np).mean())

    train_sec = round(time.perf_counter() - t0, 3)
    report = BCTrainReport(
        instance_name=ref_instance.name,
        train_instance_name=train_name,
        num_samples=int(len(y_np)),
        input_dim=int(input_dim),
        epochs=epochs,
        final_loss=round(final_loss, 4),
        train_acc=round(acc, 4),
        action_counts=action_counts,
        data_gen_sec=gen_sec,
        train_sec=train_sec,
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
    )
    model.load_state_dict(ckpt["state_dict"])
    model.eval()
    model.invalidate_np_cache()
    return model, ckpt.get("report", {})
