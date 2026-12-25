"""
纺织车间 MES 2.0 第一批核心能力验证测试（隔离临时 SQLite 库）：
1. 24 小时峰谷分时电价（TOU）逐分钟精确积分校验；
2. 纺织色系梯度换型（深->浅大洗 > 同色换款 > 浅->深快洗）及拓扑前向无重叠校验；
3. 物料齐套硬拦截：缺料工单自动跳过排产、禁止已派工工序开工，补料恢复后正常放行。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from dashboard import mes_db, server, solver_adapter


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_mes_v2.db"
    monkeypatch.setenv("MES_DB_PATH", str(db_file))
    mes_db.seed_from_preset("TX03_染整高能耗", db_path=db_file, clear_logs=True)
    return db_file


def test_tou_tariff_exact_integration() -> None:
    sched = mes_db.DEFAULT_TOU_SCHEDULE
    # 开班 00:00，对比谷段 02:00-04:00 (120min) vs 尖峰 18:00-20:00 (120min)
    valley_b = solver_adapter.integrate_tou_interval(120, 240, 10.0, 0, sched, energy_to_kwh=0.02)
    sharp_b = solver_adapter.integrate_tou_interval(1080, 1200, 10.0, 0, sched, energy_to_kwh=0.02)
    assert valley_b["VALLEY"]["kwh"] == pytest.approx(24.0)
    assert valley_b["VALLEY"]["rmb"] == pytest.approx(24.0 * 0.38)
    assert sharp_b["SHARP"]["kwh"] == pytest.approx(24.0)
    assert sharp_b["SHARP"]["rmb"] == pytest.approx(24.0 * 1.25)
    assert valley_b["VALLEY"]["rmb"] < sharp_b["SHARP"]["rmb"]

    # 跨平段->峰段边界（10:00-12:00，60min 平段 + 60min 峰段）
    cross_b = solver_adapter.integrate_tou_interval(600, 720, 10.0, 0, sched, energy_to_kwh=0.02)
    assert cross_b["FLAT"]["kwh"] == pytest.approx(12.0)
    assert cross_b["PEAK"]["kwh"] == pytest.approx(12.0)


def test_color_gradient_changeover_and_tou_schedule(isolated_db) -> None:
    d_ls, lbl_ls = solver_adapter.gradient_changeover_duration(10.0, "LIGHT", "DARK")
    d_ss, lbl_ss = solver_adapter.gradient_changeover_duration(10.0, "MEDIUM", "MEDIUM")
    d_sl, lbl_sl = solver_adapter.gradient_changeover_duration(10.0, "DARK", "LIGHT")
    assert d_ls < d_ss < d_sl
    assert lbl_ls == "浅->深快洗"
    assert lbl_sl == "深->浅大洗"

    run = server.mes_run_schedule(server.ScheduleRunReq(algorithm="ILMPEA", budget_sec=1.5, seed=42, sync=True))
    assert run["status"] == "DONE"
    sol = run["solutions"][0]
    assert sol["tou_enabled"] is True
    assert "VALLEY" in sol["tou_breakdown"]
    assert "SHARP" in sol["tou_breakdown"]
    tier_sum = sum(sol["tou_breakdown"][t]["rmb"] for t in ("VALLEY", "FLAT", "PEAK", "SHARP"))
    assert tier_sum == pytest.approx(sol["tou_cost_rmb"], abs=0.08)

    # 拓扑重排后，任何同机台上的两道工序不得重叠
    by_m = {}
    for ev in sol["op_events"]:
        by_m.setdefault(ev["machine_id"], []).append(ev)
    for m_id, evs in by_m.items():
        evs.sort(key=lambda e: e["start_time"])
        for i in range(1, len(evs)):
            assert evs[i]["start_time"] >= evs[i - 1]["end_time"] - 1e-6, f"M{m_id} 存在工序重叠"

    # 若发生异款换型，必须带有色系转换标签
    if sol["changeover_events"]:
        assert sol["changeover_events"][0].get("transition_type") in ("浅->深快洗", "深->浅大洗", "同色换款")


def test_material_shortage_interlock(isolated_db) -> None:
    orders = server.mes_list_orders()["orders"]
    target = orders[0]

    # 先发布一份排程生成派工单
    run = server.mes_run_schedule(server.ScheduleRunReq(algorithm="ILMPEA", budget_sec=1.5, seed=11, sync=True))
    server.mes_publish_schedule(run["run_id"], server.PublishReq(solution_idx=0))

    # 标记 target 工单缺料
    res = server.mes_set_order_material(
        target["id"],
        server.MaterialStatusReq(material_status="SHORTAGE", material_note="经纱批次缺货"),
    )
    assert res["order"]["material_status"] == "SHORTAGE"
    assert res["alerts"]["shortage_count"] == 1

    # 1) 缺料工单在车间派工开工时必须被硬拦截
    m_tasks = [t for t in server.mes_list_dispatch(task_type="MACHINE")["tasks"] if t["order_code"] == target["order_code"]]
    assert len(m_tasks) >= 1
    with pytest.raises(Exception, match="未齐套"):
        server.mes_dispatch_action(m_tasks[0]["task_id"], server.DispatchActionReq(action="start"))

    # 2) 重新排产时缺料工单必须被自动跳过
    run2 = server.mes_run_schedule(server.ScheduleRunReq(algorithm="MPEA-VNS", budget_sec=1.5, seed=12, sync=True))
    sol2 = run2["solutions"][0]
    assert sol2["skipped_shortage_count"] == 1
    assert target["order_code"] in sol2["skipped_shortage_codes"]
    assert all(ev["order_code"] != target["order_code"] for ev in sol2["op_events"])

    # 3) 确认齐套后恢复正常排产与开工
    server.mes_set_order_material(target["id"], server.MaterialStatusReq(material_status="READY", material_note=""))
    started = server.mes_dispatch_action(m_tasks[0]["task_id"], server.DispatchActionReq(action="start"))
    assert started["task"]["status"] == "RUNNING"
