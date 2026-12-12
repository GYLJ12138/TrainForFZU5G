"""
入口 1：生成并持久化全部标准化 JSON 算例与字段文档 SCHEMA.md。
包含：
- FIG1_EXAMPLE.json：论文 Fig.1 & Fig.2 精确核对算例
- EM01.json .. EM10.json、EK01.json .. EK10.json：对应论文 20 个算例规模的鞋服纺织映射算例
- TX01 .. TX05：自生成的 5 组带纺织换款/换轴换型特征的算例
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.models.instance import (
    build_fig1_instance,
    generate_all_benchmark_instances,
    generate_textile_suite,
)

SCHEMA_MD = """# 纺织节能 FJSP-AGV 算例 JSON 字段说明（SCHEMA）

所有算例统一保存于 `data/instances/*.json`，供精确求解器（MILP）、启发式算法（ILMPEA / MPEA / NSGA-II）、静态出图脚本及双视图 MES 看板共用同一数据源。

## 顶层字段
| 字段 | 类型 | 含义 |
| :--- | :--- | :--- |
| `name` | `string` | 算例唯一名称（如 `EM01`、`EK10`、`TX01_小批量快反`、`FIG1_EXAMPLE`） |
| `source_suite` | `string` | 算例来源系列：`fig1`（论文例图）、`EM`/`EK`（论文 20 个基准映射）、`TX`（自生成纺织特征算例） |
| `description` | `string` | 场景与算例说明 |
| `use_changeover` | `bool` | 是否启用纺织换款/换轴换型时间（`EM/EK/fig1` 为 `false` 保持论文原口径；`TX` 为 `true`） |
| `seed_used` | `int` | 生成该算例的固定随机种子（保证 100% 可复现） |
| `summary` | `object` | 规模速查：`num_jobs`（订单数）、`num_machines`（设备数）、`num_agvs`（AGV 数）、`total_ops`（总工序数 $N_o$） |
| `machines` | `array` | 车间设备列表（喷气织机、剑杆织机、高温染缸、拉幅定型机等） |
| `agvs` | `array` | 有限 AGV 搬运车列表（空载功率 $P_{\\text{idle}}^v=1$，负载功率 $P_{\\text{load}}^v=2$） |
| `transit_matrix` | `float[][]` | $(m+1)\\times(m+1)$ 对称运输时间矩阵，下标 `0` 为装卸站 LU，`1..m` 为各台设备 |
| `orders` | `array` | 鞋服纺织订单（Job）列表 |

## 嵌套对象字段
- **`machines[]`**：`machine_id`（1..m）、`name`（设备名称）、`zone`（所在车间区域：织造区/染整区/后整理区/检验区/缝制区）、`idle_power`（空转功率 $P_{\\text{idle}}^k$）、`changeover_time`（异款换型耗时）。
- **`agvs[]`**：`agv_id`（1..nA；0 保留给虚拟 AGV0 表示同机免搬运）、`name`、`load_power`（负载功率）、`idle_power`（空载功率）。
- **`orders[]`**：`job_id`（1..n）、`order_code`（订单号）、`style_code`（款式编码，用于判定是否触发换款换型）、`fabric_name`（面料品类）、`batch_meters`（批次米数）、`due_date`（交期基准）、`operations[]`（工序列表）。
- **`orders[].operations[]`**：`op_index`（1..$n_i$）、`global_idx`（0..$N_o-1$，在 MS/VS 编码中的固定槽位）、`stage_name`（纺织工艺段名）、`options[]`（可选设备集合 $K_{i,j}$，每项含 `machine_id`、`processing_time` $pt_{i,j,k}$、`processing_power` $P_{i,j,k}$）。
"""


def main() -> None:
    out_dir = ROOT / "data" / "instances"
    out_dir.mkdir(parents=True, exist_ok=True)

    fig1 = build_fig1_instance()
    fig1.save_json(out_dir / f"{fig1.name}.json")

    benchmarks = generate_all_benchmark_instances(base_seed=2026)
    for inst in benchmarks:
        inst.save_json(out_dir / f"{inst.name}.json")

    textiles = generate_textile_suite(base_seed=8800)
    for inst in textiles:
        inst.save_json(out_dir / f"{inst.name}.json")

    (out_dir / "SCHEMA.md").write_text(SCHEMA_MD, encoding="utf-8")

    print(f"Generated 1 Fig.1 example + {len(benchmarks)} EM/EK benchmarks + {len(textiles)} TX textile instances.")
    print(f"Saved to: {out_dir}")
    for inst in [fig1, benchmarks[0], benchmarks[-1], textiles[0], textiles[-1]]:
        print(
            f"  - {inst.name:18s} | jobs={inst.num_jobs:2d}, machines={inst.num_machines:2d}, "
            f"agvs={inst.num_agvs}, No={inst.total_ops:3d}, changeover={inst.use_changeover}"
        )


if __name__ == "__main__":
    main()
