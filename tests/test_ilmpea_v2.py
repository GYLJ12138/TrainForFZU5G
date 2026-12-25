"""
ILMPEA V2（方案 B）单元测试：
1. LayerNorm 策略网络的纯 NumPy 前向推理与 PyTorch forward() 数值一致（误差 < 1e-5）；
2. 10 维轻量级解状态摘要特征维度正确且全部归一化在 [0, 1]；
3. 软目标行为克隆训练 + checkpoint 保存/加载还原；
4. V2 策略排序停滞自适应协同搜索端到端正常运行并严格扣除 bc_t。
"""
from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from src.algorithms.ilmpea import ILMPEAConfig, run_ilmpea
from src.core.decoder import decode_one_level
from src.imitation.behavior_cloning import (
    SUMMARY_FEATURE_DIM,
    encode_state_vector,
    load_policy_checkpoint,
    save_policy_checkpoint,
    train_policy_network,
)
from src.imitation.policy_net import OperatorPolicyMLP
from src.models.instance import generate_textile_suite


def test_layernorm_numpy_matches_torch() -> None:
    torch.manual_seed(7)
    model = OperatorPolicyMLP(input_dim=34, num_actions=6, hidden_dims=(64, 32), use_layernorm=True)
    model.eval()
    model.invalidate_np_cache()

    x = torch.randn(12, 34)
    with torch.no_grad():
        pt_probs = F.softmax(model(x), dim=-1).numpy()
    np_probs = model.predict_batch_probs(x.numpy())
    max_diff = float(np.max(np.abs(pt_probs - np_probs)))
    assert max_diff < 1e-5, f"LayerNorm NumPy/PyTorch max diff too large: {max_diff}"


def test_enhanced_state_vector_bounds() -> None:
    inst = generate_textile_suite()[0]
    rng = random.Random(42)
    os1 = inst.base_os_template()
    rng.shuffle(os1)
    sch1 = decode_one_level(inst, os1, objective_mode="makespan", record_events=False)

    os2 = inst.base_os_template()
    rng.shuffle(os2)
    sch2 = decode_one_level(inst, os2, objective_mode="tec", record_events=False)

    plain = encode_state_vector(inst, sch1.os_vec, sch1.ms_vec, sch1.vs_vec)
    assert len(plain) == 3 * inst.total_ops

    enh = encode_state_vector(
        inst,
        sch1.os_vec,
        sch1.ms_vec,
        sch1.vs_vec,
        use_summary_features=True,
        obj=(sch1.cmax, sch1.tec),
        front_bounds=(min(sch1.cmax, sch2.cmax), max(sch1.cmax, sch2.cmax), min(sch1.tec, sch2.tec), max(sch1.tec, sch2.tec)),
        partner=(sch2.os_vec, sch2.ms_vec, sch2.vs_vec),
    )
    assert len(enh) == 3 * inst.total_ops + SUMMARY_FEATURE_DIM
    assert all(0.0 <= v <= 1.0 for v in enh), f"Feature out of [0,1]: {min(enh)}, {max(enh)}"


def test_v2_soft_bc_checkpoint_and_ranked_ilmpea(tmp_path: Path) -> None:
    inst = generate_textile_suite()[0]
    model, report = train_policy_network(
        ref_instance=inst,
        num_samples=96,
        batch_size=32,
        epochs=15,
        lr=2e-3,
        hidden_dims=(128, 64),
        seed=42,
        use_summary_features=True,
        soft_targets=True,
        use_layernorm=True,
        trials_per_op=2,
    )
    assert report.input_dim == 3 * inst.total_ops + SUMMARY_FEATURE_DIM
    assert report.use_summary_features is True
    assert report.soft_targets is True
    assert report.use_layernorm is True
    assert report.top2_acc >= report.train_acc

    ckpt_path = tmp_path / "test_v2_bc.pt"
    save_policy_checkpoint(model, report, ckpt_path)
    loaded, loaded_rep = load_policy_checkpoint(ckpt_path)
    assert loaded.use_layernorm is True
    assert loaded.input_dim == report.input_dim
    assert loaded_rep["use_summary_features"] is True

    cfg = ILMPEAConfig(
        population_size=24,
        fusion_interval=6,
        search_interval=2,
        search_trials=12,
        use_enhanced_state=True,
        use_ranked_switching=True,
        switch_patience=3,
    )
    res = run_ilmpea(
        inst,
        time_budget_sec=2.0,
        config=cfg,
        seed=42,
        policy_model=loaded,
        search_mode="il",
        algo_label="ILMPEA-V2",
        bc_time_overhead_sec=report.data_gen_sec + report.train_sec,
    )
    assert res.algorithm == "ILMPEA-V2"
    assert len(res.pareto_objectives) >= 1
    assert sum(res.operator_usage.values()) > 0
    assert res.il_train_sec > 0.0
