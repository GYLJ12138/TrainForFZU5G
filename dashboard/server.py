"""
纺织节能 FJSP-AGV 智能排产 MES/APS 软件后端服务（FastAPI）。
- 完整工程业务闭环：SQLite 持久化、车间主数据维护、订单/急单/CSV导入、
  后台实时调用 ILMPEA 等求解器、Pareto 选方案发布派工单、现场开工/完工/锁定/故障模拟、
  动态重排、Excel 兼容 CSV 导出、300 DPI 三类甘特图直出；
- 保留原科研基准只读接口（/api/health, /api/dashboard-data, /api/benchmark-summary, /figures），
  完全向后兼容 tests/test_dashboard_api.py。
"""
from __future__ import annotations

import csv
import io
import json
import socket
import sqlite3
import sys
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dashboard import mes_db, solver_adapter
from src.visualization.plots import (
    plot_overall_gantt,
    plot_single_machine_gantt,
    plot_single_order_gantt,
)

if getattr(sys, "frozen", False):
    BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    ROOT = Path(sys.executable).resolve().parent
else:
    BUNDLE_ROOT = Path(__file__).resolve().parent.parent
    ROOT = BUNDLE_ROOT

STATIC_DIR = BUNDLE_ROOT / "dashboard" / "static"
OUTPUT_DIR = ROOT / "data" / "outputs"
BUNDLE_OUTPUT_DIR = BUNDLE_ROOT / "data" / "outputs"
FIGURES_DIR = OUTPUT_DIR / "figures"
EXPORTS_DIR = OUTPUT_DIR / "mes_exports"
DASHBOARD_JSON = OUTPUT_DIR / "dashboard_data.json" if (OUTPUT_DIR / "dashboard_data.json").exists() else BUNDLE_OUTPUT_DIR / "dashboard_data.json"
SUMMARY_JSON = OUTPUT_DIR / "benchmark_summary.json" if (OUTPUT_DIR / "benchmark_summary.json").exists() else BUNDLE_OUTPUT_DIR / "benchmark_summary.json"

app = FastAPI(
    title="纺织智能排产 MES / APS 系统",
    description="基于 ILMPEA (IEEE TEVC 2026) 的可持久化、可交互纺织节能车间排产与派工执行软件",
    version="2.0.0",
)

FIGURES_DIR.mkdir(parents=True, exist_ok=True)
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/figures", StaticFiles(directory=str(FIGURES_DIR)), name="figures")
app.mount("/exports", StaticFiles(directory=str(EXPORTS_DIR)), name="exports")

# 启动时自动建表并初始化真实 TX03 纺织车间数据
mes_db.init_db()

# 实时排产互斥锁（防止重复点击同时启动多个求解线程）
_SOLVE_LOCK = threading.Lock()
_ACTIVE_SOLVE_RUN_ID: Optional[str] = None


# -------------------- Pydantic 请求模型 --------------------

class SettingsUpdateReq(BaseModel):
    plant_name: Optional[str] = None
    elec_price_rmb: Optional[float] = None
    energy_to_kwh: Optional[float] = None
    use_changeover: Optional[bool] = None
    shift_start_hour: Optional[int] = None
    tou_enabled: Optional[bool] = None
    tou_schedule: Optional[List[Dict[str, Any]]] = None


class LoadPresetReq(BaseModel):
    preset_name: str = "TX03_染整高能耗"
    clear_logs: bool = False


class MachineReq(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None
    machine_type: Optional[str] = "喷气织机"
    zone: Optional[str] = "织造区"
    idle_power: Optional[float] = 1.2
    changeover_time: Optional[float] = 6.0
    status: Optional[str] = "ONLINE"
    note: Optional[str] = ""


class FaultToggleReq(BaseModel):
    fault: bool = True
    note: str = ""


class AGVReq(BaseModel):
    name: Optional[str] = None
    load_power: Optional[float] = 2.0
    idle_power: Optional[float] = 1.0
    status: Optional[str] = "ONLINE"


class TransitMatrixReq(BaseModel):
    matrix: List[List[float]]


class OrderReq(BaseModel):
    order_code: Optional[str] = None
    style_code: Optional[str] = None
    fabric_name: Optional[str] = None
    batch_meters: Optional[int] = 600
    due_date: Optional[float] = None
    priority: Optional[str] = "NORMAL"
    status: Optional[str] = None
    color_group: Optional[str] = None
    material_status: Optional[str] = None
    material_note: Optional[str] = None
    num_ops: Optional[int] = 4
    operations: Optional[List[Dict[str, Any]]] = None


class MaterialStatusReq(BaseModel):
    material_status: str = "READY"
    material_note: str = ""


class CsvImportReq(BaseModel):
    csv_text: str


class ScheduleRunReq(BaseModel):
    algorithm: str = "ILMPEA"
    budget_sec: float = Field(default=4.0, ge=1.0, le=120.0)
    seed: int = 42
    trigger_reason: str = "手动排产"
    respect_locked: bool = True
    skip_shortage: bool = True
    sync: bool = False


class PublishReq(BaseModel):
    solution_idx: int = 0


class DispatchActionReq(BaseModel):
    action: str
    note: str = ""
    actual_meters: Optional[float] = None
    good_meters: Optional[float] = None
    defect_meters: Optional[float] = None
    defect_reason: str = ""
    actual_time: Optional[float] = None
    shift_name: str = ""
    operator_name: str = ""
    abnormal_code: str = ""


class ReassignOpReq(BaseModel):
    solution_idx: int = 0
    order_code: str
    op_index: int
    target_machine_id: int
    target_start_time: float


class GanttExportReq(BaseModel):
    run_id: Optional[str] = None
    solution_idx: Optional[int] = None
    machine_id: Optional[int] = None
    job_id: Optional[int] = None


# -------------------- 基础与科研兼容路由 --------------------

def _list_figures() -> List[Dict[str, str]]:
    if not FIGURES_DIR.exists():
        return []
    pngs = sorted(FIGURES_DIR.glob("*.png"))
    items: List[Dict[str, str]] = []
    for p in pngs:
        stem = p.stem
        svg_path = FIGURES_DIR / f"{stem}.svg"
        items.append(
            {
                "name": stem,
                "png_url": f"/figures/{p.name}",
                "svg_url": f"/figures/{svg_path.name}" if svg_path.exists() else "",
            }
        )
    return items


@app.get("/")
def index() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="前端页面未找到: dashboard/static/index.html")
    return FileResponse(str(index_file))


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "has_dashboard_data": DASHBOARD_JSON.exists(),
        "has_benchmark_summary": SUMMARY_JSON.exists(),
        "figure_count": len(_list_figures()),
        "mes_db_ready": True,
        "db_path": str(mes_db.resolve_db_path()),
    }


@app.get("/api/dashboard-data")
def get_dashboard_data() -> JSONResponse:
    if not DASHBOARD_JSON.exists():
        raise HTTPException(
            status_code=404,
            detail="尚未生成算法输出数据 data/outputs/dashboard_data.json，请先运行: python scripts/run_benchmark.py --preset quick",
        )
    data = json.loads(DASHBOARD_JSON.read_text(encoding="utf-8"))
    data["figures"] = _list_figures()
    try:
        rel_src = str(DASHBOARD_JSON.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        rel_src = DASHBOARD_JSON.name
    data["data_source_file"] = rel_src
    return JSONResponse(content=data)


@app.get("/api/benchmark-summary")
def get_benchmark_summary() -> JSONResponse:
    if not SUMMARY_JSON.exists():
        raise HTTPException(
            status_code=404,
            detail="尚未生成基准测试报告 data/outputs/benchmark_summary.json",
        )
    data = json.loads(SUMMARY_JSON.read_text(encoding="utf-8"))
    return JSONResponse(content=data)


# -------------------- MES 总览与车间主数据 --------------------

@app.get("/api/mes/overview")
def mes_overview() -> Dict[str, Any]:
    settings = mes_db.get_settings()
    machines = mes_db.list_machines()
    agvs = mes_db.list_agvs()
    orders = mes_db.list_orders()
    alerts = mes_db.get_pending_alerts()
    pub_run = mes_db.get_published_run()
    m_tasks = mes_db.list_dispatch_tasks(task_type="MACHINE")
    a_tasks = mes_db.list_dispatch_tasks(task_type="AGV")

    active_sol = None
    if pub_run and pub_run.get("solutions"):
        idx = min(pub_run["selected_idx"], len(pub_run["solutions"]) - 1)
        active_sol = pub_run["solutions"][idx]

    order_counts = {
        "total": len(orders),
        "draft": sum(1 for o in orders if o["status"] == "DRAFT"),
        "scheduled": sum(1 for o in orders if o["status"] == "SCHEDULED"),
        "in_progress": sum(1 for o in orders if o["status"] == "IN_PROGRESS"),
        "completed": sum(1 for o in orders if o["status"] == "COMPLETED"),
        "rush": sum(1 for o in orders if o["is_rush"]),
    }
    dispatch_counts = {
        "machine_total": len(m_tasks),
        "machine_pending": sum(1 for t in m_tasks if t["status"] == "PENDING"),
        "machine_running": sum(1 for t in m_tasks if t["status"] == "RUNNING"),
        "machine_done": sum(1 for t in m_tasks if t["status"] == "DONE"),
        "machine_blocked": sum(1 for t in m_tasks if t["status"] == "BLOCKED"),
        "machine_delayed": sum(1 for t in m_tasks if t["status"] == "DELAYED"),
        "agv_total": len(a_tasks),
        "agv_done": sum(1 for t in a_tasks if t["status"] == "DONE"),
    }

    return {
        "settings": settings,
        "alerts": alerts,
        "order_counts": order_counts,
        "dispatch_counts": dispatch_counts,
        "machines": machines,
        "machine_counts": {
            "total": len(machines),
            "online": sum(1 for m in machines if m["status"] == "ONLINE"),
            "fault": sum(1 for m in machines if m["status"] == "FAULT"),
            "maintenance": sum(1 for m in machines if m["status"] == "MAINTENANCE"),
        },
        "agv_counts": {
            "total": len(agvs),
            "online": sum(1 for a in agvs if a["status"] == "ONLINE"),
        },
        "published_run": {
            "run_id": pub_run["run_id"],
            "algorithm": pub_run["algorithm"],
            "selected_idx": pub_run["selected_idx"],
            "published_at": pub_run["published_at"],
            "active_solution": active_sol,
        }
        if pub_run
        else None,
        "algorithms": solver_adapter.AVAILABLE_ALGORITHMS,
        "recent_logs": mes_db.list_logs(limit=20),
        "yield_summary": mes_db.get_yield_summary(),
        "dispatch_status_map": {
            f"{t['order_code']}#{t['op_index']}": {
                "status": t["status"],
                "locked": t["locked"],
                "actual_start": t["actual_start"],
                "actual_end": t["actual_end"],
                "shift_name": t.get("shift_name", ""),
                "operator_name": t.get("operator_name", ""),
                "abnormal_code": t.get("abnormal_code", ""),
            }
            for t in m_tasks
        },
        "solving": _ACTIVE_SOLVE_RUN_ID is not None,
        "active_solve_run_id": _ACTIVE_SOLVE_RUN_ID,
    }


@app.get("/api/mes/workshop")
def mes_workshop() -> Dict[str, Any]:
    return {
        "settings": mes_db.get_settings(),
        "machines": mes_db.list_machines(),
        "agvs": mes_db.list_agvs(),
        "transit_matrix": mes_db.get_transit_matrix(),
        "changeover_rules": solver_adapter.get_changeover_matrix_rules(),
        "presets": mes_db.PRESET_CATALOG,
    }


@app.put("/api/mes/settings")
def mes_update_settings(req: SettingsUpdateReq) -> Dict[str, Any]:
    try:
        return mes_db.update_settings(req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/workshop/load-preset")
def mes_load_preset(req: LoadPresetReq) -> Dict[str, Any]:
    try:
        return mes_db.seed_from_preset(req.preset_name, clear_logs=req.clear_logs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/machines")
def mes_create_machine(req: MachineReq) -> Dict[str, Any]:
    try:
        return mes_db.create_machine(req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/mes/machines/{machine_id}")
def mes_update_machine(machine_id: int, req: MachineReq) -> Dict[str, Any]:
    try:
        return mes_db.update_machine(machine_id, req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/mes/machines/{machine_id}")
def mes_delete_machine(machine_id: int) -> Dict[str, Any]:
    try:
        return mes_db.delete_machine(machine_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/machines/{machine_id}/fault")
def mes_toggle_machine_fault(machine_id: int, req: FaultToggleReq) -> Dict[str, Any]:
    try:
        return mes_db.set_machine_fault(machine_id, fault=req.fault, note=req.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/agvs")
def mes_create_agv(req: AGVReq) -> Dict[str, Any]:
    try:
        return mes_db.create_agv(req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/mes/agvs/{agv_id}")
def mes_update_agv(agv_id: int, req: AGVReq) -> Dict[str, Any]:
    try:
        return mes_db.update_agv(agv_id, req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/mes/transit-matrix")
def mes_update_matrix(req: TransitMatrixReq) -> Dict[str, Any]:
    try:
        return {"transit_matrix": mes_db.update_transit_matrix(req.matrix)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# -------------------- 订单管理 --------------------

@app.get("/api/mes/orders")
def mes_list_orders() -> Dict[str, Any]:
    return {"orders": mes_db.list_orders()}


@app.post("/api/mes/orders")
def mes_create_order(req: OrderReq) -> Dict[str, Any]:
    try:
        return mes_db.create_order(req.model_dump(exclude_none=True), is_rush=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/orders/rush")
def mes_create_rush_order(req: OrderReq) -> Dict[str, Any]:
    try:
        payload = req.model_dump(exclude_none=True)
        if payload.get("priority") == "NORMAL":
            payload["priority"] = "URGENT"
        return mes_db.create_order(payload, is_rush=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/mes/orders/{order_id}")
def mes_update_order(order_id: int, req: OrderReq) -> Dict[str, Any]:
    try:
        return mes_db.update_order(order_id, req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/orders/{order_id}/material")
def mes_set_order_material(order_id: int, req: MaterialStatusReq) -> Dict[str, Any]:
    try:
        return mes_db.set_order_material_status(
            order_id,
            material_status=req.material_status,
            material_note=req.material_note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/mes/orders/{order_id}/traveler-card")
def mes_get_order_traveler_card(order_id: int) -> Dict[str, Any]:
    try:
        return mes_db.get_order_traveler_card(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/mes/network-info")
def mes_network_info() -> Dict[str, Any]:
    lan_ip = "127.0.0.1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            lan_ip = s.getsockname()[0]
    except Exception:
        try:
            lan_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            lan_ip = "127.0.0.1"
    return {"lan_ip": lan_ip, "hostname": socket.gethostname()}


@app.delete("/api/mes/orders/{order_id}")
def mes_delete_order(order_id: int) -> Dict[str, Any]:
    try:
        return mes_db.delete_order(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/orders/import-csv")
def mes_import_orders_csv(req: CsvImportReq) -> Dict[str, Any]:
    try:
        return mes_db.import_orders_csv(req.csv_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# -------------------- 实时排产 APS --------------------

@app.post("/api/mes/schedules/run")
def mes_run_schedule(req: ScheduleRunReq) -> Dict[str, Any]:
    global _ACTIVE_SOLVE_RUN_ID
    if not _SOLVE_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail=f"当前已有排产任务（{_ACTIVE_SOLVE_RUN_ID or '计算中'}）正在运行，请等待完成后再发起新排产",
        )

    run_id = f"RUN-{datetime.now().strftime('%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"
    _ACTIVE_SOLVE_RUN_ID = run_id
    try:
        mes_db.create_schedule_run(
            run_id=run_id,
            algorithm=req.algorithm,
            budget_sec=req.budget_sec,
            seed=req.seed,
            trigger_reason=req.trigger_reason,
        )
    except Exception:
        _ACTIVE_SOLVE_RUN_ID = None
        _SOLVE_LOCK.release()
        raise

    if req.sync:
        try:
            return solver_adapter.run_live_schedule(
                run_id=run_id,
                algorithm=req.algorithm,
                budget_sec=req.budget_sec,
                seed=req.seed,
                respect_locked=req.respect_locked,
                skip_shortage=req.skip_shortage,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            _ACTIVE_SOLVE_RUN_ID = None
            _SOLVE_LOCK.release()

    db_path = mes_db.resolve_db_path()

    def _worker() -> None:
        global _ACTIVE_SOLVE_RUN_ID
        try:
            solver_adapter.run_live_schedule(
                run_id=run_id,
                algorithm=req.algorithm,
                budget_sec=req.budget_sec,
                seed=req.seed,
                respect_locked=req.respect_locked,
                skip_shortage=req.skip_shortage,
                db_path=db_path,
            )
        except Exception:
            # 异常已由 run_live_schedule 记录到 SQLite status='FAILED' 与 execution_logs
            pass
        finally:
            _ACTIVE_SOLVE_RUN_ID = None
            _SOLVE_LOCK.release()

    try:
        threading.Thread(target=_worker, daemon=True, name=f"solver-{run_id}").start()
    except Exception:
        _ACTIVE_SOLVE_RUN_ID = None
        _SOLVE_LOCK.release()
        raise
    return {"run_id": run_id, "status": "RUNNING", "algorithm": req.algorithm, "budget_sec": req.budget_sec}


@app.get("/api/mes/schedules")
def mes_list_schedules(limit: int = 20) -> Dict[str, Any]:
    return {"runs": mes_db.list_schedule_runs(limit=limit), "algorithms": solver_adapter.AVAILABLE_ALGORITHMS}


@app.get("/api/mes/schedules/{run_id}")
def mes_get_schedule(run_id: str) -> Dict[str, Any]:
    try:
        return mes_db.get_schedule_run(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/mes/schedules/{run_id}/publish")
def mes_publish_schedule(run_id: str, req: PublishReq) -> Dict[str, Any]:
    try:
        return mes_db.publish_schedule_run(run_id, solution_idx=req.solution_idx)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/mes/schedules/{run_id}/reassign")
def mes_reassign_schedule_op(run_id: str, req: ReassignOpReq) -> Dict[str, Any]:
    try:
        return solver_adapter.reassign_schedule_operation(
            run_id=run_id,
            solution_idx=req.solution_idx,
            order_code=req.order_code,
            op_index=req.op_index,
            target_machine_id=req.target_machine_id,
            target_start_time=req.target_start_time,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# -------------------- 车间派工与现场报工 --------------------

@app.get("/api/mes/dispatch")
def mes_list_dispatch(
    task_type: Optional[str] = None,
    resource_id: Optional[int] = None,
    status: Optional[str] = None,
    order_code: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "tasks": mes_db.list_dispatch_tasks(
            task_type=task_type,
            resource_id=resource_id,
            status=status,
            order_code=order_code,
        ),
        "alerts": mes_db.get_pending_alerts(),
    }


@app.post("/api/mes/dispatch/{task_id}/action")
def mes_dispatch_action(task_id: int, req: DispatchActionReq) -> Dict[str, Any]:
    try:
        task = mes_db.execute_dispatch_action(
            task_id,
            action=req.action,
            note=req.note,
            actual_meters=req.actual_meters,
            good_meters=req.good_meters,
            defect_meters=req.defect_meters,
            defect_reason=req.defect_reason,
            actual_time=req.actual_time,
            shift_name=req.shift_name,
            operator_name=req.operator_name,
            abnormal_code=req.abnormal_code,
        )
        return {"task": task, "alerts": mes_db.get_pending_alerts()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/mes/reports/yield")
def mes_yield_report() -> Dict[str, Any]:
    return mes_db.get_yield_summary()


@app.get("/api/mes/backup/db")
def mes_backup_db() -> Response:
    """使用 SQLite 在线备份 API 生成一致性数据库快照供下载。"""
    src_path = mes_db.resolve_db_path()
    if not src_path.exists():
        raise HTTPException(status_code=404, detail="数据库文件不存在")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"textile_mes_backup_{ts}.db"
    tmp_path = Path(tempfile.gettempdir()) / f"{uuid.uuid4().hex}_{filename}"
    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        src_conn.backup(dst_conn)
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None
        data = tmp_path.read_bytes()
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    mes_db.add_log("SYSTEM", "INFO", f"已导出车间 SQLite 数据库备份：{filename}（{len(data) // 1024} KB）")
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/mes/logs")
def mes_list_logs(limit: int = 50) -> Dict[str, Any]:
    return {"logs": mes_db.list_logs(limit=limit)}


# -------------------- 工程报表与 300 DPI 甘特图导出 --------------------

@app.get("/api/mes/export/dispatch-csv")
def mes_export_dispatch_csv() -> Response:
    tasks = mes_db.list_dispatch_tasks()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "派工单号", "批次编号", "任务类型", "订单编号", "款号", "工序序号",
            "工序/搬运内容", "资源ID", "资源名称", "起点", "终点", "运段类型",
            "计划开工", "计划完工", "实际开工", "实际完工",
            "实际产量(米)", "良品(米)", "疵品(米)", "疵品原因",
            "班次", "操作工", "异常代码",
            "加工能耗", "关键路径", "是否锁定", "执行状态", "现场备注",
        ]
    )
    for t in tasks:
        writer.writerow(
            [
                t["task_id"], t["run_id"], t["task_type"], t["order_code"], t["style_code"], t["op_index"],
                t["stage_name"], t["resource_id"], t["resource_name"], t["from_loc"], t["to_loc"], t["leg_type"],
                t["planned_start"], t["planned_end"], t["actual_start"] or "", t["actual_end"] or "",
                t.get("actual_meters", 0.0), t.get("good_meters", 0.0), t.get("defect_meters", 0.0), t.get("defect_reason", ""),
                t.get("shift_name", ""), t.get("operator_name", ""), t.get("abnormal_code", ""),
                t["processing_energy"], "是" if t["is_critical"] else "否",
                "是" if t["locked"] else "否", t["status"], t["operator_note"],
            ]
        )
    content = "\ufeff" + buf.getvalue()
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dispatch_sheet.csv"'},
    )


@app.get("/api/mes/export/orders-csv")
def mes_export_orders_csv() -> Response:
    orders = mes_db.list_orders()
    pub_run = mes_db.get_published_run()
    stat_by_code: Dict[str, Dict[str, Any]] = {}
    if pub_run and pub_run.get("solutions"):
        idx = min(pub_run["selected_idx"], len(pub_run["solutions"]) - 1)
        for ost in pub_run["solutions"][idx].get("order_stats", []):
            stat_by_code[ost["order_code"]] = ost

    settings = mes_db.get_settings()
    rate = float(settings.get("energy_to_kwh", 0.02)) * float(settings.get("elec_price_rmb", 0.85))

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "订单编号", "款号", "面料名称", "产量(米)", "工序数", "交期", "优先级",
            "紧急插单", "订单状态", "计划开工", "预计完工", "是否准时", "延期时长", "加工能耗", "估算加工电费(元)",
        ]
    )
    for o in orders:
        st = stat_by_code.get(o["order_code"], {})
        proc_e = float(st.get("processing_energy", 0.0)) if st else 0.0
        writer.writerow(
            [
                o["order_code"], o["style_code"], o["fabric_name"], o["batch_meters"], o["op_count"],
                o["due_date"], o["priority"], "是" if o["is_rush"] else "否", o["status"],
                st.get("start_time", ""), st.get("completion_time", ""),
                ("准时" if st.get("on_time") else "延期") if st else "未排产",
                st.get("delay", ""), round(proc_e, 2) if st else "", round(proc_e * rate, 2) if st else "",
            ]
        )
    content = "\ufeff" + buf.getvalue()
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="orders_energy_report.csv"'},
    )


@app.post("/api/mes/export/gantt-300dpi")
def mes_export_gantt_300dpi(req: GanttExportReq) -> Dict[str, Any]:
    if req.run_id:
        try:
            run = mes_db.get_schedule_run(req.run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    else:
        run = mes_db.get_published_run()
        if run is None:
            runs = mes_db.list_schedule_runs(limit=5)
            done = next((r for r in runs if r["status"] == "DONE"), None)
            run = mes_db.get_schedule_run(done["run_id"]) if done else None

    if run is None or not run.get("solutions"):
        raise HTTPException(status_code=400, detail="当前没有已完成的排产结果，请先在【智能排产 APS】执行一次求解")

    sols = run["solutions"]
    sol_idx = req.solution_idx if req.solution_idx is not None else run["selected_idx"]
    sol_idx = max(0, min(len(sols) - 1, int(sol_idx)))
    sol = sols[sol_idx]

    out_dir = EXPORTS_DIR / f"{run['run_id']}_sol{sol_idx}"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 选定目标机台（默认瓶颈）与目标订单（默认第 1 个）
    valid_mids = {m["machine_id"] for m in sol["machine_stats"]}
    target_mid = req.machine_id if req.machine_id in valid_mids else (
        sol.get("bottleneck_machine_id") or sol["machine_stats"][0]["machine_id"]
    )
    valid_jids = {o["job_id"] for o in sol["order_stats"]}
    target_jid = req.job_id if req.job_id in valid_jids else sol["order_stats"][0]["job_id"]

    try:
        overall_paths = plot_overall_gantt(sol, out_dir / "gantt_overall", title_prefix=f"[{sol.get('algorithm', 'ILMPEA')}] ")
        machine_paths = plot_single_machine_gantt(sol, out_dir / f"gantt_machine_M{target_mid}", machine_id=target_mid)
        order_paths = plot_single_order_gantt(sol, out_dir / f"gantt_order_J{target_jid}", job_id=target_jid)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"300 DPI 甘特图渲染失败（{type(exc).__name__}）：{exc}",
        ) from exc

    def _to_item(label: str, paths: List[Path]) -> Dict[str, str]:
        png_p = next(p for p in paths if p.suffix == ".png")
        svg_p = next(p for p in paths if p.suffix == ".svg")
        rel_png = png_p.relative_to(EXPORTS_DIR).as_posix()
        rel_svg = svg_p.relative_to(EXPORTS_DIR).as_posix()
        return {
            "label": label,
            "png_url": f"/exports/{rel_png}",
            "svg_url": f"/exports/{rel_svg}",
            "png_file": str(png_p),
            "svg_file": str(svg_p),
        }

    mes_db.add_log(
        "EXPORT",
        "INFO",
        f"已直出 300 DPI 三类甘特图（PNG + SVG）：{run['run_id']} 方案#{sol_idx + 1}（M{target_mid} / J{target_jid}）",
    )

    return {
        "run_id": run["run_id"],
        "solution_idx": sol_idx,
        "machine_id": target_mid,
        "job_id": target_jid,
        "files": [
            _to_item("全车间 × AGV 综合甘特图", overall_paths),
            _to_item(f"单设备细化甘特图（M{target_mid}）", machine_paths),
            _to_item(f"单订单全链路甘特图（J{target_jid}）", order_paths),
        ],
    }
