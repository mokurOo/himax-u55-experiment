# Himax WE2（Grove Vision AI V2）Wav2Letter ASR 部署、实板测试与复现说明

面向 Seeed Grove Vision AI V2（Himax WE2 HX6538，Cortex-M55 + Ethos-U55-64 @ 400 MHz，板载 16 kHz PDM 麦克风）的 Wav2Letter CTC 英文语音识别部署工程，包含两套模型配置及 fixed（内置 LibriSpeech PCM 闭环验证）/ live（PDM + DMA 实时拾音）双模式固件。

---

## 1. 两版模型与实板对照汇总

| 模型配置 | 原始模型 | Vela 5.2.0 体积与算子 | Flash 偏移 / XIP 地址 | 测试集相似度（FVP） | COM9 实板采集现状 |
| :--- | :--- | :--- | :--- | ---: | :--- |
| tiny-wav2letter | Alif tiny_wav2letter_pruned_int8.tflite（3.9 MB） | 2,393,120 B（2.28 MiB）；17 NPU ops (100%) / 0 CPU ops | 0x3BB000 / 0x3A3BB000（尾余 9.99 MiB） | 37.78% / 56.76% | fixed（111 窗）与 live（19 窗）已完成实板采集，确认 PDM 麦与 DMA 正常（dropped=0）；受自身声学精度限制标为 deployment held |
| wav2letter-pruned | Arm MLEK 22.02 wav2letter_pruned_int8.tflite（23.8 MB） | 13,798,960 B（13.16 MiB）；39 passes / 50 NPU ops (100%) / 0 CPU ops；3.491 GMACs | 0x200000 / 0x3A200000（尾余 881,104 B） | 86.96% / 94.87% | live 固件已完成两轮共 40 窗 COM9 实板采集（含开机时钟、Arena 实占、分阶段耗时与 4 组 PMU）；fixed 单句回放待单独刷入 fixed 镜像复核 |

---

## 2. 实机片上存储与分段耗时汇总（COM9 实测）

WE2 可用片上预算：ITCM 256 KiB、DTCM 256 KiB、主系统 App SRAM 1,924 KiB（扣除二级 Bootloader 124 KiB）。

| 指标项 | Tiny 版 fixed（n=111 窗） | Tiny 版 live（n=19 窗） | 完整剪枝版 live（n=40 窗） |
| :--- | ---: | ---: | ---: |
| 实测主频（CPU / NPU / QSPI） | 400 / 400 / 200 MHz | 400 / 400 / 200 MHz | 400 / 400 / 200 MHz |
| TFLM Arena 实测占用 / 预留（SRAM） | — / 512.0 KiB | 377,124 B（368.29 KiB） / 512.0 KiB | 750,004 B（732.43 KiB） / 800.0 KiB |
| 音频 / PDM DMA 缓冲（SRAM） | 100,160 B（97.81 KiB） | 223,424 B（218.19 KiB） | 223,424 B（218.19 KiB） |
| 前端工作区（SRAM） | 62,432 B（60.97 KiB） | 62,432 B（60.97 KiB） | 62,432 B（60.97 KiB） |
| 主系统 SRAM 实占 / 应用分配 / 空闲 | 527.1 / 670.8 / 1,253.2 KiB | 647.4 / 791.2 / 1,132.8 KiB | 1,011.6 / 1,079.2 / 844.8 KiB |
| ITCM / DTCM（ELF 静态段） | 119.6 / 209.1 KiB | 124.2 / 212.0 KiB | 124.2 / 212.0 KiB |
| CPU 预处理（MFCC+Delta+INT8） | 36.32 ms（两窗均值） | 42.03 ms | 42.03 ms |
| Invoke CPU 调度 | 0.268 ms | 0.268 ms | 0.501 ms |
| 纯 Ethos-U55 NPU 实测 | 51.11 ms | 51.11 ms | 292.40 ms（FVP 140.10 ms 的 2.09×） |
| CTC 贪心解码与拼接 | 0.06 ms | 0.11 ms | 0.11 ms |
| 单窗计算总计 / RTF（vs 1.0 s hop） | 87.76 ms / — | 93.52 ms / RTF 0.094 | 335.04 ms / RTF 0.335（余 665.0 ms WFI） |
| 64-MAC 活跃率与有效算力 | 46.70% / 11.31 GMAC/s | 46.70% / 11.31 GMAC/s | 47.82% / 11.94 GMAC/s |
| 片外 Flash 读流量与实测带宽 | 2.39 MB / 46.80 MB/s | 2.39 MB / 46.80 MB/s | 13.80 MB / 47.19 MB/s |
| 片外 Flash (AXI1) 请求阻塞占比 | 97.80% | 97.80% | 98.65% |

- 配套分析图表生成脚本与输出位于 [generate_asr_figures.py](scripts/wav2letter-pruned/generate_asr_figures.py) 与 [reports/we2_asr_figures/](reports/we2_asr_figures)。
- 原始实板串口捕获与汇总归档于 `evidence/asr/measurements/`（Git 仓库）及 `artifacts/*/measurements/`（完整本地工作区）。

---

## 3. 命令行复现与烧录采集流程

### Windows (COM9) 烧录与串口采集（解压 grove-v2-wav2letter-pruned.zip 后）

```powershell
# 1. 首次烧录 fixed 固件 + 13.16 MiB 模型至 0x200000（默认 xmodem；可选 -Protocol xmodem1k 加速）
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode fixed
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode fixed --duration 20 --out measurements\fixed

# 2. 切换 live 实时 PDM 麦克风模式（复用 0x200000 已烧录模型），打开监视器后按 Reset 以捕获 ASR_READY
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode live -SkipModel
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode live --duration 20 --out measurements\live

# 3. 直接离线解析已有 serial.log 输出实板 SRAM / 分阶段耗时 / PMU 汇总表
.\.venv\Scripts\python.exe .\asr_monitor.py --mode live --inspect .\measurements\live\serial.log
```

### Linux / WSL 端构建、FVP 验证、绘图与打包

```bash
# 全流程验证（Vela -> FVP parity & audio -> fixed/live 固件 -> Arena 探针 -> ZIP 打包校验）
bash scripts/wav2letter-pruned/run.sh

# 单独重编指定模式固件
ASR_DEPLOYMENT=wav2letter-pruned bash scripts/tiny-wav2letter/build.sh fixed
ASR_DEPLOYMENT=wav2letter-pruned bash scripts/tiny-wav2letter/build.sh live --hop-slots 4 --rms-threshold 0

# 重新生成 Windows ZIP 与 4 张实测图
python3 scripts/wav2letter-pruned/package.py
python3 scripts/wav2letter-pruned/generate_asr_figures.py
```
