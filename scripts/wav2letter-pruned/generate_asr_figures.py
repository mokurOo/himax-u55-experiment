"""Generate muted, Chinese-localized Wav2Letter ASR benchmark figures for Himax WE2."""

import json
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib import font_manager
import numpy as np


ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "reports" / "we2_asr_figures"
STATS_PATH = ROOT / "artifacts/wav2letter-pruned/measurements/20261204-com9/asr_realboard_stats.json"

PALETTE = {
    "navy": "#2F4858",
    "slate_blue": "#3E5C76",
    "steel": "#5C7FA3",
    "mist_blue": "#8DA9C4",
    "sage_dark": "#4D7C73",
    "sage_mid": "#6E988E",
    "sage_light": "#A3BFB7",
    "ochre": "#B9935A",
    "sand": "#D6BC8B",
    "terracotta": "#A65B53",
    "rose_dust": "#C4847C",
    "plum": "#7B6D8D",
    "gray_dark": "#64748B",
    "gray_mid": "#8D99A6",
    "gray_light": "#CBD5E1",
    "gray_pale": "#E9EEF3",
    "ink": "#1E293B",
    "subink": "#475569",
}


def configure_fonts():
    for path in (
        "/mnt/c/Windows/Fonts/msyh.ttc",
        "/mnt/c/Windows/Fonts/msyhbd.ttc",
        "/mnt/c/Windows/Fonts/Deng.ttf",
        "/mnt/c/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        p = Path(path)
        if p.exists():
            font_manager.fontManager.addfont(str(p))

    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "DengXian", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.facecolor"] = "#FFFFFF"
    plt.rcParams["axes.facecolor"] = "#FBFBFC"
    plt.rcParams["axes.edgecolor"] = "#CBD5E1"
    plt.rcParams["axes.linewidth"] = 0.85
    plt.rcParams["grid.color"] = "#E2E8F0"
    plt.rcParams["grid.linestyle"] = "--"
    plt.rcParams["grid.linewidth"] = 0.65


def style_ax(ax, grid_axis="x"):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    if grid_axis:
        ax.grid(True, axis=grid_axis, alpha=0.75, zorder=0)
        ax.set_axisbelow(True)


def fig1_sram_and_flash(stats):
    """Figure 1: Real-board SRAM0+1 breakdown & 16 MiB QSPI Flash layout."""
    tiny_arena_kib = stats["tiny_live"]["arena_used_bytes"] / 1024.0
    full_arena_kib = stats["full_live"]["arena_used_bytes"] / 1024.0
    tiny_res_kib = 512.0
    full_res_kib = 800.0
    frontend_kib = 62432 / 1024.0  # .asr_workspace minus arena (fixed/live)
    pcm_kib = 100160 / 1024.0
    dma_kib = (128000 + 95424) / 1024.0

    configs = [
        "Tiny 版\nfixed 固件",
        "Tiny 版\nlive 实时麦",
        "完整剪枝版\nfixed 固件",
        "完整剪枝版\nlive 实时麦",
    ]
    boot = np.array([124.0, 124.0, 124.0, 124.0])
    arena_used = np.array([tiny_arena_kib, tiny_arena_kib, full_arena_kib, full_arena_kib])
    arena_pad = np.array([
        tiny_res_kib - tiny_arena_kib,
        tiny_res_kib - tiny_arena_kib,
        full_res_kib - full_arena_kib,
        full_res_kib - full_arena_kib,
    ])
    audio_buf = np.array([pcm_kib, dma_kib, pcm_kib, dma_kib])
    work_buf = np.array([frontend_kib, frontend_kib, frontend_kib, frontend_kib])
    app_alloc = arena_used + arena_pad + audio_buf + work_buf
    free_sram = 2048.0 - (boot + app_alloc)

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(15.5, 6.2), dpi=200, gridspec_kw={"width_ratios": [1.18, 1.0]}
    )

    parts = [
        ("Bootloader 固定保留", boot, PALETTE["gray_dark"], "white"),
        ("TFLM Arena 实测占用", arena_used, PALETTE["ochre"], "white"),
        ("Arena 预留余量", arena_pad, PALETTE["sand"], PALETTE["ink"]),
        ("音频 PCM / PDM DMA 缓冲", audio_buf, PALETTE["steel"], "white"),
        ("MFCC 前端工作区", work_buf, PALETTE["sage_dark"], "white"),
        ("剩余空闲 SRAM", free_sram, PALETTE["gray_pale"], PALETTE["ink"]),
    ]

    x = np.arange(len(configs))
    bottom = np.zeros(len(configs))
    for name, vals, col, txt_col in parts:
        ax1.bar(x, vals, bottom=bottom, width=0.52, color=col, edgecolor="white", linewidth=0.8, label=name, zorder=3)
        for i, v in enumerate(vals):
            if v >= 135:
                ax1.text(
                    x[i],
                    bottom[i] + v / 2,
                    f"{v:.1f} KiB" if name == "TFLM Arena 实测占用" else f"{v:.0f} KiB",
                    ha="center",
                    va="center",
                    fontsize=8.6,
                    fontweight="bold",
                    color=txt_col,
                    zorder=4,
                )
        bottom += vals

    ax1.axhline(1924, color=PALETTE["terracotta"], linestyle="--", lw=1.2, zorder=4)
    ax1.text(3.42, 1938, "应用可用上限 1,924 KiB", ha="right", va="bottom", fontsize=8.8, fontweight="bold", color=PALETTE["terracotta"])
    for i in range(len(configs)):
        actual_used = arena_used[i] + audio_buf[i] + work_buf[i]
        ax1.text(
            x[i],
            2080,
            f"实占 {actual_used:.0f} KiB\n(分配 {app_alloc[i]:.0f} / 余 {free_sram[i]:.0f})",
            ha="center",
            va="bottom",
            fontsize=8.3,
            fontweight="bold",
            color=PALETTE["ink"],
        )

    ax1.set_xticks(x)
    ax1.set_xticklabels(configs, fontsize=9.4, fontweight="bold", color=PALETTE["ink"])
    ax1.set_ylim(0, 2350)
    ax1.set_ylabel("主系统 SRAM0 + SRAM1（KiB，总计 2,048 KiB）", fontsize=10.2, color=PALETTE["subink"])
    ax1.set_title("A. 主系统 SRAM 分段实测占用（按运行模式对比）", fontsize=11.6, fontweight="bold", pad=10, color=PALETTE["ink"])
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=3, frameon=False, fontsize=8.8)
    style_ax(ax1, "y")

    # Right panel: 16 MiB Flash partition map
    flash_labels = [
        "Tiny 版\n(0x3BB000 起)",
        "完整剪枝版\n(0x200000 起)",
    ]
    fw_kib = np.array([468.0, 468.0])
    gap_kib = np.array([3820.0 - 468.0, 2048.0 - 468.0])
    model_kib = np.array([2393120 / 1024.0, 13798960 / 1024.0])
    tail_kib = 16384.0 - (fw_kib + gap_kib + model_kib)

    y = np.arange(len(flash_labels))
    h = 0.45
    fsegs = [
        ("Bootloader + live 固件（0x000000 起）", fw_kib, PALETTE["slate_blue"], "white"),
        ("固件区至模型槽前保留空隙", gap_kib, PALETTE["gray_light"], PALETTE["ink"]),
        ("Vela 编译模型槽（QSPI XIP）", model_kib, PALETTE["sage_dark"], "white"),
        ("尾部剩余空闲 Flash", tail_kib, "#F1F5F9", PALETTE["subink"]),
    ]
    left = np.zeros(len(flash_labels))
    for name, vals, col, txt_col in fsegs:
        ax2.barh(
            y,
            vals,
            left=left,
            height=h,
            color=col,
            edgecolor=PALETTE["gray_mid"] if col == "#F1F5F9" else "white",
            linewidth=0.8,
            label=name,
            zorder=3,
        )
        for i, v in enumerate(vals):
            if v >= 1500:
                txt = f"{v/1024:.2f} MiB"
                ax2.text(left[i] + v / 2, y[i], txt, ha="center", va="center", fontsize=9.2, fontweight="bold", color=txt_col, zorder=4)
        left += vals

    ax2.annotate(
        "0x200000（2 MiB）边界\n完整版占 13.16 MiB，尾部余 860 KiB",
        xy=(2048, 1.0),
        xytext=(3100, 1.48),
        fontsize=8.8,
        fontweight="bold",
        color=PALETTE["terracotta"],
        arrowprops=dict(arrowstyle="->", color=PALETTE["terracotta"], lw=1.1),
        zorder=5,
    )
    ax2.annotate(
        "0x3BB000（3.73 MiB）\nTiny 版占 2.28 MiB，尾部余 9.99 MiB",
        xy=(3820, 0.0),
        xytext=(4300, -0.45),
        fontsize=8.8,
        fontweight="bold",
        color=PALETTE["navy"],
        arrowprops=dict(arrowstyle="->", color=PALETTE["navy"], lw=1.1),
        zorder=5,
    )
    ax2.set_yticks(y)
    ax2.set_yticklabels(flash_labels, fontsize=9.6, fontweight="bold", color=PALETTE["ink"])
    ax2.set_xlim(0, 16500)
    ax2.set_ylim(-0.7, 1.8)
    ax2.set_xticks([0, 2048, 4096, 8192, 12288, 16384])
    ax2.set_xticklabels(["0", "2 MiB", "4 MiB", "8 MiB", "12 MiB", "16 MiB"], fontsize=9.2, color=PALETTE["ink"])
    ax2.set_xlabel("片外 16 MiB W25Q128JW QSPI Flash 空间分布", fontsize=10.2, color=PALETTE["subink"])
    ax2.set_title("B. 16 MiB Flash 分区布局与双模型偏移迁移", fontsize=11.6, fontweight="bold", pad=10, color=PALETTE["ink"])
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2, frameon=False, fontsize=8.8)
    style_ax(ax2, "x")

    fig.suptitle("图 1（ASR）：WE2 实机 SRAM 分段占用与片外 Flash 分区布局", fontsize=13.5, fontweight="bold", y=1.01, color=PALETTE["ink"])
    plt.tight_layout()
    fig.savefig(OUT_DIR / "asr_fig1_sram_flash.png", bbox_inches="tight")
    plt.close(fig)


def fig2_stage_latency(stats):
    """Figure 2: Single-window staged timing breakdown + NPU real-board vs FVP."""
    rows = [
        ("Tiny 版 fixed\n(2 窗均值，n=111)", stats["tiny_fixed"]),
        ("Tiny 版 live\n(完整 296 帧，n=19)", stats["tiny_live"]),
        ("完整剪枝版 live\n(完整 296 帧，n=40)", stats["full_live"]),
    ]
    labels = [r[0] for r in rows]
    pre = np.array([r[1]["timings_us"]["pre_us"] / 1000.0 for r in rows])
    cpu_pre = np.array([r[1]["timings_us"]["cpu_pre_us"] / 1000.0 for r in rows])
    npu = np.array([r[1]["timings_us"]["npu_us"] / 1000.0 for r in rows])
    cpu_post = np.array([r[1]["timings_us"]["cpu_post_us"] / 1000.0 for r in rows])
    post = np.array([r[1]["timings_us"]["post_us"] / 1000.0 for r in rows])
    total = pre + cpu_pre + npu + cpu_post + post

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.0, 5.8), dpi=200)
    x = np.arange(len(labels))
    w = 0.48

    ax1.bar(x, pre, width=w, color=PALETTE["steel"], label="CPU 音频预处理（MFCC + Delta + 量化）", zorder=3)
    ax1.bar(x, npu, width=w, bottom=pre, color=PALETTE["sage_dark"], label="Ethos-U55 NPU 纯执行耗时", zorder=3)
    ax1.bar(x, cpu_pre + cpu_post + post, width=w, bottom=pre + npu, color=PALETTE["ochre"], label="CPU Invoke 调度 + CTC 解码后处理", zorder=3)

    for i in range(len(x)):
        if pre[i] >= 25:
            ax1.text(x[i], pre[i] / 2, f"{pre[i]:.1f} ms\n({pre[i]/total[i]*100:.1f}%)",
                     ha="center", va="center", fontsize=8.6, fontweight="bold", color="white", zorder=4)
        ax1.text(x[i], pre[i] + npu[i] / 2, f"{npu[i]:.1f} ms\n({npu[i]/total[i]*100:.1f}%)",
                 ha="center", va="center", fontsize=8.8, fontweight="bold", color="white", zorder=4)
        ax1.text(x[i], total[i] + 7, f"总计 {total[i]:.2f} ms\n(Invoke {cpu_pre[i]+npu[i]+cpu_post[i]:.2f} ms)",
                 ha="center", va="bottom", fontsize=9.0, fontweight="bold", color=PALETTE["ink"])

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=9.5, fontweight="bold", color=PALETTE["ink"])
    ax1.set_ylim(0, 395)
    ax1.set_ylabel("单窗计算耗时（ms，@ 400 MHz）", fontsize=10.3, color=PALETTE["subink"])
    ax1.set_title("A. 实机单窗分阶段耗时拆分（CPU 前端 / NPU / 后处理）", fontsize=11.4, fontweight="bold", pad=10, color=PALETTE["ink"])
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=1, frameon=False, fontsize=9.0)
    style_ax(ax1, "y")

    # Right panel: Tiny vs Full NPU实板 vs FVP vs 理论算力下限
    cmp_labels = ["Tiny 版\n(0.578 GMACs)", "完整剪枝版\n(3.491 GMACs)"]
    mac_floor = np.array([578273000 / 25.6e9 * 1000.0, 3491106584 / 25.6e9 * 1000.0])
    fvp_ms = np.array([stats["tiny_live"]["fvp_npu_ms_at_400mhz"], stats["full_live"]["fvp_npu_ms_at_400mhz"]])
    vela_ms = np.array([26.32, 142.43])
    board_ms = np.array([stats["tiny_live"]["timings_us"]["npu_us"] / 1000.0, stats["full_live"]["timings_us"]["npu_us"] / 1000.0])

    x2 = np.arange(len(cmp_labels))
    bw = 0.18
    ax2.bar(x2 - 1.5 * bw, mac_floor, width=bw, color=PALETTE["gray_light"], edgecolor=PALETTE["gray_mid"], label="64-MAC 理论算力下限", zorder=3)
    ax2.bar(x2 - 0.5 * bw, fvp_ms, width=bw, color=PALETTE["mist_blue"], label="Corstone-300 FVP 仿真（400 MHz）", zorder=3)
    ax2.bar(x2 + 0.5 * bw, vela_ms, width=bw, color=PALETTE["ochre"], label="Vela 5.2.0 编译器估算", zorder=3)
    ax2.bar(x2 + 1.5 * bw, board_ms, width=bw, color=PALETTE["terracotta"], label="WE2 实板 QSPI XIP 实测", zorder=3)

    for j in range(len(cmp_labels)):
        for offset, val in zip((-1.5 * bw, -0.5 * bw, 0.5 * bw, 1.5 * bw), (mac_floor[j], fvp_ms[j], vela_ms[j], board_ms[j])):
            ax2.text(x2[j] + offset, val + 5, f"{val:.1f}", ha="center", va="bottom", fontsize=8.4, fontweight="bold", color=PALETTE["ink"])
        ratio = board_ms[j] / fvp_ms[j]
        ax2.text(x2[j] + 1.5 * bw, board_ms[j] + 24, f"{ratio:.2f}× FVP", ha="center", va="bottom", fontsize=8.8, fontweight="bold", color=PALETTE["terracotta"])

    ax2.set_xticks(x2)
    ax2.set_xticklabels(cmp_labels, fontsize=9.8, fontweight="bold", color=PALETTE["ink"])
    ax2.set_ylim(0, 355)
    ax2.set_ylabel("纯 NPU 耗时（ms）", fontsize=10.3, color=PALETTE["subink"])
    ax2.set_title("B. 纯 NPU 实测与 FVP / Vela / 理论算力下限对比", fontsize=11.4, fontweight="bold", pad=10, color=PALETTE["ink"])
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2, frameon=False, fontsize=8.8)
    style_ax(ax2, "y")

    fig.suptitle("图 2（ASR）：WE2 实机分阶段耗时拆分及 NPU 仿真对照", fontsize=13.5, fontweight="bold", y=1.01, color=PALETTE["ink"])
    plt.tight_layout()
    fig.savefig(OUT_DIR / "asr_fig2_stage_latency.png", bbox_inches="tight")
    plt.close(fig)


def fig3_e2e_timeline(stats):
    """Figure 3: End-to-end 1,000 ms sliding-window live budget & RTF."""
    fig, ax = plt.subplots(figsize=(14.0, 5.2), dpi=200)

    models = [
        "Tiny 版 live（2.28 MiB）\n总耗时 93.52 ms · RTF = 0.094",
        "完整剪枝版 live（13.16 MiB）\n总耗时 335.04 ms · RTF = 0.335",
    ]
    rows = [stats["tiny_live"], stats["full_live"]]
    pre = np.array([r["timings_us"]["pre_us"] / 1000.0 for r in rows])
    cpu_sched = np.array([(r["timings_us"]["cpu_pre_us"] + r["timings_us"]["cpu_post_us"]) / 1000.0 for r in rows])
    npu = np.array([r["timings_us"]["npu_us"] / 1000.0 for r in rows])
    post = np.array([r["timings_us"]["post_us"] / 1000.0 for r in rows])
    compute = pre + cpu_sched + npu + post
    idle = 1000.0 - compute

    y = np.arange(len(models))
    h = 0.44
    segs = [
        ("CPU MFCC + Delta + INT8 预处理（pre_us）", pre, PALETTE["steel"], "white"),
        ("Ethos-U55 NPU 推理 + 调度（invoke_us）", npu + cpu_sched, PALETTE["sage_dark"], "white"),
        ("CTC 贪心解码与拼接（post_us）", post, PALETTE["ochre"], "white"),
        ("WFI 低功耗空闲等待（后台 DMA2 持续采满下一 1.0 s hop）", idle, PALETTE["gray_pale"], PALETTE["subink"]),
    ]

    left = np.zeros(len(models))
    for name, vals, col, txt_col in segs:
        ax.barh(y, vals, left=left, height=h, color=col, edgecolor="white", linewidth=0.9, label=name, zorder=3)
        for i, v in enumerate(vals):
            if v >= 40:
                ax.text(
                    left[i] + v / 2,
                    y[i],
                    f"{v:.1f} ms" if "WFI" not in name else f"空闲等待 {v:.1f} ms\n(余量 {v/10:.1f}% · dropped=0)",
                    ha="center",
                    va="center",
                    fontsize=9.0,
                    fontweight="bold",
                    color=txt_col,
                    zorder=4,
                )
        left += vals

    ax.axvline(1000.0, color=PALETTE["terracotta"], linestyle="--", lw=1.4, zorder=4)
    ax.text(1000.0, 1.42, "1,000 ms 实时滑窗步进节拍上限（16,000 样本 / hop）\n完整音频感受野 2,982 ms（重叠 1,982 ms，980 ms 右侧上下文）",
            ha="right", va="bottom", fontsize=9.2, fontweight="bold", color=PALETTE["terracotta"])

    for i in range(len(models)):
        ax.annotate(
            f"单窗计算合计 {compute[i]:.2f} ms\n(post = {post[i]:.2f} ms)",
            xy=(compute[i], y[i]),
            xytext=(compute[i] + 55, y[i] + (0.32 if i == 0 else -0.34)),
            fontsize=9.0,
            fontweight="bold",
            color=PALETTE["ink"],
            arrowprops=dict(arrowstyle="->", color=PALETTE["ink"], lw=1.0),
            zorder=5,
        )

    ax.set_yticks(y)
    ax.set_yticklabels(models, fontsize=10.0, fontweight="bold", color=PALETTE["ink"])
    ax.set_xlim(0, 1080)
    ax.set_ylim(-0.6, 1.72)
    ax.set_xlabel("端到端单步长实时周期（ms，16 kHz PDM DMA 异步连续拾音）", fontsize=10.3, color=PALETTE["subink"])
    ax.set_title("图 3（ASR）：实时滑窗 ASR 端到端 1,000 ms 节拍内计算与等待分布", fontsize=13.2, fontweight="bold", pad=14, color=PALETTE["ink"])
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2, frameon=False, fontsize=9.2)
    style_ax(ax, "x")
    plt.tight_layout()
    fig.savefig(OUT_DIR / "asr_fig3_e2e_timeline.png", bbox_inches="tight")
    plt.close(fig)


def fig4_pmu_bottleneck(stats):
    """Figure 4: Hardware PMU breakdown & AXI1 off-chip Flash bottleneck."""
    rows = [
        ("Tiny 版 fixed\n(2.28 MiB @ 0x3BB000)", stats["tiny_fixed"]),
        ("Tiny 版 live\n(2.28 MiB @ 0x3BB000)", stats["tiny_live"]),
        ("完整剪枝版 live\n(13.16 MiB @ 0x200000)", stats["full_live"]),
    ]
    labels = [r[0] for r in rows]
    axi1_stall = np.array([r[1]["pmu"]["axi1_rd_stall_pct"] for r in rows])
    axi0_stall = np.array([r[1]["pmu"]["axi0_rd_stall_pct"] for r in rows])
    mac_act = np.array([r[1]["pmu"]["mac_active_pct"] for r in rows])
    gmacs = np.array([r[1]["effective_gmac_per_s"] for r in rows])
    axi1_bw = np.array([r[1]["pmu"]["axi1_mb_per_s"] for r in rows])
    axi1_mb = np.array([r[1]["pmu"]["axi1_bytes"] / 1e6 for r in rows])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.0, 5.8), dpi=200)
    x = np.arange(len(labels))
    w = 0.24

    b1 = ax1.bar(x - w, mac_act, width=w, color=PALETTE["sage_dark"], label="64-MAC 活跃计算率 (%)", zorder=3)
    b2 = ax1.bar(x, axi0_stall, width=w, color=PALETTE["ochre"], label="片上 SRAM (AXI0) 读阻塞 (%)", zorder=3)
    b3 = ax1.bar(x + w, axi1_stall, width=w, color=PALETTE["terracotta"], label="片外 Flash (AXI1) 读阻塞 (%)", zorder=3)

    for bars in (b1, b2, b3):
        for bar in bars:
            v = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, v + 1.5, f"{v:.1f}%",
                     ha="center", va="bottom", fontsize=8.4, fontweight="bold", color=PALETTE["ink"])

    for i in range(len(labels)):
        ax1.text(x[i], 108, f"有效算力 {gmacs[i]:.2f} GMAC/s\nFlash 读取 {axi1_mb[i]:.2f} MB/次",
                 ha="center", va="bottom", fontsize=8.5, fontweight="bold", color=PALETTE["navy"])

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=9.2, fontweight="bold", color=PALETTE["ink"])
    ax1.set_ylim(0, 123)
    ax1.set_ylabel("占总 NPU 周期百分比（%）", fontsize=10.2, color=PALETTE["subink"])
    ax1.set_title("A. 硬件 PMU：计算利用率与总线阻塞对比", fontsize=11.4, fontweight="bold", pad=10, color=PALETTE["ink"])
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2, frameon=False, fontsize=8.8)
    style_ax(ax1, "y")

    # Right panel: AXI1 sustained bandwidth vs board/chip theoretical limits
    bw_labels = [
        "Tiny 版\n(live)",
        "完整剪枝版\n(live)",
        "视觉对照\n(Pose Flash)",
        "WE2 100 MHz\nQuad 理论上限",
    ]
    bw_vals = [axi1_bw[1], axi1_bw[2], 47.50, 50.00]
    cols = [PALETTE["steel"], PALETTE["sage_dark"], PALETTE["ochre"], PALETTE["gray_mid"]]
    y2 = np.arange(len(bw_labels))
    bars2 = ax2.barh(y2, bw_vals, height=0.50, color=cols, edgecolor="white", zorder=3)
    for bar, val in zip(bars2, bw_vals):
        ax2.text(val + 0.8, bar.get_y() + bar.get_height() / 2, f"{val:.2f} MB/s",
                 ha="left", va="center", fontsize=9.2, fontweight="bold", color=PALETTE["ink"])

    ax2.axvline(50.0, color=PALETTE["terracotta"], linestyle="--", lw=1.2, zorder=4)
    ax2.text(49.5, 3.35, "0.9 V 100 MHz QSPI 理论顶板 50.0 MB/s（实测持续跑满 ~94%）",
             ha="right", va="bottom", fontsize=8.8, fontweight="bold", color=PALETTE["terracotta"])
    ax2.set_yticks(y2)
    ax2.set_yticklabels(bw_labels, fontsize=9.5, fontweight="bold", color=PALETTE["ink"])
    ax2.set_xlim(0, 59)
    ax2.set_ylim(-0.5, 3.65)
    ax2.set_xlabel("Ethos-U55 AXI1 片外 Flash 实测有效带宽（MB/s）", fontsize=10.2, color=PALETTE["subink"])
    ax2.set_title("B. 片外 QSPI Flash 实测持续带宽与理论顶板对比", fontsize=11.4, fontweight="bold", pad=10, color=PALETTE["ink"])
    style_ax(ax2, "x")

    fig.suptitle("图 4（ASR）：Ethos-U55 硬件 PMU 性能瓶颈与 QSPI Flash 带宽实测", fontsize=13.5, fontweight="bold", y=1.01, color=PALETTE["ink"])
    plt.tight_layout()
    fig.savefig(OUT_DIR / "asr_fig4_pmu_bottleneck.png", bbox_inches="tight")
    plt.close(fig)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    configure_fonts()
    stats = json.loads(STATS_PATH.read_text(encoding="utf-8"))
    fig1_sram_and_flash(stats)
    fig2_stage_latency(stats)
    fig3_e2e_timeline(stats)
    fig4_pmu_bottleneck(stats)
    print("Generated 4 ASR figures in", OUT_DIR)


if __name__ == "__main__":
    main()
