"""
一键打包 Windows 原生独立桌面软件（dist/纺织智能排产MES/纺织智能排产MES.exe）。
- 自动生成工业蓝（SAP Fiori #0070F2）多分辨率 .ico 专属软件图标；
- 打包内嵌 FastAPI + SQLite + Vue3 静态前端 + ILMPEA 预训策略权重 + Edge WebView2 容器；
- 无黑框、无 Python 图标、免安装、双击即开。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
ICON_PATH = ASSETS_DIR / "textile_mes.ico"
APP_NAME = "纺织智能排产MES"


def generate_app_icon(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # SAP Fiori Horizon 工业蓝圆角底座 + 3 条白色甘特图排程横条
    pad = 12
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=42,
        fill=(0, 112, 242, 255),
    )
    # 细微边框
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=42,
        outline=(0, 84, 184, 255),
        width=4,
    )
    # 3 道甘特条
    bar_h = 28
    draw.rounded_rectangle([54, 66, 162, 66 + bar_h], radius=8, fill=(255, 255, 255, 255))
    draw.rounded_rectangle([54, 114, 204, 114 + bar_h], radius=8, fill=(255, 255, 255, 255))
    draw.rounded_rectangle([54, 162, 134, 162 + bar_h], radius=8, fill=(255, 255, 255, 255))
    # 右下角小高亮块（代表 AGV / 关键节点）
    draw.rounded_rectangle([148, 162, 204, 162 + bar_h], radius=8, fill=(147, 197, 253, 255))

    img.save(
        str(out_path),
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"[ICON] Generated {out_path}")


def main() -> None:
    generate_app_icon(ICON_PATH)

    add_data = [
        (ROOT / "dashboard" / "static", "dashboard/static"),
        (ROOT / "configs", "configs"),
        (ROOT / "data" / "raw_benchmarks", "data/raw_benchmarks"),
    ]
    bc_dir = ROOT / "data" / "outputs" / "bc_models"
    if bc_dir.exists():
        add_data.append((bc_dir, "data/outputs/bc_models"))
    for jf in ("dashboard_data.json", "benchmark_summary.json"):
        p = ROOT / "data" / "outputs" / jf
        if p.exists():
            add_data.append((p, "data/outputs"))

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        f"--name={APP_NAME}",
        f"--icon={ICON_PATH}",
        "--collect-all=webview",
        "--collect-submodules=numpy.random",
        "--collect-binaries=numpy.random",
        "--hidden-import=numpy.random._generator",
        "--hidden-import=numpy.random._pcg64",
        "--hidden-import=numpy.random.bit_generator",
        "--hidden-import=numpy.random._common",
        "--hidden-import=numpy.random._bounded_integers",
        "--hidden-import=matplotlib.backends.backend_agg",
        "--hidden-import=matplotlib.backends.backend_svg",
        "--hidden-import=matplotlib.backends.backend_pdf",
        "--hidden-import=uvicorn.logging",
        "--hidden-import=uvicorn.loops",
        "--hidden-import=uvicorn.loops.auto",
        "--hidden-import=uvicorn.protocols",
        "--hidden-import=uvicorn.protocols.http",
        "--hidden-import=uvicorn.protocols.http.auto",
        "--hidden-import=uvicorn.protocols.websockets",
        "--hidden-import=uvicorn.protocols.websockets.auto",
        "--hidden-import=uvicorn.lifespan",
        "--hidden-import=uvicorn.lifespan.on",
        "--hidden-import=clr_loader",
        "--hidden-import=pythonnet",
        "--exclude-module=pytest",
        "--exclude-module=pulp",
        "--exclude-module=tkinter",
        "--exclude-module=IPython",
        "--exclude-module=jupyter",
    ]
    for src, dst in add_data:
        cmd.append(f"--add-data={src};{dst}")

    cmd.append(str(ROOT / "scripts" / "run_desktop_mes.py"))

    print("[BUILD] Running PyInstaller...")
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    exe_path = ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"打包未产出预期可执行文件: {exe_path}")
    print(f"[BUILD OK] {exe_path}")


if __name__ == "__main__":
    main()
