"""
单元测试 1：用论文 P4 Fig. 1 & P5 Fig. 2 的精确手工算例验证核心解码器。
硬性验收：Cmax == 40, PE == 64, IE == 77, TE == 84, TEC == 225（误差 < 1e-6）。
"""
from __future__ import annotations

import math

from src.core.decoder import decode_one_level, decode_three_level
from src.models.instance import build_fig1_instance


def test_fig1_exact_three_level_decoding():
    inst = build_fig1_instance()
    # Fig. 1 & Fig. 2 编码：
    # 固定工序顺序 [O11, O12, O21, O22]
    # options 中第 1 项分别是 M3(8,1.4), M1(14,1.8), M1(11,1.2), M2(9,1.6)
    os_vec = [2, 1, 1, 2]
    ms_vec = [1, 1, 1, 1]
    vs_vec = [1, 2, 2, 1]

    sch = decode_three_level(inst, os_vec, ms_vec, vs_vec, record_events=True)

    assert math.isclose(sch.cmax, 40.0, abs_tol=1e-6), f"Expected Cmax=40, got {sch.cmax}"
    assert math.isclose(sch.pe, 64.0, abs_tol=1e-6), f"Expected PE=64, got {sch.pe}"
    assert math.isclose(sch.ie, 77.0, abs_tol=1e-6), f"Expected IE=77, got {sch.ie}"
    assert math.isclose(sch.te, 84.0, abs_tol=1e-6), f"Expected TE=84, got {sch.te}"
    assert math.isclose(sch.tec, 225.0, abs_tol=1e-6), f"Expected TEC=225, got {sch.tec}"

    # 逐项核对 Fig. 2 中全部时间变量
    starts = {(e.job_id, e.op_index): e.start_time for e in sch.op_events}
    arrives = {(e.job_id, e.op_index): e.arrive_time for e in sch.op_events}
    assert starts == {(1, 1): 10.0, (1, 2): 26.0, (2, 1): 6.0, (2, 2): 26.0}
    assert arrives == {(1, 1): 10.0, (1, 2): 26.0, (2, 1): 6.0, (2, 2): 26.0}
    assert sch.machine_shutdown == {1: 40.0, 2: 35.0, 3: 18.0}
    assert sch.agv_endtime == {1: 26.0, 2: 26.0}
    assert sch.bottleneck_machine_id == 1


def test_fig1_one_level_writes_back_ms_vs():
    inst = build_fig1_instance()
    os_vec = [2, 1, 1, 2]
    sch_m = decode_one_level(inst, os_vec, objective_mode="makespan", record_events=True)
    sch_t = decode_one_level(inst, os_vec, objective_mode="tec", record_events=True)

    assert len(sch_m.ms_vec) == inst.total_ops
    assert len(sch_m.vs_vec) == inst.total_ops
    # 验证 Algorithm 1 反写出的 MS/VS 送入 Algorithm 2 得到完全一致的 (Cmax, TEC)
    sch_m2 = decode_three_level(inst, sch_m.os_vec, sch_m.ms_vec, sch_m.vs_vec)
    assert math.isclose(sch_m.cmax, sch_m2.cmax, abs_tol=1e-6)
    assert math.isclose(sch_m.tec, sch_m2.tec, abs_tol=1e-6)
    assert sch_t.tec > 0 and sch_t.cmax > 0
