# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Render evidence-based WE2 charts in the supplied reference style."""
from pathlib import Path
import json
import shutil
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
import os
from matplotlib.patches import FancyBboxPatch

OUT = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[2]
FONT_PATH = os.environ.get('WE2_CHART_FONT', '/mnt/c/Windows/Fonts/msyh.ttc')
FONT = font_manager.FontProperties(fname=FONT_PATH)
plt.rcParams['font.family'] = font_manager.FontProperties(
    fname=FONT_PATH).get_name()
font_manager.fontManager.addfont(FONT_PATH)
plt.rcParams.update({'font.size': 12, 'axes.unicode_minus': False})
INK, SUB, BLUE, TEAL, PURPLE, ORANGE = (
    '#193252', '#48688e', '#286cbd', '#147e70', '#7953b8', '#be5728')


def canvas(title: str, subtitle: str, height: float = 8) -> tuple:
    """Create a pale canvas with consistent typography.

    :param title:       Figure title.
    :param subtitle:    Scope and measurement note.
    :param height:      Figure height in inches.
    :returns:          Figure and axes factory.
    """
    fig = plt.figure(figsize=(16, height), facecolor='#f3f6fc')
    fig.text(.04, .94, title, fontsize=25, weight='bold', color=INK)
    fig.text(.04, .89, subtitle, fontsize=13, color=SUB)
    return fig


def panel(fig: object, rect: list, title: str) -> object:
    """Create a white chart panel.

    :param fig:     Target figure.
    :param rect:    Axes rectangle.
    :param title:   Panel title.
    :returns:      Chart axes.
    """
    ax = fig.add_axes(rect, facecolor='white')
    ax.set_title(title, loc='left', pad=18, fontsize=17, weight='bold', color=INK)
    ax.spines[['top', 'right', 'left']].set_visible(False)
    ax.spines['bottom'].set_color('#cbd9ed')
    ax.tick_params(colors=SUB, length=0, pad=8)
    ax.grid(axis='x', color='#dce5f2', linewidth=.7)
    ax.set_axisbelow(True)
    return ax


def save(fig: object, name: str):
    """Save a chart in raster and editable vector formats.

    :param fig:     Target figure.
    :param name:    Output stem.
    """
    fig.savefig(OUT / (name + '.png'), dpi=130, facecolor=fig.get_facecolor())
    fig.savefig(OUT / (name + '.svg'), facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    """Generate four charts and preserve the primary local evidence."""
    fig = canvas('Himax WE2｜二维码实板 NPU 性能',
                 '固定输入 · CPU / Ethos-U55-64 @ 400 MHz · 启动搬运不计入推理')
    ax = panel(fig, [.23, .46, .69, .34], 'NPU 与 Invoke 耗时（线性刻度）')
    labels = ['未剪枝 · Flash', '剪枝 · Flash', '剪枝 · SRAM-only / AXI0']
    for i, (npu, invoke) in enumerate(zip([38.066, 13.599, 8.626], [43.317, 13.753, 8.747])):
        ax.barh(i-.13, npu, .22, color=BLUE, label='NPU' if i == 0 else '')
        ax.barh(i+.13, invoke, .22, color=TEAL, label='Invoke（含 NPU）' if i == 0 else '')
        ax.text(npu+.4, i-.13, f'{npu:.3f}', va='center', color=BLUE, weight='bold')
        ax.text(invoke+.4, i+.13, f'{invoke:.3f}', va='center', color=TEAL, weight='bold')
    ax.set(yticks=range(3), yticklabels=labels, xlim=(0, 49), xlabel='ms')
    ax.invert_yaxis()
    ax.legend(loc='lower right', frameon=False)
    ax = panel(fig, [.23, .12, .69, .22], 'NPU 等待事件占 NPU_ACTIVE 的比例（可重叠，不相加）')
    for i, (stall, wd) in enumerate(zip([65.98, 59.99, 0], [1.55, 34.85, .79])):
        ax.barh(i-.13, stall, .22, color=PURPLE, label='AXI1 请求阻塞' if i == 0 else '')
        ax.barh(i+.13, wd, .22, color=ORANGE, label='权重解码器等待源端' if i == 0 else '')
        ax.text(stall+.8, i-.13, f'{stall:.2f}%', va='center', color=PURPLE)
        ax.text(wd+.8, i+.13, f'{wd:.2f}%', va='center', color=ORANGE)
    ax.set(yticks=range(3), yticklabels=labels, xlim=(0, 78), xlabel='%')
    ax.invert_yaxis()
    ax.legend(loc='lower right', frameon=False)
    fig.text(.04, .025, '剪枝后再搬入 SRAM：NPU 耗时降低 36.6%。未剪枝输入 256×256，剪枝输入 192×160，非等精度对照。', color=SUB)
    save(fig, 'we2-qr-performance')

    fig = canvas('Himax WE2｜SRAM 与 Flash 实测性能',
                 'CPU 冷区间微基准：512 KiB · MB/s 为十进制 · NPU 指标另列，避免混作 CPU 带宽')
    ax = panel(fig, [.25, .46, .66, .33], 'CPU 持续带宽 / 32 位展开搬运')
    names = ['SRAM 顺序读', 'SRAM 顺序写', 'SRAM → SRAM Copy32', 'Flash XIP 顺序读', 'Flash → SRAM Copy32']
    vals = [672.41, 533.15, 510.36, 26.22, 25.80]
    bars = ax.barh(range(5), vals, color=[BLUE, BLUE, TEAL, PURPLE, TEAL], height=.5)
    for i, value in enumerate(vals):
        ax.text(value+7, i, f'{value:.2f}', va='center', color=INK, weight='bold')
    ax.set(yticks=range(5), yticklabels=names, xlim=(0, 760), xlabel='MB/s')
    ax.invert_yaxis()
    ax = panel(fig, [.25, .14, .66, .20], 'CPU 随机访问延迟（测试访问模式不同）')
    ax.barh([0, 1], [20, 600], color=[BLUE, PURPLE], height=.4)
    for i, value in enumerate([20, 600]):
        ax.text(value+7, i, f'{value:.1f} ns', va='center', color=INK, weight='bold')
    ax.set(yticks=[0, 1], yticklabels=['SRAM 64 B 指针追逐', 'Flash 64 B 跨步读取'], xlim=(0, 720), xlabel='ns / 次')
    ax.invert_yaxis()
    fig.text(.04, .04, 'NPU：SRAM-only 模型读＋写均值 626.55 MB/s；Flash 读均值 27.92–31.77 MB/s。', color=SUB)
    fig.text(.04, .012, 'Flash 的 45.9–47.6 MB/s 为 PMU 活跃窗口推算值，不是独立持续带宽实测。', color=SUB)
    save(fig, 'we2-storage-benchmark')

    fig = canvas('Himax WE2｜二维码主系统 SRAM 占用',
                 '范围：0x34000000–0x34200000（2,048 KiB）· 图中仅画已知占用，不画空闲或 arena 余量', 7)
    ax = panel(fig, [.23, .34, .69, .43], '分项占用参考（含 Bootloader 固定保留；不是整机运行峰值）')
    groups = [[124, 243.84765625, 0, 460.90625],
              [124, 243.84765625, 0, 181.359375],
              [124, 243.84765625, 349.3125, 180.6875]]
    cats = ['Bootloader 保留', '相机缓冲容量', '常驻模型（含对齐）', 'arena_used_bytes']
    colors = ['#8c9eb5', TEAL, PURPLE, BLUE]
    for i, values in enumerate(groups):
        left = 0
        for j, value in enumerate(values):
            if value:
                ax.barh(i, value, left=left, height=.48, color=colors[j], label=cats[j] if i == 2 else '')
                ax.text(left+value/2, i, f'{value:.2f}', color='white', ha='center', va='center', fontsize=11, weight='bold')
                left += value
        ax.text(left+10, i, f'{left:.2f} KiB', va='center', color=INK, weight='bold')
    ax.set(yticks=range(3), yticklabels=labels, xlim=(0, 1080), xlabel='KiB')
    ax.invert_yaxis()
    ax.legend(loc='upper center', bbox_to_anchor=(.45, -.24), ncol=2, frameon=False)
    fig.text(.04, .09, '历史 arena 预留：未剪枝 640 KiB；剪枝两模式 320 KiB。当前剪枝性能固件目标：192 KiB（尚未重编验证）。', color=SUB)
    fig.text(.04, .045, 'ITCM / DTCM 在报告中单列；DTCM 堆 180 KiB、栈 12 KiB 为预留，尚无运行高水位。', color=SUB)
    save(fig, 'we2-qr-sram')

    fig = canvas('Himax WE2｜二维码 Flash 存储',
                 '16 MiB QSPI Flash · 固件与模型分开烧写 · 图中仅计文件载荷，不把地址空洞算成数据', 6)
    ax = panel(fig, [.23, .30, .69, .46], '部署文件有效载荷')
    for i, model in enumerate([1211904, 361008, 357680]):
        ax.barh(i, 328, height=.45, color=TEAL, label='固件 output.img 328 KiB' if i == 0 else '')
        ax.barh(i, model/1024, left=328, height=.45, color=PURPLE, label='独立模型' if i == 0 else '')
        ax.text(164, i, '328.00', color='white', ha='center', va='center')
        ax.text(328+model/2048, i, f'{model/1024:.2f}', color='white', ha='center', va='center')
        ax.text(340+model/1024, i, f'{328+model/1024:.2f} KiB', va='center', color=INK, weight='bold')
    ax.set(yticks=range(3), yticklabels=labels, xlim=(0, 1750), xlabel='KiB')
    ax.invert_yaxis()
    ax.legend(loc='upper center', bbox_to_anchor=(.4, -.2), frameon=False, ncol=2)
    fig.text(.04, .08, '固件偏移 0；模型偏移 0x3BB000（3,820 KiB）。中间 3,492 KiB 未计入有效载荷。', color=SUB)
    fig.text(.04, .03, 'SRAM-only 启动后 Flash 模型原件仍保留；一次性搬运 357,680 B / 13.979 ms，不属于单次 NPU 耗时。', color=SUB)
    save(fig, 'we2-qr-flash')


if __name__ == '__main__':
    main()
