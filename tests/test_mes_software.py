"""
纺织智能排产 MES / APS 软件完整闭环自动化测试（使用隔离临时 SQLite 库，不污染真实数据）。
覆盖：
1. TX03 初始建库与真实交期初始化；
2. 订单 CRUD、紧急插单、CSV 批量导入；
3. 同步触发真实 ILMPEA 求解（验证真实 Pareto 前沿与非零 Cmax/TEC）；
4. 正式发布排程生成机台与 AGV 派工单；
5. 现场开工 / 完工报工与订单状态联动；
6. 模拟机台故障 -> 验证待执行派工阻塞与 needs_reschedule 告警；
7. 故障后带锁定工序动态重排 -> 验证 0 条新工序分配给故障机台且与已完工/锁定工序零重叠；
8. 派工单 / 订单能耗 CSV 导出（UTF-8 BOM）；
9. 300 DPI 三类甘特图（3 PNG + 3 SVG）导出落地验证。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from dashboard import mes_db, server


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_mes.db"
    export_dir = tmp_path / "mes_exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MES_DB_PATH", str(db_file))
    monkeypatch.setattr(server, "EXPORTS_DIR", export_dir)
    mes_db.seed_from_preset("TX03_染整高能耗", db_path=db_file, clear_logs=True)
    return db_file, export_dir


def test_full_mes_aps_workflow(isolated_db) -> None:
    db_file, export_dir = isolated_db

    # 1. 初始化状态校验
    ov = server.mes_overview()
    assert ov["machine_counts"]["total"] == 8
    assert ov["machine_counts"]["online"] == 8
    assert ov["order_counts"]["total"] == 10
    assert ov["agv_counts"]["total"] == 2

    # 2. 新建、编辑、CSV 导入、紧急插单与删除
    created = server.mes_create_order(
        server.OrderReq(order_code="TEST-ORD-01", style_code="STY-T1", fabric_name="测试斜纹", batch_meters=500, num_ops=3)
    )
    assert created["order_code"] == "TEST-ORD-01"
    updated = server.mes_update_order(created["id"], server.OrderReq(batch_meters=750, priority="VIP"))
    assert updated["batch_meters"] == 750
    assert updated["priority"] == "VIP"
    deleted = server.mes_delete_order(created["id"])
    assert deleted["deleted_order_id"] == created["id"]

    csv_res = server.mes_import_orders_csv(
        server.CsvImportReq(
            csv_text=(
                "order_code,style_code,fabric_name,batch_meters,due_date,priority,num_ops\n"
                "CSV-01,CS-01,精梳棉,400,320,NORMAL,3\n"
            )
        )
    )
    assert csv_res["created_count"] == 1

    rush = server.mes_create_rush_order(
        server.OrderReq(order_code="RUSH-01", style_code="RS-01", fabric_name="急单速干布", batch_meters=300, num_ops=3)
    )
    assert rush["is_rush"] is True
    assert rush["priority"] == "URGENT"

    # 3. 真实 ILMPEA 同步求解
    run = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="ILMPEA", budget_sec=1.5, seed=42, sync=True)
    )
    assert run["status"] == "DONE"
    assert len(run["solutions"]) >= 1
    sol0 = run["solutions"][0]
    assert sol0["cmax"] > 0
    assert sol0["tec"] > 0
    assert len(sol0["op_events"]) > 0

    # 4. 发布排程生成派工单
    pub = server.mes_publish_schedule(run["run_id"], server.PublishReq(solution_idx=0))
    assert pub["machine_tasks_created"] > 0
    assert pub["agv_tasks_created"] >= 0

    # 5. 现场开工/完工报工
    m_tasks = server.mes_list_dispatch(task_type="MACHINE")["tasks"]
    first_task = m_tasks[0]
    started = server.mes_dispatch_action(first_task["task_id"], server.DispatchActionReq(action="start"))
    assert started["task"]["status"] == "RUNNING"
    assert started["task"]["locked"] is True

    done = server.mes_dispatch_action(first_task["task_id"], server.DispatchActionReq(action="complete"))
    assert done["task"]["status"] == "DONE"
    frozen_end = done["task"]["actual_end"]

    # 6. 模拟机台故障 -> 验证阻塞与告警
    # 选择一个尚有待执行任务的机台（且尽量确保不会造成某工序无备选机台）
    pending_tasks = [t for t in server.mes_list_dispatch(task_type="MACHINE")["tasks"] if t["status"] == "PENDING"]
    fault_mid = pending_tasks[0]["resource_id"]
    fault_res = server.mes_toggle_machine_fault(fault_mid, server.FaultToggleReq(fault=True, note="测试电机过热"))
    assert fault_res["machine"]["status"] == "FAULT"
    assert fault_res["affected_tasks"] >= 1
    assert fault_res["alerts"]["needs_reschedule"] is True

    # 7. 动态重排避让故障机台并保留已完工冻结工序
    resch_run = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="MPEA-VNS", budget_sec=1.5, seed=7, respect_locked=True, sync=True)
    )
    assert resch_run["status"] == "DONE"
    r_sol = resch_run["solutions"][0]
    new_ops = [ev for ev in r_sol["op_events"] if not ev.get("is_frozen")]
    assert len(new_ops) > 0
    # 故障机台不得被分配任何新工序
    assert all(int(ev["machine_id"]) != fault_mid for ev in new_ops)
    # 新工序不得与已完工冻结工序在时间上重叠
    assert all(float(ev["start_time"]) >= float(frozen_end) - 1e-6 for ev in new_ops)

    # 8. CSV 导出校验（UTF-8 BOM）
    disp_csv = server.mes_export_dispatch_csv()
    disp_text = disp_csv.body.decode("utf-8")
    assert disp_text.startswith("\ufeff派工单号")
    assert len(disp_text.splitlines()) >= 5

    ord_csv = server.mes_export_orders_csv()
    ord_text = ord_csv.body.decode("utf-8")
    assert ord_text.startswith("\ufeff订单编号")
    assert "RUSH-01" in ord_text

    # 9. 300 DPI 三类甘特图导出校验
    exp = server.mes_export_gantt_300dpi(server.GanttExportReq(run_id=resch_run["run_id"], solution_idx=0))
    assert len(exp["files"]) == 3
    for item in exp["files"]:
        assert Path(item["png_file"]).exists()
        assert Path(item["svg_file"]).exists()
        assert item["png_url"].startswith("/exports/")
        assert item["svg_url"].startswith("/exports/")
