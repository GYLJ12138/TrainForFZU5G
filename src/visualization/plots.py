"""
汇报级高分辨率可视化模块（统一输出 300 DPI PNG + 矢量 SVG）：
1. 整体调度甘特图（设备分道 + 订单配色 + AGV 负载/空载单独着色 + 瓶颈设备/关键路径高亮 + 换型/空闲纹理区分）
2. 单设备细化甘特图（聚焦瓶颈机台，展示加工/换型/待料空转明细与占比）
3. 单订单全链路甘特图（追踪单笔纺织订单跨机台加工与 AGV 转运全流程）
4. Pareto 前沿对比图（对标论文 Fig. 18）
5. HV 5阶段收敛曲线图（对标论文 Fig. 19）
6. ANOVA 缺口箱线图（对标论文 Fig. 16 & 17，含 p-value 标注）
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np

# 配置中文字体（同时兼容 Windows 微软雅黑/黑体 与 Linux/Colab 思源黑体/文泉驿正黑）
plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei",
    "SimHei",
    "WenQuanYi Zen Hei",
    "Noto Sans CJK SC",
    "Droid Sans Fallback",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["axes.edgecolor"] = "#CBD5E1"
plt.rcParams["axes.linewidth"] = 0.9

# 色盲友好、印刷清晰的订单调色板
ORDER_PALETTE = [
    "#2563EB",  # 钴蓝
    "#059669",  # 翠绿
    "#D97706",  # 琥珀
    "#7C3AED",  # 紫罗兰
    "#0891B2",  # 青色
    "#DB2777",  # 玫红
    "#4F46E5",  # 靛蓝
    "#16A34A",  # 鲜绿
    "#EA580C",  # 橘橙
    "#0D9488",  # 蓝绿
    "#9333EA",  # 深紫
    "#CA8A04",  # 芥末黄
    "#0284C7",  # 天蓝
    "#E11D48",  # 绯红
    "#65A30D",  # 橄榄绿
    "#B45309",  # 焦糖
    "#6366F1",  # 亮靛
    "#14B8A6",  # 碧绿
    "#F97316",  # 亮橙
    "#A855F7",  # 淡紫
]

ALGO_STYLE = {
    "ILMPEA": ("#059669", "o", "-"),
    "MPEA-VNS": ("#7C3AED", "v", "-."),
    "MPEA-S": ("#2563EB", "s", "--"),
    "MPEA": ("#D97706", "^", "-."),
    "MOEA/D": ("#0891B2", "p", ":"),
    "NSGA-II": ("#64748B", "D", ":"),
    "MILP(精确)": ("#DC2626", "*", "-"),
}


def _save_dual(fig: plt.Figure, out_stem: Path) -> List[Path]:
    out_stem.parent.mkdir(parents=True, exist_ok=True)
    png_path = out_stem.with_suffix(".png")
    svg_path = out_stem.with_suffix(".svg")
    fig.savefig(str(png_path), dpi=300, bbox_inches="tight", facecolor="white")
    fig.savefig(str(svg_path), bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return [png_path, svg_path]


def plot_overall_gantt(schedule_dict: Dict[str, Any], out_stem: Path, title_prefix: str = "") -> List[Path]:
    """
    汇报级整体甘特图：
    - 上半区：全部设备轨道（瓶颈设备淡红底带 + ★ 标注；关键路径粗红边框；换型斜线琥珀块；空闲浅灰点纹块）
    - 下半区：AGV1 / AGV2 运输轨道（负载实色按订单配色，空载浅蓝虚线框）
    """
    m_stats = schedule_dict["machine_stats"]
    a_stats = schedule_dict["agv_stats"]
    op_events = schedule_dict["op_events"]
    co_events = schedule_dict["changeover_events"]
    agv_events = schedule_dict["agv_events"]
    cmax = float(schedule_dict["cmax"])

    n_m = len(m_stats)
    n_a = len(a_stats)
    total_lanes = n_m + n_a

    fig_h = max(6.2, total_lanes * 0.68 + 2.4)
    fig, ax = plt.subplots(figsize=(14.5, fig_h))

    # 轨道 y 坐标：底部放 AGV，顶部放 M1..Mm
    y_labels = []
    agv_y = {}
    for idx, a in enumerate(reversed(a_stats)):
        agv_y[a["agv_id"]] = idx
        y_labels.append(f"{a['name']}\n(负载{a['loaded_ratio_pct']}%)")

    machine_y = {}
    for idx, m in enumerate(reversed(m_stats)):
        y = n_a + 0.6 + idx
        machine_y[m["machine_id"]] = y
        tag = " ★瓶颈" if m["is_bottleneck"] else ""
        y_labels.append(f"{m['name']}{tag}\n(利用率{m['utilization_pct']}%)")

    # 画瓶颈设备浅粉背景突出 + 机器/AGV 分隔虚线
    for m in m_stats:
        y = machine_y[m["machine_id"]]
        if m["is_bottleneck"]:
            ax.axhspan(y - 0.42, y + 0.42, color="#FEF2F2", alpha=0.85, zorder=0)
        # 空闲时段用浅灰点纹区分
        for ib in m.get("idle_blocks", []):
            if ib["duration"] > 0.5:
                rect = mpatches.Rectangle(
                    (ib["start"], y - 0.24),
                    ib["duration"],
                    0.48,
                    facecolor="#F1F5F9",
                    edgecolor="#CBD5E1",
                    hatch="...",
                    linewidth=0.6,
                    alpha=0.85,
                    zorder=1,
                )
                ax.add_patch(rect)

    ax.axhline(n_a - 0.15, color="#94A3B8", linestyle="--", linewidth=1.2, zorder=2)

    # 画换款/换轴换型块（琥珀斜线纹理）
    for co in co_events:
        y = machine_y[co["machine_id"]]
        rect = mpatches.Rectangle(
            (co["start_time"], y - 0.30),
            co["duration"],
            0.60,
            facecolor="#FEF3C7",
            edgecolor="#D97706",
            hatch="///",
            linewidth=0.9,
            zorder=2,
        )
        ax.add_patch(rect)
        if co["duration"] >= cmax * 0.035:
            ax.text(
                co["start_time"] + co["duration"] / 2,
                y,
                "换型",
                ha="center",
                va="center",
                fontsize=7.2,
                color="#92400E",
                fontweight="bold",
                zorder=4,
            )

    # 画设备加工工序块（按订单配色，关键路径加粗红边框）
    used_jobs = sorted({e["job_id"] for e in op_events})
    for ev in op_events:
        y = machine_y[ev["machine_id"]]
        color = ORDER_PALETTE[(ev["job_id"] - 1) % len(ORDER_PALETTE)]
        is_crit = ev.get("is_critical", False)
        rect = mpatches.Rectangle(
            (ev["start_time"], y - 0.33),
            ev["processing_time"],
            0.66,
            facecolor=color,
            edgecolor="#DC2626" if is_crit else "#FFFFFF",
            linewidth=2.0 if is_crit else 0.9,
            alpha=0.92,
            zorder=3,
        )
        ax.add_patch(rect)
        if ev["processing_time"] >= cmax * 0.032:
            lbl = f"J{ev['job_id']}-{ev['op_index']}"
            if ev["processing_time"] >= cmax * 0.068:
                lbl += f"\n{ev['stage_name'][:2]}"
            ax.text(
                ev["start_time"] + ev["processing_time"] / 2,
                y,
                lbl,
                ha="center",
                va="center",
                fontsize=7.3,
                color="white",
                fontweight="bold",
                zorder=5,
            )

    # 画 AGV 运输段（空载浅蓝虚线，负载订单实色）
    for leg in agv_events:
        y = agv_y[leg["agv_id"]]
        if leg["leg_type"] == "empty":
            rect = mpatches.Rectangle(
                (leg["start_time"], y - 0.25),
                leg["duration"],
                0.50,
                facecolor="#E0F2FE",
                edgecolor="#0284C7",
                linestyle="--",
                linewidth=0.9,
                alpha=0.85,
                zorder=2,
            )
            ax.add_patch(rect)
            if leg["duration"] >= cmax * 0.032:
                ax.text(
                    leg["start_time"] + leg["duration"] / 2,
                    y,
                    "空载",
                    ha="center",
                    va="center",
                    fontsize=6.8,
                    color="#0369A1",
                    zorder=4,
                )
        else:
            color = ORDER_PALETTE[(leg["job_id"] - 1) % len(ORDER_PALETTE)]
            rect = mpatches.Rectangle(
                (leg["start_time"], y - 0.30),
                leg["duration"],
                0.60,
                facecolor=color,
                edgecolor="#0F172A",
                linewidth=0.8,
                alpha=0.88,
                zorder=3,
            )
            ax.add_patch(rect)
            if leg["duration"] >= cmax * 0.028:
                agv_lbl = f"运J{leg['job_id']}-{leg['op_index']}" if leg["duration"] >= cmax * 0.050 else f"J{leg['job_id']}"
                ax.text(
                    leg["start_time"] + leg["duration"] / 2,
                    y,
                    agv_lbl,
                    ha="center",
                    va="center",
                    fontsize=6.8,
                    color="white",
                    fontweight="bold",
                    zorder=5,
                )

    # Cmax 垂直基准线
    ax.axvline(cmax, color="#DC2626", linestyle="-.", linewidth=1.3, zorder=4)
    ax.text(cmax, n_a + 0.6 + n_m - 0.35, f" Cmax={cmax:.1f}", color="#DC2626", fontsize=9, fontweight="bold")

    y_ticks = [agv_y[a["agv_id"]] for a in reversed(a_stats)] + [
        machine_y[m["machine_id"]] for m in reversed(m_stats)
    ]
    ax.set_yticks(y_ticks)
    ax.set_yticklabels(y_labels, fontsize=8.5)
    ax.set_xlim(0, cmax * 1.07)
    ax.set_ylim(-0.65, n_a + 0.6 + n_m - 0.35)
    ax.set_xlabel("调度时间轴（时间单位）", fontsize=10, fontweight="bold")
    ax.grid(axis="x", linestyle=":", alpha=0.5, color="#CBD5E1")

    subtitle = (
        f"Cmax = {cmax:.1f}  |  TEC = {schedule_dict['tec']:.1f} "
        f"(PE={schedule_dict['pe']:.1f}, IE={schedule_dict['ie']:.1f}, TE={schedule_dict['te']:.1f})  |  "
        f"折合电费 ¥{schedule_dict['estimated_cost_rmb']:.2f}  |  平均利用率 {schedule_dict['avg_machine_utilization_pct']}%"
    )
    disp_name = str(schedule_dict["instance_name"]).replace("_", " · ")
    ax.set_title(
        f"{title_prefix}{disp_name} 纺织节能车间-AGV 综合调度甘特图\n{subtitle}",
        fontsize=11.5,
        fontweight="bold",
        linespacing=1.45,
        pad=14,
    )

    # 统一清晰图例
    legend_handles = [
        mpatches.Patch(facecolor="#FFFFFF", edgecolor="#DC2626", linewidth=2.0, label="关键路径工序（红框）"),
        mpatches.Patch(facecolor="#FEF3C7", edgecolor="#D97706", hatch="///", label="换款/换轴换型"),
        mpatches.Patch(facecolor="#F1F5F9", edgecolor="#CBD5E1", hatch="...", label="设备待料/空转"),
        mpatches.Patch(facecolor="#E0F2FE", edgecolor="#0284C7", linestyle="--", label="AGV 空载赶赴"),
    ]
    for jid in used_jobs:
        legend_handles.append(
            mpatches.Patch(
                facecolor=ORDER_PALETTE[(jid - 1) % len(ORDER_PALETTE)],
                label=f"订单 J{jid}",
            )
        )
    ax.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.11),
        ncol=min(7, len(legend_handles)),
        frameon=True,
        fontsize=8,
    )

    return _save_dual(fig, out_stem)


def plot_single_machine_gantt(
    schedule_dict: Dict[str, Any], out_stem: Path, machine_id: Optional[int] = None
) -> List[Path]:
    """按单设备拆分的细化甘特图（默认聚焦瓶颈设备，同时展示时间构成饼/柱分析）。"""
    m_stats = schedule_dict["machine_stats"]
    target_mid = machine_id or schedule_dict.get("bottleneck_machine_id") or m_stats[0]["machine_id"]
    m_info = next(m for m in m_stats if m["machine_id"] == target_mid)
    ops = sorted(
        [e for e in schedule_dict["op_events"] if e["machine_id"] == target_mid],
        key=lambda x: x["start_time"],
    )
    cos = [c for c in schedule_dict["changeover_events"] if c["machine_id"] == target_mid]
    cmax = float(schedule_dict["cmax"])

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(13.5, 4.2), gridspec_kw={"width_ratios": [3.2, 1.2]}
    )

    # 左图：单机精细时间轴
    span_x = max(cmax, float(m_info["shutdown_time"]), 1.0)
    for ib in m_info.get("idle_blocks", []):
        ax1.add_patch(
            mpatches.Rectangle(
                (ib["start"], 0.25),
                ib["duration"],
                0.50,
                facecolor="#F1F5F9",
                edgecolor="#CBD5E1",
                hatch="...",
            )
        )
    for co in cos:
        ax1.add_patch(
            mpatches.Rectangle(
                (co["start_time"], 0.22),
                co["duration"],
                0.56,
                facecolor="#FEF3C7",
                edgecolor="#D97706",
                hatch="///",
            )
        )
    for ev in ops:
        color = ORDER_PALETTE[(ev["job_id"] - 1) % len(ORDER_PALETTE)]
        ax1.add_patch(
            mpatches.Rectangle(
                (ev["start_time"], 0.18),
                ev["processing_time"],
                0.64,
                facecolor=color,
                edgecolor="#DC2626" if ev.get("is_critical") else "#FFFFFF",
                linewidth=2.0 if ev.get("is_critical") else 1.0,
            )
        )
        if ev["processing_time"] >= span_x * 0.085:
            lbl = f"J{ev['job_id']}-{ev['op_index']}\n[{ev['start_time']:.0f}-{ev['end_time']:.0f}]"
            fsize = 7.6
        elif ev["processing_time"] >= span_x * 0.042:
            lbl = f"J{ev['job_id']}-{ev['op_index']}"
            fsize = 7.3
        else:
            lbl = ""
            fsize = 7.0
        if lbl:
            ax1.text(
                ev["start_time"] + ev["processing_time"] / 2,
                0.50,
                lbl,
                ha="center",
                va="center",
                fontsize=fsize,
                color="white",
                fontweight="bold",
            )

    role_lbl = "瓶颈设备" if m_info.get("is_bottleneck") else "目标设备"
    ax1.set_xlim(0, span_x * 1.05)
    ax1.set_ylim(0, 1)
    ax1.set_yticks([0.5])
    ax1.set_yticklabels([f"{m_info['name']}\n({m_info['zone']})"], fontsize=9.5, fontweight="bold")
    ax1.set_xlabel("调度时间轴（时间单位）", fontsize=9.5)
    ax1.set_title(
        f"单设备细化甘特图（{role_lbl}：{m_info['name']}｜关机 {m_info['shutdown_time']}｜利用率 {m_info['utilization_pct']}%）",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )
    ax1.grid(axis="x", linestyle=":", alpha=0.6)
    sm_handles = [
        mpatches.Patch(facecolor="#FFFFFF", edgecolor="#DC2626", linewidth=2.0, label="关键路径工序（红框）"),
        mpatches.Patch(facecolor="#FEF3C7", edgecolor="#D97706", hatch="///", label="换款/换轴换型"),
        mpatches.Patch(facecolor="#F1F5F9", edgecolor="#CBD5E1", hatch="...", label="设备待料/空转"),
    ]
    ax1.legend(
        handles=sm_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.22),
        ncol=3,
        frameon=True,
        fontsize=8,
    )

    # 右图：工时结构柱状图（加工 vs 换型 vs 空转）
    cats = ["加工工时", "换型停台", "待料空转"]
    vals = [m_info["processing_time"], m_info["changeover_time"], m_info["idle_time"]]
    colors = ["#2563EB", "#D97706", "#94A3B8"]
    bars = ax2.bar(cats, vals, color=colors, width=0.52)
    y_max = max(vals + [1.0])
    for bar, v in zip(bars, vals):
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            v + y_max * 0.035,
            f"{v:.1f}",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
        )
    ax2.set_ylabel("时长（时间单位）", fontsize=8.8)
    ax2.set_title(
        f"单机工时拆解\n(加工电 {m_info['processing_energy']:.1f} / 空转电 {m_info['idle_energy']:.1f})",
        fontsize=9.5,
        fontweight="bold",
        pad=10,
    )
    ax2.set_ylim(0, y_max * 1.28)
    ax2.grid(axis="y", linestyle=":", alpha=0.5)

    return _save_dual(fig, out_stem)


def plot_single_order_gantt(
    schedule_dict: Dict[str, Any], out_stem: Path, job_id: int = 1
) -> List[Path]:
    """按单订单拆分的细化甘特图：清晰展示单笔纺织订单的跨机台加工与 AGV 转运全过程。"""
    o_info = next(o for o in schedule_dict["order_stats"] if o["job_id"] == job_id)
    ops = sorted(
        [e for e in schedule_dict["op_events"] if e["job_id"] == job_id],
        key=lambda x: x["op_index"],
    )
    legs = sorted(
        [g for g in schedule_dict["agv_events"] if g["job_id"] == job_id and g["leg_type"] == "loaded"],
        key=lambda x: x["start_time"],
    )

    fig, ax = plt.subplots(figsize=(12.2, max(4.3, len(ops) * 0.92 + 1.8)))
    color = ORDER_PALETTE[(job_id - 1) % len(ORDER_PALETTE)]
    max_x_ref = max(o_info["completion_time"], o_info["due_date"], 1.0)

    y_labels = []
    op_y: Dict[int, int] = {}
    for idx, ev in enumerate(reversed(ops)):
        y = idx
        op_y[int(ev["op_index"])] = y
        y_labels.append(f"工序{ev['op_index']}: {ev['stage_name']}\n(M{ev['machine_id']})")
        matching_legs = [g for g in legs if g["op_index"] == ev["op_index"]]
        for g in matching_legs:
            ax.add_patch(
                mpatches.Rectangle(
                    (g["start_time"], y - 0.22),
                    g["duration"],
                    0.44,
                    facecolor="#0EA5E9",
                    edgecolor="#0369A1",
                    alpha=0.88,
                    zorder=2,
                )
            )
            if g["duration"] >= max_x_ref * 0.045:
                agv_txt = f"AGV{g['agv_id']}"
            elif g["duration"] >= max_x_ref * 0.025:
                agv_txt = f"V{g['agv_id']}"
            else:
                agv_txt = ""
            if agv_txt:
                ax.text(
                    g["start_time"] + g["duration"] / 2,
                    y,
                    agv_txt,
                    ha="center",
                    va="center",
                    fontsize=7.2,
                    color="white",
                    fontweight="bold",
                    zorder=4,
                )
            if ev["start_time"] > g["end_time"] + 0.5:
                ax.add_patch(
                    mpatches.Rectangle(
                        (g["end_time"], y - 0.14),
                        ev["start_time"] - g["end_time"],
                        0.28,
                        facecolor="#F1F5F9",
                        edgecolor="#94A3B8",
                        hatch="...",
                        zorder=1,
                    )
                )

        # 画加工段（关键路径加粗红框）
        is_crit = bool(ev.get("is_critical"))
        ax.add_patch(
            mpatches.Rectangle(
                (ev["start_time"], y - 0.30),
                ev["processing_time"],
                0.60,
                facecolor=color,
                edgecolor="#DC2626" if is_crit else "#0F172A",
                linewidth=2.0 if is_crit else 1.0,
                zorder=3,
            )
        )
        if ev["processing_time"] >= max_x_ref * 0.105:
            proc_txt = f"M{ev['machine_id']} 加工 {ev['processing_time']:.0f}\n[{ev['start_time']:.0f}-{ev['end_time']:.0f}]"
            fsize = 7.8
        elif ev["processing_time"] >= max_x_ref * 0.052:
            proc_txt = f"M{ev['machine_id']} ({ev['processing_time']:.0f})"
            fsize = 7.4
        else:
            proc_txt = ""
            fsize = 7.0
        if proc_txt:
            ax.text(
                ev["start_time"] + ev["processing_time"] / 2,
                y,
                proc_txt,
                ha="center",
                va="center",
                fontsize=fsize,
                color="white",
                fontweight="bold",
                zorder=5,
            )

    # 工序先后衔接虚线箭头
    for i in range(1, len(ops)):
        prev_ev, cur_ev = ops[i - 1], ops[i]
        y_prev = op_y[int(prev_ev["op_index"])]
        y_cur = op_y[int(cur_ev["op_index"])]
        ax.annotate(
            "",
            xy=(cur_ev["start_time"], y_cur + 0.30),
            xytext=(prev_ev["end_time"], y_prev - 0.30),
            arrowprops=dict(arrowstyle="->", color="#64748B", linestyle="--", lw=1.0, alpha=0.75),
            zorder=1,
        )

    ax.axvline(o_info["due_date"], color="#D97706", linestyle="--", linewidth=1.3, label=f"交期基准 ({o_info['due_date']:.1f})")
    ax.axvline(o_info["completion_time"], color="#059669", linestyle="-.", linewidth=1.3, label=f"实际完工 ({o_info['completion_time']:.1f})")

    ax.set_yticks(range(len(ops)))
    ax.set_yticklabels(y_labels, fontsize=9)
    ax.set_xlim(0, max_x_ref * 1.10)
    ax.set_ylim(-0.6, len(ops) - 0.4)
    ax.set_xlabel("调度时间轴（时间单位）", fontsize=9.5)
    disp_ord = str(o_info["order_code"]).replace("_", " · ")
    ax.set_title(
        f"单订单全链路甘特图：{disp_ord}（{o_info['fabric_name']} / {o_info['style_code']}）\n"
        f"完工 {o_info['completion_time']:.1f} ｜ 加工 {o_info['processing_time']:.1f} ｜ 搬运与等待 {o_info['wait_and_transit_time']:.1f} ｜ 加工能耗 {o_info['processing_energy']:.1f}",
        fontsize=10.5,
        fontweight="bold",
        linespacing=1.45,
        pad=12,
    )
    ax.grid(axis="x", linestyle=":", alpha=0.6)
    handles, _ = ax.get_legend_handles_labels()
    handles.extend([
        mpatches.Patch(facecolor="#FFFFFF", edgecolor="#DC2626", linewidth=2.0, label="关键路径工序（红框）"),
        mpatches.Patch(facecolor="#0EA5E9", label="AGV 负载搬运"),
        mpatches.Patch(facecolor="#F1F5F9", edgecolor="#94A3B8", hatch="...", label="机台前排队待料"),
        mpatches.Patch(facecolor=color, label="机台加工段"),
    ])
    ax.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.17),
        ncol=3,
        frameon=True,
        fontsize=8.2,
    )
    return _save_dual(fig, out_stem)


def plot_pareto_comparison(
    instance_name: str,
    fronts_by_algo: Dict[str, List[Tuple[float, float]]],
    out_stem: Path,
) -> List[Path]:
    """对标论文 Fig. 18：不同算法 Pareto 前沿散点/阶梯对比图。"""
    fig, ax = plt.subplots(figsize=(8.2, 5.4))
    for algo, pts in fronts_by_algo.items():
        if not pts:
            continue
        ordered = sorted(pts, key=lambda x: x[0])
        xs = [p[0] for p in ordered]
        ys = [p[1] for p in ordered]
        color, marker, ls = ALGO_STYLE.get(algo, ("#334155", "o", "-"))
        ax.plot(
            xs,
            ys,
            color=color,
            marker=marker,
            linestyle=ls,
            linewidth=1.8 if algo == "ILMPEA" else 1.2,
            markersize=7.5 if algo in ("ILMPEA", "MILP(精确)") else 6.0,
            alpha=0.92,
            label=f"{algo} ({len(ordered)}点)",
        )

    ax.set_xlabel("最大完工时间 Makespan (Cmax，越小越好)", fontsize=10, fontweight="bold")
    ax.set_ylabel("车间总能耗 TEC（越小越好）", fontsize=10, fontweight="bold")
    ax.set_title(f"{instance_name} 多算法 Pareto 前沿对比（越靠左下角越优）", fontsize=11.5, fontweight="bold")
    ax.grid(True, linestyle=":", alpha=0.6)
    ax.legend(frameon=True, fontsize=9)
    return _save_dual(fig, out_stem)


def plot_hv_convergence(
    instance_name: str,
    hv_curves_by_algo: Dict[str, List[float]],
    out_stem: Path,
) -> List[Path]:
    """对标论文 Fig. 19：每隔 1/5 运行时间的 HV 收敛曲线图。"""
    fig, ax = plt.subplots(figsize=(8.0, 5.0))
    xs = [1, 2, 3, 4, 5]
    for algo, curve in hv_curves_by_algo.items():
        color, marker, ls = ALGO_STYLE.get(algo, ("#334155", "o", "-"))
        ax.plot(
            xs,
            curve,
            color=color,
            marker=marker,
            linestyle=ls,
            linewidth=2.2 if algo == "ILMPEA" else 1.5,
            markersize=7,
            label=algo,
        )
    ax.set_xticks(xs)
    ax.set_xticklabels(["20%时间", "40%时间", "60%时间", "80%时间", "100%时间"], fontsize=9)
    ax.set_ylabel("超体积指标 HV（越大越好）", fontsize=10, fontweight="bold")
    ax.set_title(f"{instance_name} 算法 HV 收敛曲线对比", fontsize=11.5, fontweight="bold")
    ax.set_ylim(0, 1.05)
    ax.grid(True, linestyle=":", alpha=0.6)
    ax.legend(frameon=True, fontsize=9)
    return _save_dual(fig, out_stem)


def plot_anova_boxplots(
    rpi_gd: Dict[str, List[float]],
    rpi_igd: Dict[str, List[float]],
    rpi_hv: Dict[str, List[float]],
    stats_summary: Dict[str, Dict[str, Any]],
    out_stem: Path,
) -> List[Path]:
    """对标论文 Fig. 16 & 17：GD / IGD / HV 三联 RPI 缺口箱线图（带 ANOVA p-value）。"""
    fig, axes = plt.subplots(1, 3, figsize=(15.0, 4.6))
    panels = [
        ("GD", rpi_gd, "RPI(GD)（越靠下越好）"),
        ("IGD", rpi_igd, "RPI(IGD)（越靠下越好）"),
        ("HV", rpi_hv, "RPI(HV)（越靠上越好）"),
    ]
    for ax, (m_key, rpi_dict, ylabel) in zip(axes, panels):
        algos = list(rpi_dict.keys())
        data = [rpi_dict[a] for a in algos]
        bp = ax.boxplot(
            data,
            tick_labels=algos,
            notch=False,
            patch_artist=True,
            medianprops={"color": "#DC2626", "linewidth": 2.0},
            boxprops={"linewidth": 1.2},
        )
        for patch, a in zip(bp["boxes"], algos):
            col = ALGO_STYLE.get(a, ("#64748B", "o", "-"))[0]
            patch.set_facecolor(col)
            patch.set_alpha(0.32)
            patch.set_edgecolor(col)
        p_val = stats_summary.get(m_key, {}).get("anova_p", 1.0)
        ax.set_title(f"ANOVA {m_key} (p = {p_val:.2e})", fontsize=10.5, fontweight="bold")
        ax.set_ylabel(ylabel, fontsize=9)
        if len(algos) >= 5:
            ax.tick_params(axis="x", labelsize=8.5, labelrotation=18)
        ax.grid(axis="y", linestyle=":", alpha=0.6)

    fig.suptitle("多算法 RPI 指标 ANOVA 方差分析箱线图", fontsize=12.5, fontweight="bold", y=1.02)
    return _save_dual(fig, out_stem)
