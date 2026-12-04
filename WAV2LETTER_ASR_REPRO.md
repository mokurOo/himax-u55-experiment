# Himax WE2（Grove Vision AI V2）Wav2Letter ASR 部署与复现说明

面向 Seeed Grove Vision AI V2（Himax WE2 HX6538，Cortex-M55 + Ethos-U55-64 @ 400 MHz，板载 16 kHz PDM 麦克风）的 Wav2Letter CTC 英文语音识别部署工程，包含两套模型配置及 `fixed`（内置 LibriSpeech PCM 验证）/ `live`（PDM + DMA 实时拾音）双模式固件。

---

## 1. 两版模型与关键指标对照

| 模型配置 | 原始模型 | Vela 5.2.0 体积与算子 | Flash 偏移 / XIP 地址 | `testing_routine.wav` 相似度 | `i_tell_you.wav` 相似度 | 状态说明 |
| :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| **`tiny-wav2letter`** | Alif `tiny_wav2letter_pruned_int8.tflite`（3.9 MB） | `2,393,120 B`（`2.28 MiB`）；17 NPU ops (100%) / 0 CPU ops | `0x3BB000` / `0x3A3BB000` | 37.78% | 56.76% | 已在 `COM9` 完成 `live` 采集（`dropped=0`，`rms=1930..10097`），验证了 PDM DMA 采集链路；因模型自身词错率高标记 `deployment held` |
| **`wav2letter-pruned`** | Arm MLEK 22.02 `wav2letter_pruned_int8.tflite`（23.8 MB） | **`13,798,960 B`（`13.16 MiB`）**；39 passes / 50 NPU ops (100%) / 0 CPU ops；3.491 GMACs | **`0x200000` / `0x3A200000`**（距 16 MiB 余 `881,104 B`） | **86.96%** | **94.87%** | 已通过 Vela、FVP、WE2 Arena 探针、C++ 前端零误差对齐、ELF/强符号门限与打包校验；实板 `WE2_SINGLE`/`WE2_PMU` 与实时麦待 `COM9` 采集 |

---

## 2. 片上存储与分阶段耗时（`wav2letter-pruned`）

WE2 可用片上预算：**ITCM 256 KiB**、**DTCM 256 KiB**、**App SRAM 1,924 KiB（`1,970,176 B`）**。

| 存储区域 | `fixed` 固件 | `live` 固件（PDM 实时麦） | 说明 |
| :--- | ---: | ---: | :--- |
| **Flash 模型槽位（`0x200000`）** | `13,798,960 B`（`13.16 MiB`） | `13,798,960 B`（`13.16 MiB`） | 占用 `0x200000–0xF28E30`，余 `881,104 B` |
| **Flash 固件镜像（`output.img`）** | `573,440 B`（`560.0 KiB`） | `479,232 B`（`468.0 KiB`） | 位于 `0x200000` 之前 |
| **TFLM Arena 实测 / 预留（SRAM）** | `750,004 B` / `819,200 B`（`800 KiB`） | `750,004 B` / `819,200 B`（`800 KiB`） | Vela 估算 `731.98 KiB`；Corstone-300 FVP probe 实测 `750,004 B` |
| **音频 / DMA 缓冲（SRAM）** | `100,160 B`（内置 3.13s PCM） | `223,424 B`（`128,000 B` DMA 环 + `95,424 B` 窗快照） | DMA 16 槽 × `8,000 B`（4.0 s），32 B 对齐 |
| **前端工作区（`.asr_workspace`）** | `62,432 B`（~`61.0 KiB`） | `62,432 B`（~`61.0 KiB`） | RFFT-512 / 128 Mel / DCT13 / 296×39 特征缓存 |
| **主系统 SRAM 合计 / 余量** | **`981,792 B`（`958.8 KiB`）** / 余 `965.2 KiB` | **`1,105,056 B`（`1,079.2 KiB`）** / 余 `844.8 KiB` | 通过 `.asr_workspace` 段归入 SRAM |
| **ITCM / DTCM 占用** | `122,452 B` / `214,124 B` | `127,156 B` / `217,044 B` | 均满足 256 KiB 上限；强符号 `ethosu_inference_begin/end` 等均已链接 |

### 数值对齐与分阶段耗时口径
- **FVP 与前端零误差对齐**：`ifm0.npy → ofm0.npy` `max_abs_int8_diff = 0`（4,292 值），`npu_active_cycles = 56,039,790`；`testing_routine.wav` 两窗的 C++ CMSIS-DSP 前端 vs Python（11,544 值）与 FVP vs TFLite CPU（4,292 值）均 `max_abs_int8_diff = 0`。
- **单窗耗时（2.982 s 感受野 / 1.0 s hop）**：
  - **离线 / FVP 已测**：Vela 估算 **142.43 ms**（`56.97M` cycles）；Corstone-300 FVP **`56,039,790` active cycles**（400 MHz 折合约 **140.1 ms**）。
  - **WE2 实板预估（待 `COM9` 确认）**：CPU MFCC/Delta/Quant 约 **15–35 ms**；Ethos-U55 受片外 QSPI ~`47.5 MB/s` 制约（`13.13 MiB` 权重读取）预计 **~280–340 ms**；CTC 后处理 **< 0.5 ms**；单窗合计 **~300–375 ms**（`1.0 s` 步进下 **RTF ≈ 0.30–0.38**）。

---

## 3. 命令行复现与烧录采集流程

### Windows (`COM9`) 烧录与串口采集（解压 `grove-v2-wav2letter-pruned.zip` 后）

```powershell
# 1. 首次烧录 fixed 固件 + 13.16 MiB 模型至 0x200000（默认 xmodem；可选 -Protocol xmodem1k 加速）
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode fixed
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode fixed --duration 30 --out measurements\fixed

# 2. 切换 live 实时 PDM 麦克风模式（复用 0x200000 已烧录模型）
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Port COM9 -Mode live -SkipModel
.\.venv\Scripts\python.exe .\asr_monitor.py --port COM9 --baudrate 921600 --mode live --duration 30 --out measurements\live
```

### Linux / WSL 端构建、FVP 验证与打包

```bash
# 全流程验证（Vela -> FVP parity & audio -> fixed/live 固件 -> Arena 探针 -> ZIP 打包校验）
bash scripts/wav2letter-pruned/run.sh

# 单独重编指定模式固件
ASR_DEPLOYMENT=wav2letter-pruned bash scripts/tiny-wav2letter/build.sh fixed
ASR_DEPLOYMENT=wav2letter-pruned bash scripts/tiny-wav2letter/build.sh live --hop-slots 4 --rms-threshold 0

# 仅重新打包 Windows ZIP
python3 scripts/wav2letter-pruned/package.py
```

---

## 4. 关键文件索引

- 脚本目录：[scripts/tiny-wav2letter/](scripts/tiny-wav2letter)（共享前端 `frontend.cpp`、PDM DMA 采集 `pdm_capture.cpp`、PMU 遥测 `telemetry.cpp`、烧录与串口脚本）与 [scripts/wav2letter-pruned/](scripts/wav2letter-pruned)（完整模型入口、Arena 探针与包校验）
- 校验证据：`evidence/asr/`（`github-export`）与完整本地产物 `artifacts/wav2letter-pruned/`、`artifacts/tiny-wav2letter/`
