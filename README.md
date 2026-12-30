# 纺织节能柔性作业车间与 AGV 协同调度系统（ILMPEA 复现与工业 MES / APS 桌面软件）

本项目严格复现 IEEE TEVC 2026 论文：
> L. Cheng, Q. Tang, Z. Zhang, et al., *"Imitation Learning-Assisted Evolutionary Algorithm for Energy-Efficient Flexible Job Shop Scheduling Problem With Automated Guided Vehicles"*, **IEEE Transactions on Evolutionary Computation**, Vol. 30, No. 1, pp. 171–185, Feb. 2026 (DOI: `10.1109/TEVC.2025.3540105`).

在此基础上，面向**纺织织造与染整车间**生产场景（整经准备、穿综织造、胚布检验、高温染整、后整理定型、浅→中→深色系梯度换型、24 小时峰谷分时电价、物料齐套与按米良率计量），构建了从 **精确数学规划（MILP + ε-约束）→ 离线行为克隆模仿学习 → 多种群协同进化（ILMPEA）→ 23 算例全量统计检验与三类 300 DPI 汇报级甘特图 → 独立 Windows 桌面版纺织 MES / APS 软件（含局域网平板工位端）** 的完整闭环工程。

---

## 一、工程目录结构（严格分层解耦）

```text
textile_efjsp_agv/
├── configs/
│   └── default_config.json          # 论文超参数、随机种子 (seed=42)、停机准则 (2*No 秒) 与电价配置
├── data/
│   ├── raw_benchmarks/              # 国际公开原版 MFJS01-10 / MK01-10 / FAST 布局与 PROVENANCE.md
│   ├── instances/                   # 26 份标准 JSON 算例（FIG1、EM01-10、EK01-10、TX01-05）与 SCHEMA.md
│   └── outputs/
│       ├── bc_models/               # 离线行为克隆 MLP 权重 (.pt) 与训练汇总 JSON（严格零泄漏）
│       ├── milp/                    # MILP + ε-约束法精确 Pareto 前沿输出 (FIG1, EM01)
│       ├── final_gantts_300dpi/     # 终期三类 300 DPI 汇报级甘特图（PNG + SVG：整体/单机/单订单）
│       ├── figures/                 # 23 算例 Pareto、收敛曲线、ANOVA/RPI 统计图（PNG + SVG）
│       ├── benchmark_summary.json   # 6 算法 × 23 算例 × 10 次全量 GD/IGD/HV/RPI 与 ANOVA 统计报告
│       ├── factory_reuse_ablation.json # 工厂固定布局离线预训复用 vs 实时扣 bc_t 对照消融报告
│       └── dashboard_data.json      # 看板科研引擎视图唯一同源数据文件（零手工填表）
├── src/
│   ├── models/instance.py           # JSON 算例解析/生成、纺织工艺映射与防泄漏扰动训练算例生成
│   ├── core/
│   │   ├── decoder.py               # Algorithm 1（单层贪心回写）& Algorithm 2（三层解码）+ 换型/瓶颈/关键路径
│   │   ├── nondominated.py          # 快速非支配排序、拥挤度距离与 NSGA-II 环境选择
│   │   └── operators.py             # POX、UC 与模仿学习 6 大邻域搜索算子
│   ├── exact/milp_epsilon.py        # Eq.(1)-(22) 完整 MILP（含 Eq.4 McCormick 线性化）与 ε-约束法
│   ├── imitation/
│   │   ├── policy_net.py            # 行为克隆 MLP（含 LayerNorm 与等价纯 NumPy 快速推理）
│   │   └── behavior_cloning.py      # 独立扰动训练算例上的专家采样与软目标轻量行为克隆训练
│   ├── algorithms/
│   │   ├── ilmpea.py                # 完整 ILMPEA（三岛进化 + Ft 融合 + St 无放回策略排序协同搜索）
│   │   └── baselines.py             # 5 种对照与消融算法（MPEA-VNS、MPEA-S、MPEA、NSGA-II、MOEA/D）
│   ├── evaluation/metrics.py        # 精确 2D HV、GD、IGD、RPI (Eq.24)、单因素 ANOVA 与配对 t 检验
│   └── visualization/plots.py       # 300 DPI PNG + SVG 汇报级甘特图与科研统计图引擎
├── dashboard/
│   ├── mes_db.py                    # SQLite 持久化层（工单/齐套/流转卡/班次操作工/报工/良率/日志）
│   ├── solver_adapter.py            # MES 业务库 ↔ 求解器适配层（色系梯度换型、24h 分时电价、六重改派防呆）
│   ├── server.py                    # FastAPI 后端（并发排产锁、在线库备份、CSV/300 DPI 甘特图导出）
│   └── static/                      # Vue 3 + Element Plus 构建产物（离线内嵌，零外网 CDN）
├── frontend/                        # Vue 3 + Vite + ECharts 前端源码（SAP Fiori Horizon 工业规范）
├── scripts/                         # 严格分离的训练入口、评测入口、软件运行入口与打包入口
│   ├── prepare_data.py              # 算例解析与 JSON 生成
│   ├── train_bc.py                  # 【训练入口】独立离线训练行为克隆策略网络
│   ├── pretrain_textile_bc.py       # 【训练入口】纺织车间固定布局预训权重与复用消融实验
│   ├── run_milp.py                  # 【运行入口】MILP + ε-约束法精确求解验真
│   ├── run_benchmark.py             # 【运行入口】6 算法全量基准对比、统计检验与出图
│   ├── export_final_gantts.py       # 【运行入口】直出三类 300 DPI 汇报级甘特图
│   ├── run_dashboard.py             # 【运行入口】启动 MES Web 服务（支持 --lan 局域网平板扫码）
│   ├── run_desktop_mes.py           # 【运行入口】启动独立 Windows 原生桌面客户端 (pywebview)
│   └── build_windows_exe.py         # 【打包入口】一键打包免安装 Windows .exe (PyInstaller)
├── docs/
│   ├── AI编程图形界面错配实录与反思.md  # 6 大真实 AI 编程 GUI 错配案例实录与复盘（15 分核心交付）
│   └── 纺织MES_APS零基础快速入门教程.md # 纺织 MES / APS 业务入门与答辩速查手册
├── DESIGN.md                        # SAP Fiori Horizon 工业界面视觉与交互设计规范
└── tests/                           # 23 项自动化单元测试（解码、MILP、算子、MES 闭环与守恒校验）
```

---

## 二、环境安装、随机种子与全部可手跑入口

> 推荐 Python 3.11 + `uv`（或标准 `venv` + `pip`），所有实验默认固定随机种子 **`seed = 42`**（见 `configs/default_config.json`）。

```powershell
cd textile_efjsp_agv
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
$env:PYTHONPATH = "."
```

### 1. 数据准备与 JSON 算例字段说明
```powershell
.venv\Scripts\python.exe scripts\prepare_data.py
```
在 `data/instances/` 生成 26 个 JSON 算例（含 `EM01–10`、`EK01–10`、`FIG1_EXAMPLE`、`TX01–05`）及完整字段说明 [`data/instances/SCHEMA.md`](data/instances/SCHEMA.md)：
- 顶层字段：`name`（算例名）、`num_jobs`（订单数）、`num_machines`（机台数）、`num_agvs`（AGV 数量）、`use_changeover`（是否启用异款换型）、`transit_matrix`（`(m+1)×(m+1)` 搬运耗时矩阵，索引 `0` 为上料站 LU）、`machines`（机台编号、空转功率 `idle_power`、基准换型工时 `changeover_time`）、`agvs`（负载/空驶功率）、`orders`（订单编号、款号、面料、米数、交期 `due_date`、工序列表 `operations` 及每道工序可选机台 `[machine_id, processing_time, processing_power]`）。

### 2. 独立离线训练行为克隆策略网络（训练与运行严格解耦，零数据泄漏）
```powershell
# 通用算例独立训练（仅在扰动训练算例上采样，严禁接触测试算例）
.venv\Scripts\python.exe scripts\train_bc.py --instances EM01 TX01_小批量快反 --samples 1024 --epochs 40 --seed 42

# 纺织固定布局离线预训与 8s 短预算复用消融对照
.venv\Scripts\python.exe scripts\pretrain_textile_bc.py
```

### 3. MILP + ε-约束法精确求解验真
```powershell
.venv\Scripts\python.exe scripts\run_milp.py --instances FIG1_EXAMPLE EM01 --time-limit 180
```
- `FIG1_EXAMPLE`（4 工序）：三层解码器误差 `<1e-6`，MILP `0.21s` 求得全局最优 `(31, 121)`。
- `EM01`（15 工序）：首点 `Cmax = 485`（**严格对齐原论文 Table VI**）`153.3s` 证得最优，后续 4 点均触及 `180s TimeLimit`，直观体现 MILP 在中大规模问题上的组合爆炸局限。

### 4. 6 算法全量基准对比与统计检验
```powershell
# 快速验证模式（约 1~2 分钟）
.venv\Scripts\python.exe scripts\run_benchmark.py --preset quick --suite paper_full --workers 0 --seed 42

# 完整论文标准模式（23 算例 × 6 算法 × 10 次 × 2*No 秒，支持断点续跑）
.venv\Scripts\python.exe scripts\run_benchmark.py --preset full --suite paper_full --workers 0 --seed 42
```

### 5. 直出三类 300 DPI 汇报级甘特图（PNG + SVG）
```powershell
.venv\Scripts\python.exe scripts\export_final_gantts.py
```
输出至 `data/outputs/final_gantts_300dpi/`：
- `01_overall_gantt_TX03.{png,svg}`（全车间设备 × AGV 综合甘特图）
- `02_single_machine_gantt_TX03.{png,svg}`（瓶颈机台 `M2` 单设备细化甘特图）
- `03_single_order_gantt_TX03.{png,svg}`（单订单 `J10` 全链路甘特图）

### 6. 启动纺织 MES / APS 软件（桌面版 / 局域网平板版 / 打包独立 `.exe`）
```powershell
# 方式 A：直接启动独立 Windows 原生桌面客户端（无浏览器地址栏）
.venv\Scripts\python.exe scripts\run_desktop_mes.py

# 方式 B：启动 Web 与局域网平板扫码模式（手机/平板同网扫码直达工位端）
.venv\Scripts\python.exe scripts\run_dashboard.py --lan --port 8050

# 方式 C：一键打包免安装 Windows 桌面软件 dist/纺织智能排产MES/纺织智能排产MES.exe
.venv\Scripts\python.exe scripts\build_windows_exe.py
```

### 7. 运行全部 23 项自动化单元测试
```powershell
.venv\Scripts\python.exe -m pytest -v tests/
```

---

## 三、最新云端 23 算例全量实测结果（100% 严格原论文 `3×No` 输入）

由 GitHub Actions 23 分片并行工作流（`.github/workflows/full_benchmark.yml`，提交 `13fe546`，`seed=42`，`23 算例 × 6 算法 × 10 次 × 2*No 秒 = 1,380 次运行`，`count_bc_time_in_budget=true` 严格扣时）实测得到：

| 算法 | 全局均值 HV（↑） | 全局均值 IGD（↓） | 全局均值 GD（↓） |
| :--- | :---: | :---: | :---: |
| **`ILMPEA`（纯 `3×No` 输入）** | `0.7041` | `0.1853` | **`0.0679`（全场第 1）** |
| `MPEA-VNS` | `0.7120` | `0.1806` | `0.0680` |
| `MPEA-S` | `0.7029` | `0.1886` | `0.0735` |
| `MPEA` | `0.6715` | `0.2137` | `0.0806` |
| `NSGA-II` | `0.6608` | `0.2358` | `0.0833` |
| `MOEA/D` | `0.5819` | `0.2949` | `0.1199` |

- **显著性检验**：6 算法单因素 ANOVA 在 `HV (p = 9.73e-10)`、`IGD (p = 3.65e-16)`、`GD (p = 2.86e-13)` 上均极显著。
- **机器学习验证与改善**：在不改动原论文 `3×No` `[OS, MS, VS]` 编码输入和三岛框架的前提下，仅针对行为克隆模块采用轻量 `(128,64)` MLP + 软目标训练 + 无放回策略排序切换，策略网络准确率由中期 `32.4%` 提升至 **`Top-1 = 45.0%`、`Top-2 = 69.8%`**，平均训练耗时由 `4.31s` 降至 **`2.97s`**；对 `MPEA-VNS` 胜场由 `7/23` 提升至 **`9/23`**（对 `MPEA` `20/23`、对 `NSGA-II` `18/23`），全局收敛精度 `GD` 居全场第 1，并在大规模复杂算例 **`EK05 / EK08 / EK09 / EK10`** 及纺织 **`TX01`** 上全线胜出。
- **与原文差异客观分析**：① 学术主实验严格将离线训练耗时 `bc_t` 计入测试预算；② 纯 Python 解码器速度限制使相同时间内迭代代数远低于编译型语言，协同搜索触发轮次偏少。因此在真实纺织车间固定布局场景下，进一步通过 `scripts/pretrain_textile_bc.py` 验证了“一次离线预训、日常排产免扣时复用”的工程增益。

---

## 四、工业 MES / APS 桌面软件核心特性与 AI 界面错配反思

- **6 大核心工作区 + 独立只读大屏**：车间总览（含当班逐小时负荷×分时电价削峰填谷图、订单周期构成图与风险诊断）、排产计划（单轨甘特图、实时仿真推演、六重防呆挂钟改派、三套业务方案对比）、生产工单（CSV 导入、齐套硬拦截、二维码流转卡）、车间工位（POD 触控端、班次/操作工、流转卡扫码定位、真实报工偏差、标准异常代码与故障滚动重排）、设备台账（含 3×3 染整色系梯度换型矩阵与 24h 分时电价）、派工报表（4 张多维分析图表、按米良率统计、300 DPI 甘特图与 SQLite 在线备份）。
- **三级权限隔离**：车间机台长（`W01`）、排产员（`P01`）、系统管理员（`A00`，演示口令 `1234`）。
- **AI 编程图形界面错配实录与反思**：完整 6 大真实案例与修复闭环见 [`docs/AI编程图形界面错配实录与反思.md`](docs/AI编程图形界面错配实录与反思.md)。
