"""
算例数据结构、JSON 读写器、论文 Fig. 1 核对算例、
20 个国际公开标准基准算例（EM01-10 = MFJST01-10 / EK01-10 = MKT01-10）加载与鞋服纺织语义映射、
基于纺织装备工业铭牌定额的纺织特征算例（TX01-05）以及防泄漏的离线训练算例扰动生成器。
"""
from __future__ import annotations

import copy
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# 鞋服纺织车间语义映射词典
TEXTILE_PROCESS_STAGES = [
    "整经准备",
    "穿综织造",
    "胚布检验",
    "高温染整",
    "拉幅定型",
    "裁剪缝制",
    "整烫质检",
    "成品打包",
]

# 纺织装备公开工业铭牌功率与换型工时定额表：
# (设备类型, 车间分区, 待料空转额定功率 kW, 加工额定功率区间 (min_kW, max_kW), 异款换型标准工时 min)
TEXTILE_EQUIPMENT_RATINGS: List[Tuple[str, str, float, Tuple[float, float], float]] = [
    ("喷气织机", "织造区", 1.2, (4.2, 5.8), 6.0),
    ("剑杆织机", "织造区", 1.0, (3.5, 4.8), 7.5),
    ("高速圆机", "织造区", 1.1, (4.0, 5.5), 5.0),
    ("高温溢流染缸", "染整区", 3.2, (12.0, 16.5), 12.0),
    ("气流染色机", "染整区", 2.5, (9.5, 13.5), 9.0),
    ("拉幅定型机", "后整理区", 4.5, (18.0, 24.0), 8.0),
    ("自动验布机", "检验区", 0.6, (1.8, 2.6), 3.0),
    ("智能裁床/缝制线", "缝制区", 1.5, (4.5, 6.5), 5.5),
]

TEXTILE_MACHINE_POOL = [
    (m_type, zone, idle_kw) for m_type, zone, idle_kw, _, _ in TEXTILE_EQUIPMENT_RATINGS
]

TEXTILE_FABRICS = [
    ("精梳棉斜纹布", "COT-TWL"),
    ("弹力莫代尔针织", "MOD-KNT"),
    ("再生涤纶速干网眼", "RPET-MSH"),
    ("高支防绒府绸", "POP-DWN"),
    ("牛仔靛蓝斜纹", "DNM-IND"),
    ("莱赛尔天丝混纺", "LYO-BLD"),
    ("户外防风压胶布", "OUT-SHL"),
    ("羊绒混纺呢料", "CSH-WVN"),
]

RAW_BENCHMARK_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "raw_benchmarks"


@dataclass
class MachineSpec:
    machine_id: int  # 1..m (0 is reserved for LU loading/unloading station)
    name: str
    zone: str
    idle_power: float
    changeover_time: float = 0.0  # 换款/换轴换型耗时（基准 EM/EK 设为 0，纺织 TX 算例非 0）


@dataclass
class AGVSpec:
    agv_id: int  # 1..nA (0 is virtual AGV0 for same-machine zero-transport)
    name: str
    load_power: float = 2.0
    idle_power: float = 1.0


@dataclass
class OperationSpec:
    job_id: int  # 1..n
    op_index: int  # 1..n_i
    global_idx: int  # 0..No-1 (fixed slot in MS and VS vectors!)
    stage_name: str
    # List of (machine_id, processing_time, processing_power)
    options: List[Tuple[int, float, float]]

    def machine_ids(self) -> List[int]:
        return [o[0] for o in self.options]

    def get_option_by_choice(self, choice_1based: int) -> Tuple[int, float, float]:
        idx = max(0, min(len(self.options) - 1, choice_1based - 1))
        return self.options[idx]

    def get_option_by_machine(self, machine_id: int) -> Optional[Tuple[int, float, float]]:
        for o in self.options:
            if o[0] == machine_id:
                return o
        return None


@dataclass
class OrderSpec:
    job_id: int  # 1..n
    order_code: str
    style_code: str
    fabric_name: str
    batch_meters: int
    due_date: float
    operations: List[OperationSpec] = field(default_factory=list)


@dataclass
class ProblemInstance:
    name: str
    source_suite: str  # "fig1" | "EM" | "EK" | "TX"
    description: str
    machines: List[MachineSpec]
    agvs: List[AGVSpec]
    orders: List[OrderSpec]
    # Directed transit matrix of size (m+1) x (m+1), index 0 = LU station, 1..m = machines
    transit_matrix: List[List[float]]
    use_changeover: bool = False
    seed_used: Optional[int] = None

    def __post_init__(self) -> None:
        self._machine_map = {m.machine_id: m for m in self.machines}
        self._agv_map = {a.agv_id: a for a in self.agvs}
        self._op_flat: List[OperationSpec] = []
        self._op_lookup: Dict[Tuple[int, int], OperationSpec] = {}
        self._order_map: Dict[int, OrderSpec] = {}
        g = 0
        for order in self.orders:
            self._order_map[order.job_id] = order
            for op in order.operations:
                op.global_idx = g
                self._op_flat.append(op)
                self._op_lookup[(op.job_id, op.op_index)] = op
                g += 1

        # 预缓存 1-based 平铺列表，加速解码器内层热点循环（数学语义完全不变）
        max_m = max((m.machine_id for m in self.machines), default=0)
        max_a = max((a.agv_id for a in self.agvs), default=0)
        max_j = max((o.job_id for o in self.orders), default=0)
        self._m_idle_p: List[float] = [0.0] * (max_m + 1)
        self._m_co_t: List[float] = [0.0] * (max_m + 1)
        for m in self.machines:
            self._m_idle_p[m.machine_id] = float(m.idle_power)
            self._m_co_t[m.machine_id] = float(m.changeover_time)

        self._a_idle_p: List[float] = [0.0] * (max_a + 1)
        self._a_load_diff: List[float] = [0.0] * (max_a + 1)
        self._agv_ids: List[int] = [a.agv_id for a in self.agvs]
        for a in self.agvs:
            self._a_idle_p[a.agv_id] = float(a.idle_power)
            self._a_load_diff[a.agv_id] = float(a.load_power - a.idle_power)

        self._job_ops: List[List[OperationSpec]] = [[] for _ in range(max_j + 1)]
        self._job_style: List[str] = [""] * (max_j + 1)
        for o in self.orders:
            self._job_ops[o.job_id] = list(o.operations)
            self._job_style[o.job_id] = o.style_code
        self._max_m = max_m
        self._max_a = max_a
        self._max_j = max_j

    @property
    def num_jobs(self) -> int:
        return len(self.orders)

    @property
    def num_machines(self) -> int:
        return len(self.machines)

    @property
    def num_agvs(self) -> int:
        return len(self.agvs)

    @property
    def total_ops(self) -> int:
        return len(self._op_flat)

    @property
    def all_ops(self) -> List[OperationSpec]:
        return self._op_flat

    def get_op(self, job_id: int, op_index: int) -> OperationSpec:
        return self._op_lookup[(job_id, op_index)]

    def get_machine(self, machine_id: int) -> MachineSpec:
        return self._machine_map[machine_id]

    def get_agv(self, agv_id: int) -> AGVSpec:
        return self._agv_map[agv_id]

    def get_order(self, job_id: int) -> OrderSpec:
        return self._order_map[job_id]

    def transit_time(self, from_loc: int, to_loc: int) -> float:
        return float(self.transit_matrix[from_loc][to_loc])

    def base_os_template(self) -> List[int]:
        vec: List[int] = []
        for order in self.orders:
            vec.extend([order.job_id] * len(order.operations))
        return vec

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "source_suite": self.source_suite,
            "description": self.description,
            "use_changeover": self.use_changeover,
            "seed_used": self.seed_used,
            "summary": {
                "num_jobs": self.num_jobs,
                "num_machines": self.num_machines,
                "num_agvs": self.num_agvs,
                "total_ops": self.total_ops,
            },
            "machines": [
                {
                    "machine_id": m.machine_id,
                    "name": m.name,
                    "zone": m.zone,
                    "idle_power": m.idle_power,
                    "changeover_time": m.changeover_time,
                }
                for m in self.machines
            ],
            "agvs": [
                {
                    "agv_id": a.agv_id,
                    "name": a.name,
                    "load_power": a.load_power,
                    "idle_power": a.idle_power,
                }
                for a in self.agvs
            ],
            "transit_matrix": self.transit_matrix,
            "orders": [
                {
                    "job_id": o.job_id,
                    "order_code": o.order_code,
                    "style_code": o.style_code,
                    "fabric_name": o.fabric_name,
                    "batch_meters": o.batch_meters,
                    "due_date": o.due_date,
                    "operations": [
                        {
                            "op_index": op.op_index,
                            "global_idx": op.global_idx,
                            "stage_name": op.stage_name,
                            "options": [
                                {
                                    "machine_id": mid,
                                    "processing_time": pt,
                                    "processing_power": pwr,
                                }
                                for mid, pt, pwr in op.options
                            ],
                        }
                        for op in o.operations
                    ],
                }
                for o in self.orders
            ],
        }

    def save_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProblemInstance":
        machines = [
            MachineSpec(
                machine_id=int(m["machine_id"]),
                name=m["name"],
                zone=m["zone"],
                idle_power=float(m["idle_power"]),
                changeover_time=float(m.get("changeover_time", 0.0)),
            )
            for m in data["machines"]
        ]
        agvs = [
            AGVSpec(
                agv_id=int(a["agv_id"]),
                name=a["name"],
                load_power=float(a["load_power"]),
                idle_power=float(a["idle_power"]),
            )
            for a in data["agvs"]
        ]
        orders: List[OrderSpec] = []
        g = 0
        for o in data["orders"]:
            ops: List[OperationSpec] = []
            for op in o["operations"]:
                opts = [
                    (int(x["machine_id"]), float(x["processing_time"]), float(x["processing_power"]))
                    for x in op["options"]
                ]
                ops.append(
                    OperationSpec(
                        job_id=int(o["job_id"]),
                        op_index=int(op["op_index"]),
                        global_idx=g,
                        stage_name=op.get("stage_name", f"工序{op['op_index']}"),
                        options=opts,
                    )
                )
                g += 1
            orders.append(
                OrderSpec(
                    job_id=int(o["job_id"]),
                    order_code=o["order_code"],
                    style_code=o["style_code"],
                    fabric_name=o["fabric_name"],
                    batch_meters=int(o.get("batch_meters", 500)),
                    due_date=float(o.get("due_date", 500.0)),
                    operations=ops,
                )
            )
        return cls(
            name=data["name"],
            source_suite=data.get("source_suite", "custom"),
            description=data.get("description", ""),
            machines=machines,
            agvs=agvs,
            orders=orders,
            transit_matrix=[[float(v) for v in row] for row in data["transit_matrix"]],
            use_changeover=bool(data.get("use_changeover", False)),
            seed_used=data.get("seed_used"),
        )

    @classmethod
    def load_json(cls, path: Path) -> "ProblemInstance":
        with path.open("r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def build_fig1_instance() -> ProblemInstance:
    """
    精确复现论文 P4 Fig. 1 & P5 Fig. 2 的 2工件-3机器-2AGV 核对算例：
    当给定 OS=[2,1,1,2], MS(机器)=[M3,M1,M1,M2], VS=[1,2,2,1] 时，
    必须精确输出：Cmax=40, PE=64, IE=77, TE=84, TEC=225。
    """
    machines = [
        MachineSpec(1, "M1-喷气织机#1", "织造区", idle_power=1.0),
        MachineSpec(2, "M2-高温染缸#1", "染整区", idle_power=2.0),
        MachineSpec(3, "M3-剑杆织机#1", "织造区", idle_power=1.0),
    ]
    agvs = [
        AGVSpec(1, "AGV1-胚布周转车", load_power=2.0, idle_power=1.0),
        AGVSpec(2, "AGV2-成品周转车", load_power=2.0, idle_power=1.0),
    ]
    # 0=LU, 1=M1, 2=M2, 3=M3
    transit = [
        [0, 6, 8, 10],
        [6, 0, 8, 8],
        [8, 8, 0, 6],
        [10, 8, 6, 0],
    ]
    orders = [
        OrderSpec(
            job_id=1,
            order_code="ORD-FIG1-01",
            style_code="ST-A",
            fabric_name="精梳棉斜纹布",
            batch_meters=400,
            due_date=45.0,
            operations=[
                OperationSpec(1, 1, 0, "穿综织造", [(3, 8.0, 1.4), (1, 11.0, 1.2)]),
                OperationSpec(1, 2, 1, "高温染整", [(1, 14.0, 1.8), (2, 17.0, 1.5)]),
            ],
        ),
        OrderSpec(
            job_id=2,
            order_code="ORD-FIG1-02",
            style_code="ST-B",
            fabric_name="弹力莫代尔针织",
            batch_meters=350,
            due_date=40.0,
            operations=[
                OperationSpec(2, 1, 2, "穿综织造", [(1, 11.0, 1.2), (2, 14.0, 1.3)]),
                OperationSpec(2, 2, 3, "拉幅定型", [(2, 9.0, 1.6), (3, 13.0, 1.2)]),
            ],
        ),
    ]
    return ProblemInstance(
        name="FIG1_EXAMPLE",
        source_suite="fig1",
        description="论文 Fig.1 & Fig.2 精确核对小算例（2工件3机器2AGV，标准解 Cmax=40, PE=64, IE=77, TE=84, TEC=225）",
        machines=machines,
        agvs=agvs,
        orders=orders,
        transit_matrix=transit,
        use_changeover=False,
        seed_used=0,
    )


# ---------------------------------------------------------------------------
# 国际公开原始基准集解析器（Fattahi MFJS01-10, Brandimarte MK01-10, FAST AGV Layouts）
# ---------------------------------------------------------------------------
def parse_fast_layouts(raw_dir: Path = RAW_BENCHMARK_DIR) -> Dict[int, List[List[float]]]:
    """
    解析 Homayouni & Fontes (2021) FAST 标准车间布局矩阵（含 LU=0 与机器 1..m 的有向运输时间）。
    """
    layouts: Dict[int, List[List[float]]] = {}
    for fname in ("2to8machines_layouts.txt", "4to18machines_layouts-1.txt"):
        fpath = raw_dir / fname
        if not fpath.exists():
            raise FileNotFoundError(f"Missing raw FAST layout file: {fpath}")
        txt = fpath.read_text(encoding="utf-8", errors="replace").replace("\x0c", "\n")
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        i = 0
        while i < len(lines):
            m = re.match(r"^(\d+)\s+Machine\s+layout", lines[i], re.I)
            if m:
                nm = int(m.group(1))
                i += 2  # skip title line and header row ("6-M LU 1 2 ...")
                mat: List[List[float]] = []
                for r in range(nm + 1):
                    parts = lines[i + r].split()
                    vals = [float(x) for x in parts[1 : nm + 2]]
                    if len(vals) != nm + 1:
                        raise ValueError(f"Layout {nm}-M row {r} expected {nm + 1} entries, got {len(vals)}")
                    mat.append(vals)
                # Prefer 2to8 first if already loaded, otherwise store
                if nm not in layouts:
                    layouts[nm] = mat
                i += nm + 1
            else:
                i += 1
    return layouts


def parse_fattahi_mfjs(raw_dir: Path = RAW_BENCHMARK_DIR) -> Dict[str, Tuple[int, List[List[List[Tuple[int, float]]]]]]:
    """
    解析 Fattahi et al. (2007) / Homayouni & Fontes (2021) `fjspt_hf2020.txt` 中的 MFJS01-10 原始工序与加工时间。
    返回 dict: "mfjs01" -> (num_machines, jobs_ops)，其中机器编号已转为 1..m。
    """
    fpath = raw_dir / "fjspt_hf2020.txt"
    if not fpath.exists():
        raise FileNotFoundError(f"Missing raw Fattahi benchmark file: {fpath}")
    txt = fpath.read_text(encoding="utf-8", errors="replace").replace("\x0c", "\n")
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    parsed: Dict[str, Tuple[int, List[List[List[Tuple[int, float]]]]]] = {}
    i = 0
    while i < len(lines):
        m = re.match(r"^(mfjs\d+)\s+(\d+)\*(\d+)\*(\d+)", lines[i], re.I)
        if m:
            key = m.group(1).lower()
            nm, nj, no = int(m.group(2)), int(m.group(3)), int(m.group(4))
            n_prec = no - nj
            edges: Dict[int, int] = {}
            has_pred = set()
            for k in range(n_prec):
                u, v = [int(x) for x in lines[i + 1 + k].split()]
                edges[u] = v
                has_pred.add(v)
            starts = sorted(set(range(no)) - has_pred)
            op_lines = lines[i + 1 + n_prec : i + 1 + n_prec + no]
            raw_ops: List[List[Tuple[int, float]]] = []
            for ol in op_lines:
                nums = [int(x) for x in ol.split()]
                cnt = nums[0]
                opts = sorted([(nums[1 + 2 * t] + 1, float(nums[2 + 2 * t])) for t in range(cnt)], key=lambda x: x[0])
                raw_ops.append(opts)

            jobs: List[List[List[Tuple[int, float]]]] = []
            for s in starts:
                chain = [raw_ops[s]]
                cur = s
                while cur in edges:
                    cur = edges[cur]
                    chain.append(raw_ops[cur])
                jobs.append(chain)
            parsed[key] = (nm, jobs)
            i += 1 + n_prec + no
        else:
            i += 1
    return parsed


def parse_brandimarte_mk(idx: int, raw_dir: Path = RAW_BENCHMARK_DIR) -> Tuple[int, List[List[List[Tuple[int, float]]]]]:
    """
    解析 Brandimarte (1993) / FJSPLIB 零基标准 `.fjs` 文件（Mk01.fjs .. Mk10.fjs），机器编号转为 1..m。
    """
    fpath = raw_dir / "brandimarte" / f"Mk{idx:02d}.fjs"
    if not fpath.exists():
        raise FileNotFoundError(f"Missing raw Brandimarte file: {fpath}")
    lines = [ln.strip() for ln in fpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
    hdr = lines[0].split()
    nj, nm = int(hdr[0]), int(hdr[1])
    jobs: List[List[List[Tuple[int, float]]]] = []
    for j in range(nj):
        nums = [int(x) for x in lines[1 + j].split()]
        n_ops = nums[0]
        pos = 1
        j_ops: List[List[Tuple[int, float]]] = []
        for _ in range(n_ops):
            k_cnt = nums[pos]
            pos += 1
            opts: List[Tuple[int, float]] = []
            for _ in range(k_cnt):
                mid = nums[pos] + 1
                pt = float(nums[pos + 1])
                pos += 2
                opts.append((mid, pt))
            opts.sort(key=lambda x: x[0])
            j_ops.append(opts)
        jobs.append(j_ops)
    return nm, jobs


def _build_from_public_benchmark(
    name: str,
    suite: str,
    origin_label: str,
    num_machines: int,
    raw_jobs: List[List[List[Tuple[int, float]]]],
    transit_matrix: List[List[float]],
    energy_seed: int,
) -> ProblemInstance:
    """
    将公开标准 FJSP-AGV 算例（真实工序路线、可选机器、加工时间、FAST 有向 AGV 路网）
    与文献 [1] Meng et al. (Sustainability 2023, DOI:10.3390/su15010776) 第 4 节公开能耗参数规范结合：
    - 加工功率 P_{i,j,k} ∈ [4.0, 8.0]（1 位小数）
    - 机器空转功率 P_idle^k ∈ {1.0, 2.0, 3.0}
    - 2 辆 AGV：P_idle^v = 1.0, P_load^v = 2.0
    并附加鞋服纺织车间语义映射。
    """
    rng = random.Random(energy_seed)
    machines: List[MachineSpec] = []
    for k in range(1, num_machines + 1):
        m_type, zone, _ = TEXTILE_MACHINE_POOL[(k - 1) % len(TEXTILE_MACHINE_POOL)]
        idle_p = float(rng.choice([1, 2, 3]))
        machines.append(
            MachineSpec(
                machine_id=k,
                name=f"M{k}-{m_type}#{k}",
                zone=zone,
                idle_power=idle_p,
                changeover_time=0.0,
            )
        )

    agvs = [
        AGVSpec(1, "AGV1-胚布自动导引车", load_power=2.0, idle_power=1.0),
        AGVSpec(2, "AGV2-跨区自动导引车", load_power=2.0, idle_power=1.0),
    ]

    orders: List[OrderSpec] = []
    g = 0
    for i, job_ops in enumerate(raw_jobs, start=1):
        fabric_name, style_prefix = TEXTILE_FABRICS[(i - 1) % len(TEXTILE_FABRICS)]
        style_code = f"{style_prefix}-{(i - 1) // len(TEXTILE_FABRICS) + 1:02d}"
        ops: List[OperationSpec] = []
        est_job_time = 0.0
        for j, raw_opts in enumerate(job_ops, start=1):
            opts: List[Tuple[int, float, float]] = []
            for mid, pt in raw_opts:
                pwr = round(rng.randint(40, 80) / 10.0, 1)
                opts.append((mid, float(pt), pwr))
            est_job_time += min(x[1] for x in opts)
            stage = TEXTILE_PROCESS_STAGES[(j - 1) % len(TEXTILE_PROCESS_STAGES)]
            ops.append(OperationSpec(job_id=i, op_index=j, global_idx=g, stage_name=stage, options=opts))
            g += 1

        orders.append(
            OrderSpec(
                job_id=i,
                order_code=f"{name}-ORD{i:02d}",
                style_code=style_code,
                fabric_name=fabric_name,
                batch_meters=300 + ((i * 173) % 5) * 200,
                due_date=round(est_job_time * 1.45, 1),
                operations=ops,
            )
        )

    desc = (
        f"国际公开基准 {origin_label} 原版工序/加工时间 + FAST 官方 {num_machines} 机有向 AGV 路网 "
        f"+ Meng et al. (2023) 标准能耗参数（鞋服纺织语义映射）"
    )
    return ProblemInstance(
        name=name,
        source_suite=suite,
        description=desc,
        machines=machines,
        agvs=agvs,
        orders=orders,
        transit_matrix=[list(row) for row in transit_matrix],
        use_changeover=False,
        seed_used=energy_seed,
    )


def generate_all_benchmark_instances(
    base_seed: int = 2026, raw_dir: Path = RAW_BENCHMARK_DIR
) -> List[ProblemInstance]:
    """
    加载全部 20 个国际公开标准基准算例：
    - EM01..EM10 对应公开 MFJST01..MFJST10（Fattahi 2007 + Homayouni & Fontes 2021 FAST 路网）
    - EK01..EK10 对应公开 MKT01..MKT10（Brandimarte 1993 + Homayouni & Fontes 2021 FAST 路网）
    """
    layouts = parse_fast_layouts(raw_dir)
    mfjs_map = parse_fattahi_mfjs(raw_dir)
    instances: List[ProblemInstance] = []

    for idx in range(1, 11):
        key = f"mfjs{idx:02d}"
        nm, raw_jobs = mfjs_map[key]
        instances.append(
            _build_from_public_benchmark(
                name=f"EM{idx:02d}",
                suite="EM",
                origin_label=f"MFJST{idx:02d} (Fattahi MFJS{idx:02d})",
                num_machines=nm,
                raw_jobs=raw_jobs,
                transit_matrix=layouts[nm],
                energy_seed=base_seed + (idx - 1) * 17,
            )
        )

    for idx in range(1, 11):
        nm, raw_jobs = parse_brandimarte_mk(idx, raw_dir)
        instances.append(
            _build_from_public_benchmark(
                name=f"EK{idx:02d}",
                suite="EK",
                origin_label=f"MKT{idx:02d} (Brandimarte MK{idx:02d})",
                num_machines=nm,
                raw_jobs=raw_jobs,
                transit_matrix=layouts[nm],
                energy_seed=base_seed + 1000 + (idx - 1) * 19,
            )
        )
    return instances


def _build_rated_textile_instance(
    name: str,
    scenario_note: str,
    num_jobs: int,
    num_machines: int,
    ops_per_job_range: Tuple[int, int],
    flex_range: Tuple[int, int],
    pt_range: Tuple[int, int],
    transit_matrix: List[List[float]],
    seed: int,
) -> ProblemInstance:
    """
    构建带纺织工艺特征的扩展算例（TX01-TX05）：
    - 采用 FAST 公开车间 AGV 路网矩阵（4..15 机布局）；
    - 设备空转功率、加工功率区间与换款/换轴换型耗时严格依据 TEXTILE_EQUIPMENT_RATINGS 工业设备铭牌定额表。
    """
    rng = random.Random(seed)
    machines: List[MachineSpec] = []
    m_proc_ranges: Dict[int, Tuple[float, float]] = {}
    for k in range(1, num_machines + 1):
        m_type, zone, idle_kw, proc_kw_range, std_co_min = TEXTILE_EQUIPMENT_RATINGS[
            (k - 1) % len(TEXTILE_EQUIPMENT_RATINGS)
        ]
        m_proc_ranges[k] = proc_kw_range
        machines.append(
            MachineSpec(
                machine_id=k,
                name=f"M{k}-{m_type}#{k}",
                zone=zone,
                idle_power=idle_kw,
                changeover_time=std_co_min,
            )
        )

    agvs = [
        AGVSpec(1, "AGV1-胚布自动导引车", load_power=2.0, idle_power=1.0),
        AGVSpec(2, "AGV2-跨区自动导引车", load_power=2.0, idle_power=1.0),
    ]

    orders: List[OrderSpec] = []
    g = 0
    for i in range(1, num_jobs + 1):
        n_ops = rng.randint(ops_per_job_range[0], ops_per_job_range[1])
        fabric_name, style_prefix = TEXTILE_FABRICS[(i - 1) % len(TEXTILE_FABRICS)]
        style_code = f"{style_prefix}-{(i - 1) // len(TEXTILE_FABRICS) + 1:02d}"
        ops: List[OperationSpec] = []
        est_job_time = 0.0
        for j in range(1, n_ops + 1):
            k_cnt = rng.randint(min(flex_range[0], num_machines), min(flex_range[1], num_machines))
            chosen_ms = sorted(rng.sample(range(1, num_machines + 1), k_cnt))
            opts: List[Tuple[int, float, float]] = []
            base_pt = rng.randint(pt_range[0], pt_range[1])
            for mid in chosen_ms:
                speed_factor = rng.uniform(0.80, 1.25)
                pt = float(max(2, round(base_pt * speed_factor)))
                p_lo, p_hi = m_proc_ranges[mid]
                # 同工序高车速档对应铭牌功率上限侧，低车速对应下限侧
                ratio = max(0.0, min(1.0, (1.25 - speed_factor) / 0.45))
                pwr = round(p_lo + ratio * (p_hi - p_lo), 2)
                opts.append((mid, pt, pwr))
            est_job_time += min(x[1] for x in opts)
            stage = TEXTILE_PROCESS_STAGES[(j - 1) % len(TEXTILE_PROCESS_STAGES)]
            ops.append(OperationSpec(job_id=i, op_index=j, global_idx=g, stage_name=stage, options=opts))
            g += 1

        orders.append(
            OrderSpec(
                job_id=i,
                order_code=f"{name}-ORD{i:02d}",
                style_code=style_code,
                fabric_name=fabric_name,
                batch_meters=rng.choice([300, 500, 800, 1000, 1200]),
                due_date=round(est_job_time * 1.45, 1),
                operations=ops,
            )
        )

    return ProblemInstance(
        name=name,
        source_suite="TX",
        description=f"纺织工艺特征算例（{scenario_note}；采用 FAST 路网与纺织装备工业铭牌功率/换型工时定额）",
        machines=machines,
        agvs=agvs,
        orders=orders,
        transit_matrix=[list(row) for row in transit_matrix],
        use_changeover=True,
        seed_used=seed,
    )


def generate_textile_suite(
    base_seed: int = 8800, raw_dir: Path = RAW_BENCHMARK_DIR
) -> List[ProblemInstance]:
    """
    生成 5 组带显著鞋服纺织特征的算例（TX01-TX05）：
    采用 FAST 官方路网布局（6/7/8/10 机）与真实纺织设备铭牌功率及标准换型工时定额。
    """
    layouts = parse_fast_layouts(raw_dir)
    tx_specs = [
        ("TX01_小批量快反", "小批量多品种快反订单", 6, 6, (3, 4), (2, 3), (12, 45)),
        ("TX02_多款式混产", "多面料混流穿综与换轴", 8, 7, (4, 4), (2, 4), (15, 55)),
        ("TX03_染整高能耗", "高温溢流染整与拉幅定型高能耗瓶颈", 10, 8, (4, 5), (2, 4), (18, 65)),
        ("TX04_旺季急单压期", "旺季多急单高负荷并行", 12, 8, (4, 5), (2, 5), (15, 60)),
        ("TX05_全工序大规模", "织造-染整-定型-验布-裁缝全流程", 15, 10, (5, 6), (3, 5), (15, 65)),
    ]
    out: List[ProblemInstance] = []
    for idx, (name, note, nj, nm, op_r, fl_r, pt_r) in enumerate(tx_specs):
        out.append(
            _build_rated_textile_instance(
                name=name,
                scenario_note=note,
                num_jobs=nj,
                num_machines=nm,
                ops_per_job_range=op_r,
                flex_range=fl_r,
                pt_range=pt_r,
                transit_matrix=layouts[nm],
                seed=base_seed + idx * 31,
            )
        )
    return out


def generate_perturbed_training_instance(
    ref_instance: ProblemInstance, seed: int
) -> ProblemInstance:
    """
    严格按论文 Section IV-F-3 Step 1 生成离线行为克隆的“模拟练习算例”：
    保持总工序数 No、工件数、机器数与 AGV 数不变（确保 MLP 输入维度 3*No 严格一致），
    微调每道工序的可选机器子集和加工时间，彻底杜绝测试集数据泄漏/作弊！
    """
    rng = random.Random(seed)
    inst = copy.deepcopy(ref_instance)
    inst.name = f"{ref_instance.name}_TRAIN"
    inst.description = f"从 {ref_instance.name} 微调生成的离线行为克隆训练算例（防数据泄漏）"

    all_mids = [m.machine_id for m in inst.machines]
    for order in inst.orders:
        for op in order.operations:
            orig_opts = list(op.options)
            new_opts: List[Tuple[int, float, float]] = []
            for mid, pt, pwr in orig_opts:
                new_pt = float(max(1, round(pt * rng.uniform(0.80, 1.25))))
                new_pwr = round(pwr * rng.uniform(0.88, 1.12), 2)
                new_opts.append((mid, new_pt, new_pwr))

            # 以 35% 概率微调可选机器数量（增加或删减 1 台，但至少保留 1 台）
            r = rng.random()
            if r < 0.2 and len(new_opts) < len(all_mids):
                unused = [m for m in all_mids if m not in [x[0] for x in new_opts]]
                if unused:
                    add_m = rng.choice(unused)
                    avg_pt = sum(x[1] for x in new_opts) / len(new_opts)
                    avg_pwr = sum(x[2] for x in new_opts) / len(new_opts)
                    new_opts.append(
                        (
                            add_m,
                            float(max(1, round(avg_pt * rng.uniform(0.8, 1.25)))),
                            round(avg_pwr * rng.uniform(0.85, 1.15), 2),
                        )
                    )
            elif r < 0.35 and len(new_opts) > 1:
                new_opts.pop(rng.randrange(len(new_opts)))

            new_opts.sort(key=lambda x: x[0])
            op.options = new_opts

    inst.__post_init__()
    return inst
