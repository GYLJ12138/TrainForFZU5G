#!/usr/bin/env bash
# ==============================================================================
# Google Cloud (GCP Compute Engine) / Linux 云服务器一键全量复现脚本
# 推荐机型：e2-standard-32 或 n2-standard-32（32核纯 CPU Spot 抢占式，约 1.5~2 小时跑完！）
#
# 用法：
#   chmod +x cloud/run_cloud_full.sh
#   bash cloud/run_cloud_full.sh              # 默认跑 full + paper_full (6算法×23算例×10次×2*No秒)
#   SUITE=core bash cloud/run_cloud_full.sh   # 仅跑 4 核心算法 (约 1.1 小时)
# ==============================================================================
set -euo pipefail

PRESET="${PRESET:-full}"
SUITE="${SUITE:-paper_full}"
WORKERS="${WORKERS:-0}"   # 0 = 自动使用 CPU 总核数 - 1
SEED="${SEED:-42}"

echo "======================================================================"
echo "  纺织节能 FJSP-AGV (IEEE TEVC 2026) 云端多核全量复现启动"
echo "  PRESET=${PRESET} | SUITE=${SUITE} | WORKERS=${WORKERS} | SEED=${SEED}"
echo "======================================================================"

# 1. 安装中文字体（解决 Linux 云端 Matplotlib 中文变方框问题）与基础编译依赖
if command -v apt-get >/dev/null 2>&1; then
  echo "[1/5] 安装 Linux 中文字体 (fonts-wqy-zenhei) 与 venv 支持..."
  sudo apt-get update -qq
  sudo apt-get install -y -qq fonts-wqy-zenhei python3-venv python3-pip >/dev/null
  rm -rf ~/.cache/matplotlib
fi

# 2. 创建独立 Python 虚拟环境并安装 CPU 版依赖（跳过 3GB CUDA 依赖，1 分钟装完）
echo "[2/5] 配置虚拟环境与依赖..."
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
pip install --upgrade pip -q
pip install --index-url https://download.pytorch.org/whl/cpu torch -q
pip install numpy scipy matplotlib "pulp>=2.8.0,<3.0.0" highspy fastapi "uvicorn[standard]" pytest -q

# 3. 核对数据与跑一遍单元测试 + 小算例精确 MILP 验证
echo "[3/5] 核对算例数据并运行自动化测试与 EM01 MILP 精确前沿..."
export PYTHONPATH="."
python scripts/prepare_data.py
python -m pytest -v tests/test_fig1_decoder.py tests/test_operators.py tests/test_milp_fig1.py tests/test_parallel_suite.py
python scripts/run_milp.py --instances FIG1_EXAMPLE EM01 --time-limit 45 --max-points 12

# 4. 启动多核全量论文标准实验（支持断点续跑！）
echo "[4/5] 开始云端多核全量运行（支持断点续跑，实时写入 cloud_benchmark.log）..."
python -u scripts/run_benchmark.py \
  --preset "${PRESET}" \
  --suite "${SUITE}" \
  --workers "${WORKERS}" \
  --seed "${SEED}" \
  2>&1 | tee cloud_benchmark.log

# 5. 打包全部结果（300 DPI 图表 + 统计汇总 + 同源看板 JSON）方便一键拉回本地
echo "[5/5] 打包实验成果 -> results_${PRESET}_${SUITE}.tar.gz"
tar -czf "results_${PRESET}_${SUITE}.tar.gz" \
  data/outputs/benchmark_summary.json \
  data/outputs/dashboard_data.json \
  data/outputs/figures \
  data/outputs/milp \
  cloud_benchmark.log

echo "======================================================================"
echo "  全量复现完成！成果包：$(pwd)/results_${PRESET}_${SUITE}.tar.gz"
echo "  拉回本地解压覆盖 data/outputs/ 即可直接刷新本地 http://127.0.0.1:8050 看板！"
echo "  提示：下载完成果包后别忘了去 GCP 控制台删除/停止云虚拟机以免持续计费。"
echo "======================================================================"
