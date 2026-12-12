"""
多目标调度评价指标与统计学显著性检验（对应论文 Section V-B, Eq. 24, Tables VII-XV）：
- GD (Generational Distance，越小越好)
- IGD (Inverted Generational Distance，越小越好)
- HV (Hypervolume 超体积，越大越好，2D 精确阶梯面积)
- RPI (Relative Percentage Increase，Eq. 24)
- 单因素方差分析 (One-way ANOVA) 与 95% 置信度配对 t 检验 (Paired t-test)
"""
from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import numpy as np
from scipy import stats

from src.core.nondominated import extract_pareto_front

Point2D = Tuple[float, float]


def build_reference_front_and_bounds(
    all_fronts: Sequence[Sequence[Point2D]],
) -> Tuple[List[Point2D], Tuple[float, float], Tuple[float, float]]:
    """
    从同一算例所有对比算法的并集中提取参考真实前沿 PF* 及归一化上下界 (min_pt, max_pt)。
    """
    pooled: List[Point2D] = []
    for f in all_fronts:
        pooled.extend(f)
    if not pooled:
        return [], (0.0, 0.0), (1.0, 1.0)

    ref_front = extract_pareto_front(pooled, get_obj=lambda p: p)
    f1_vals = [p[0] for p in pooled]
    f2_vals = [p[1] for p in pooled]
    mins = (min(f1_vals), min(f2_vals))
    maxs = (max(f1_vals), max(f2_vals))
    return ref_front, mins, maxs


def _normalize(pts: Sequence[Point2D], mins: Point2D, maxs: Point2D) -> List[Point2D]:
    span0 = max(1e-9, maxs[0] - mins[0])
    span1 = max(1e-9, maxs[1] - mins[1])
    return [((p[0] - mins[0]) / span0, (p[1] - mins[1]) / span1) for p in pts]


def compute_gd(
    front: Sequence[Point2D],
    ref_front: Sequence[Point2D],
    mins: Point2D,
    maxs: Point2D,
) -> float:
    """GD：前沿每个点到参考真前沿 PF* 最短欧氏距离的均方根均值（越小越好）。"""
    if not front or not ref_front:
        return 1.0
    nf = _normalize(front, mins, maxs)
    nr = _normalize(ref_front, mins, maxs)
    sq_sum = 0.0
    for p in nf:
        d_min = min(math.hypot(p[0] - r[0], p[1] - r[1]) for r in nr)
        sq_sum += d_min * d_min
    return round(math.sqrt(sq_sum) / len(nf), 6)


def compute_igd(
    front: Sequence[Point2D],
    ref_front: Sequence[Point2D],
    mins: Point2D,
    maxs: Point2D,
) -> float:
    """IGD：参考真前沿 PF* 每个点到求得前沿最短欧氏距离的均值（越小越好）。"""
    if not front or not ref_front:
        return 1.0
    nf = _normalize(front, mins, maxs)
    nr = _normalize(ref_front, mins, maxs)
    d_sum = 0.0
    for r in nr:
        d_min = min(math.hypot(r[0] - p[0], r[1] - p[1]) for p in nf)
        d_sum += d_min
    return round(d_sum / len(nr), 6)


def compute_hv(
    front: Sequence[Point2D],
    mins: Point2D,
    maxs: Point2D,
    ref_point: Point2D = (1.1, 1.1),
) -> float:
    """
    2D 精确超体积 HV（归一化后以 ref_point=(1.1,1.1) 围出面积，并除以 1.1*1.1 映射至 [0, 1]，越大越好）。
    """
    if not front:
        return 0.0
    nf = _normalize(front, mins, maxs)
    # 过滤掉超出参考点的点并按 f1 升序排列（保持非支配单调递减 f2）
    nd = extract_pareto_front(
        [p for p in nf if p[0] <= ref_point[0] and p[1] <= ref_point[1]],
        get_obj=lambda p: p,
    )
    if not nd:
        return 0.0

    area = 0.0
    prev_y = ref_point[1]
    for x, y in nd:
        width = max(0.0, ref_point[0] - x)
        height = max(0.0, prev_y - y)
        area += width * height
        prev_y = min(prev_y, y)
    max_area = ref_point[0] * ref_point[1]
    return round(min(1.0, area / max_area), 6)


def compute_rpi_table(
    metric_by_algo: Dict[str, List[float]],
) -> Dict[str, List[float]]:
    """
    论文 Eq. (24): RPI_i = (V_i - V_max) / V_max * 100。
    对每个算例取各算法最大值 V_max；若全为 0 则记 0.0。
    """
    algos = list(metric_by_algo.keys())
    if not algos:
        return {}
    n_inst = len(metric_by_algo[algos[0]])
    rpi: Dict[str, List[float]] = {a: [] for a in algos}
    for idx in range(n_inst):
        vals = [metric_by_algo[a][idx] for a in algos]
        v_max = max(vals)
        for a in algos:
            v = metric_by_algo[a][idx]
            if v_max <= 1e-12:
                rpi[a].append(0.0)
            else:
                rpi[a].append(round(((v - v_max) / v_max) * 100.0, 3))
    return rpi


def run_anova_and_paired_ttest(
    rpi_by_algo: Dict[str, List[float]],
    primary_algo: str = "ILMPEA",
) -> Dict[str, object]:
    """执行单因素 ANOVA 与 primary_algo 相对各对手的 95% 置信度配对 t 检验。"""
    algos = list(rpi_by_algo.keys())
    groups = [np.asarray(rpi_by_algo[a], dtype=float) for a in algos]
    try:
        f_stat, anova_p = stats.f_oneway(*groups)
        anova_p = float(anova_p) if not math.isnan(anova_p) else 1.0
        f_stat = float(f_stat) if not math.isnan(f_stat) else 0.0
    except Exception:
        f_stat, anova_p = 0.0, 1.0

    paired: Dict[str, float] = {}
    if primary_algo in rpi_by_algo:
        a_vals = np.asarray(rpi_by_algo[primary_algo], dtype=float)
        for other in algos:
            if other == primary_algo:
                continue
            b_vals = np.asarray(rpi_by_algo[other], dtype=float)
            if len(a_vals) < 2 or np.allclose(a_vals, b_vals):
                paired[f"{primary_algo} vs {other}"] = 1.0
            else:
                _, p_val = stats.ttest_rel(a_vals, b_vals)
                paired[f"{primary_algo} vs {other}"] = round(float(p_val), 6) if not math.isnan(p_val) else 1.0

    return {
        "anova_f": round(f_stat, 4),
        "anova_p": anova_p,
        "paired_ttest_p": paired,
    }
