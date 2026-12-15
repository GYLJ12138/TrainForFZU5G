# Raw Public Benchmark Provenance (`EM01–10` / `EK01–10`)

本目录保存用于构建论文 20 个标准测试算例（`EM01–EM10`、`EK01–EK10`）的**国际公开原始基准文件**，彻底替代原先按规模区间随机生成工序拓扑、加工时间与欧氏坐标运输矩阵的方式。

## 1. 工序拓扑、可选设备与加工时间 $pt_{i,j,k}$
- **`fjspt_hf2020.txt`（对应 `EM01–EM10`）**：
  - 原始出处：P. Fattahi, M. Saidi Mehrabad, and F. Jolai, *"Mathematical modeling and heuristic approaches to flexible job shop scheduling problems"*, **Journal of Intelligent Manufacturing**, vol. 18, pp. 331–342, 2007 (`MFJS01–MFJS10`).
  - 格式整理：S. M. Homayouni and D. B. M. M. Fontes, FAST Manufacturing Project (`MFJST01–MFJST10`).
- **`brandimarte/Mk01.fjs` – `Mk10.fjs`（对应 `EK01–EK10`）**：
  - 原始出处：P. Brandimarte, *"Routing and scheduling in a flexible job shop by tabu search"*, **Annals of Operations Research**, vol. 41, pp. 157–183, 1993 (`MK01–MK10`).
  - 格式来源：SchedulingLab / FJSPLIB 零基索引标准 `.fjs` 文件（MIT License）。

## 2. AGV 运输时间矩阵 $Tr_{k,k'}$（含装卸站 `LU`）
- **`2to8machines_layouts.txt` & `4to18machines_layouts-1.txt`**：
  - 原始出处：S. M. Homayouni and D. B. M. M. Fontes, *"Production and transport scheduling in flexible job shop manufacturing systems"*, **Journal of Global Optimization**, vol. 79, pp. 463–502, 2021（FAST 标准车间布局矩阵，覆盖 `4, 5, 6, 7, 8, 10, 15` 台机器及 `LU` 装卸站的有向单行道/双行道运输时间）。
  - 精确对账验证：采用 `MFJS01` + `6 Machine layout` + 2 辆 AGV（即 `EM01` / `MFJST01`）通过 MILP 精确求解最小最大完工时间，结果**严格等于 `Cmax = 485`**，与目标复现论文 Cheng et al. (*IEEE TEVC*, 2026) **Table VI 中 `EM01` 的最小完工时间 `485` 完全一致**。

## 3. 能耗参数设定（对齐原论文与文献 `[1]`）
由于原论文未开源附加能耗后的文本文件（通讯作者 GitHub `mengleilei/testData-for-energy-conscious-DRCFJSP` 为空仓库），能耗参数严格按照原论文引用的文献 `[1]`：
> L. Meng, B. Zhang, K. Gao, and P. Duan, *"An MILP Model for Energy-Conscious Flexible Job Shop Problem with Transportation and Sequence-Dependent Setup Times"*, **Sustainability**, vol. 15, no. 1, p. 776, 2023 (`DOI: 10.3390/su15010776`, Section 4)

给出的公开构造规范通过固定随机种子确定性生成：
- **AGV 参数**：每算例固定 **2 辆 AGV**，空载功率 $P_{\text{idle}}^v = 1.0$，负载功率 $P_{\text{load}}^v = 2.0$（原论文给定常数）；
- **设备加工功率 $P_{i,j,k}$**：在区间 **$[4.0, 8.0]$** 内取 1 位小数；
- **设备空转功率 $P_{\text{idle}}^k$**：在集合 **$\{1.0, 2.0, 3.0\}$** 中取值。
