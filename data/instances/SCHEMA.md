# 纺织节能 FJSP-AGV 算例 JSON 字段说明（SCHEMA）

所有算例统一保存于 `data/instances/*.json`，供精确求解器（MILP）、启发式算法（ILMPEA / MPEA / NSGA-II）、静态出图脚本及双视图 MES 看板共用同一数据源。

## 算例数据来源（Provenance）
1. **`EM01–EM10`（对应 `MFJST01–MFJST10`）与 `EK01–EK10`（对应 `MKT01–MKT10`）**：
   - **工序拓扑、可选机器与加工时间 $pt_{i,j,k}$**：100% 解析自 `data/raw_benchmarks/` 中的国际公开原始基准文件（Fattahi et al. 2007 `MFJS01–10` 与 Brandimarte 1993 `MK01–10`）；
   - **AGV 有向运输时间矩阵 $Tr_{k,k'}$**：100% 解析自 Homayouni & Fontes (2021) FAST 官方车间布局矩阵（`2to8machines_layouts.txt`、`4to18machines_layouts-1.txt`，含单行道非对称路网）；`EM01` 经 MILP 精确求解最小完工时间严格等于论文 Table VI 的 **`Cmax = 485`**；
   - **能耗参数**：严格按原论文引用的文献 `[1]` Meng et al. (*Sustainability* 2023, `10.3390/su15010776`, Section 4) 公开规范设定（加工功率 $P_{i,j,k} \in [4.0, 8.0]$ 取一位小数，设备空转功率 $P_{\text{idle}}^k \in \{1, 2, 3\}$，2 辆 AGV 空载功率 `1.0`、负载功率 `2.0`）。
2. **`TX01–TX05`（鞋服纺织工艺特征扩展算例）**：
   - 路网采用 FAST 官方车间布局矩阵；设备加工功率、待料空转功率及换款/换轴换型耗时依据公开纺织装备工业铭牌功率与标准工时定额表（`TEXTILE_EQUIPMENT_RATINGS`）确定性构建。

## 顶层字段
| 字段 | 类型 | 含义 |
| :--- | :--- | :--- |
| `name` | `string` | 算例唯一名称（如 `EM01`、`EK10`、`TX01_小批量快反`、`FIG1_EXAMPLE`） |
| `source_suite` | `string` | 算例来源系列：`fig1`（论文例图）、`EM`/`EK`（国际公开 `MFJST`/`MKT` 基准映射）、`TX`（纺织装备定额特征算例） |
| `description` | `string` | 场景、原始基准出处与算例说明 |
| `use_changeover` | `bool` | 是否启用纺织换款/换轴换型时间（`EM/EK/fig1` 为 `false` 保持论文原口径；`TX` 为 `true`） |
| `seed_used` | `int` | 确定性种子（`EM/EK` 仅用于未开源的机器功率项，工序与路网零随机） |
| `summary` | `object` | 规模速查：`num_jobs`（订单数）、`num_machines`（设备数）、`num_agvs`（AGV 数）、`total_ops`（总工序数 $N_o$） |
| `machines` | `array` | 车间设备列表（喷气织机、剑杆织机、高温染缸、拉幅定型机等） |
| `agvs` | `array` | 有限 AGV 搬运车列表（空载功率 $P_{\text{idle}}^v=1$，负载功率 $P_{\text{load}}^v=2$） |
| `transit_matrix` | `float[][]` | $(m+1)\times(m+1)$ 有向运输时间矩阵 `transit[from][to]`，下标 `0` 为装卸站 LU，`1..m` 为各台设备 |
| `orders` | `array` | 鞋服纺织订单（Job）列表 |

## 嵌套对象字段
- **`machines[]`**：`machine_id`（1..m）、`name`（设备名称）、`zone`（所在车间区域：织造区/染整区/后整理区/检验区/缝制区）、`idle_power`（空转功率 $P_{\text{idle}}^k$）、`changeover_time`（异款换型耗时）。
- **`agvs[]`**：`agv_id`（1..nA；0 保留给虚拟 AGV0 表示同机免搬运）、`name`、`load_power`（负载功率）、`idle_power`（空载功率）。
- **`orders[]`**：`job_id`（1..n）、`order_code`（订单号）、`style_code`（款式编码，用于判定是否触发换款换型）、`fabric_name`（面料品类）、`batch_meters`（批次米数）、`due_date`（交期基准）、`operations[]`（工序列表）。
- **`orders[].operations[]`**：`op_index`（1..$n_i$）、`global_idx`（0..$N_o-1$，在 MS/VS 编码中的固定槽位）、`stage_name`（纺织工艺段名）、`options[]`（可选设备集合 $K_{i,j}$，每项含 `machine_id`、`processing_time` $pt_{i,j,k}$、`processing_power` $P_{i,j,k}$）。
