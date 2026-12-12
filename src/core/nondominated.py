"""
多目标支配判断、快速非支配排序（Fast Nondominated Sorting）与拥挤距离计算。
"""
from __future__ import annotations

from typing import List, Sequence, Tuple, TypeVar

T = TypeVar("T")


def dominates(a: Tuple[float, float], b: Tuple[float, float], eps: float = 1e-9) -> bool:
    """双目标最小化支配关系：a 在两目标均不差于 b，且至少一目标严格更小。"""
    return (a[0] <= b[0] + eps and a[1] <= b[1] + eps) and (a[0] < b[0] - eps or a[1] < b[1] - eps)


def fast_nondominated_sort(objectives: Sequence[Tuple[float, float]]) -> List[List[int]]:
    """Deb et al. (2002) 快速非支配排序，返回各层 Pareto 前沿的下标列表。"""
    n = len(objectives)
    if n == 0:
        return []
    dom_sets: List[List[int]] = [[] for _ in range(n)]
    dom_count = [0] * n
    fronts: List[List[int]] = [[]]

    for p in range(n):
        obj_p = objectives[p]
        for q in range(p + 1, n):
            obj_q = objectives[q]
            if dominates(obj_p, obj_q):
                dom_sets[p].append(q)
                dom_count[q] += 1
            elif dominates(obj_q, obj_p):
                dom_sets[q].append(p)
                dom_count[p] += 1

    for i in range(n):
        if dom_count[i] == 0:
            fronts[0].append(i)

    cur = 0
    while cur < len(fronts) and fronts[cur]:
        nxt: List[int] = []
        for p in fronts[cur]:
            for q in dom_sets[p]:
                dom_count[q] -= 1
                if dom_count[q] == 0:
                    nxt.append(q)
        cur += 1
        if nxt:
            fronts.append(nxt)
    return fronts


def crowding_distance(objectives: Sequence[Tuple[float, float]], indices: Sequence[int]) -> List[float]:
    k = len(indices)
    if k == 0:
        return []
    if k <= 2:
        return [float("inf")] * k

    dists = [0.0] * k
    for m in range(2):
        order = sorted(range(k), key=lambda pos: objectives[indices[pos]][m])
        dists[order[0]] = float("inf")
        dists[order[-1]] = float("inf")
        f_min = objectives[indices[order[0]]][m]
        f_max = objectives[indices[order[-1]]][m]
        span = f_max - f_min
        if span <= 1e-12:
            continue
        for pos in range(1, k - 1):
            dists[order[pos]] += (
                objectives[indices[order[pos + 1]]][m] - objectives[indices[order[pos - 1]]][m]
            ) / span
    return dists


def extract_pareto_front(items: Sequence[T], get_obj) -> List[T]:
    """O(N log N) 双目标精确非支配前沿提取（按 Cmax 升序、去重，比 O(N^2) 排序快一个数量级）。"""
    if not items:
        return []
    eps = 1e-9
    paired = [(get_obj(x), idx) for idx, x in enumerate(items)]
    paired.sort(key=lambda t: (t[0][0], t[0][1]))

    res: List[T] = []
    best_f2 = float("inf")
    last_key = None
    for (f1, f2), idx in paired:
        if f2 < best_f2 - eps:
            key = (round(f1, 5), round(f2, 5))
            if key != last_key:
                res.append(items[idx])
                last_key = key
            best_f2 = f2
    return res


def nsga2_environmental_selection(items: Sequence[T], get_obj, target_size: int) -> List[T]:
    """经典非支配排序 + 拥挤距离环境选择，用于更新 Knowledge 种群与 NSGA-II。"""
    if len(items) <= target_size:
        return list(items)
    objs = [get_obj(x) for x in items]
    fronts = fast_nondominated_sort(objs)
    selected: List[T] = []
    for front in fronts:
        if len(selected) + len(front) <= target_size:
            selected.extend(items[i] for i in front)
        else:
            need = target_size - len(selected)
            cds = crowding_distance(objs, front)
            ranked = sorted(range(len(front)), key=lambda pos: cds[pos], reverse=True)
            selected.extend(items[front[pos]] for pos in ranked[:need])
            break
    return selected
