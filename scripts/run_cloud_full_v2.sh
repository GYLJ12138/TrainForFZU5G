#!/usr/bin/env bash
set -euo pipefail

# 一键云端运行 23 算例 × 10 次 × 2*No 秒完整对比实验（ILMPEA V2-R1 vs 5 大对照算法）
# 用法：
#   首次全量（清旧缓存与断点）: bash scripts/run_cloud_full_v2.sh fresh
#   断线续跑（默认）          : bash scripts/run_cloud_full_v2.sh resume

MODE="${1:-resume}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export MKL_NUM_THREADS=1
export NUMEXPR_NUM_THREADS=1
export PYTHONPATH="."

PY_BIN="python3"
if [[ -x ".venv/bin/python" ]]; then
  PY_BIN=".venv/bin/python"
elif command -v python >/dev/null 2>&1; then
  PY_BIN="python"
fi

CORES="$(nproc 2>/dev/null || echo 4)"
WORKERS=$(( CORES > 2 ? CORES - 1 : 1 ))

echo "================================================================"
echo " ILMPEA V2-R1 全量基准实验（23 算例 × 10 次 × 2*No 秒 × 6 算法）"
echo " 模式: ${MODE} | CPU: ${CORES} 核 | 并行进程: ${WORKERS}"
echo " 粗估耗时: 16核≈3~4h | 32核≈1.5~2h | 64核≈50~70min"
echo " 建议配合 tmux 或 nohup 后台防断线："
echo "   nohup bash scripts/run_cloud_full_v2.sh ${MODE} > data/outputs/cloud_run.log 2>&1 &"
echo "================================================================"

if [[ "$MODE" == "fresh" ]]; then
  "$PY_BIN" scripts/run_benchmark.py \
    --preset full \
    --suite paper_full \
    --retrain-bc \
    --no-resume \
    --workers "$WORKERS"
else
  "$PY_BIN" scripts/run_benchmark.py \
    --preset full \
    --suite paper_full \
    --workers "$WORKERS"
fi

echo "=== 完成！核心产物已落盘 data/outputs/benchmark_summary.json、dashboard_data.json 与 figures/ ==="
