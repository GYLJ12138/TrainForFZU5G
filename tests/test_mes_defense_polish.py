"""
MES 终期答辩防问倒修复与工程补强专项测试：
1. 真实报工时刻（不再照抄计划时间）+ 显式班次时刻支持；
2. 人工改派换型间隔硬校验（不再静默截断）+ 跨机台改派关联 AGV 搬运段与搬运能耗重算；
3. 车间运行日志去学术词（零 Cmax= / Pareto 方案）；
4. 存在锁定工序时，分时电费各档度数之和与总预估度数对齐；
5. 一键排产并发互斥锁（409 拦截）；
6. 良率/疵点统计汇总接口与 SQLite 在线备份下载接口。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from dashboard import mes_db, server


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "mes_polish_test.db"
    monkeypatch.setenv("MES_DB_PATH", str(db_file))
    mes_db.seed_from_preset("TX01_小批量快反", db_path=db_file, clear_logs=True)
    return db_file


def test_real_reporting_time_and_yield_summary_and_logs(isolated_db: Path) -> None:
    run = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, sync=True)
    )
    run_id = run["run_id"]
    server.mes_publish_schedule(run_id, server.PublishReq(solution_idx=0))

    # 校验运行期日志已去除 Cmax= / Pareto 方案 等学术词
    logs = server.mes_list_logs(limit=30)["logs"]
    joined = "\n".join(l["message"] for l in logs)
    assert "Cmax=" not in joined
    assert "Pareto 方案" not in joined
    assert "预计全部了机" in joined

    tasks = server.mes_list_dispatch(task_type="MACHINE")["tasks"]
    t1, t2 = tasks[0], tasks[1]
    # 使用与计划时刻明显不同的显式报工时刻验证不会照抄 planned_start/planned_end，并校验班次与操作工落库
    res_start = server.mes_dispatch_action(
        t1["task_id"],
        server.DispatchActionReq(
            action="start",
            actual_time=125.5,
            shift_name="早班",
            operator_name="张伟(W01)",
        ),
    )
    assert res_start["task"]["actual_start"] == 125.5
    assert res_start["task"]["shift_name"] == "早班"
    assert res_start["task"]["operator_name"] == "张伟(W01)"

    res_done = server.mes_dispatch_action(
        t1["task_id"],
        server.DispatchActionReq(
            action="complete",
            actual_time=168.0,
            actual_meters=600,
            good_meters=576,
            defect_meters=24,
            defect_reason="断经",
            shift_name="早班",
            operator_name="张伟(W01)",
        ),
    )
    assert res_done["task"]["actual_start"] == 125.5
    assert res_done["task"]["actual_end"] == 168.0

    # 标准异常代码上报 + overview 实时状态映射回显甘特图
    res_abn = server.mes_dispatch_action(
        t2["task_id"],
        server.DispatchActionReq(
            action="report_delay",
            abnormal_code="断经/断纬",
            note="3号经轴断头",
            shift_name="早班",
            operator_name="张伟(W01)",
        ),
    )
    assert res_abn["task"]["abnormal_code"] == "断经/断纬"
    ov = server.mes_overview()
    smap = ov["dispatch_status_map"]
    assert smap[f"{t1['order_code']}#{t1['op_index']}"]["status"] == "DONE"
    assert smap[f"{t2['order_code']}#{t2['op_index']}"]["abnormal_code"] == "断经/断纬"

    # 校验良率与疵点汇总
    y = server.mes_yield_report()
    assert y["reported_tasks_count"] == 1
    assert y["total_actual_meters"] == 600.0
    assert y["total_good_meters"] == 576.0
    assert y["total_defect_meters"] == 24.0
    assert y["yield_rate_pct"] == 96.0
    assert y["defect_reasons"][0]["reason"] == "断经"
    assert y["defect_reasons"][0]["meters"] == 24.0


def test_tou_kwh_alignment_with_frozen_tasks(isolated_db: Path) -> None:
    r1 = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, sync=True)
    )
    server.mes_publish_schedule(r1["run_id"], server.PublishReq(solution_idx=0))

    tasks = server.mes_list_dispatch(task_type="MACHINE")["tasks"]
    # 锁定并完工第一道工序（制造 frozen_offset > 0 场景）
    server.mes_dispatch_action(
        tasks[0]["task_id"],
        server.DispatchActionReq(action="start", actual_time=10.0),
    )
    server.mes_dispatch_action(
        tasks[0]["task_id"],
        server.DispatchActionReq(action="complete", actual_time=45.0),
    )

    r2 = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, respect_locked=True, sync=True)
    )
    sol = r2["solutions"][0]
    assert sol["frozen_count"] >= 1
    tou_sum = sum(v["kwh"] for v in sol["tou_breakdown"].values())
    assert abs(tou_sum - sol["estimated_kwh"]) <= 0.15
    assert isinstance(sol.get("hourly_profile"), list) and len(sol["hourly_profile"]) >= 8
    ws = server.mes_workshop()
    assert len(ws.get("changeover_rules", [])) == 3


def test_reassign_changeover_hard_check_and_agv_recompute(isolated_db: Path) -> None:
    r1 = server.mes_run_schedule(
        server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, sync=True)
    )
    run_id = r1["run_id"]
    sol = r1["solutions"][0]
    server.mes_publish_schedule(run_id, server.PublishReq(solution_idx=0))
    orders_by_code = {o["order_code"]: o for o in server.mes_list_orders()["orders"]}

    # 1. 寻找同机台上两道不同款工序，把后一道紧贴前一道完工时刻（间隔=0 < 换型时长），应被硬校验拦截
    by_m: dict[int, list[dict]] = {}
    for ev in sol["op_events"]:
        by_m.setdefault(ev["machine_id"], []).append(ev)

    checked_co = False
    for mid, seq in by_m.items():
        seq.sort(key=lambda x: x["start_time"])
        for i in range(1, len(seq)):
            prev_e, cur_e = seq[i - 1], seq[i]
            if prev_e["style_code"] == cur_e["style_code"]:
                continue
            # 确保不会先触发前道工序先后约束
            same_job_prev = [
                e for e in sol["op_events"]
                if e["order_code"] == cur_e["order_code"] and e["op_index"] < cur_e["op_index"]
            ]
            job_ready = max((e["end_time"] for e in same_job_prev), default=0.0)
            if prev_e["end_time"] >= job_ready:
                with pytest.raises(HTTPException) as exc_co:
                    server.mes_reassign_schedule_op(
                        run_id,
                        server.ReassignOpReq(
                            solution_idx=0,
                            order_code=cur_e["order_code"],
                            op_index=cur_e["op_index"],
                            target_machine_id=mid,
                            target_start_time=prev_e["end_time"],
                        ),
                    )
                assert exc_co.value.status_code == 400
                assert "换型时间" in exc_co.value.detail
                checked_co = True
                break
        if checked_co:
            break
    assert checked_co

    # 2. 跨机台改派：把最后一道有多候选机台的工序改派到另一候选机台（放在队尾，避免冲突），校验 AGV 搬运段与提示更新
    cand = None
    max_end = max(e["end_time"] for e in sol["op_events"])
    for ev in sorted(sol["op_events"], key=lambda x: -x["end_time"]):
        op_spec = next(
            op for op in orders_by_code[ev["order_code"]]["operations"] if op["op_index"] == ev["op_index"]
        )
        alt_mids = [opt["machine_id"] for opt in op_spec["options"] if opt["machine_id"] != ev["machine_id"]]
        if alt_mids and ev["op_index"] == max(
            e["op_index"] for e in sol["op_events"] if e["order_code"] == ev["order_code"]
        ):
            cand = (ev, alt_mids[0])
            break
    assert cand is not None
    ev_move, alt_mid = cand
    res = server.mes_reassign_schedule_op(
        run_id,
        server.ReassignOpReq(
            solution_idx=0,
            order_code=ev_move["order_code"],
            op_index=ev_move["op_index"],
            target_machine_id=alt_mid,
            target_start_time=round(max_end + 30.0, 2),
        ),
    )
    assert "AGV" in res["agv_notice"]
    moved_leg = next(
        (
            l for l in res["solution"]["agv_events"]
            if l["job_id"] == ev_move["job_id"] and l["op_index"] == ev_move["op_index"] and l["leg_type"] == "loaded"
        ),
        None,
    )
    if moved_leg is not None:
        assert moved_leg["to_loc"] == alt_mid


def test_solve_mutex_and_db_backup(isolated_db: Path) -> None:
    # 模拟锁已被占用，第二次排产请求应返回 409
    assert server._SOLVE_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as exc_busy:
            server.mes_run_schedule(
                server.ScheduleRunReq(algorithm="NSGA-II", budget_sec=2.0, seed=42, sync=True)
            )
        assert exc_busy.value.status_code == 409
    finally:
        server._SOLVE_LOCK.release()

    # 数据库在线备份下载应返回标准 SQLite 文件头
    resp = server.mes_backup_db()
    assert resp.body.startswith(b"SQLite format 3\x00")
    assert "textile_mes_backup_" in resp.headers.get("Content-Disposition", "")
