"""
单元测试 2：验证 POX、UC 以及模仿学习 6 大搜索算子（JBX, TPX, MPX, Swap, Reassign, Improve）
生成的编码 100% 合法（每个工件出现次数守恒、MS/VS 在合法范围内）。
"""
from __future__ import annotations

import random
from collections import Counter

from src.core.operators import (
    OPERATOR_NAMES,
    apply_il_operator,
    pox_crossover,
    uc_crossover,
)
from src.models.instance import generate_all_benchmark_instances


def _check_valid(inst, os_vec, ms_vec, vs_vec):
    expected_counts = Counter(inst.base_os_template())
    assert Counter(os_vec) == expected_counts, "OS 工序数量不守恒"
    assert len(ms_vec) == inst.total_ops
    assert len(vs_vec) == inst.total_ops
    for gidx, op in enumerate(inst.all_ops):
        assert 1 <= ms_vec[gidx] <= len(op.options)
        assert 1 <= vs_vec[gidx] <= inst.num_agvs


def test_all_crossover_and_il_operators_preserve_legality():
    rng = random.Random(123)
    inst = generate_all_benchmark_instances(base_seed=2026)[0]  # EM01

    os1 = inst.base_os_template()
    os2 = inst.base_os_template()
    rng.shuffle(os1)
    rng.shuffle(os2)

    ms1 = [rng.randint(1, len(op.options)) for op in inst.all_ops]
    ms2 = [rng.randint(1, len(op.options)) for op in inst.all_ops]
    vs1 = [rng.randint(1, inst.num_agvs) for _ in inst.all_ops]
    vs2 = [rng.randint(1, inst.num_agvs) for _ in inst.all_ops]

    o1, o2 = pox_crossover(os1, os2, inst.num_jobs, rng)
    m1, m2 = uc_crossover(ms1, ms2, rng)
    v1, v2 = uc_crossover(vs1, vs2, rng)
    _check_valid(inst, o1, m1, v1)
    _check_valid(inst, o2, m2, v2)

    for op_idx in range(len(OPERATOR_NAMES)):
        no, nm, nv = apply_il_operator(op_idx, inst, (os1, ms1, vs1), (os2, ms2, vs2), rng)
        _check_valid(inst, no, nm, nv)
