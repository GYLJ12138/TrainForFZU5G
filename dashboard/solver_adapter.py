"""
算法引擎解耦适配层（MES 业务数据库 ↔ src/algorithms/* 求解器）。
MES 2.0 增强（不改动 src/ 论文基准代码，保持科研可复现性）：
1. 物料齐套硬过滤：自动跳过缺料待补订单（skip_shortage=True），并在结果中明示跳过数量；
2. 纺织色系梯度换型（浅→深快洗 0.5×、同色换款 0.65×、深→浅大洗 1.8×）：
   通过拓扑前向重排严格保证同工单顺序约束与同机台零重叠；
3. 24 小时峰谷分时电价（TOU）逐分钟精确积分：按开班时刻映射尖峰/峰/平/谷，
   准确核算加工、空转、换型与 AGV 搬运的真实分时电费（元）。
"""
from __future__ import annotations

import copy
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from dashboard import mes_db
from src.algorithms.baselines import run_moead, run_mpea, run_mpea_random, run_mpea_vns, run_nsga2
from src.algorithms.ilmpea import ILMPEAConfig, run_ilmpea
from src.core.decoder import decode_three_level
from src.imitation.behavior_cloning import load_policy_checkpoint
from src.models.instance import AGVSpec, MachineSpec, OperationSpec, OrderSpec, ProblemInstance

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    ROOT = Path(__file__).resolve().parent.parent
BC_MODELS_DIR = ROOT / "data" / "outputs" / "bc_models"

COLOR_RANK = {"LIGHT": 0, "MEDIUM": 1, "DARK": 2}
COLOR_LABEL = {"LIGHT": "浅色", "MEDIUM": "中色", "DARK": "深色"}
TIER_ORDER = ("VALLEY", "FLAT", "PEAK", "SHARP")
TIER_LABEL = {"VALLEY": "谷段", "FLAT": "平段", "PEAK": "峰段", "SHARP": "尖峰"}

AVAILABLE_ALGORITHMS = [
    {"id": "ILMPEA", "label": "ILMPEA（模仿学习多种群 · 主算法）"},
    {"id": "MPEA-VNS", "label": "MPEA-VNS（变邻域多种群对照）"},
    {"id": "MPEA-S", "label": "MPEA-S（随机算子多种群消融）"},
    {"id": "MPEA", "label": "MPEA（基础多种群框架）"},
    {"id": "NSGA-II", "label": "NSGA-II（经典遗传算法）"},
    {"id": "MOEA/D", "label": "MOEA/D（经典分解算法）"},
]


@dataclass
class BuildContext:
    instance: ProblemInstance
    settings: Dict[str, Any]
    online_machine_ids: Set[int]
    agv_id_map: Dict[int, int]  # compact_agv_id (1..k) -> db agv_id
    job_id_to_order_code: Dict[int, str]
    op_index_map: Dict[Tuple[int, int], int]  # (job_id, compact_op_idx) -> original db op_index
    frozen_tasks: List[Dict[str, Any]]
    frozen_offset: float
    all_orders_by_code: Dict[str, Dict[str, Any]]
    all_machines_by_id: Dict[int, Dict[str, Any]]
    all_agvs_by_id: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    order_color_by_code: Dict[str, str] = field(default_factory=dict)
    skipped_shortage_orders: List[Dict[str, Any]] = field(default_factory=list)


def integrate_tou_interval(
    start_min: float,
    end_min: float,
    power_kw: float,
    shift_start_hour: int,
    tou_schedule: List[Dict[str, Any]],
    energy_to_kwh: float = 0.02,
) -> Dict[str, Dict[str, float]]:
    """
    将 [start_min, end_min] 按开班时刻映射为 24 小时挂钟区间，跨天/跨档位逐段精确积分：
    返回 {"VALLEY": {"kwh": ..., "rmb": ...}, "FLAT": ..., "PEAK": ..., "SHARP": ...}
    """
    buckets = {t: {"kwh": 0.0, "rmb": 0.0} for t in TIER_ORDER}
    if end_min <= start_min + 1e-9 or power_kw <= 0.0:
        return buckets

    segs = sorted(tou_schedule or mes_db.DEFAULT_TOU_SCHEDULE, key=lambda x: x["start_hour"])
    abs_s = float(shift_start_hour) * 60.0 + float(start_min)
    abs_e = float(shift_start_hour) * 60.0 + float(end_min)

    cur = abs_s
    while cur < abs_e - 1e-9:
        day_base = math.floor(cur / 1440.0) * 1440.0
        in_day = cur - day_base
        matched = None
        for seg in segs:
            ss = float(seg["start_hour"]) * 60.0
            se = float(seg["end_hour"]) * 60.0
            if ss <= in_day < se:
                matched = seg
                seg_end_abs = day_base + se
                break
        if matched is None:
            # 兜底跳至下一个整点
            seg_end_abs = min(abs_e, cur + 60.0)
            tier = "FLAT"
            price = 0.72
        else:
            tier = str(matched.get("tier", "FLAT")).upper()
            if tier not in buckets:
                tier = "FLAT"
            price = float(matched.get("price", 0.72))
        nxt = min(abs_e, seg_end_abs)
        overlap_min = max(0.0, nxt - cur)
        kwh = overlap_min * power_kw * energy_to_kwh
        buckets[tier]["kwh"] += kwh
        buckets[tier]["rmb"] += kwh * price
        cur = nxt
    return buckets


def gradient_changeover_duration(
    base_changeover: float,
    from_color: str,
    to_color: str,
) -> Tuple[float, str]:
    """根据纺织染整色系深浅梯度计算换型清洗耗时与类型说明。"""
    r_from = COLOR_RANK.get(str(from_color or "MEDIUM").upper(), 1)
    r_to = COLOR_RANK.get(str(to_color or "MEDIUM").upper(), 1)
    base = max(0.0, float(base_changeover))
    if base <= 0.0:
        return 0.0, "免换型"
    if r_from < r_to:
        return round(base * 0.50, 1), "浅->深快洗"
    if r_from > r_to:
        return round(base * 1.80, 1), "深->浅大洗"
    return round(base * 0.65, 1), "同色换款"


def build_instance_from_db(
    db_path: Optional[Path | str] = None,
    respect_locked: bool = True,
    skip_shortage: bool = True,
) -> BuildContext:
    """从 SQLite 实时读取车间状态，构造供求解器直接执行的 ProblemInstance。"""
    settings = mes_db.get_settings(db_path)
    machines_db = mes_db.list_machines(db_path)
    agvs_db = mes_db.list_agvs(db_path)
    transit_raw = mes_db.get_transit_matrix(db_path)
    orders_db = mes_db.list_orders(db_path)

    if not machines_db:
        raise ValueError("车间暂无任何机台，请先在主数据中配置机台")
    online_machines = [m for m in machines_db if m["status"] == "ONLINE"]
    if not online_machines:
        raise ValueError("当前无任何在线机台可用，请先修复故障机台")
    online_machine_ids = {int(m["machine_id"]) for m in online_machines}

    online_agvs_db = [a for a in agvs_db if a["status"] == "ONLINE"]
    if not online_agvs_db:
        raise ValueError("当前无任何在线 AGV 可用，请先恢复至少 1 台 AGV")

    # 紧凑编号 1..k 保证与 src/core/decoder.py & operators.py 完全兼容
    agv_specs: List[AGVSpec] = []
    agv_id_map: Dict[int, int] = {}
    for compact_id, a in enumerate(online_agvs_db, start=1):
        agv_id_map[compact_id] = int(a["agv_id"])
        agv_specs.append(
            AGVSpec(
                agv_id=compact_id,
                name=a["name"],
                load_power=float(a["load_power"]),
                idle_power=float(a["idle_power"]),
            )
        )

    # 保持 machine_id 与 transit_matrix 下标 1..max_mid 严格对齐，绝不重排 machine_id！
    max_mid = max(int(m["machine_id"]) for m in machines_db)
    machines_by_id = {int(m["machine_id"]): m for m in machines_db}
    agvs_by_id = {int(a["agv_id"]): a for a in agvs_db}
    machine_specs: List[MachineSpec] = []
    for mid in range(1, max_mid + 1):
        m = machines_by_id.get(mid)
        if m is not None:
            machine_specs.append(
                MachineSpec(
                    machine_id=mid,
                    name=m["name"],
                    zone=m["zone"],
                    idle_power=float(m["idle_power"]),
                    changeover_time=float(m["changeover_time"]),
                )
            )
        else:
            machine_specs.append(
                MachineSpec(
                    machine_id=mid,
                    name=f"M{mid}-已停用",
                    zone="停用区",
                    idle_power=0.0,
                    changeover_time=0.0,
                )
            )

    target_dim = max_mid + 1
    transit_matrix: List[List[float]] = []
    for r in range(target_dim):
        row: List[float] = []
        for c in range(target_dim):
            if r == c:
                row.append(0.0)
            elif r < len(transit_raw) and c < len(transit_raw[r]):
                row.append(float(transit_raw[r][c]))
            else:
                row.append(4.0 if (r == 0 or c == 0) else round(2.0 + abs(r - c) * 1.2, 1))
        transit_matrix.append(row)

    frozen_tasks: List[Dict[str, Any]] = []
    frozen_keys: Set[Tuple[str, int]] = set()
    frozen_order_codes: Set[str] = set()
    frozen_offset = 0.0
    if respect_locked:
        pub_run = mes_db.get_published_run(db_path)
        if pub_run:
            all_tasks = mes_db.list_dispatch_tasks(task_type="MACHINE", db_path=db_path)
            for t in all_tasks:
                if t["run_id"] == pub_run["run_id"] and (t["status"] in ("DONE", "RUNNING") or t["locked"]):
                    frozen_tasks.append(t)
                    frozen_keys.add((t["order_code"], int(t["op_index"])))
                    frozen_order_codes.add(t["order_code"])
                    st_t = float(t["actual_start"] if t["actual_start"] is not None else t["planned_start"])
                    if t["actual_end"] is not None:
                        end_t = max(st_t, float(t["actual_end"]))
                    else:
                        planned_dur = max(0.0, float(t["planned_end"]) - float(t["planned_start"]))
                        end_t = max(float(t["planned_end"]), round(st_t + planned_dur, 2))
                    if end_t > frozen_offset:
                        frozen_offset = end_t

    order_specs: List[OrderSpec] = []
    job_id_to_order_code: Dict[int, str] = {}
    op_index_map: Dict[Tuple[int, int], int] = {}
    all_orders_by_code = {o["order_code"]: o for o in orders_db}
    order_color_by_code = {o["order_code"]: o.get("color_group", "MEDIUM") for o in orders_db}
    skipped_shortage_orders: List[Dict[str, Any]] = []

    g = 0
    job_id = 0
    for order in orders_db:
        if order["status"] == "COMPLETED":
            continue
        # 缺料工单自动跳过（若已有在制锁定工序则仅保留其已冻结状态，不新排未开工工序）
        if skip_shortage and order.get("material_status") == "SHORTAGE":
            skipped_shortage_orders.append(
                {
                    "id": order["id"],
                    "order_code": order["order_code"],
                    "material_note": order.get("material_note", ""),
                }
            )
            continue

        pending_ops: List[OperationSpec] = []
        compact_op_idx = 0
        for op in order["operations"]:
            orig_op_idx = int(op["op_index"])
            if (order["order_code"], orig_op_idx) in frozen_keys:
                continue
            filtered_opts = [
                (int(opt["machine_id"]), float(opt["processing_time"]), float(opt["processing_power"]))
                for opt in op["options"]
                if int(opt["machine_id"]) in online_machine_ids
            ]
            if not filtered_opts:
                raise ValueError(
                    f"订单 {order['order_code']} 工序 {orig_op_idx}（{op['stage_name']}）无可用在线机台，"
                    f"请先修复故障机台或为该工序增加备选机台"
                )
            compact_op_idx += 1
            pending_ops.append(
                OperationSpec(
                    job_id=job_id + 1,
                    op_index=compact_op_idx,
                    global_idx=g,
                    stage_name=op["stage_name"],
                    options=filtered_opts,
                )
            )
            op_index_map[(job_id + 1, compact_op_idx)] = orig_op_idx
            g += 1

        if not pending_ops:
            continue
        job_id += 1
        job_id_to_order_code[job_id] = order["order_code"]
        order_specs.append(
            OrderSpec(
                job_id=job_id,
                order_code=order["order_code"],
                style_code=order["style_code"],
                fabric_name=order["fabric_name"],
                batch_meters=int(order["batch_meters"]),
                due_date=float(order["due_date"]),
                operations=pending_ops,
            )
        )

    if not order_specs:
        if skipped_shortage_orders:
            raise ValueError("所有待排订单均处于缺料状态，请先在生产工单页确认物料齐套后再排产")
        raise ValueError("当前没有待排产的未完工工序（所有订单均已完工或被锁定）")

    inst = ProblemInstance(
        name=settings.get("active_preset") or "MES_LIVE",
        source_suite="TX",
        description=f"MES 实时车间模型（{len(order_specs)} 待排订单 / {len(online_machines)} 在线机台 / {len(agv_specs)} 在线AGV）",
        machines=machine_specs,
        agvs=agv_specs,
        orders=order_specs,
        transit_matrix=transit_matrix,
        use_changeover=bool(settings.get("use_changeover", True)),
        seed_used=None,
    )

    return BuildContext(
        instance=inst,
        settings=settings,
        online_machine_ids=online_machine_ids,
        agv_id_map=agv_id_map,
        job_id_to_order_code=job_id_to_order_code,
        op_index_map=op_index_map,
        frozen_tasks=frozen_tasks,
        frozen_offset=round(frozen_offset, 2),
        all_orders_by_code=all_orders_by_code,
        all_machines_by_id=machines_by_id,
        all_agvs_by_id=agvs_by_id,
        order_color_by_code=order_color_by_code,
        skipped_shortage_orders=skipped_shortage_orders,
    )


def _select_representative_solutions(raw_sols: List[Dict[str, Any]], max_keep: int = 12) -> List[Dict[str, Any]]:
    """按 (cmax, estimated_cost_rmb) 排序，去重并挑选最多 max_keep 个均匀分布代表解。"""
    if not raw_sols:
        return []
    dedup: Dict[Tuple[float, float], Dict[str, Any]] = {}
    for s in raw_sols:
        key = (round(s["cmax"], 2), round(s["tec"], 2))
        if key not in dedup:
            dedup[key] = s
    ordered = sorted(dedup.values(), key=lambda x: (x["cmax"], x["estimated_cost_rmb"]))

    if len(ordered) > max_keep:
        picked_idxs = sorted({round(i * (len(ordered) - 1) / (max_keep - 1)) for i in range(max_keep)})
        ordered = [ordered[i] for i in picked_idxs]

    c_min, c_max = min(x["cmax"] for x in ordered), max(x["cmax"] for x in ordered)
    t_min, t_max = min(x["estimated_cost_rmb"] for x in ordered), max(x["estimated_cost_rmb"] for x in ordered)
    knee_idx = 0
    best_dist = math.inf
    for i, s in enumerate(ordered):
        nc = (s["cmax"] - c_min) / max(1e-6, c_max - c_min)
        nt = (s["estimated_cost_rmb"] - t_min) / max(1e-6, t_max - t_min)
        d = math.hypot(nc, nt)
        if d < best_dist:
            best_dist = d
            knee_idx = i

    for i, s in enumerate(ordered):
        if i == 0:
            s["strategy_role"] = "极速交期"
        elif i == len(ordered) - 1:
            s["strategy_role"] = "极限节能"
        elif i == knee_idx:
            s["strategy_role"] = "均衡折衷"
        else:
            s["strategy_role"] = f"备选方案#{i + 1}"
    return ordered


def _apply_color_gradient_changeover(sol: Dict[str, Any], ctx: BuildContext) -> None:
    """
    基于订单色系（浅/中/深）执行拓扑前向重排：
    - 浅->深快洗 (0.5x)、同色换款 (0.65x)、深->浅大洗 (1.8x)；
    - 严格保留同工单工序顺序、同机台顺序及已冻结工序时间不变，确保零重叠。
    """
    if not bool(ctx.settings.get("use_changeover", True)):
        return

    ops = sol.get("op_events", [])
    if not ops:
        return

    # 按原 start_time 记录每台机台上的执行次序，以及每张工单上的工序次序
    machine_seqs: Dict[int, List[Dict[str, Any]]] = {}
    job_seqs: Dict[str, List[Dict[str, Any]]] = {}
    for ev in ops:
        ev["color_group"] = ctx.order_color_by_code.get(ev["order_code"], "MEDIUM")
        machine_seqs.setdefault(int(ev["machine_id"]), []).append(ev)
        job_seqs.setdefault(ev["order_code"], []).append(ev)

    for seq in machine_seqs.values():
        seq.sort(key=lambda e: (float(e["start_time"]), int(e["op_index"])))
    for seq in job_seqs.values():
        seq.sort(key=lambda e: int(e["op_index"]))

    # 构建前后继索引：非冻结节点依赖 (job前驱, machine前驱)
    job_prev: Dict[int, Optional[Dict[str, Any]]] = {}
    for seq in job_seqs.values():
        for i, ev in enumerate(seq):
            job_prev[id(ev)] = seq[i - 1] if i > 0 else None

    mach_prev: Dict[int, Optional[Dict[str, Any]]] = {}
    for seq in machine_seqs.values():
        for i, ev in enumerate(seq):
            mach_prev[id(ev)] = seq[i - 1] if i > 0 else None

    # 拓扑排序前向重算开始/完工时间（冻结节点保持原时间）
    resolved: Set[int] = set()
    new_changeovers: List[Dict[str, Any]] = []
    # 预先把冻结节点标记为 resolved
    for ev in ops:
        if ev.get("is_frozen"):
            resolved.add(id(ev))

    pending = [ev for ev in ops if id(ev) not in resolved]
    guard = 0
    max_guard = len(pending) * len(pending) + 20
    while pending and guard < max_guard:
        guard += 1
        progressed = False
        next_pending: List[Dict[str, Any]] = []
        for ev in pending:
            jp = job_prev.get(id(ev))
            mp = mach_prev.get(id(ev))
            if (jp is None or id(jp) in resolved) and (mp is None or id(mp) in resolved):
                earliest = max(float(ev["arrive_time"]), float(ctx.frozen_offset))
                if jp is not None:
                    earliest = max(earliest, float(jp["end_time"]))
                if mp is not None:
                    mp_end = float(mp["end_time"])
                    if mp.get("style_code") != ev.get("style_code"):
                        base_co = float(ctx.all_machines_by_id.get(int(ev["machine_id"]), {}).get("changeover_time", 0.0))
                        co_dur, trans_type = gradient_changeover_duration(
                            base_co, mp.get("color_group", "MEDIUM"), ev.get("color_group", "MEDIUM")
                        )
                        if co_dur > 0:
                            co_start = mp_end
                            co_end = round(co_start + co_dur, 2)
                            new_changeovers.append(
                                {
                                    "machine_id": int(ev["machine_id"]),
                                    "from_style": mp.get("style_code", ""),
                                    "to_style": ev.get("style_code", ""),
                                    "from_color": mp.get("color_group", "MEDIUM"),
                                    "to_color": ev.get("color_group", "MEDIUM"),
                                    "from_color_label": COLOR_LABEL.get(mp.get("color_group", "MEDIUM"), "中色"),
                                    "to_color_label": COLOR_LABEL.get(ev.get("color_group", "MEDIUM"), "中色"),
                                    "transition_type": trans_type,
                                    "start_time": round(co_start, 2),
                                    "end_time": co_end,
                                    "duration": co_dur,
                                }
                            )
                            mp_end = co_end
                    earliest = max(earliest, mp_end)

                st = round(earliest, 2)
                et = round(st + float(ev["processing_time"]), 2)
                ev["start_time"] = st
                ev["end_time"] = et
                resolved.add(id(ev))
                progressed = True
            else:
                next_pending.append(ev)
        pending = next_pending
        if not progressed:
            break

    sol["changeover_events"] = new_changeovers
    sol["total_changeover_time"] = round(sum(float(c["duration"]) for c in new_changeovers), 2)
    sol["cmax"] = round(max((float(e["end_time"]) for e in ops), default=0.0), 2)

    # 重建 machine_stats 里的关机、换型、空转与 idle_blocks
    new_ie = 0.0
    total_idle_t = 0.0
    cmax = max(1e-6, float(sol["cmax"]))
    for ms in sol.get("machine_stats", []):
        mid = int(ms["machine_id"])
        m_ops = [e for e in ops if int(e["machine_id"]) == mid]
        m_cos = [c for c in new_changeovers if int(c["machine_id"]) == mid]
        lm = max(
            [float(e["end_time"]) for e in m_ops] + [float(c["end_time"]) for c in m_cos],
            default=0.0,
        )
        proc_t = sum(float(e["processing_time"]) for e in m_ops)
        co_t = sum(float(c["duration"]) for c in m_cos)
        idle_t = max(0.0, lm - proc_t - co_t)
        busy = sorted(
            [(float(e["start_time"]), float(e["end_time"])) for e in m_ops]
            + [(float(c["start_time"]), float(c["end_time"])) for c in m_cos],
            key=lambda x: x[0],
        )
        idle_blocks = []
        cur = 0.0
        for s, e in busy:
            if s > cur + 1e-6:
                idle_blocks.append({"start": round(cur, 2), "end": round(s, 2), "duration": round(s - cur, 2)})
            cur = max(cur, e)
        idle_p = float(ctx.all_machines_by_id.get(mid, {}).get("idle_power", 0.0))
        idle_e = round((co_t + idle_t) * idle_p, 2)
        ms["shutdown_time"] = round(lm, 2)
        ms["processing_time"] = round(proc_t, 2)
        ms["changeover_time"] = round(co_t, 2)
        ms["idle_time"] = round(idle_t, 2)
        ms["idle_blocks"] = idle_blocks
        ms["idle_energy"] = idle_e
        ms["utilization_pct"] = round((proc_t / cmax) * 100.0, 1)
        new_ie += idle_e
        total_idle_t += idle_t

    sol["pe"] = round(sum(float(e["processing_energy"]) for e in ops), 2)
    sol["ie"] = round(new_ie, 2)
    sol["tec"] = round(float(sol["pe"]) + float(sol["ie"]) + float(sol["te"]), 2)
    sol["total_idle_time"] = round(total_idle_t, 2)


def get_changeover_matrix_rules() -> List[Dict[str, Any]]:
    """返回染整 3×3 色系梯度换型规则矩阵（与排产求解器单一数据源）。"""
    colors = ("LIGHT", "MEDIUM", "DARK")
    rows: List[Dict[str, Any]] = []
    for fc in colors:
        cells = []
        for tc in colors:
            ratio, label = gradient_changeover_duration(1.0, fc, tc)
            cells.append(
                {
                    "from_color": fc,
                    "to_color": tc,
                    "from_label": COLOR_LABEL[fc],
                    "to_label": COLOR_LABEL[tc],
                    "multiplier": round(ratio, 2),
                    "rule_label": label,
                }
            )
        rows.append({"from_color": fc, "from_label": COLOR_LABEL[fc], "cells": cells})
    return rows


def _accum_hourly_interval(
    hourly: Dict[int, Dict[str, float]],
    start_min: float,
    end_min: float,
    power_kw: float,
    shift_start_hour: int,
    energy_to_kwh: float,
    bucket_key: str,
) -> None:
    if end_min <= start_min + 1e-9 or power_kw <= 0.0:
        return
    abs_s = float(shift_start_hour) * 60.0 + float(start_min)
    abs_e = float(shift_start_hour) * 60.0 + float(end_min)
    cur = abs_s
    while cur < abs_e - 1e-9:
        h_idx = int(math.floor(cur / 60.0))
        nxt = min(abs_e, float((h_idx + 1) * 60))
        overlap_min = max(0.0, nxt - cur)
        kwh = overlap_min * power_kw * energy_to_kwh
        slot = hourly.setdefault(h_idx, {"proc_kwh": 0.0, "idle_kwh": 0.0, "agv_kwh": 0.0})
        slot[bucket_key] += kwh
        cur = nxt


def _tariff_for_abs_hour(abs_hour: int, tou_schedule: List[Dict[str, Any]]) -> Tuple[str, float]:
    h = abs_hour % 24
    for seg in tou_schedule or mes_db.DEFAULT_TOU_SCHEDULE:
        if int(seg["start_hour"]) <= h < int(seg["end_hour"]):
            return str(seg.get("tier", "FLAT")).upper(), float(seg.get("price", 0.72))
    return "FLAT", 0.72


def _compute_tou_metrics(sol: Dict[str, Any], ctx: BuildContext) -> None:
    """精确按峰谷分时电价积分计算整批排产、单机电费及逐小时负荷曲线。"""
    shift_start_hour = int(ctx.settings.get("shift_start_hour", 8))
    tou_enabled = bool(ctx.settings.get("tou_enabled", True))
    tou_schedule = ctx.settings.get("tou_schedule") or mes_db.DEFAULT_TOU_SCHEDULE
    energy_to_kwh = float(ctx.settings.get("energy_to_kwh", 0.02))
    flat_price = float(ctx.settings.get("elec_price_rmb", 0.85))

    total_kwh = round(float(sol["tec"]) * energy_to_kwh, 2)
    flat_cost_rmb = round(total_kwh * flat_price, 2)

    totals = {t: {"kwh": 0.0, "rmb": 0.0} for t in TIER_ORDER}
    per_m_rmb: Dict[int, float] = {}
    hourly: Dict[int, Dict[str, float]] = {}

    def _accum(buckets: Dict[str, Dict[str, float]], mid: Optional[int] = None) -> None:
        sub_rmb = 0.0
        for t in TIER_ORDER:
            totals[t]["kwh"] += buckets[t]["kwh"]
            totals[t]["rmb"] += buckets[t]["rmb"]
            sub_rmb += buckets[t]["rmb"]
        if mid is not None:
            per_m_rmb[mid] = per_m_rmb.get(mid, 0.0) + sub_rmb

    for ev in sol.get("op_events", []):
        dur = max(1e-6, float(ev["processing_time"]))
        pwr = float(ev["processing_energy"]) / dur
        b = integrate_tou_interval(ev["start_time"], ev["end_time"], pwr, shift_start_hour, tou_schedule, energy_to_kwh)
        _accum(b, int(ev["machine_id"]))
        _accum_hourly_interval(hourly, ev["start_time"], ev["end_time"], pwr, shift_start_hour, energy_to_kwh, "proc_kwh")

    for co in sol.get("changeover_events", []):
        mid = int(co["machine_id"])
        idle_p = float(ctx.all_machines_by_id.get(mid, {}).get("idle_power", 0.0))
        b = integrate_tou_interval(co["start_time"], co["end_time"], idle_p, shift_start_hour, tou_schedule, energy_to_kwh)
        _accum(b, mid)
        _accum_hourly_interval(hourly, co["start_time"], co["end_time"], idle_p, shift_start_hour, energy_to_kwh, "idle_kwh")

    for ms in sol.get("machine_stats", []):
        mid = int(ms["machine_id"])
        idle_p = float(ctx.all_machines_by_id.get(mid, {}).get("idle_power", 0.0))
        for ib in ms.get("idle_blocks", []):
            b = integrate_tou_interval(ib["start"], ib["end"], idle_p, shift_start_hour, tou_schedule, energy_to_kwh)
            _accum(b, mid)
            _accum_hourly_interval(hourly, ib["start"], ib["end"], idle_p, shift_start_hour, energy_to_kwh, "idle_kwh")

    agv_busy_by_id: Dict[int, List[Tuple[float, float]]] = {}
    for leg in sol.get("agv_events", []):
        aid = int(leg["agv_id"])
        a_db = ctx.all_agvs_by_id.get(aid, {})
        pwr = float(a_db.get("load_power", 2.0) if leg.get("leg_type") == "loaded" else a_db.get("idle_power", 1.0))
        s_t, e_t = float(leg["start_time"]), float(leg["end_time"])
        b = integrate_tou_interval(s_t, e_t, pwr, shift_start_hour, tou_schedule, energy_to_kwh)
        _accum(b, None)
        _accum_hourly_interval(hourly, s_t, e_t, pwr, shift_start_hour, energy_to_kwh, "agv_kwh")
        agv_busy_by_id.setdefault(aid, []).append((s_t, e_t))

    # 补齐 AGV 在 [agv_start, end_time] 内的待机等待能耗，与论文公式 te 完全对齐
    agv_start_base = float(ctx.frozen_offset) if ctx.frozen_tasks else 0.0
    for a_st in sol.get("agv_stats", []):
        aid = int(a_st["agv_id"])
        a_end = float(a_st.get("end_time", 0.0))
        if a_end <= agv_start_base + 1e-6:
            continue
        idle_p = float(ctx.all_agvs_by_id.get(aid, {}).get("idle_power", 1.0))
        busy_legs = sorted(agv_busy_by_id.get(aid, []), key=lambda x: x[0])
        cur = agv_start_base
        for s_t, e_t in busy_legs:
            if s_t > cur + 1e-6:
                b = integrate_tou_interval(cur, s_t, idle_p, shift_start_hour, tou_schedule, energy_to_kwh)
                _accum(b, None)
                _accum_hourly_interval(hourly, cur, s_t, idle_p, shift_start_hour, energy_to_kwh, "agv_kwh")
            cur = max(cur, e_t)
        if a_end > cur + 1e-6:
            b = integrate_tou_interval(cur, a_end, idle_p, shift_start_hour, tou_schedule, energy_to_kwh)
            _accum(b, None)
            _accum_hourly_interval(hourly, cur, a_end, idle_p, shift_start_hour, energy_to_kwh, "agv_kwh")

    tou_cost_rmb = round(sum(totals[t]["rmb"] for t in TIER_ORDER), 2)
    sol["flat_cost_rmb"] = flat_cost_rmb
    sol["tou_cost_rmb"] = tou_cost_rmb
    sol["tou_enabled"] = tou_enabled
    sol["estimated_kwh"] = total_kwh
    sol["estimated_cost_rmb"] = tou_cost_rmb if tou_enabled else flat_cost_rmb
    sol["tou_breakdown"] = {
        t: {
            "label": TIER_LABEL[t],
            "kwh": round(totals[t]["kwh"], 2),
            "rmb": round(totals[t]["rmb"], 2),
        }
        for t in TIER_ORDER
    }

    # 生成逐小时负荷-电价曲线（供驾驶舱与排产页削峰填谷分析）
    cmax_hours = max(8, int(math.ceil(float(sol.get("cmax", 0.0)) / 60.0)))
    max_h = max(shift_start_hour + cmax_hours - 1, max(hourly.keys(), default=shift_start_hour + 7))
    profile: List[Dict[str, Any]] = []
    for abs_h in range(shift_start_hour, max_h + 1):
        slot = hourly.get(abs_h, {"proc_kwh": 0.0, "idle_kwh": 0.0, "agv_kwh": 0.0})
        tier, price = _tariff_for_abs_hour(abs_h, tou_schedule)
        eff_price = price if tou_enabled else flat_price
        day_off = abs_h // 24
        hh = abs_h % 24
        label = f"{hh:02d}:00" if day_off == 0 else f"+{day_off}d {hh:02d}:00"
        p_kwh = round(slot["proc_kwh"], 2)
        i_kwh = round(slot["idle_kwh"], 2)
        a_kwh = round(slot["agv_kwh"], 2)
        tot_kwh = round(p_kwh + i_kwh + a_kwh, 2)
        profile.append(
            {
                "abs_hour": abs_h,
                "hour_label": label,
                "tier": tier,
                "tier_label": TIER_LABEL.get(tier, "平段"),
                "price": round(eff_price, 2),
                "proc_kwh": p_kwh,
                "idle_kwh": i_kwh,
                "agv_kwh": a_kwh,
                "total_kwh": tot_kwh,
                "cost_rmb": round(tot_kwh * eff_price, 2),
            }
        )
    sol["hourly_profile"] = profile

    for ms in sol.get("machine_stats", []):
        mid = int(ms["machine_id"])
        flat_m = round((float(ms["processing_energy"]) + float(ms["idle_energy"])) * energy_to_kwh * flat_price, 2)
        ms["tou_cost_rmb"] = round(per_m_rmb.get(mid, 0.0), 2) if tou_enabled else flat_m


def _remap_and_merge_frozen(sol: Dict[str, Any], ctx: BuildContext) -> Dict[str, Any]:
    """还原紧凑 AGV/工序编号，并入冻结工序，重算色系梯度换型与分时电费。"""
    offset = ctx.frozen_offset
    sol["op_events"] = [
        {
            **ev,
            "agv_id": ctx.agv_id_map.get(int(ev["agv_id"]), int(ev["agv_id"])) if int(ev["agv_id"]) > 0 else 0,
            "op_index": ctx.op_index_map.get((int(ev["job_id"]), int(ev["op_index"])), int(ev["op_index"])),
            "arrive_time": round(float(ev["arrive_time"]) + offset, 2),
            "start_time": round(float(ev["start_time"]) + offset, 2),
            "end_time": round(float(ev["end_time"]) + offset, 2),
            "color_group": ctx.order_color_by_code.get(ev["order_code"], "MEDIUM"),
            "is_frozen": False,
        }
        for ev in sol.get("op_events", [])
    ]
    sol["changeover_events"] = [
        {
            **co,
            "start_time": round(float(co["start_time"]) + offset, 2),
            "end_time": round(float(co["end_time"]) + offset, 2),
        }
        for co in sol.get("changeover_events", [])
    ]
    sol["agv_events"] = [
        {
            **leg,
            "agv_id": ctx.agv_id_map.get(int(leg["agv_id"]), int(leg["agv_id"])),
            "op_index": ctx.op_index_map.get((int(leg["job_id"]), int(leg["op_index"])), int(leg["op_index"])),
            "start_time": round(float(leg["start_time"]) + offset, 2),
            "end_time": round(float(leg["end_time"]) + offset, 2),
        }
        for leg in sol.get("agv_events", [])
    ]

    for a in sol.get("agv_stats", []):
        a["agv_id"] = ctx.agv_id_map.get(int(a["agv_id"]), int(a["agv_id"]))
        a["end_time"] = round(float(a["end_time"]) + offset, 2)

    if ctx.frozen_tasks:
        for ft in ctx.frozen_tasks:
            st = float(ft["actual_start"] if ft["actual_start"] is not None else ft["planned_start"])
            if ft["actual_end"] is not None:
                et = max(st, float(ft["actual_end"]))
            else:
                planned_dur = max(0.0, float(ft["planned_end"]) - float(ft["planned_start"]))
                et = max(float(ft["planned_end"]), round(st + planned_dur, 2))
            sol["op_events"].append(
                {
                    "job_id": int(ft["job_id"]),
                    "order_code": ft["order_code"],
                    "style_code": ft.get("style_code", ""),
                    "op_index": int(ft["op_index"]),
                    "stage_name": ft.get("stage_name", ""),
                    "machine_id": int(ft["resource_id"]),
                    "agv_id": 0,
                    "arrive_time": round(st, 2),
                    "start_time": round(st, 2),
                    "end_time": round(et, 2),
                    "processing_time": round(max(0.0, et - st), 2),
                    "processing_energy": float(ft.get("processing_energy", 0.0)),
                    "color_group": ctx.order_color_by_code.get(ft["order_code"], "MEDIUM"),
                    "is_critical": bool(ft.get("is_critical")),
                    "is_frozen": True,
                    "exec_status": ft["status"],
                }
            )
        sol["frozen_count"] = len(ctx.frozen_tasks)
        sol["frozen_offset"] = offset
    else:
        sol["frozen_count"] = 0
        sol["frozen_offset"] = 0.0

    # 应用染整色系梯度换型（拓扑前向无重叠重排）
    _apply_color_gradient_changeover(sol, ctx)

    # 重算订单完工与真实准时率
    order_stats_by_code: Dict[str, Dict[str, Any]] = {
        o["order_code"]: dict(o) for o in sol.get("order_stats", [])
    }
    for ev in sol["op_events"]:
        oc = ev["order_code"]
        if oc not in order_stats_by_code:
            o_db = ctx.all_orders_by_code.get(oc, {})
            order_stats_by_code[oc] = {
                "job_id": ev["job_id"],
                "order_code": oc,
                "style_code": ev.get("style_code", o_db.get("style_code", "")),
                "fabric_name": o_db.get("fabric_name", ""),
                "color_group": ctx.order_color_by_code.get(oc, "MEDIUM"),
                "batch_meters": int(o_db.get("batch_meters", 0)),
                "due_date": float(o_db.get("due_date", 0.0)),
                "start_time": ev["start_time"],
                "completion_time": ev["end_time"],
                "processing_time": ev["processing_time"],
                "wait_and_transit_time": 0.0,
                "processing_energy": ev["processing_energy"],
                "on_time": True,
            }
    on_time_cnt = 0
    new_order_stats = []
    for oc, ost in order_stats_by_code.items():
        evs = [e for e in sol["op_events"] if e["order_code"] == oc]
        st = min((float(e["start_time"]) for e in evs), default=0.0)
        et = max((float(e["end_time"]) for e in evs), default=0.0)
        pt = sum(float(e["processing_time"]) for e in evs)
        pe = sum(float(e["processing_energy"]) for e in evs)
        due = float(ost.get("due_date", 0.0))
        on_time = et <= due + 1e-6
        if on_time:
            on_time_cnt += 1
        ost["start_time"] = round(st, 2)
        ost["completion_time"] = round(et, 2)
        ost["processing_time"] = round(pt, 2)
        ost["wait_and_transit_time"] = round(max(0.0, et - pt), 2)
        ost["processing_energy"] = round(pe, 2)
        ost["color_group"] = ctx.order_color_by_code.get(oc, "MEDIUM")
        ost["on_time"] = on_time
        ost["delay"] = round(max(0.0, et - due), 2)
        new_order_stats.append(ost)

    sol["order_stats"] = sorted(new_order_stats, key=lambda x: x["order_code"])
    sol["on_time_rate_pct"] = round(on_time_cnt / max(1, len(new_order_stats)) * 100.0, 1)

    for ms in sol.get("machine_stats", []):
        m_db = ctx.all_machines_by_id.get(int(ms["machine_id"]), {})
        ms["status"] = m_db.get("status", "ONLINE")

    # 精确计算 24 小时峰谷分时电费
    _compute_tou_metrics(sol, ctx)

    sol["skipped_shortage_count"] = len(ctx.skipped_shortage_orders)
    sol["skipped_shortage_codes"] = [o["order_code"] for o in ctx.skipped_shortage_orders]
    return sol


def _try_load_matching_bc_model(instance: ProblemInstance) -> Tuple[Optional[Any], float, bool]:
    if not BC_MODELS_DIR.exists():
        return None, 0.0, False
    preset = instance.name.split("_")[0]
    for path in (
        BC_MODELS_DIR / f"{instance.name}_bc_mlp.pt",
        BC_MODELS_DIR / f"{preset}_bc.pt",
        BC_MODELS_DIR / f"{instance.name}_bc.pt",
    ):
        if path.exists():
            try:
                model, report = load_policy_checkpoint(path)
                is_v2 = bool(report.get("use_summary_features", False))
                expected_dim = 3 * instance.total_ops + (10 if is_v2 else 0)
                if int(model.input_dim) == expected_dim:
                    bc_t = float(report.get("data_gen_sec", 0.0)) + float(report.get("train_sec", 0.0))
                    return model, bc_t, is_v2
            except Exception:
                continue
    return None, 0.0, False


def run_live_schedule(
    run_id: str,
    algorithm: str = "ILMPEA",
    budget_sec: float = 5.0,
    seed: int = 42,
    respect_locked: bool = True,
    skip_shortage: bool = True,
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """执行一次真实求解，应用色系梯度换型与峰谷分时电价积分，写入 SQLite。"""
    algo = (algorithm or "ILMPEA").upper().strip()
    budget = max(1.0, min(120.0, float(budget_sec)))

    try:
        mes_db.update_schedule_progress(run_id, 10, "正在读取订单、物料齐套与机台状态...", db_path=db_path)
        ctx = build_instance_from_db(db_path=db_path, respect_locked=respect_locked, skip_shortage=skip_shortage)
        inst = ctx.instance

        skip_note = f"（已跳过 {len(ctx.skipped_shortage_orders)} 张缺料工单）" if ctx.skipped_shortage_orders else ""
        mes_db.update_schedule_progress(
            run_id,
            25,
            f"正在排产 {inst.num_jobs} 张订单 / {len(ctx.online_machine_ids)} 台在线机台{skip_note}...",
            db_path=db_path,
        )

        pop_size = 60 if budget <= 10.0 else 120
        ilmpea_cfg = ILMPEAConfig(
            population_size=pop_size,
            crossover_prob=0.8,
            fusion_interval=40,
            search_interval=15,
            search_trials=20 if budget <= 10.0 else 40,
            expert_samples=256 if budget <= 10.0 else 1024,
            bc_epochs=15 if budget <= 10.0 else 20,
        )

        if algo == "ILMPEA":
            policy, bc_t, is_v2 = _try_load_matching_bc_model(inst)
            if is_v2:
                ilmpea_cfg.use_enhanced_state = True
                ilmpea_cfg.use_ranked_switching = True
                ilmpea_cfg.switch_patience = 3
                ilmpea_cfg.prob_temperature = 0.67
            # 生产 MES 场景下工厂布局固定，命中预训权重时直接复用（不重复扣除离线训练耗时）；
            # 学术基准评测（scripts/run_benchmark.py）仍严格保持 count_bc_time_in_budget=true。
            res = run_ilmpea(
                inst,
                time_budget_sec=budget,
                config=ilmpea_cfg,
                seed=seed,
                policy_model=policy,
                search_mode="il",
                algo_label="ILMPEA",
                bc_time_overhead_sec=0.0,
            )
            bc_reused = policy is not None
        elif algo == "MPEA-VNS":
            bc_reused = False
            res = run_mpea_vns(inst, time_budget_sec=budget, config=ilmpea_cfg, seed=seed)
        elif algo == "MPEA-S":
            bc_reused = False
            res = run_mpea_random(inst, time_budget_sec=budget, config=ilmpea_cfg, seed=seed)
        elif algo == "MPEA":
            bc_reused = False
            res = run_mpea(inst, time_budget_sec=budget, config=ilmpea_cfg, seed=seed)
        elif algo == "NSGA-II":
            bc_reused = False
            res = run_nsga2(inst, time_budget_sec=budget, population_size=pop_size, seed=seed)
        elif algo == "MOEA/D":
            bc_reused = False
            res = run_moead(inst, time_budget_sec=budget, population_size=pop_size, seed=seed)
        else:
            raise ValueError(f"不支持的算法: {algo}")

        mes_db.update_schedule_progress(run_id, 82, "正在计算色系梯度换型与峰谷分时电费...", db_path=db_path)

        elec_price = float(ctx.settings.get("elec_price_rmb", 0.85))
        energy_to_kwh = float(ctx.settings.get("energy_to_kwh", 0.02))

        decoded_sols: List[Dict[str, Any]] = []
        for ind in res.pareto_individuals:
            sch = decode_three_level(inst, ind.os_vec, ind.ms_vec, ind.vs_vec, record_events=True)
            exported = sch.to_export_dict(inst, elec_price=elec_price, energy_to_kwh=energy_to_kwh)
            exported["algorithm"] = res.algorithm
            exported["generations"] = res.generations
            exported["runtime_sec"] = res.runtime_sec
            exported["il_train_sec"] = res.il_train_sec
            exported["bc_reused"] = bc_reused
            exported = _remap_and_merge_frozen(exported, ctx)
            decoded_sols.append(exported)

        picked = _select_representative_solutions(decoded_sols, max_keep=12)
        if not picked:
            raise ValueError("未生成可行排产方案，请增加求解时间重试")

        msg = (
            f"排产完成：{res.runtime_sec:.2f}s，生成 {len(picked)} 个候选方案"
            + (f"，保留 {len(ctx.frozen_tasks)} 道锁定工序" if ctx.frozen_tasks else "")
            + (f"，跳过 {len(ctx.skipped_shortage_orders)} 张缺料工单" if ctx.skipped_shortage_orders else "")
        )
        mes_db.complete_schedule_run(run_id, picked, message=msg, db_path=db_path)
        return mes_db.get_schedule_run(run_id, db_path=db_path)

    except Exception as exc:
        mes_db.fail_schedule_run(run_id, str(exc), db_path=db_path)
        raise


def reassign_schedule_operation(
    run_id: str,
    solution_idx: int,
    order_code: str,
    op_index: int,
    target_machine_id: int,
    target_start_time: float,
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    甘特图人工改派与拖拽微调（五重硬约束校验 + 指标重算 + 派工单同步）：
    1. 冻结/锁定拦截；
    2. 目标机台可用性与非故障校验；
    3. 工艺路线候选机台可行性校验；
    4. 同工单前后道工序先后顺序约束；
    5. 目标机台时间零重叠校验。
    """
    run = mes_db.get_schedule_run(run_id, db_path=db_path)
    sols = run.get("solutions") or []
    if not sols:
        raise ValueError(f"排产批次 {run_id} 不含任何方案")
    idx = max(0, min(len(sols) - 1, int(solution_idx)))
    sol = copy.deepcopy(sols[idx])

    target_mid = int(target_machine_id)
    target_op_idx = int(op_index)

    ev = next(
        (
            e
            for e in sol.get("op_events", [])
            if e.get("order_code") == order_code and int(e.get("op_index", -1)) == target_op_idx
        ),
        None,
    )
    if ev is None:
        raise ValueError(f"未在当前方案中找到 {order_code}-OP{target_op_idx}")

    # 1. 冻结拦截
    if ev.get("is_frozen"):
        raise ValueError("该工序已开工/完工或锁定，禁止拖拽改派")

    settings = mes_db.get_settings(db_path)
    machines_db = mes_db.list_machines(db_path)
    agvs_db = mes_db.list_agvs(db_path)
    orders_db = mes_db.list_orders(db_path)
    machines_by_id = {int(m["machine_id"]): m for m in machines_db}
    agvs_by_id = {int(a["agv_id"]): a for a in agvs_db}
    orders_by_code = {o["order_code"]: o for o in orders_db}

    # 2. 机台可用性
    target_m = machines_by_id.get(target_mid)
    if target_m is None:
        raise ValueError(f"目标机台 M{target_mid} 不存在")
    if target_m.get("status") == "FAULT":
        raise ValueError(f"目标机台 M{target_mid} 当前处于故障状态，禁止改派")

    # 3. 工艺路线可行性
    order_db = orders_by_code.get(order_code)
    if order_db is None:
        raise ValueError(f"工单 {order_code} 不存在")
    op_spec = next(
        (op for op in order_db.get("operations", []) if int(op.get("op_index", -1)) == target_op_idx),
        None,
    )
    if op_spec is None:
        raise ValueError(f"工单 {order_code} 缺少工序 OP{target_op_idx} 工艺定义")
    opt_by_mid = {int(opt["machine_id"]): opt for opt in op_spec.get("options", [])}
    if target_mid not in opt_by_mid:
        valid_str = "、".join(f"M{m}" for m in sorted(opt_by_mid.keys()))
        raise ValueError(
            f"工序 OP{target_op_idx}（{op_spec.get('stage_name', '')}）不支持改派至 M{target_mid}，工艺可选机台：{valid_str}"
        )
    chosen_opt = opt_by_mid[target_mid]
    new_pt = float(chosen_opt["processing_time"])
    new_pwr = float(chosen_opt["processing_power"])

    # 4. 目标时间与同工单先后工序约束
    new_start = max(0.0, round(float(target_start_time), 2))
    new_end = round(new_start + new_pt, 2)
    same_job_ops = sorted(
        (e for e in sol["op_events"] if e.get("order_code") == order_code and e is not ev),
        key=lambda x: int(x["op_index"]),
    )
    prev_ops = [e for e in same_job_ops if int(e["op_index"]) < target_op_idx]
    next_ops = [e for e in same_job_ops if int(e["op_index"]) > target_op_idx]
    if prev_ops:
        prev_op = prev_ops[-1]
        prev_end = float(prev_op["end_time"])
        if new_start < prev_end - 1e-6:
            raise ValueError(
                f"开工时刻（{new_start:.0f} 分）早于前道工序 OP{prev_op['op_index']} 完工时间（{prev_end:.0f} 分）"
            )
    if next_ops:
        next_op = next_ops[0]
        next_start = float(next_op["start_time"])
        if new_end > next_start + 1e-6:
            raise ValueError(
                f"预计完工时刻（{new_end:.0f} 分）晚于后道工序 OP{next_op['op_index']} 开工时间（{next_start:.0f} 分），请先将后道右移"
            )

    # 5. 目标机台时间防撞约束 + 6. 换型间隙硬校验（不再静默截断）
    use_changeover = bool(settings.get("use_changeover", True))
    base_co_target = float(target_m.get("changeover_time", 0.0))
    cur_color = ev.get("color_group") or order_db.get("color_group", "MEDIUM")
    cur_style = ev.get("style_code", "")

    same_m_others = []
    for other in sol["op_events"]:
        if other is ev or int(other["machine_id"]) != target_mid:
            continue
        o_st = float(other["start_time"])
        o_et = float(other["end_time"])
        if new_start < o_et - 1e-6 and new_end > o_st + 1e-6:
            raise ValueError(
                f"与机台 M{target_mid} 上的 {other['order_code']}-OP{other['op_index']}（{o_st:.0f}~{o_et:.0f} 分）存在时间冲突"
            )
        same_m_others.append(other)

    if use_changeover and base_co_target > 0:
        prev_on_m = [o for o in same_m_others if float(o["end_time"]) <= new_start + 1e-6]
        next_on_m = [o for o in same_m_others if float(o["start_time"]) >= new_end - 1e-6]
        if prev_on_m:
            prev_m = max(prev_on_m, key=lambda o: float(o["end_time"]))
            if prev_m.get("style_code", "") != cur_style:
                pc = prev_m.get("color_group") or orders_by_code.get(prev_m["order_code"], {}).get("color_group", "MEDIUM")
                req_co, _ = gradient_changeover_duration(base_co_target, pc, cur_color)
                gap_prev = new_start - float(prev_m["end_time"])
                if gap_prev < req_co - 1e-6:
                    raise ValueError(
                        f"与机台 M{target_mid} 前道不同款工序 {prev_m['order_code']}-OP{prev_m['op_index']} 间隔仅 {gap_prev:.0f} 分，"
                        f"不足所需换型时间 {req_co:.0f} 分，请右移开工时间"
                    )
        if next_on_m:
            next_m = min(next_on_m, key=lambda o: float(o["start_time"]))
            if next_m.get("style_code", "") != cur_style:
                nc = next_m.get("color_group") or orders_by_code.get(next_m["order_code"], {}).get("color_group", "MEDIUM")
                req_co, _ = gradient_changeover_duration(base_co_target, cur_color, nc)
                gap_next = float(next_m["start_time"]) - new_end
                if gap_next < req_co - 1e-6:
                    raise ValueError(
                        f"与机台 M{target_mid} 后道不同款工序 {next_m['order_code']}-OP{next_m['op_index']} 间隔仅 {gap_next:.0f} 分，"
                        f"不足所需换型时间 {req_co:.0f} 分，请左移开工时间或先调整后道工序"
                    )

    # 校验全部通过：更新工序事件
    old_mid = int(ev["machine_id"])
    ev["machine_id"] = target_mid
    ev["start_time"] = new_start
    ev["end_time"] = new_end
    ev["processing_time"] = round(new_pt, 2)
    ev["processing_energy"] = round(new_pt * new_pwr, 2)

    # 重算该工序及紧邻后道工序的关联 AGV 搬运段与搬运能耗
    transit_raw = mes_db.get_transit_matrix(db_path)

    def _transit_dur(src: int, dst: int) -> float:
        if src == dst:
            return 0.0
        if 0 <= src < len(transit_raw) and 0 <= dst < len(transit_raw[src]):
            return round(max(0.0, float(transit_raw[src][dst])), 2)
        return round(4.0 if (src == 0 or dst == 0) else 2.0 + abs(src - dst) * 1.2, 2)

    agv_events = sol.get("agv_events", [])
    ev_job_id = int(ev["job_id"])
    agv_recomputed = False
    for leg in agv_events:
        if int(leg.get("job_id", -1)) != ev_job_id:
            continue
        leg_op = int(leg.get("op_index", -1))
        if leg_op == target_op_idx and leg.get("leg_type") == "loaded":
            src = int(leg.get("from_loc", 0))
            dur = _transit_dur(src, target_mid)
            leg["to_loc"] = target_mid
            leg["end_time"] = new_start
            leg["start_time"] = round(max(0.0, new_start - dur), 2)
            agv_recomputed = True
            # 同步调整对应的空驶赶赴段终点
            for empty_leg in agv_events:
                if (
                    int(empty_leg.get("job_id", -1)) == ev_job_id
                    and int(empty_leg.get("op_index", -1)) == target_op_idx
                    and empty_leg.get("leg_type") == "empty"
                ):
                    e_dur = _transit_dur(int(empty_leg.get("from_loc", 0)), int(empty_leg.get("to_loc", src)))
                    empty_leg["end_time"] = leg["start_time"]
                    empty_leg["start_time"] = round(max(0.0, float(leg["start_time"]) - e_dur), 2)
        elif leg_op == target_op_idx + 1 and leg.get("leg_type") == "loaded" and old_mid != target_mid:
            dst = int(leg.get("to_loc", 0))
            dur = _transit_dur(target_mid, dst)
            leg["from_loc"] = target_mid
            leg["start_time"] = new_end
            leg["end_time"] = round(new_end + dur, 2)
            agv_recomputed = True

    # 重算总搬运能耗 te
    new_te = 0.0
    for leg in agv_events:
        aid = int(leg.get("agv_id", 0))
        a_db = agvs_by_id.get(aid, {})
        pwr = float(a_db.get("load_power", 2.0) if leg.get("leg_type") == "loaded" else a_db.get("idle_power", 1.0))
        dur = max(0.0, float(leg.get("end_time", 0.0)) - float(leg.get("start_time", 0.0)))
        new_te += dur * pwr
    sol["te"] = round(new_te, 2)
    agv_notice = (
        "已同步重算关联 AGV 搬运路径与能耗；若跨机台调整较多，建议重新排产以全局优化车队调度。"
        if old_mid != target_mid
        else ("已同步微调关联 AGV 到达时刻。" if agv_recomputed else "")
    )

    # 重建 changeovers & machine_stats
    ops = sol["op_events"]
    new_changeovers: List[Dict[str, Any]] = []
    if use_changeover:
        by_m: Dict[int, List[Dict[str, Any]]] = {}
        for item in ops:
            by_m.setdefault(int(item["machine_id"]), []).append(item)
        for mid, seq in by_m.items():
            seq.sort(key=lambda e: (float(e["start_time"]), int(e["op_index"])))
            base_co = float(machines_by_id.get(mid, {}).get("changeover_time", 0.0))
            for i in range(1, len(seq)):
                prev_e, cur_e = seq[i - 1], seq[i]
                if prev_e.get("style_code") == cur_e.get("style_code"):
                    continue
                gap = float(cur_e["start_time"]) - float(prev_e["end_time"])
                if gap <= 0.1:
                    continue
                fc = prev_e.get("color_group") or orders_by_code.get(prev_e["order_code"], {}).get("color_group", "MEDIUM")
                tc = cur_e.get("color_group") or orders_by_code.get(cur_e["order_code"], {}).get("color_group", "MEDIUM")
                co_dur, trans_type = gradient_changeover_duration(base_co, fc, tc)
                eff_dur = round(co_dur, 2) if gap + 1e-6 >= co_dur else round(gap, 2)
                if eff_dur > 0:
                    co_start = round(float(prev_e["end_time"]), 2)
                    new_changeovers.append(
                        {
                            "machine_id": mid,
                            "from_style": prev_e.get("style_code", ""),
                            "to_style": cur_e.get("style_code", ""),
                            "from_color": fc,
                            "to_color": tc,
                            "from_color_label": COLOR_LABEL.get(fc, "中色"),
                            "to_color_label": COLOR_LABEL.get(tc, "中色"),
                            "transition_type": trans_type,
                            "start_time": co_start,
                            "end_time": round(co_start + eff_dur, 2),
                            "duration": eff_dur,
                        }
                    )

    sol["changeover_events"] = new_changeovers
    sol["total_changeover_time"] = round(sum(float(c["duration"]) for c in new_changeovers), 2)
    sol["cmax"] = round(max((float(e["end_time"]) for e in ops), default=0.0), 2)
    cmax = max(1e-6, float(sol["cmax"]))

    new_pe = round(sum(float(e["processing_energy"]) for e in ops), 2)
    new_ie = 0.0
    total_idle_t = 0.0
    frozen_offset = float(sol.get("frozen_offset", 0.0) or 0.0)
    has_frozen = bool(sol.get("frozen_count", 0))
    for ms in sol.get("machine_stats", []):
        mid = int(ms["machine_id"])
        m_ops = [e for e in ops if int(e["machine_id"]) == mid]
        m_cos = [c for c in new_changeovers if int(c["machine_id"]) == mid]
        lm = max(
            [float(e["end_time"]) for e in m_ops] + [float(c["end_time"]) for c in m_cos],
            default=0.0,
        )
        proc_t = sum(float(e["processing_time"]) for e in m_ops)
        proc_e = sum(float(e["processing_energy"]) for e in m_ops)
        co_t = sum(float(c["duration"]) for c in m_cos)
        idle_t = max(0.0, lm - proc_t - co_t)
        busy = sorted(
            [(float(e["start_time"]), float(e["end_time"])) for e in m_ops]
            + [(float(c["start_time"]), float(c["end_time"])) for c in m_cos],
            key=lambda x: x[0],
        )
        idle_blocks = []
        cur = 0.0
        for s, e in busy:
            if s > cur + 1e-6:
                idle_blocks.append({"start": round(cur, 2), "end": round(s, 2), "duration": round(s - cur, 2)})
            cur = max(cur, e)
        idle_p = float(machines_by_id.get(mid, {}).get("idle_power", 0.0))
        idle_e = round((co_t + idle_t) * idle_p, 2)
        ms["shutdown_time"] = round(lm, 2)
        ms["processing_time"] = round(proc_t, 2)
        ms["processing_energy"] = round(proc_e, 2)
        ms["changeover_time"] = round(co_t, 2)
        ms["idle_time"] = round(idle_t, 2)
        ms["idle_blocks"] = idle_blocks
        ms["idle_energy"] = idle_e
        ms["utilization_pct"] = round((proc_t / cmax) * 100.0, 1)
        ms["status"] = machines_by_id.get(mid, {}).get("status", "ONLINE")
        ms["is_bottleneck"] = False
        new_ie += idle_e
        total_idle_t += idle_t

    if sol.get("machine_stats"):
        best_m = max(sol["machine_stats"], key=lambda m: float(m.get("utilization_pct", 0.0)))
        if float(best_m.get("utilization_pct", 0.0)) > 0:
            best_m["is_bottleneck"] = True
            sol["bottleneck_machine_id"] = best_m["machine_id"]

    sol["pe"] = new_pe
    sol["ie"] = round(new_ie, 2)
    sol["tec"] = round(new_pe + float(sol["ie"]) + float(sol.get("te", 0.0)), 2)
    sol["total_idle_time"] = round(total_idle_t, 2)

    # 重算订单完工与准时率
    on_time_cnt = 0
    for ost in sol.get("order_stats", []):
        oc = ost["order_code"]
        o_ops = [e for e in ops if e.get("order_code") == oc]
        st = min((float(e["start_time"]) for e in o_ops), default=0.0)
        et = max((float(e["end_time"]) for e in o_ops), default=0.0)
        pt = sum(float(e["processing_time"]) for e in o_ops)
        pe = sum(float(e["processing_energy"]) for e in o_ops)
        due = float(ost.get("due_date", 0.0))
        on_time = et <= due + 1e-6
        if on_time:
            on_time_cnt += 1
        ost["start_time"] = round(st, 2)
        ost["completion_time"] = round(et, 2)
        ost["processing_time"] = round(pt, 2)
        ost["processing_energy"] = round(pe, 2)
        ost["wait_and_transit_time"] = round(max(0.0, et - pt), 2)
        ost["on_time"] = on_time
        ost["delay"] = round(max(0.0, et - due), 2)
    sol["on_time_rate_pct"] = round(on_time_cnt / max(1, len(sol.get("order_stats", []))) * 100.0, 1)

    dummy_ctx = BuildContext(
        instance=None,  # type: ignore[arg-type]
        settings=settings,
        online_machine_ids={int(m["machine_id"]) for m in machines_db if m["status"] == "ONLINE"},
        agv_id_map={},
        job_id_to_order_code={},
        op_index_map={},
        frozen_tasks=[],
        frozen_offset=frozen_offset,
        all_orders_by_code=orders_by_code,
        all_machines_by_id=machines_by_id,
        all_agvs_by_id=agvs_by_id,
    )
    _compute_tou_metrics(sol, dummy_ctx)

    sols[idx] = sol
    mes_db.update_schedule_run_solutions(run_id, sols, db_path=db_path)

    # 若当前方案已发布，同步更新未完工机台派工单及关联 AGV 搬运单
    if run.get("is_published") and int(run.get("selected_idx", 0)) == idx:
        with mes_db.get_conn(db_path) as conn:
            conn.execute(
                """
                UPDATE dispatch_tasks
                SET resource_id=?, resource_name=?, planned_start=?, planned_end=?, processing_energy=?
                WHERE run_id=? AND task_type='MACHINE' AND order_code=? AND op_index=? AND status!='DONE'
                """,
                (
                    target_mid,
                    target_m.get("name", f"M{target_mid}"),
                    new_start,
                    new_end,
                    ev["processing_energy"],
                    run_id,
                    order_code,
                    target_op_idx,
                ),
            )
            if agv_recomputed:
                for leg in agv_events:
                    if int(leg.get("job_id", -1)) != ev_job_id:
                        continue
                    leg_op = int(leg.get("op_index", -1))
                    if leg_op in (target_op_idx, target_op_idx + 1):
                        conn.execute(
                            """
                            UPDATE dispatch_tasks
                            SET from_loc=?, to_loc=?, planned_start=?, planned_end=?
                            WHERE run_id=? AND task_type='AGV' AND order_code=? AND op_index=? AND leg_type=? AND status!='DONE'
                            """,
                            (
                                int(leg["from_loc"]),
                                int(leg["to_loc"]),
                                float(leg["start_time"]),
                                float(leg["end_time"]),
                                run_id,
                                order_code,
                                leg_op,
                                str(leg["leg_type"]),
                            ),
                        )
            conn.commit()

    mes_db.add_log(
        "APS",
        "INFO",
        f"人工微调排程：{order_code}-OP{target_op_idx} 调整至 M{target_mid}（{new_start:.0f}~{new_end:.0f} 分）"
        + (f"；{agv_notice}" if agv_notice else ""),
        db_path=db_path,
    )
    return {
        "run_id": run_id,
        "solution_idx": idx,
        "solution": sol,
        "agv_recomputed": agv_recomputed,
        "agv_notice": agv_notice,
    }
