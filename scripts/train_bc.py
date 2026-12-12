"""
入口 2（独立离线训练入口，与求解运行入口严格解耦）：
为指定算例在独立微调训练算例上生成 1024 条专家样本，训练 5 层行为克隆 MLP，
并将模型权重 (.pt) 与训练报告保存至 data/outputs/bc_models/。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.imitation.behavior_cloning import save_policy_checkpoint, train_policy_network
from src.models.instance import ProblemInstance


def main() -> None:
    parser = argparse.ArgumentParser(description="独立离线训练行为克隆策略网络 (5层MLP)")
    parser.add_argument("--instances", nargs="+", default=["EM01", "EK01", "TX01_小批量快反"], help="算例名称列表（或 all）")
    parser.add_argument("--samples", type=int, default=1024, help="专家样本数（论文默认 1024）")
    parser.add_argument("--epochs", type=int, default=20, help="训练轮数（论文默认 20）")
    parser.add_argument("--seed", type=int, default=42, help="固定随机种子")
    args = parser.parse_args()

    inst_dir = ROOT / "data" / "instances"
    ckpt_dir = ROOT / "data" / "outputs" / "bc_models"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    if args.instances == ["all"]:
        paths = sorted(p for p in inst_dir.glob("*.json") if p.stem != "FIG1_EXAMPLE")
    else:
        paths = [inst_dir / f"{name}.json" for name in args.instances]

    reports = []
    for p in paths:
        if not p.exists():
            print(f"[SKIP] 未找到算例: {p}")
            continue
        inst = ProblemInstance.load_json(p)
        model, rep = train_policy_network(
            ref_instance=inst,
            num_samples=args.samples,
            epochs=args.epochs,
            seed=args.seed,
        )
        ckpt_path = ckpt_dir / f"{inst.name}_bc_mlp.pt"
        save_policy_checkpoint(model, rep, ckpt_path)
        reports.append(rep.__dict__)
        print(
            f"[BC OK] {inst.name:16s} | dim={rep.input_dim:3d} | samples={rep.num_samples} | "
            f"loss={rep.final_loss:.4f} | acc={rep.train_acc*100:5.1f}% | "
            f"gen={rep.data_gen_sec:.2f}s, train={rep.train_sec:.2f}s | actions={rep.action_counts}"
        )

    (ckpt_dir / "bc_training_summary.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
