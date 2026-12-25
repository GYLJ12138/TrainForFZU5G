"""
MES 2.0 Batch 2 自动化测试（隔离临时 SQLite 库，遵循仓库零额外测试依赖规范）：
1. 实际产量 / 良品 / 疵品 / 疵品原因报工闭环、异常校验与 CSV 导出；
2. 随工流转卡二维码载荷接口；
3. 甘特图人工改派五重硬约束校验（工艺路线/故障机台/先后顺序/同机撞车/冻结拦截）及派工单同步；
4. 局域网平板入口信息接口。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from dashboard import mes_db, server


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "mes_v2_b2_test.db"
    monkeypatch.setenv("MES_DB_PATH", str(db_file))
    mes_db.seed_from_preset("TX01_小批量快反", db_path=db_file, clear_logs=True)
    return db_file


def test_complete_report_actual_good_defect_and_csv(isolated_db: Path) -> None:
    run = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, sync=True)
    )
    run_id = run["run_id"]
    server.mes_publish_schedule(run_id, server.PublishReq(solution_idx=0))

    tasks = server.mes_list_dispatch(task_type="MACHINE")["tasks"]
    assert len(tasks) >= 2
    t1, t2 = tasks[0], tasks[1]

    server.mes_dispatch_action(t1["task_id"], server.DispatchActionReq(action="start"))

    # 负数校验拦截
    with pytest.raises(HTTPException) as exc_neg:
        server.mes_dispatch_action(
            t1["task_id"],
            server.DispatchActionReq(action="complete", actual_meters=100, good_meters=-5, defect_meters=5),
        )
    assert exc_neg.value.status_code == 400

    # 良品+疵品 > 实产 拦截
    with pytest.raises(HTTPException) as exc_sum:
        server.mes_dispatch_action(
            t1["task_id"],
            server.DispatchActionReq(action="complete", actual_meters=500, good_meters=480, defect_meters=30),
        )
    assert exc_sum.value.status_code == 400

    # 正常带质量报工
    ok_res = server.mes_dispatch_action(
        t1["task_id"],
        server.DispatchActionReq(
            action="complete",
            actual_meters=500,
            good_meters=485,
            defect_meters=15,
            defect_reason="纬档",
            note="正常落布",
        ),
    )
    saved = ok_res["task"]
    assert saved["actual_meters"] == 500.0
    assert saved["good_meters"] == 485.0
    assert saved["defect_meters"] == 15.0
    assert saved["defect_reason"] == "纬档"

    # 不传计量参数时默认回填订单批量米数
    orders = {o["id"]: o for o in server.mes_list_orders()["orders"]}
    expected_m = float(orders[t2["order_id"]]["batch_meters"])
    ok_default = server.mes_dispatch_action(t2["task_id"], server.DispatchActionReq(action="complete"))
    assert ok_default["task"]["actual_meters"] == expected_m
    assert ok_default["task"]["good_meters"] == expected_m
    assert ok_default["task"]["defect_meters"] == 0.0

    # CSV 导出包含 4 个新列与报工值
    csv_res = server.mes_export_dispatch_csv()
    csv_text = csv_res.body.decode("utf-8-sig")
    assert "实际产量(米),良品(米),疵品(米),疵品原因" in csv_text
    assert "纬档" in csv_text


def test_order_traveler_card_endpoint(isolated_db: Path) -> None:
    orders = server.mes_list_orders()["orders"]
    o = orders[0]

    body = server.mes_get_order_traveler_card(o["id"])
    assert body["order"]["order_code"] == o["order_code"]
    assert body["qr_payload"].startswith(f"MES|ORD:{o['order_code']}|STYLE:")
    assert "plant_name" in body["settings"]
    assert isinstance(body["tasks"], list)

    with pytest.raises(HTTPException) as exc_miss:
        server.mes_get_order_traveler_card(999999)
    assert exc_miss.value.status_code == 404


def test_manual_gantt_reassign_constraints_and_sync(isolated_db: Path) -> None:
    run = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, sync=True)
    )
    run_id = run["run_id"]
    sol = run["solutions"][0]
    server.mes_publish_schedule(run_id, server.PublishReq(solution_idx=0))

    orders_by_code = {o["order_code"]: o for o in server.mes_list_orders()["orders"]}
    machines = server.mes_workshop()["machines"]
    all_mids = {m["machine_id"] for m in machines}
    ops = sol["op_events"]

    # 1. 工艺不可行机台校验
    picked_invalid = None
    for ev in ops:
        op_spec = next(
            op for op in orders_by_code[ev["order_code"]]["operations"] if op["op_index"] == ev["op_index"]
        )
        valid_mids = {opt["machine_id"] for opt in op_spec["options"]}
        invalid_mids = sorted(all_mids - valid_mids)
        if invalid_mids:
            picked_invalid = (ev, invalid_mids[0])
            break
    assert picked_invalid is not None
    ev0, bad_mid = picked_invalid
    with pytest.raises(HTTPException) as exc_route:
        server.mes_reassign_schedule_op(
            run_id,
            server.ReassignOpReq(
                solution_idx=0,
                order_code=ev0["order_code"],
                op_index=ev0["op_index"],
                target_machine_id=bad_mid,
                target_start_time=ev0["start_time"],
            ),
        )
    assert exc_route.value.status_code == 400
    assert "不支持改派" in exc_route.value.detail

    # 2. 故障机台校验
    fault_mid = ev0["machine_id"]
    server.mes_toggle_machine_fault(fault_mid, server.FaultToggleReq(fault=True))
    with pytest.raises(HTTPException) as exc_fault:
        server.mes_reassign_schedule_op(
            run_id,
            server.ReassignOpReq(
                solution_idx=0,
                order_code=ev0["order_code"],
                op_index=ev0["op_index"],
                target_machine_id=fault_mid,
                target_start_time=ev0["start_time"],
            ),
        )
    assert exc_fault.value.status_code == 400
    assert "故障" in exc_fault.value.detail
    server.mes_toggle_machine_fault(fault_mid, server.FaultToggleReq(fault=False))

    # 3. 同工单前道顺序约束
    ev_later = next((e for e in ops if e["op_index"] >= 2), None)
    assert ev_later is not None
    prev_e = next(
        e for e in ops if e["order_code"] == ev_later["order_code"] and e["op_index"] == ev_later["op_index"] - 1
    )
    with pytest.raises(HTTPException) as exc_prec:
        server.mes_reassign_schedule_op(
            run_id,
            server.ReassignOpReq(
                solution_idx=0,
                order_code=ev_later["order_code"],
                op_index=ev_later["op_index"],
                target_machine_id=ev_later["machine_id"],
                target_start_time=max(0.0, prev_e["end_time"] - 5.0),
            ),
        )
    assert exc_prec.value.status_code == 400
    assert "早于前道" in exc_prec.value.detail

    # 4. 同机台时间冲突校验
    by_m: dict[int, list[dict]] = {}
    for e in ops:
        by_m.setdefault(e["machine_id"], []).append(e)
    pair = next((v for v in by_m.values() if len(v) >= 2), None)
    assert pair is not None
    a, b = sorted(pair, key=lambda x: x["start_time"])[:2]
    with pytest.raises(HTTPException) as exc_clash:
        server.mes_reassign_schedule_op(
            run_id,
            server.ReassignOpReq(
                solution_idx=0,
                order_code=b["order_code"],
                op_index=b["op_index"],
                target_machine_id=a["machine_id"],
                target_start_time=a["start_time"],
            ),
        )
    assert exc_clash.value.status_code == 400
    assert "时间冲突" in exc_clash.value.detail

    # 5. 合法微调：把全局完工最晚的一道工序右移 15 分钟
    last_ev = max(ops, key=lambda x: x["end_time"])
    new_start = round(last_ev["start_time"] + 15.0, 2)
    r_ok = server.mes_reassign_schedule_op(
        run_id,
        server.ReassignOpReq(
            solution_idx=0,
            order_code=last_ev["order_code"],
            op_index=last_ev["op_index"],
            target_machine_id=last_ev["machine_id"],
            target_start_time=new_start,
        ),
    )
    updated_sol = r_ok["solution"]
    updated_ev = next(
        e for e in updated_sol["op_events"]
        if e["order_code"] == last_ev["order_code"] and e["op_index"] == last_ev["op_index"]
    )
    assert updated_ev["start_time"] == new_start
    assert updated_sol["tou_cost_rmb"] >= 0

    # 同步到 dispatch_tasks
    dt = server.mes_list_dispatch(task_type="MACHINE", order_code=last_ev["order_code"])["tasks"]
    synced_task = next(t for t in dt if t["op_index"] == last_ev["op_index"])
    assert synced_task["planned_start"] == new_start

    # 6. 冻结/锁定拦截
    server.mes_dispatch_action(synced_task["task_id"], server.DispatchActionReq(action="start"))
    r2 = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, respect_locked=True, sync=True)
    )
    r2_id = r2["run_id"]
    frozen_ev = next((e for e in r2["solutions"][0]["op_events"] if e.get("is_frozen")), None)
    assert frozen_ev is not None
    with pytest.raises(HTTPException) as exc_frozen:
        server.mes_reassign_schedule_op(
            r2_id,
            server.ReassignOpReq(
                solution_idx=0,
                order_code=frozen_ev["order_code"],
                op_index=frozen_ev["op_index"],
                target_machine_id=frozen_ev["machine_id"],
                target_start_time=frozen_ev["start_time"] + 10.0,
            ),
        )
    assert exc_frozen.value.status_code == 400
    assert "锁定" in exc_frozen.value.detail


def test_network_info_endpoint() -> None:
    data = server.mes_network_info()
    assert data["lan_ip"]
    assert data["hostname"]
