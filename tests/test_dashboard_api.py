"""
双视图 MES 看板后端接口与同源数据完整性验证测试。
验证：
1. /api/health 返回健康状态且已关联算法输出；
2. /api/dashboard-data 返回结构完整的算例、Pareto 解、机台/AGV/订单统计与 300 DPI 图表列表；
3. 前端静态资源文件完整存在。
"""
from __future__ import annotations

import json

from dashboard.server import (
    STATIC_DIR,
    get_benchmark_summary,
    get_dashboard_data,
    health,
    index,
)


def test_dashboard_static_files_exist() -> None:
    assert (STATIC_DIR / "index.html").exists()
    assert (STATIC_DIR / "styles.css").exists()
    assert (STATIC_DIR / "app.js").exists()
    resp = index()
    assert resp.path.endswith("index.html")


def test_dashboard_api_serves_live_algorithm_outputs() -> None:
    h = health()
    assert h["status"] == "ok"
    assert h["has_dashboard_data"] is True
    assert h["has_benchmark_summary"] is True
    assert h["figure_count"] >= 10

    dash_resp = get_dashboard_data()
    payload = json.loads(dash_resp.body.decode("utf-8"))
    assert len(payload["instance_names"]) >= 1
    assert len(payload["figures"]) >= 10

    first_name = payload["instance_names"][0]
    inst_obj = payload["instances"][first_name]
    assert len(inst_obj["solutions"]) >= 1
    sol0 = inst_obj["solutions"][0]
    assert sol0["cmax"] > 0
    assert sol0["tec"] > 0
    assert len(sol0["machine_stats"]) > 0
    assert len(sol0["agv_stats"]) > 0
    assert len(sol0["order_stats"]) > 0
    assert len(sol0["op_events"]) > 0

    sum_resp = get_benchmark_summary()
    summary = json.loads(sum_resp.body.decode("utf-8"))
    assert "ILMPEA" in summary["mean_metrics"]
    assert "HV" in summary["statistical_tests"]
