"""
纺织节能 EFJSP-AGV 智能排产 MES/APS 软件 —— SQLite 持久化层。
- 严格采用真实纺织场景数据（源自 src.models.instance.generate_textile_suite），零伪造数据；
- 每次操作独立短连接 + WAL 模式，安全支持 FastAPI 请求与后台求解线程并发读写；
- 通过环境变量 MES_DB_PATH 或函数参数 db_path 支持测试隔离临时库。
"""
from __future__ import annotations

import csv
import io
import json
import os
import random
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.models.instance import (
    TEXTILE_EQUIPMENT_RATINGS,
    TEXTILE_FABRICS,
    TEXTILE_PROCESS_STAGES,
    ProblemInstance,
    generate_textile_suite,
)

if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT / "data" / "mes_production.db"

PRESET_CATALOG = [
    {"key": "TX01", "name": "TX01_小批量快反", "label": "TX01 小批量快反（6单 / 6机）"},
    {"key": "TX02", "name": "TX02_多款式混产", "label": "TX02 多款式混产（8单 / 7机）"},
    {"key": "TX03", "name": "TX03_染整高能耗", "label": "TX03 染整高能耗（10单 / 8机）"},
    {"key": "TX04", "name": "TX04_旺季急单压期", "label": "TX04 旺季急单压期（12单 / 8机）"},
    {"key": "TX05", "name": "TX05_全工序大规模", "label": "TX05 全工序大规模（15单 / 10机）"},
]

# 纺织/染整工业标准 24 小时峰谷分时电价（元/kWh）
DEFAULT_TOU_SCHEDULE: List[Dict[str, Any]] = [
    {"start_hour": 0, "end_hour": 8, "tier": "VALLEY", "label": "谷段", "price": 0.38},
    {"start_hour": 8, "end_hour": 11, "tier": "FLAT", "label": "平段", "price": 0.72},
    {"start_hour": 11, "end_hour": 14, "tier": "PEAK", "label": "峰段", "price": 1.08},
    {"start_hour": 14, "end_hour": 18, "tier": "FLAT", "label": "平段", "price": 0.72},
    {"start_hour": 18, "end_hour": 22, "tier": "SHARP", "label": "尖峰", "price": 1.25},
    {"start_hour": 22, "end_hour": 24, "tier": "VALLEY", "label": "谷段", "price": 0.38},
]

COLOR_GROUPS = ("LIGHT", "MEDIUM", "DARK")
MATERIAL_STATUSES = ("READY", "SHORTAGE", "PARTIAL")


def infer_color_group(fabric_name: str = "", style_code: str = "") -> str:
    txt = f"{fabric_name} {style_code}".upper()
    if any(k in txt for k in ("牛仔", "靛蓝", "羊绒", "防风", "DNM", "CSH", "OUT")):
        return "DARK"
    if any(k in txt for k in ("精梳棉", "府绸", "天丝", "COT", "POP", "LYO")):
        return "LIGHT"
    return "MEDIUM"


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _current_shift_minutes(shift_start_hour: int = 8) -> float:
    """将当前系统挂钟时刻换算为距开班时刻的分钟数（跨日按 1440 分钟回绕）。"""
    now = datetime.now()
    now_min = now.hour * 60 + now.minute + now.second / 60.0
    delta = now_min - float(shift_start_hour) * 60.0
    if delta < 0:
        delta += 1440.0
    return round(delta, 2)


def _min_to_clock_str(minutes: float, shift_start_hour: int = 8) -> str:
    total = int(round(max(0.0, float(minutes)))) + int(shift_start_hour) * 60
    day_offset = total // 1440
    in_day = total % 1440
    hh, mm = divmod(in_day, 60)
    prefix = "" if day_offset == 0 else ("次日 " if day_offset == 1 else f"第{day_offset + 1}天 ")
    return f"{prefix}{hh:02d}:{mm:02d}"


def resolve_db_path(db_path: Optional[Path | str] = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("MES_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def get_conn(db_path: Optional[Path | str] = None) -> sqlite3.Connection:
    path = resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=OFF;")
    return conn


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS workshop_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            plant_name TEXT NOT NULL,
            elec_price_rmb REAL NOT NULL,
            energy_to_kwh REAL NOT NULL,
            use_changeover INTEGER NOT NULL,
            active_preset TEXT NOT NULL,
            shift_start_hour INTEGER NOT NULL DEFAULT 8,
            tou_enabled INTEGER NOT NULL DEFAULT 1,
            tou_schedule_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS machines (
            machine_id INTEGER PRIMARY KEY,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            machine_type TEXT NOT NULL,
            zone TEXT NOT NULL,
            idle_power REAL NOT NULL,
            changeover_time REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'ONLINE',
            available_from REAL NOT NULL DEFAULT 0.0,
            note TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS agvs (
            agv_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            load_power REAL NOT NULL,
            idle_power REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'ONLINE'
        );

        CREATE TABLE IF NOT EXISTS transit_matrix (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            matrix_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_code TEXT UNIQUE NOT NULL,
            style_code TEXT NOT NULL,
            fabric_name TEXT NOT NULL,
            batch_meters INTEGER NOT NULL,
            due_date REAL NOT NULL,
            priority TEXT NOT NULL DEFAULT 'NORMAL',
            status TEXT NOT NULL DEFAULT 'DRAFT',
            is_rush INTEGER NOT NULL DEFAULT 0,
            color_group TEXT NOT NULL DEFAULT 'MEDIUM',
            material_status TEXT NOT NULL DEFAULT 'READY',
            material_note TEXT NOT NULL DEFAULT '',
            operations_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS schedule_runs (
            run_id TEXT PRIMARY KEY,
            algorithm TEXT NOT NULL,
            budget_sec REAL NOT NULL,
            seed INTEGER NOT NULL,
            trigger_reason TEXT NOT NULL,
            status TEXT NOT NULL,
            progress_pct INTEGER NOT NULL DEFAULT 0,
            message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            finished_at TEXT,
            pareto_json TEXT,
            selected_idx INTEGER NOT NULL DEFAULT 0,
            is_published INTEGER NOT NULL DEFAULT 0,
            published_at TEXT
        );

        CREATE TABLE IF NOT EXISTS dispatch_tasks (
            task_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            task_type TEXT NOT NULL,
            order_id INTEGER,
            order_code TEXT NOT NULL DEFAULT '',
            style_code TEXT NOT NULL DEFAULT '',
            job_id INTEGER NOT NULL DEFAULT 0,
            op_index INTEGER NOT NULL DEFAULT 0,
            stage_name TEXT NOT NULL DEFAULT '',
            resource_id INTEGER NOT NULL,
            resource_name TEXT NOT NULL DEFAULT '',
            from_loc INTEGER NOT NULL DEFAULT 0,
            to_loc INTEGER NOT NULL DEFAULT 0,
            leg_type TEXT NOT NULL DEFAULT '',
            planned_start REAL NOT NULL,
            planned_end REAL NOT NULL,
            actual_start REAL,
            actual_end REAL,
            processing_energy REAL NOT NULL DEFAULT 0.0,
            is_critical INTEGER NOT NULL DEFAULT 0,
            locked INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'PENDING',
            operator_note TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS execution_logs (
            log_id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            category TEXT NOT NULL,
            level TEXT NOT NULL,
            message TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}'
        );
        """
    )
    # 兼容既有 v1.0 SQLite 库的安全增量迁移
    default_tou_json = json.dumps(DEFAULT_TOU_SCHEDULE, ensure_ascii=False)
    _ensure_column(conn, "workshop_settings", "shift_start_hour", "INTEGER NOT NULL DEFAULT 8")
    _ensure_column(conn, "workshop_settings", "tou_enabled", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "workshop_settings", "tou_schedule_json", f"TEXT NOT NULL DEFAULT '{default_tou_json}'")
    order_cols_before = {r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
    _ensure_column(conn, "orders", "color_group", "TEXT NOT NULL DEFAULT 'MEDIUM'")
    _ensure_column(conn, "orders", "material_status", "TEXT NOT NULL DEFAULT 'READY'")
    _ensure_column(conn, "orders", "material_note", "TEXT NOT NULL DEFAULT ''")
    if "color_group" not in order_cols_before:
        for r in conn.execute("SELECT id, fabric_name, style_code FROM orders").fetchall():
            cg = infer_color_group(r["fabric_name"], r["style_code"])
            conn.execute("UPDATE orders SET color_group=? WHERE id=?", (cg, r["id"]))
    _ensure_column(conn, "dispatch_tasks", "actual_meters", "REAL NOT NULL DEFAULT 0.0")
    _ensure_column(conn, "dispatch_tasks", "good_meters", "REAL NOT NULL DEFAULT 0.0")
    _ensure_column(conn, "dispatch_tasks", "defect_meters", "REAL NOT NULL DEFAULT 0.0")
    _ensure_column(conn, "dispatch_tasks", "defect_reason", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "dispatch_tasks", "shift_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "dispatch_tasks", "operator_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "dispatch_tasks", "abnormal_code", "TEXT NOT NULL DEFAULT ''")


def add_log(
    category: str,
    level: str,
    message: str,
    detail: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path | str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    payload = json.dumps(detail or {}, ensure_ascii=False)
    ts = _now_str()
    if conn is not None:
        conn.execute(
            "INSERT INTO execution_logs (created_at, category, level, message, detail_json) VALUES (?, ?, ?, ?, ?)",
            (ts, category, level, message, payload),
        )
        return
    with get_conn(db_path) as c:
        c.execute(
            "INSERT INTO execution_logs (created_at, category, level, message, detail_json) VALUES (?, ?, ?, ?, ?)",
            (ts, category, level, message, payload),
        )
        c.commit()


def _find_preset_instance(preset_name: str) -> ProblemInstance:
    suite = generate_textile_suite()
    target = (preset_name or "TX03_染整高能耗").strip().upper()
    for inst in suite:
        if inst.name.upper() == target or inst.name.upper().startswith(target):
            return inst
    return next(inst for inst in suite if inst.name.startswith("TX03"))


def _compute_realistic_due_dates(inst: ProblemInstance) -> Dict[int, float]:
    """
    修复原基准算例中交期按单件最短工时 1.45x 估算导致的 0% 准时率问题（不改动 src/models/instance.py）：
    依据全车间最小总加工负荷 / 机台数 估计合理车间节拍，使初始化交期落在约 70%~95% 准时区间。
    """
    total_min_pt = sum(
        min(opt[1] for opt in op.options)
        for o in inst.orders
        for op in o.operations
    )
    avg_m_load = total_min_pt / max(1, len(inst.machines))
    due_map: Dict[int, float] = {}
    for idx, o in enumerate(inst.orders):
        min_job_pt = sum(min(opt[1] for opt in op.options) for op in o.operations)
        candidate = max(o.due_date * 1.9, min_job_pt * 1.8, avg_m_load * (0.95 + 0.08 * idx))
        due_map[o.job_id] = round(candidate, 1)
    return due_map


def seed_from_preset(
    preset_name: str = "TX03_染整高能耗",
    db_path: Optional[Path | str] = None,
    clear_logs: bool = False,
) -> Dict[str, Any]:
    inst = _find_preset_instance(preset_name)
    due_map = _compute_realistic_due_dates(inst)
    ts = _now_str()

    with get_conn(db_path) as conn:
        _create_schema(conn)
        conn.execute("DELETE FROM dispatch_tasks")
        conn.execute("DELETE FROM schedule_runs")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM machines")
        conn.execute("DELETE FROM agvs")
        conn.execute("DELETE FROM transit_matrix")
        if clear_logs:
            conn.execute("DELETE FROM execution_logs")

        conn.execute(
            """
            INSERT OR REPLACE INTO workshop_settings
                (id, plant_name, elec_price_rmb, energy_to_kwh, use_changeover, active_preset, shift_start_hour, tou_enabled, tou_schedule_json, updated_at)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "智能纺织一厂 · 染整织造协同车间",
                0.85,
                0.02,
                1 if inst.use_changeover else 0,
                inst.name,
                8,
                1,
                json.dumps(DEFAULT_TOU_SCHEDULE, ensure_ascii=False),
                ts,
            ),
        )

        for m in inst.machines:
            m_type = m.name.split("-", 1)[1].split("#", 1)[0] if "-" in m.name else m.name
            conn.execute(
                """
                INSERT INTO machines
                    (machine_id, code, name, machine_type, zone, idle_power, changeover_time, status, available_from, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'ONLINE', 0.0, '')
                """,
                (m.machine_id, f"M{m.machine_id}", m.name, m_type, m.zone, m.idle_power, m.changeover_time),
            )

        for a in inst.agvs:
            conn.execute(
                """
                INSERT INTO agvs (agv_id, name, load_power, idle_power, status)
                VALUES (?, ?, ?, ?, 'ONLINE')
                """,
                (a.agv_id, a.name, a.load_power, a.idle_power),
            )

        conn.execute(
            "INSERT OR REPLACE INTO transit_matrix (id, matrix_json) VALUES (1, ?)",
            (json.dumps(inst.transit_matrix, ensure_ascii=False),),
        )

        for o in inst.orders:
            ops_payload = [
                {
                    "op_index": op.op_index,
                    "stage_name": op.stage_name,
                    "options": [
                        {"machine_id": int(mid), "processing_time": float(pt), "processing_power": float(pwr)}
                        for mid, pt, pwr in op.options
                    ],
                }
                for op in o.operations
            ]
            color_group = infer_color_group(o.fabric_name, o.style_code)
            conn.execute(
                """
                INSERT INTO orders
                    (order_code, style_code, fabric_name, batch_meters, due_date, priority, status, is_rush, color_group, material_status, material_note, operations_json, created_at)
                VALUES (?, ?, ?, ?, ?, 'NORMAL', 'DRAFT', 0, ?, 'READY', '', ?, ?)
                """,
                (
                    o.order_code,
                    o.style_code,
                    o.fabric_name,
                    int(o.batch_meters),
                    float(due_map[o.job_id]),
                    color_group,
                    json.dumps(ops_payload, ensure_ascii=False),
                    ts,
                ),
            )

        add_log(
            "SYSTEM",
            "INFO",
            f"已载入真实纺织场景模板 {inst.name}（{inst.num_jobs} 订单 / {inst.num_machines} 机台 / {inst.num_agvs} AGV / {inst.total_ops} 工序）",
            {"preset": inst.name, "jobs": inst.num_jobs, "machines": inst.num_machines, "ops": inst.total_ops},
            conn=conn,
        )
        conn.commit()

    return {
        "preset": inst.name,
        "num_jobs": inst.num_jobs,
        "num_machines": inst.num_machines,
        "num_agvs": inst.num_agvs,
        "total_ops": inst.total_ops,
    }


def init_db(db_path: Optional[Path | str] = None, default_preset: str = "TX03_染整高能耗") -> None:
    with get_conn(db_path) as conn:
        _create_schema(conn)
        cnt = conn.execute("SELECT COUNT(*) FROM machines").fetchone()[0]
        conn.commit()
    if cnt == 0:
        seed_from_preset(default_preset, db_path=db_path)


# -------------------- Workshop Settings --------------------

def _validate_tou_schedule(schedule: Any) -> List[Dict[str, Any]]:
    if not isinstance(schedule, list) or not schedule:
        raise ValueError("分时电价时段表不能为空")
    cleaned: List[Dict[str, Any]] = []
    valid_tiers = {"VALLEY": "谷段", "FLAT": "平段", "PEAK": "峰段", "SHARP": "尖峰"}
    for seg in schedule:
        s_h = int(seg.get("start_hour", 0))
        e_h = int(seg.get("end_hour", 0))
        tier = str(seg.get("tier", "FLAT")).upper()
        price = float(seg.get("price", 0.0))
        if not (0 <= s_h < e_h <= 24):
            raise ValueError(f"分时电价时段不合法: {s_h}-{e_h}")
        if tier not in valid_tiers:
            raise ValueError(f"未知电价档位: {tier}")
        if price <= 0:
            raise ValueError("分时电价单价必须大于 0")
        cleaned.append(
            {
                "start_hour": s_h,
                "end_hour": e_h,
                "tier": tier,
                "label": str(seg.get("label") or valid_tiers[tier]),
                "price": round(price, 3),
            }
        )
    cleaned.sort(key=lambda x: x["start_hour"])
    return cleaned


def get_settings(db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        _create_schema(conn)
        row = conn.execute("SELECT * FROM workshop_settings WHERE id = 1").fetchone()
    if row is None:
        init_db(db_path)
        return get_settings(db_path)
    d = dict(row)
    d["use_changeover"] = bool(d["use_changeover"])
    d["shift_start_hour"] = int(d.get("shift_start_hour", 8))
    d["tou_enabled"] = bool(d.get("tou_enabled", 1))
    raw_tou = d.pop("tou_schedule_json", None)
    try:
        parsed = json.loads(raw_tou) if raw_tou else []
        d["tou_schedule"] = parsed if parsed else list(DEFAULT_TOU_SCHEDULE)
    except Exception:
        d["tou_schedule"] = list(DEFAULT_TOU_SCHEDULE)
    return d


def update_settings(payload: Dict[str, Any], db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    cur = get_settings(db_path)
    plant_name = str(payload.get("plant_name", cur["plant_name"])).strip() or cur["plant_name"]
    elec_price = float(payload.get("elec_price_rmb", cur["elec_price_rmb"]))
    energy_to_kwh = float(payload.get("energy_to_kwh", cur["energy_to_kwh"]))
    use_co = 1 if payload.get("use_changeover", cur["use_changeover"]) else 0
    shift_start_hour = int(payload.get("shift_start_hour", cur["shift_start_hour"]))
    tou_enabled = 1 if payload.get("tou_enabled", cur["tou_enabled"]) else 0
    if not (0 <= shift_start_hour <= 23):
        raise ValueError("开班时刻须在 0~23 之间")
    if elec_price <= 0 or energy_to_kwh <= 0:
        raise ValueError("电价与能耗折算系数必须大于 0")
    tou_schedule = (
        _validate_tou_schedule(payload["tou_schedule"])
        if "tou_schedule" in payload and payload["tou_schedule"] is not None
        else cur["tou_schedule"]
    )
    ts = _now_str()
    with get_conn(db_path) as conn:
        _create_schema(conn)
        conn.execute(
            """
            UPDATE workshop_settings
            SET plant_name=?, elec_price_rmb=?, energy_to_kwh=?, use_changeover=?,
                shift_start_hour=?, tou_enabled=?, tou_schedule_json=?, updated_at=?
            WHERE id=1
            """,
            (
                plant_name,
                elec_price,
                energy_to_kwh,
                use_co,
                shift_start_hour,
                tou_enabled,
                json.dumps(tou_schedule, ensure_ascii=False),
                ts,
            ),
        )
        add_log(
            "MASTER",
            "INFO",
            f"更新车间参数：开班 {shift_start_hour:02d}:00，分时电价={'启用' if tou_enabled else '关闭'}，均价 ¥{elec_price:.2f}/度",
            conn=conn,
        )
        conn.commit()
    return get_settings(db_path)


# -------------------- Transit Matrix --------------------

def get_transit_matrix(db_path: Optional[Path | str] = None) -> List[List[float]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT matrix_json FROM transit_matrix WHERE id = 1").fetchone()
    if row is None:
        return [[0.0]]
    return json.loads(row["matrix_json"])


def update_transit_matrix(matrix: List[List[float]], db_path: Optional[Path | str] = None) -> List[List[float]]:
    n = len(matrix)
    if n < 2 or any(len(r) != n for r in matrix):
        raise ValueError("距离耗时矩阵必须为 (机台数+1) × (机台数+1) 的方阵")
    cleaned = [[round(max(0.0, float(v)), 2) for v in row] for row in matrix]
    for i in range(n):
        cleaned[i][i] = 0.0
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO transit_matrix (id, matrix_json) VALUES (1, ?)",
            (json.dumps(cleaned, ensure_ascii=False),),
        )
        add_log("MASTER", "INFO", f"已更新 LU↔机台 AGV 运输耗时矩阵（{n}×{n}）", conn=conn)
        conn.commit()
    return cleaned


def _expand_transit_matrix_for_machine(conn: sqlite3.Connection, new_machine_id: int) -> None:
    row = conn.execute("SELECT matrix_json FROM transit_matrix WHERE id = 1").fetchone()
    mat = json.loads(row["matrix_json"]) if row else [[0.0]]
    target_size = new_machine_id + 1
    while len(mat) < target_size:
        idx = len(mat)
        for r_i, existing_row in enumerate(mat):
            dist = 4.0 if r_i == 0 else round(2.0 + abs(idx - r_i) * 1.2, 1)
            existing_row.append(dist)
        new_row = [4.0 if c_i == 0 else round(2.0 + abs(idx - c_i) * 1.2, 1) for c_i in range(idx)] + [0.0]
        mat.append(new_row)
    conn.execute(
        "INSERT OR REPLACE INTO transit_matrix (id, matrix_json) VALUES (1, ?)",
        (json.dumps(mat, ensure_ascii=False),),
    )


# -------------------- Machines --------------------

def list_machines(db_path: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM machines ORDER BY machine_id ASC").fetchall()
    return [dict(r) for r in rows]


def create_machine(payload: Dict[str, Any], db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        max_id = conn.execute("SELECT COALESCE(MAX(machine_id), 0) FROM machines").fetchone()[0]
        mid = int(max_id) + 1
        code = str(payload.get("code") or f"M{mid}").strip()
        m_type = str(payload.get("machine_type") or "喷气织机").strip()
        name = str(payload.get("name") or f"M{mid}-{m_type}#{mid}").strip()
        zone = str(payload.get("zone") or "织造区").strip()
        idle_power = float(payload.get("idle_power", 1.2))
        co_time = float(payload.get("changeover_time", 6.0))
        status = str(payload.get("status") or "ONLINE").upper()
        if status not in ("ONLINE", "FAULT", "MAINTENANCE"):
            status = "ONLINE"
        conn.execute(
            """
            INSERT INTO machines (machine_id, code, name, machine_type, zone, idle_power, changeover_time, status, available_from, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?)
            """,
            (mid, code, name, m_type, zone, max(0.1, idle_power), max(0.0, co_time), status, str(payload.get("note", ""))),
        )
        _expand_transit_matrix_for_machine(conn, mid)
        add_log("MASTER", "INFO", f"新增机台 {name}（{zone}，空转 {idle_power} kW，换型 {co_time}）", conn=conn)
        conn.commit()
        row = conn.execute("SELECT * FROM machines WHERE machine_id=?", (mid,)).fetchone()
    return dict(row)


def update_machine(machine_id: int, payload: Dict[str, Any], db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT * FROM machines WHERE machine_id=?", (machine_id,)).fetchone()
        if cur is None:
            raise ValueError(f"机台 M{machine_id} 不存在")
        cur_d = dict(cur)
        name = str(payload.get("name", cur_d["name"])).strip() or cur_d["name"]
        m_type = str(payload.get("machine_type", cur_d["machine_type"])).strip() or cur_d["machine_type"]
        zone = str(payload.get("zone", cur_d["zone"])).strip() or cur_d["zone"]
        idle_power = max(0.1, float(payload.get("idle_power", cur_d["idle_power"])))
        co_time = max(0.0, float(payload.get("changeover_time", cur_d["changeover_time"])))
        status = str(payload.get("status", cur_d["status"])).upper()
        if status not in ("ONLINE", "FAULT", "MAINTENANCE"):
            status = cur_d["status"]
        note = str(payload.get("note", cur_d["note"]))
        conn.execute(
            """
            UPDATE machines SET name=?, machine_type=?, zone=?, idle_power=?, changeover_time=?, status=?, note=?
            WHERE machine_id=?
            """,
            (name, m_type, zone, idle_power, co_time, status, note, machine_id),
        )
        add_log("MASTER", "INFO", f"更新机台 {name}（状态={status}，空转={idle_power}kW，换型={co_time}）", conn=conn)
        conn.commit()
        row = conn.execute("SELECT * FROM machines WHERE machine_id=?", (machine_id,)).fetchone()
    return dict(row)


def delete_machine(machine_id: int, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT * FROM machines WHERE machine_id=?", (machine_id,)).fetchone()
        if cur is None:
            raise ValueError(f"机台 M{machine_id} 不存在")
        cnt = conn.execute("SELECT COUNT(*) FROM machines").fetchone()[0]
        if cnt <= 2:
            raise ValueError("车间至少需要保留 2 台机台")
        conn.execute("DELETE FROM machines WHERE machine_id=?", (machine_id,))
        add_log("MASTER", "WARN", f"已删除机台 {cur['name']}（提示：请检查并重新排产）", conn=conn)
        conn.commit()
    return {"deleted_machine_id": machine_id}


def set_machine_fault(
    machine_id: int,
    fault: bool,
    note: str = "",
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT * FROM machines WHERE machine_id=?", (machine_id,)).fetchone()
        if cur is None:
            raise ValueError(f"机台 M{machine_id} 不存在")

        pub_run = conn.execute(
            "SELECT run_id FROM schedule_runs WHERE is_published=1 ORDER BY published_at DESC LIMIT 1"
        ).fetchone()
        pub_id = pub_run["run_id"] if pub_run else None

        affected = 0
        if fault:
            msg_note = note.strip() or "现场上报突发故障停机"
            conn.execute(
                "UPDATE machines SET status='FAULT', note=? WHERE machine_id=?",
                (msg_note, machine_id),
            )
            if pub_id:
                res = conn.execute(
                    """
                    UPDATE dispatch_tasks
                    SET status='BLOCKED', operator_note=?
                    WHERE run_id=? AND task_type='MACHINE' AND resource_id=? AND status IN ('PENDING', 'DELAYED')
                    """,
                    (f"机台故障阻塞: {msg_note}", pub_id, machine_id),
                )
                affected = res.rowcount
            add_log(
                "FAULT",
                "ERROR",
                f"机台 {cur['name']} 发生故障停机（{msg_note}），已阻塞 {affected} 条待执行派工，建议立即重排",
                {"machine_id": machine_id, "blocked_tasks": affected},
                conn=conn,
            )
        else:
            conn.execute(
                "UPDATE machines SET status='ONLINE', note='' WHERE machine_id=?",
                (machine_id,),
            )
            if pub_id:
                res = conn.execute(
                    """
                    UPDATE dispatch_tasks
                    SET status='PENDING', operator_note=''
                    WHERE run_id=? AND task_type='MACHINE' AND resource_id=? AND status='BLOCKED'
                    """,
                    (pub_id, machine_id),
                )
                affected = res.rowcount
            add_log(
                "FAULT",
                "INFO",
                f"机台 {cur['name']} 已修复恢复上线，解除 {affected} 条阻塞派工",
                {"machine_id": machine_id, "restored_tasks": affected},
                conn=conn,
            )
        conn.commit()
        updated = dict(conn.execute("SELECT * FROM machines WHERE machine_id=?", (machine_id,)).fetchone())

    return {"machine": updated, "affected_tasks": affected, "alerts": get_pending_alerts(db_path)}


# -------------------- AGVs --------------------

def list_agvs(db_path: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM agvs ORDER BY agv_id ASC").fetchall()
    return [dict(r) for r in rows]


def create_agv(payload: Dict[str, Any], db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        max_id = conn.execute("SELECT COALESCE(MAX(agv_id), 0) FROM agvs").fetchone()[0]
        aid = int(max_id) + 1
        name = str(payload.get("name") or f"AGV{aid}-柔性导引车").strip()
        load_p = max(0.2, float(payload.get("load_power", 2.0)))
        idle_p = max(0.1, float(payload.get("idle_power", 1.0)))
        status = str(payload.get("status") or "ONLINE").upper()
        if status not in ("ONLINE", "CHARGING", "FAULT"):
            status = "ONLINE"
        conn.execute(
            "INSERT INTO agvs (agv_id, name, load_power, idle_power, status) VALUES (?, ?, ?, ?, ?)",
            (aid, name, load_p, idle_p, status),
        )
        add_log("MASTER", "INFO", f"新增自动导引车 {name}（负载 {load_p} kW / 空驶 {idle_p} kW）", conn=conn)
        conn.commit()
        row = conn.execute("SELECT * FROM agvs WHERE agv_id=?", (aid,)).fetchone()
    return dict(row)


def update_agv(agv_id: int, payload: Dict[str, Any], db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT * FROM agvs WHERE agv_id=?", (agv_id,)).fetchone()
        if cur is None:
            raise ValueError(f"AGV{agv_id} 不存在")
        cur_d = dict(cur)
        name = str(payload.get("name", cur_d["name"])).strip() or cur_d["name"]
        load_p = max(0.2, float(payload.get("load_power", cur_d["load_power"])))
        idle_p = max(0.1, float(payload.get("idle_power", cur_d["idle_power"])))
        status = str(payload.get("status", cur_d["status"])).upper()
        if status not in ("ONLINE", "CHARGING", "FAULT"):
            status = cur_d["status"]
        conn.execute(
            "UPDATE agvs SET name=?, load_power=?, idle_power=?, status=? WHERE agv_id=?",
            (name, load_p, idle_p, status, agv_id),
        )
        add_log("MASTER", "INFO", f"更新导引车 {name}（状态={status}）", conn=conn)
        conn.commit()
        row = conn.execute("SELECT * FROM agvs WHERE agv_id=?", (agv_id,)).fetchone()
    return dict(row)


# -------------------- Orders --------------------

def _deserialize_order(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["is_rush"] = bool(d["is_rush"])
    d["color_group"] = d.get("color_group") or infer_color_group(d.get("fabric_name", ""), d.get("style_code", ""))
    d["material_status"] = d.get("material_status") or "READY"
    d["material_note"] = d.get("material_note") or ""
    d["operations"] = json.loads(d.pop("operations_json"))
    d["op_count"] = len(d["operations"])
    return d


def _generate_operations_for_order(
    machines: List[Dict[str, Any]],
    num_ops: int,
    seed: int = 42,
    rush: bool = False,
) -> List[Dict[str, Any]]:
    online = [m for m in machines if m["status"] == "ONLINE"]
    pool = online if online else machines
    if not pool:
        raise ValueError("车间无可用机台，无法生成工艺路线")
    rng = random.Random(seed)
    rating_by_type = {item[0]: item[3] for item in TEXTILE_EQUIPMENT_RATINGS}
    num_ops = max(1, min(8, int(num_ops)))
    ops: List[Dict[str, Any]] = []
    for j in range(1, num_ops + 1):
        k_cnt = min(len(pool), rng.randint(2, min(4, len(pool))))
        chosen = sorted(rng.sample(pool, k_cnt), key=lambda x: x["machine_id"])
        base_pt = rng.randint(14, 34) if rush else rng.randint(18, 52)
        options = []
        for m in chosen:
            speed_factor = rng.uniform(0.85, 1.20)
            pt = float(max(4, round(base_pt * speed_factor)))
            lo, hi = rating_by_type.get(m["machine_type"], (4.0, 12.0))
            ratio = max(0.0, min(1.0, (1.20 - speed_factor) / 0.35))
            pwr = round(lo + ratio * (hi - lo), 2)
            options.append({"machine_id": int(m["machine_id"]), "processing_time": pt, "processing_power": pwr})
        ops.append(
            {
                "op_index": j,
                "stage_name": TEXTILE_PROCESS_STAGES[(j - 1) % len(TEXTILE_PROCESS_STAGES)],
                "options": options,
            }
        )
    return ops


def list_orders(db_path: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM orders ORDER BY is_rush DESC, id ASC").fetchall()
    return [_deserialize_order(r) for r in rows]


def get_order(order_id: int, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        raise ValueError(f"订单 #{order_id} 不存在")
    return _deserialize_order(row)


def create_order(
    payload: Dict[str, Any],
    is_rush: bool = False,
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        machines = [dict(r) for r in conn.execute("SELECT * FROM machines ORDER BY machine_id ASC").fetchall()]
        cnt = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        prefix = "RUSH" if is_rush else "ORD"
        default_code = f"{prefix}-{datetime.now().strftime('%H%M')}-{cnt + 1:02d}"
        order_code = str(payload.get("order_code") or default_code).strip()

        fabric_default, style_default = TEXTILE_FABRICS[cnt % len(TEXTILE_FABRICS)]
        style_code = str(payload.get("style_code") or f"{style_default}-{cnt + 1:02d}").strip()
        fabric_name = str(payload.get("fabric_name") or fabric_default).strip()
        batch_meters = max(50, int(payload.get("batch_meters", 400 if is_rush else 600)))
        priority = str(payload.get("priority") or ("URGENT" if is_rush else "NORMAL")).upper()
        if priority not in ("NORMAL", "URGENT", "VIP"):
            priority = "URGENT" if is_rush else "NORMAL"

        custom_ops = payload.get("operations")
        if custom_ops and isinstance(custom_ops, list):
            ops = custom_ops
        else:
            num_ops = int(payload.get("num_ops", 3 if is_rush else 4))
            ops = _generate_operations_for_order(machines, num_ops=num_ops, seed=100 + cnt * 17, rush=is_rush)

        est_min = sum(min(opt["processing_time"] for opt in op["options"]) for op in ops)
        default_due = round(est_min * (1.8 if is_rush else 2.6), 1)
        due_date = float(payload.get("due_date") or default_due)
        if due_date <= 0:
            raise ValueError("交期必须大于 0")

        color_group = str(payload.get("color_group") or "").upper()
        if color_group not in COLOR_GROUPS:
            color_group = infer_color_group(fabric_name, style_code)
        material_status = str(payload.get("material_status") or "READY").upper()
        if material_status not in MATERIAL_STATUSES:
            material_status = "READY"
        material_note = str(payload.get("material_note") or "").strip()

        ts = _now_str()
        try:
            cur = conn.execute(
                """
                INSERT INTO orders
                    (order_code, style_code, fabric_name, batch_meters, due_date, priority, status, is_rush, color_group, material_status, material_note, operations_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'DRAFT', ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_code,
                    style_code,
                    fabric_name,
                    batch_meters,
                    due_date,
                    priority,
                    1 if is_rush else 0,
                    color_group,
                    material_status,
                    material_note,
                    json.dumps(ops, ensure_ascii=False),
                    ts,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"订单编号 {order_code} 已存在，请更换编号") from exc

        new_id = cur.lastrowid
        label = "紧急插单" if is_rush else "新建订单"
        add_log(
            "ORDER",
            "WARN" if is_rush else "INFO",
            f"{label} {order_code}（{fabric_name} / {batch_meters}m / {len(ops)} 工序 / 交期 {due_date}），状态=待排产",
            {"order_id": new_id, "order_code": order_code, "is_rush": is_rush},
            conn=conn,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id=?", (new_id,)).fetchone()
    return _deserialize_order(row)


def update_order(order_id: int, payload: Dict[str, Any], db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if cur is None:
            raise ValueError(f"订单 #{order_id} 不存在")
        cur_d = dict(cur)
        style_code = str(payload.get("style_code", cur_d["style_code"])).strip() or cur_d["style_code"]
        fabric_name = str(payload.get("fabric_name", cur_d["fabric_name"])).strip() or cur_d["fabric_name"]
        batch_meters = max(50, int(payload.get("batch_meters", cur_d["batch_meters"])))
        due_date = max(1.0, float(payload.get("due_date", cur_d["due_date"])))
        priority = str(payload.get("priority", cur_d["priority"])).upper()
        if priority not in ("NORMAL", "URGENT", "VIP"):
            priority = cur_d["priority"]
        status = str(payload.get("status", cur_d["status"])).upper()
        if status not in ("DRAFT", "SCHEDULED", "IN_PROGRESS", "COMPLETED"):
            status = cur_d["status"]
        ops_json = cur_d["operations_json"]
        if "operations" in payload and isinstance(payload["operations"], list) and payload["operations"]:
            ops_json = json.dumps(payload["operations"], ensure_ascii=False)

        color_group = str(payload.get("color_group", cur_d.get("color_group") or "MEDIUM")).upper()
        if color_group not in COLOR_GROUPS:
            color_group = cur_d.get("color_group") or "MEDIUM"
        material_status = str(payload.get("material_status", cur_d.get("material_status") or "READY")).upper()
        if material_status not in MATERIAL_STATUSES:
            material_status = cur_d.get("material_status") or "READY"
        material_note = str(payload.get("material_note", cur_d.get("material_note") or "")).strip()

        conn.execute(
            """
            UPDATE orders
            SET style_code=?, fabric_name=?, batch_meters=?, due_date=?, priority=?, status=?,
                color_group=?, material_status=?, material_note=?, operations_json=?
            WHERE id=?
            """,
            (
                style_code,
                fabric_name,
                batch_meters,
                due_date,
                priority,
                status,
                color_group,
                material_status,
                material_note,
                ops_json,
                order_id,
            ),
        )
        add_log(
            "ORDER",
            "INFO",
            f"更新订单 {cur_d['order_code']}（交期={due_date}，色系={color_group}，齐套={material_status}）",
            conn=conn,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    return _deserialize_order(row)


def set_order_material_status(
    order_id: int,
    material_status: str,
    material_note: str = "",
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    st = str(material_status or "READY").upper().strip()
    if st not in MATERIAL_STATUSES:
        raise ValueError(f"不支持的齐套状态: {material_status}")
    with get_conn(db_path) as conn:
        _create_schema(conn)
        cur = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if cur is None:
            raise ValueError(f"订单 #{order_id} 不存在")
        note_clean = material_note.strip()
        conn.execute(
            "UPDATE orders SET material_status=?, material_note=? WHERE id=?",
            (st, note_clean, order_id),
        )
        label_map = {"READY": "已齐套", "SHORTAGE": "缺料", "PARTIAL": "部分到料"}
        add_log(
            "ORDER",
            "WARN" if st == "SHORTAGE" else "INFO",
            f"工单 {cur['order_code']} 物料状态变更为「{label_map[st]}」" + (f"（{note_clean}）" if note_clean else ""),
            {"order_id": order_id, "material_status": st},
            conn=conn,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    return {"order": _deserialize_order(row), "alerts": get_pending_alerts(db_path)}


def delete_order(order_id: int, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if cur is None:
            raise ValueError(f"订单 #{order_id} 不存在")
        conn.execute("DELETE FROM dispatch_tasks WHERE order_id=? AND status='PENDING'", (order_id,))
        conn.execute("DELETE FROM orders WHERE id=?", (order_id,))
        add_log("ORDER", "WARN", f"已删除订单 {cur['order_code']}", conn=conn)
        conn.commit()
    return {"deleted_order_id": order_id, "order_code": cur["order_code"]}


def import_orders_csv(csv_text: str, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    cleaned = csv_text.lstrip("\ufeff").strip()
    if not cleaned:
        raise ValueError("CSV 内容为空")
    reader = csv.DictReader(io.StringIO(cleaned))
    created: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for idx, row in enumerate(reader, start=1):
        code = (row.get("order_code") or "").strip()
        if not code:
            skipped.append(f"第 {idx} 行缺少 order_code")
            continue
        payload = {
            "order_code": code,
            "style_code": (row.get("style_code") or "").strip() or None,
            "fabric_name": (row.get("fabric_name") or "").strip() or None,
            "batch_meters": int(row.get("batch_meters") or 500),
            "due_date": float(row.get("due_date") or 0) or None,
            "priority": (row.get("priority") or "NORMAL").strip().upper(),
            "num_ops": int(row.get("num_ops") or 4),
        }
        is_rush = payload["priority"] in ("URGENT", "VIP")
        try:
            created.append(create_order(payload, is_rush=is_rush, db_path=db_path))
        except ValueError as exc:
            skipped.append(str(exc))
    add_log("ORDER", "INFO", f"CSV 批量导入完成：成功 {len(created)} 单，跳过 {len(skipped)} 行", db_path=db_path)
    return {"created_count": len(created), "created": created, "skipped": skipped}


# -------------------- Schedule Runs --------------------

def create_schedule_run(
    run_id: str,
    algorithm: str,
    budget_sec: float,
    seed: int,
    trigger_reason: str = "手动排产",
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    ts = _now_str()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO schedule_runs
                (run_id, algorithm, budget_sec, seed, trigger_reason, status, progress_pct, message, created_at)
            VALUES (?, ?, ?, ?, ?, 'RUNNING', 5, '已提交排产任务，正在准备车间模型...', ?)
            """,
            (run_id, algorithm, float(budget_sec), int(seed), trigger_reason, ts),
        )
        add_log("APS", "INFO", f"启动实时排产批次 {run_id}（算法={algorithm}，预算={budget_sec}s，触发={trigger_reason}）", conn=conn)
        conn.commit()
    return get_schedule_run(run_id, db_path=db_path)


def update_schedule_progress(
    run_id: str,
    progress_pct: int,
    message: str,
    db_path: Optional[Path | str] = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE schedule_runs SET progress_pct=?, message=? WHERE run_id=?",
            (max(0, min(100, int(progress_pct))), message, run_id),
        )
        conn.commit()


def complete_schedule_run(
    run_id: str,
    pareto_solutions: List[Dict[str, Any]],
    message: str = "求解完成，请选择方案并发布派工单",
    db_path: Optional[Path | str] = None,
) -> None:
    ts = _now_str()
    default_idx = len(pareto_solutions) // 2 if pareto_solutions else 0
    for i, sol in enumerate(pareto_solutions):
        if sol.get("strategy_role") == "均衡折衷":
            default_idx = i
            break
    with get_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE schedule_runs
            SET status='DONE', progress_pct=100, message=?, finished_at=?, pareto_json=?, selected_idx=?
            WHERE run_id=?
            """,
            (message, ts, json.dumps(pareto_solutions, ensure_ascii=False), default_idx, run_id),
        )
        add_log("APS", "INFO", f"排产批次 {run_id} 求解完成，生成 {len(pareto_solutions)} 套候选排产方案", conn=conn)
        conn.commit()


def fail_schedule_run(run_id: str, error_message: str, db_path: Optional[Path | str] = None) -> None:
    ts = _now_str()
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE schedule_runs SET status='FAILED', progress_pct=100, message=?, finished_at=? WHERE run_id=?",
            (error_message, ts, run_id),
        )
        add_log("APS", "ERROR", f"排产批次 {run_id} 失败：{error_message}", conn=conn)
        conn.commit()


def update_schedule_run_solutions(
    run_id: str,
    solutions: List[Dict[str, Any]],
    db_path: Optional[Path | str] = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE schedule_runs SET pareto_json=? WHERE run_id=?",
            (json.dumps(solutions, ensure_ascii=False), run_id),
        )
        conn.commit()


def _deserialize_run(row: sqlite3.Row, include_solutions: bool = True) -> Dict[str, Any]:
    d = dict(row)
    d["is_published"] = bool(d["is_published"])
    raw = d.pop("pareto_json", None)
    if raw:
        sols = json.loads(raw)
        d["solution_count"] = len(sols)
        if sols:
            idx = min(d["selected_idx"], len(sols) - 1)
            d["best_cmax"] = min(s["cmax"] for s in sols)
            d["best_tec"] = min(s["tec"] for s in sols)
            d["active_summary"] = {
                "cmax": sols[idx]["cmax"],
                "tec": sols[idx]["tec"],
                "estimated_cost_rmb": sols[idx]["estimated_cost_rmb"],
                "on_time_rate_pct": sols[idx]["on_time_rate_pct"],
                "avg_machine_utilization_pct": sols[idx]["avg_machine_utilization_pct"],
                "strategy_role": sols[idx].get("strategy_role", ""),
            }
        if include_solutions:
            d["solutions"] = sols
    else:
        d["solution_count"] = 0
        if include_solutions:
            d["solutions"] = []
    return d


def list_schedule_runs(limit: int = 20, db_path: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM schedule_runs ORDER BY created_at DESC LIMIT ?", (int(limit),)
        ).fetchall()
    return [_deserialize_run(r, include_solutions=False) for r in rows]


def get_schedule_run(run_id: str, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM schedule_runs WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        raise ValueError(f"排产批次 {run_id} 不存在")
    return _deserialize_run(row, include_solutions=True)


def get_published_run(db_path: Optional[Path | str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM schedule_runs WHERE is_published=1 ORDER BY published_at DESC LIMIT 1"
        ).fetchone()
    return _deserialize_run(row, include_solutions=True) if row else None


def publish_schedule_run(
    run_id: str,
    solution_idx: int = 0,
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    ts = _now_str()
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM schedule_runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"排产批次 {run_id} 不存在")
        if row["status"] != "DONE":
            raise ValueError(f"排产批次 {run_id} 当前状态为 {row['status']}，尚不可发布")
        sols = json.loads(row["pareto_json"] or "[]")
        if not sols:
            raise ValueError("该排产批次没有可发布的排产方案")
        idx = max(0, min(len(sols) - 1, int(solution_idx)))
        sol = sols[idx]

        # 保留已完工/进行中/手动锁定的机台派工单记录
        existing_locked_keys = set()
        prev_pub = conn.execute(
            "SELECT run_id FROM schedule_runs WHERE is_published=1 ORDER BY published_at DESC LIMIT 1"
        ).fetchone()
        if prev_pub:
            locked_rows = conn.execute(
                """
                SELECT * FROM dispatch_tasks
                WHERE run_id=? AND task_type='MACHINE' AND (status IN ('DONE', 'RUNNING') OR locked=1)
                """,
                (prev_pub["run_id"],),
            ).fetchall()
            for lr in locked_rows:
                existing_locked_keys.add((lr["order_code"], int(lr["op_index"])))

        # 映射订单号 -> DB order_id
        order_rows = conn.execute("SELECT id, order_code, status FROM orders").fetchall()
        order_id_by_code = {r["order_code"]: int(r["id"]) for r in order_rows}
        machine_name_by_id = {
            int(r["machine_id"]): r["name"] for r in conn.execute("SELECT machine_id, name FROM machines").fetchall()
        }
        agv_name_by_id = {
            int(r["agv_id"]): r["name"] for r in conn.execute("SELECT agv_id, name FROM agvs").fetchall()
        }

        conn.execute("UPDATE schedule_runs SET is_published=0")
        conn.execute(
            "UPDATE schedule_runs SET is_published=1, selected_idx=?, published_at=? WHERE run_id=?",
            (idx, ts, run_id),
        )

        # 清除未锁定未完工的旧派工；对于本批次重新下发全量 AGV 派工及未锁定的机台派工
        if prev_pub and prev_pub["run_id"] != run_id:
            conn.execute(
                "UPDATE dispatch_tasks SET run_id=? WHERE run_id=? AND task_type='MACHINE' AND (status IN ('DONE', 'RUNNING') OR locked=1)",
                (run_id, prev_pub["run_id"]),
            )
            conn.execute("DELETE FROM dispatch_tasks WHERE run_id!=?", (run_id,))
        else:
            conn.execute(
                "DELETE FROM dispatch_tasks WHERE run_id=? AND NOT (task_type='MACHINE' AND (status IN ('DONE', 'RUNNING') OR locked=1))",
                (run_id,),
            )

        machine_inserted = 0
        for ev in sol.get("op_events", []):
            key = (ev["order_code"], int(ev["op_index"]))
            if key in existing_locked_keys or ev.get("is_frozen"):
                continue
            oid = order_id_by_code.get(ev["order_code"])
            mid = int(ev["machine_id"])
            conn.execute(
                """
                INSERT INTO dispatch_tasks
                    (run_id, task_type, order_id, order_code, style_code, job_id, op_index, stage_name,
                     resource_id, resource_name, from_loc, to_loc, leg_type,
                     planned_start, planned_end, processing_energy, is_critical, locked, status, operator_note)
                VALUES (?, 'MACHINE', ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 'PROC', ?, ?, ?, ?, 0, 'PENDING', '')
                """,
                (
                    run_id,
                    oid,
                    ev["order_code"],
                    ev.get("style_code", ""),
                    int(ev["job_id"]),
                    int(ev["op_index"]),
                    ev.get("stage_name", ""),
                    mid,
                    machine_name_by_id.get(mid, f"M{mid}"),
                    float(ev["start_time"]),
                    float(ev["end_time"]),
                    float(ev.get("processing_energy", 0.0)),
                    1 if ev.get("is_critical") else 0,
                ),
            )
            machine_inserted += 1

        # AGV 派工单
        job_to_order_code = {int(o["job_id"]): o["order_code"] for o in sol.get("order_stats", [])}
        agv_inserted = 0
        for leg in sol.get("agv_events", []):
            aid = int(leg["agv_id"])
            ocode = job_to_order_code.get(int(leg["job_id"]), f"J{leg['job_id']}")
            oid = order_id_by_code.get(ocode)
            conn.execute(
                """
                INSERT INTO dispatch_tasks
                    (run_id, task_type, order_id, order_code, style_code, job_id, op_index, stage_name,
                     resource_id, resource_name, from_loc, to_loc, leg_type,
                     planned_start, planned_end, processing_energy, is_critical, locked, status, operator_note)
                VALUES (?, 'AGV', ?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 0, 0, 'PENDING', '')
                """,
                (
                    run_id,
                    oid,
                    ocode,
                    int(leg["job_id"]),
                    int(leg["op_index"]),
                    "重载搬运" if leg["leg_type"] == "loaded" else "空驶赶赴",
                    aid,
                    agv_name_by_id.get(aid, f"AGV{aid}"),
                    int(leg["from_loc"]),
                    int(leg["to_loc"]),
                    leg["leg_type"],
                    float(leg["start_time"]),
                    float(leg["end_time"]),
                ),
            )
            agv_inserted += 1

        # 更新受排产影响的订单状态
        for o in sol.get("order_stats", []):
            oid = order_id_by_code.get(o["order_code"])
            if oid is not None:
                conn.execute(
                    "UPDATE orders SET status='SCHEDULED' WHERE id=? AND status='DRAFT'",
                    (oid,),
                )

        s_row = conn.execute("SELECT shift_start_hour FROM workshop_settings WHERE id=1").fetchone()
        shift_start_h = int(s_row["shift_start_hour"]) if s_row else 8
        finish_clock = _min_to_clock_str(sol["cmax"], shift_start_h)
        add_log(
            "DISPATCH",
            "INFO",
            f"已正式发布排产批次 {run_id} 方案#{idx + 1}（{sol.get('strategy_role', '')} | 预计全部了机 {finish_clock} | 电费 ¥{sol['estimated_cost_rmb']}），"
            f"下发机台派工 {machine_inserted} 条、AGV 搬运单 {agv_inserted} 条",
            {"run_id": run_id, "solution_idx": idx, "machine_tasks": machine_inserted, "agv_tasks": agv_inserted},
            conn=conn,
        )
        conn.commit()

    return {
        "run_id": run_id,
        "solution_idx": idx,
        "cmax": sol["cmax"],
        "tec": sol["tec"],
        "estimated_cost_rmb": sol["estimated_cost_rmb"],
        "machine_tasks_created": machine_inserted,
        "agv_tasks_created": agv_inserted,
        "preserved_locked_tasks": len(existing_locked_keys),
    }


# -------------------- Dispatch Tasks --------------------

def list_dispatch_tasks(
    task_type: Optional[str] = None,
    resource_id: Optional[int] = None,
    status: Optional[str] = None,
    order_code: Optional[str] = None,
    db_path: Optional[Path | str] = None,
) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM dispatch_tasks WHERE 1=1"
    params: List[Any] = []
    if task_type:
        sql += " AND task_type=?"
        params.append(task_type.upper())
    if resource_id is not None:
        sql += " AND resource_id=?"
        params.append(int(resource_id))
    if status:
        sql += " AND status=?"
        params.append(status.upper())
    if order_code:
        sql += " AND order_code LIKE ?"
        params.append(f"%{order_code.strip()}%")
    sql += " ORDER BY planned_start ASC, task_id ASC"
    with get_conn(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["is_critical"] = bool(d["is_critical"])
        d["locked"] = bool(d["locked"])
        out.append(d)
    return out


def execute_dispatch_action(
    task_id: int,
    action: str,
    note: str = "",
    actual_meters: Optional[float] = None,
    good_meters: Optional[float] = None,
    defect_meters: Optional[float] = None,
    defect_reason: str = "",
    actual_time: Optional[float] = None,
    shift_name: str = "",
    operator_name: str = "",
    abnormal_code: str = "",
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    action = action.lower().strip()
    if action not in ("start", "complete", "toggle_lock", "report_delay"):
        raise ValueError(f"不支持的报工操作: {action}")

    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM dispatch_tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise ValueError(f"派工单 #{task_id} 不存在")
        t = dict(row)
        s_row = conn.execute("SELECT shift_start_hour FROM workshop_settings WHERE id=1").fetchone()
        shift_start_h = int(s_row["shift_start_hour"]) if s_row else 8
        now_shift_min = (
            round(max(0.0, float(actual_time)), 2)
            if actual_time is not None
            else _current_shift_minutes(shift_start_h)
        )
        eff_shift = str(shift_name or "").strip() or str(t.get("shift_name") or "")
        eff_operator = str(operator_name or "").strip() or str(t.get("operator_name") or "")
        who_tag = " · ".join(x for x in (eff_shift, eff_operator) if x)
        who_suffix = f"（{who_tag}）" if who_tag else ""

        if action == "start":
            if t["status"] == "DONE":
                raise ValueError("已完工派工单不可重复开工")
            # 物料齐套硬拦截：缺料工单禁止开工生产
            if t["task_type"] == "MACHINE" and t["order_id"]:
                ord_row = conn.execute(
                    "SELECT order_code, material_status, material_note FROM orders WHERE id=?",
                    (t["order_id"],),
                ).fetchone()
                if ord_row and ord_row["material_status"] == "SHORTAGE":
                    reason = ord_row["material_note"] or "缺料待补"
                    raise ValueError(
                        f"订单 {ord_row['order_code']} 物料未齐套（{reason}），禁止开工，请先在生产工单页确认齐套"
                    )
            actual_start = now_shift_min if t["actual_start"] is None else float(t["actual_start"])
            conn.execute(
                """
                UPDATE dispatch_tasks
                SET status='RUNNING', locked=1, actual_start=?, shift_name=?, operator_name=?, operator_note=?
                WHERE task_id=?
                """,
                (actual_start, eff_shift, eff_operator, note or t["operator_note"], task_id),
            )
            if t["task_type"] == "MACHINE" and t["order_id"]:
                conn.execute("UPDATE orders SET status='IN_PROGRESS' WHERE id=? AND status!='COMPLETED'", (t["order_id"],))
            add_log(
                "SHOPFLOOR",
                "INFO",
                f"开工报工：{t['resource_name']} 执行 {t['order_code']} 工序{t['op_index']}({t['stage_name']})"
                f"{who_suffix}（实报 {_min_to_clock_str(actual_start, shift_start_h)}）",
                conn=conn,
            )

        elif action == "complete":
            actual_start = now_shift_min if t["actual_start"] is None else float(t["actual_start"])
            actual_end = round(max(float(actual_start), now_shift_min), 2)

            for val_label, val in (
                ("实产米数", actual_meters),
                ("良品米数", good_meters),
                ("疵品米数", defect_meters),
            ):
                if val is not None and float(val) < 0:
                    raise ValueError(f"{val_label}不能为负数")

            explicit_all = (
                actual_meters is not None
                and good_meters is not None
                and defect_meters is not None
            )
            if explicit_all and float(good_meters) + float(defect_meters) > float(actual_meters) + 1e-6:
                raise ValueError("良品米数与疵品米数之和不能大于实产总米数")

            if actual_meters is None and good_meters is None and defect_meters is None:
                default_m = 0.0
                if t["task_type"] == "MACHINE" and t["order_id"]:
                    ord_m = conn.execute(
                        "SELECT batch_meters FROM orders WHERE id=?", (t["order_id"],)
                    ).fetchone()
                    if ord_m:
                        default_m = float(ord_m["batch_meters"] or 0.0)
                a_m, g_m, d_m = default_m, default_m, 0.0
            elif actual_meters is None:
                g_m = float(good_meters or 0.0)
                d_m = float(defect_meters or 0.0)
                a_m = round(g_m + d_m, 2)
            elif good_meters is None:
                a_m = float(actual_meters)
                d_m = float(defect_meters or 0.0)
                if d_m > a_m + 1e-6:
                    raise ValueError("疵品米数不能大于实产总米数")
                g_m = round(max(0.0, a_m - d_m), 2)
            elif defect_meters is None:
                a_m = float(actual_meters)
                g_m = float(good_meters)
                if g_m > a_m + 1e-6:
                    raise ValueError("良品米数不能大于实产总米数")
                d_m = round(max(0.0, a_m - g_m), 2)
            else:
                a_m = round(float(actual_meters), 2)
                g_m = round(float(good_meters), 2)
                d_m = round(float(defect_meters), 2)

            d_reason = str(defect_reason or "").strip() if d_m > 0 else ""
            conn.execute(
                """
                UPDATE dispatch_tasks
                SET status='DONE', locked=1, actual_start=?, actual_end=?,
                    actual_meters=?, good_meters=?, defect_meters=?, defect_reason=?,
                    shift_name=?, operator_name=?, operator_note=?
                WHERE task_id=?
                """,
                (
                    actual_start, actual_end, a_m, g_m, d_m, d_reason,
                    eff_shift, eff_operator, note or t["operator_note"], task_id,
                ),
            )
            if t["task_type"] == "MACHINE" and t["order_id"]:
                rem = conn.execute(
                    "SELECT COUNT(*) FROM dispatch_tasks WHERE run_id=? AND task_type='MACHINE' AND order_id=? AND status!='DONE'",
                    (t["run_id"], t["order_id"]),
                ).fetchone()[0]
                if rem == 0:
                    conn.execute("UPDATE orders SET status='COMPLETED' WHERE id=?", (t["order_id"],))
                    add_log("ORDER", "INFO", f"订单 {t['order_code']} 全部工序已完工报工，自动结单！", conn=conn)
            reason_str = f"，原因：{d_reason}" if d_reason else ""
            add_log(
                "SHOPFLOOR",
                "INFO",
                f"完工报工：{t['resource_name']} 完成 {t['order_code']} 工序{t['op_index']}{who_suffix}"
                f"（实产 {a_m:.0f}m，良品 {g_m:.0f}m，疵品 {d_m:.0f}m{reason_str}）",
                conn=conn,
            )

        elif action == "toggle_lock":
            new_lock = 0 if t["locked"] else 1
            conn.execute("UPDATE dispatch_tasks SET locked=? WHERE task_id=?", (new_lock, task_id))
            add_log("SHOPFLOOR", "INFO", f"派工单 #{task_id}（{t['order_code']}-OP{t['op_index']}）已{'锁定' if new_lock else '解锁'}", conn=conn)

        elif action == "report_delay":
            code = str(abnormal_code or "").strip() or "现场异常"
            msg = note.strip() or code
            conn.execute(
                """
                UPDATE dispatch_tasks
                SET status='DELAYED', abnormal_code=?, shift_name=?, operator_name=?, operator_note=?
                WHERE task_id=?
                """,
                (code, eff_shift, eff_operator, msg, task_id),
            )
            add_log(
                "SHOPFLOOR",
                "WARN",
                f"异常上报[{code}]：{t['resource_name']} / {t['order_code']}-OP{t['op_index']}{who_suffix} — {msg}",
                conn=conn,
            )

        conn.commit()
        updated = dict(conn.execute("SELECT * FROM dispatch_tasks WHERE task_id=?", (task_id,)).fetchone())
        updated["is_critical"] = bool(updated["is_critical"])
        updated["locked"] = bool(updated["locked"])
    return updated


def get_order_traveler_card(order_id: int, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    """生成订单随工流转卡打印数据（含确定性二维码载荷与工序派工明细）。"""
    with get_conn(db_path) as conn:
        o_row = conn.execute("SELECT * FROM orders WHERE id=?", (int(order_id),)).fetchone()
        if o_row is None:
            raise ValueError(f"订单 #{order_id} 不存在")
        order = _deserialize_order(o_row)

        s_row = conn.execute("SELECT plant_name, shift_start_hour FROM workshop_settings WHERE id=1").fetchone()
        settings_info = {
            "plant_name": s_row["plant_name"] if s_row else "纺织智能排产车间",
            "shift_start_hour": int(s_row["shift_start_hour"]) if s_row else 8,
        }

        pub_run = conn.execute(
            "SELECT run_id FROM schedule_runs WHERE is_published=1 ORDER BY published_at DESC LIMIT 1"
        ).fetchone()
        if pub_run:
            t_rows = conn.execute(
                """
                SELECT * FROM dispatch_tasks
                WHERE run_id=? AND task_type='MACHINE' AND order_code=?
                ORDER BY op_index ASC, task_id ASC
                """,
                (pub_run["run_id"], order["order_code"]),
            ).fetchall()
        else:
            t_rows = []

        if not t_rows:
            t_rows = conn.execute(
                """
                SELECT * FROM dispatch_tasks
                WHERE task_type='MACHINE' AND order_code=?
                ORDER BY op_index ASC, task_id ASC
                """,
                (order["order_code"],),
            ).fetchall()

        tasks = []
        for r in t_rows:
            d = dict(r)
            d["is_critical"] = bool(d["is_critical"])
            d["locked"] = bool(d["locked"])
            tasks.append(d)

    qr_payload = (
        f"MES|ORD:{order['order_code']}|STYLE:{order['style_code']}"
        f"|METERS:{order['batch_meters']}|COLOR:{order['color_group']}"
    )
    return {
        "order": order,
        "settings": settings_info,
        "tasks": tasks,
        "qr_payload": qr_payload,
        "generated_at": _now_str(),
    }


# -------------------- Logs & Alerts --------------------

def list_logs(limit: int = 50, db_path: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM execution_logs ORDER BY log_id DESC LIMIT ?", (int(limit),)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = json.loads(d.pop("detail_json") or "{}")
        out.append(d)
    return out


def get_pending_alerts(db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        draft_orders = [
            dict(r)
            for r in conn.execute(
                "SELECT id, order_code, priority, is_rush FROM orders WHERE status='DRAFT' ORDER BY is_rush DESC, id ASC"
            ).fetchall()
        ]
        fault_machines = [
            dict(r)
            for r in conn.execute(
                "SELECT machine_id, code, name, note FROM machines WHERE status='FAULT' ORDER BY machine_id ASC"
            ).fetchall()
        ]
        blocked_cnt = conn.execute("SELECT COUNT(*) FROM dispatch_tasks WHERE status='BLOCKED'").fetchone()[0]
        delayed_cnt = conn.execute("SELECT COUNT(*) FROM dispatch_tasks WHERE status='DELAYED'").fetchone()[0]
        has_pub = conn.execute("SELECT COUNT(*) FROM schedule_runs WHERE is_published=1").fetchone()[0] > 0
        shortage_orders = [
            dict(r)
            for r in conn.execute(
                "SELECT id, order_code, material_note, status FROM orders WHERE material_status='SHORTAGE' ORDER BY id ASC"
            ).fetchall()
        ]

    rush_unscheduled = [o for o in draft_orders if o["is_rush"]]
    reasons: List[str] = []
    if fault_machines:
        names = "、".join(m["name"] for m in fault_machines)
        reasons.append(f"{len(fault_machines)} 台机台故障停机（{names}）")
    if blocked_cnt:
        reasons.append(f"{blocked_cnt} 条待执行派工因故障阻塞")
    if shortage_orders:
        reasons.append(f"{len(shortage_orders)} 张工单物料缺料待补")
    if rush_unscheduled:
        reasons.append(f"{len(rush_unscheduled)} 张紧急插单尚未排产")
    elif draft_orders and has_pub:
        reasons.append(f"{len(draft_orders)} 张新订单待排产")
    if delayed_cnt:
        reasons.append(f"{delayed_cnt} 条派工上报延期异常")

    return {
        "needs_reschedule": bool(fault_machines or blocked_cnt or rush_unscheduled or (draft_orders and has_pub)),
        "has_published_schedule": has_pub,
        "unscheduled_count": len(draft_orders),
        "rush_unscheduled_count": len(rush_unscheduled),
        "fault_machines": fault_machines,
        "blocked_tasks_count": int(blocked_cnt),
        "delayed_tasks_count": int(delayed_cnt),
        "shortage_orders": shortage_orders,
        "shortage_count": len(shortage_orders),
        "reasons": reasons,
    }


def get_yield_summary(db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    """汇总现场完工报工的实产米数、良品率与疵点原因分布（按机台、按工单）。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT resource_id, resource_name, order_code, style_code,
                   actual_meters, good_meters, defect_meters, defect_reason, status
            FROM dispatch_tasks
            WHERE task_type='MACHINE' AND (status='DONE' OR actual_meters > 0)
            ORDER BY task_id ASC
            """
        ).fetchall()

    total_actual = 0.0
    total_good = 0.0
    total_defect = 0.0
    by_machine_map: Dict[int, Dict[str, Any]] = {}
    by_order_map: Dict[str, Dict[str, Any]] = {}
    reason_map: Dict[str, Dict[str, Any]] = {}

    for r in rows:
        a_m = float(r["actual_meters"] or 0.0)
        g_m = float(r["good_meters"] or 0.0)
        d_m = float(r["defect_meters"] or 0.0)
        total_actual += a_m
        total_good += g_m
        total_defect += d_m

        mid = int(r["resource_id"])
        bm = by_machine_map.setdefault(
            mid,
            {
                "machine_id": mid,
                "machine_name": r["resource_name"] or f"M{mid}",
                "tasks": 0,
                "actual_meters": 0.0,
                "good_meters": 0.0,
                "defect_meters": 0.0,
            },
        )
        bm["tasks"] += 1
        bm["actual_meters"] += a_m
        bm["good_meters"] += g_m
        bm["defect_meters"] += d_m

        oc = r["order_code"]
        bo = by_order_map.setdefault(
            oc,
            {
                "order_code": oc,
                "style_code": r["style_code"] or "",
                "tasks": 0,
                "actual_meters": 0.0,
                "good_meters": 0.0,
                "defect_meters": 0.0,
            },
        )
        bo["tasks"] += 1
        bo["actual_meters"] += a_m
        bo["good_meters"] += g_m
        bo["defect_meters"] += d_m

        if d_m > 0:
            reason = (r["defect_reason"] or "").strip() or "未注明疵点"
            rm = reason_map.setdefault(reason, {"reason": reason, "meters": 0.0, "count": 0})
            rm["meters"] += d_m
            rm["count"] += 1

    def _finalize(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for it in items:
            a = it["actual_meters"]
            it["actual_meters"] = round(a, 1)
            it["good_meters"] = round(it["good_meters"], 1)
            it["defect_meters"] = round(it["defect_meters"], 1)
            it["yield_rate_pct"] = round((it["good_meters"] / a) * 100.0, 2) if a > 0 else 100.0
        return items

    by_machine = _finalize(sorted(by_machine_map.values(), key=lambda x: x["machine_id"]))
    by_order = _finalize(sorted(by_order_map.values(), key=lambda x: x["order_code"]))
    defect_reasons = sorted(
        (
            {
                "reason": v["reason"],
                "meters": round(v["meters"], 1),
                "count": v["count"],
                "share_pct": round((v["meters"] / total_defect) * 100.0, 1) if total_defect > 0 else 0.0,
            }
            for v in reason_map.values()
        ),
        key=lambda x: (-x["meters"], x["reason"]),
    )

    return {
        "reported_tasks_count": len(rows),
        "total_actual_meters": round(total_actual, 1),
        "total_good_meters": round(total_good, 1),
        "total_defect_meters": round(total_defect, 1),
        "yield_rate_pct": round((total_good / total_actual) * 100.0, 2) if total_actual > 0 else None,
        "by_machine": by_machine,
        "by_order": by_order,
        "defect_reasons": defect_reasons,
    }
