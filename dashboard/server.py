"""
纺织节能 FJSP-AGV 双视图 MES 看板后端服务（FastAPI）。
数据 100% 实时读取算法输出目录 data/outputs/dashboard_data.json 与 figures/，绝无硬编码假数据。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "dashboard" / "static"
OUTPUT_DIR = ROOT / "data" / "outputs"
FIGURES_DIR = OUTPUT_DIR / "figures"
DASHBOARD_JSON = OUTPUT_DIR / "dashboard_data.json"
SUMMARY_JSON = OUTPUT_DIR / "benchmark_summary.json"

app = FastAPI(
    title="纺织节能 FJSP-AGV 智能排产双视图 MES 看板",
    description="基于 ILMPEA (IEEE TEVC 2026) 的纺织车间现场大屏与管理分析双视图系统",
    version="1.0.0",
)

FIGURES_DIR.mkdir(parents=True, exist_ok=True)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/figures", StaticFiles(directory=str(FIGURES_DIR)), name="figures")


def _list_figures() -> List[Dict[str, str]]:
    if not FIGURES_DIR.exists():
        return []
    pngs = sorted(FIGURES_DIR.glob("*.png"))
    items: List[Dict[str, str]] = []
    for p in pngs:
        stem = p.stem
        svg_path = FIGURES_DIR / f"{stem}.svg"
        items.append(
            {
                "name": stem,
                "png_url": f"/figures/{p.name}",
                "svg_url": f"/figures/{svg_path.name}" if svg_path.exists() else "",
            }
        )
    return items


@app.get("/")
def index() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="前端页面未找到: dashboard/static/index.html")
    return FileResponse(str(index_file))


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "has_dashboard_data": DASHBOARD_JSON.exists(),
        "has_benchmark_summary": SUMMARY_JSON.exists(),
        "figure_count": len(_list_figures()),
    }


@app.get("/api/dashboard-data")
def get_dashboard_data() -> JSONResponse:
    if not DASHBOARD_JSON.exists():
        raise HTTPException(
            status_code=404,
            detail="尚未生成算法输出数据 data/outputs/dashboard_data.json，请先运行: python scripts/run_benchmark.py --preset quick",
        )
    data = json.loads(DASHBOARD_JSON.read_text(encoding="utf-8"))
    data["figures"] = _list_figures()
    data["data_source_file"] = str(DASHBOARD_JSON.relative_to(ROOT)).replace("\\", "/")
    return JSONResponse(content=data)


@app.get("/api/benchmark-summary")
def get_benchmark_summary() -> JSONResponse:
    if not SUMMARY_JSON.exists():
        raise HTTPException(
            status_code=404,
            detail="尚未生成基准测试报告 data/outputs/benchmark_summary.json",
        )
    data = json.loads(SUMMARY_JSON.read_text(encoding="utf-8"))
    return JSONResponse(content=data)
