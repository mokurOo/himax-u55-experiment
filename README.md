# Himax WE2 / Ethos-U 学习与实板复现工程

面向 Seeed Grove Vision AI V2（Himax WE2、Cortex-M55 + Ethos-U55-64）的模型编译、FVP 数值核验、固件构建、烧录和性能研究。环境基线：Ubuntu 24.04 / WSL2、Python 3.12、Arm GNU 13.3.1、Vela 5.2.0、Corstone-300 FVP 11.27.42。

**2026-12-02 实板数据已保存**：二维码剪枝 Flash NPU 13.599 ms，SRAM-only NPU 8.626 ms；模型副本含对齐 349.31 KiB，arena_used 180.69 KiB。它们是历史实测，历史 arena 容量为 320 KiB；新构建默认 192 KiB，尚未在板上复测。完整口径见 [报告](reports/we2-20261203/report-local.md)。

## 三条入口

| 目的 | 入口 | 所需条件 |
| --- | --- | --- |
| 直接在另一台 Windows 电脑烧录 | Release 中 grove-v2-*.zip | Python 3、USB 串口、开发板；无需 FVP / Linux 编译环境 |
| 用已存的精确 Vela 模型重新构建固件 | scripts/reproduce-board.sh 的 baseline 模式 | WSL2 / Linux、GNU 工具链、setup.sh 准备的 SDK |
| 从原始 TFLite 重新编译并核验 | scripts/reproduce-board.sh 的 rebuild 模式 | 上述条件，加 LiteRT、Vela、Corstone-300 FVP |

## 1. 下载 Release 并烧录（历史实测基线）

仓库远程：[mokurOo/himax-u55-experiment](https://github.com/mokurOo/himax-u55-experiment)。本地发布资产准备不代表已经发布到该地址；具体发布状态以 GitHub Releases 为准。

下载对应目标 ZIP；完整发布校验时同时下载 SHA256SUMS 及其列出的所有资产，执行 `python tools/verify_release.py <下载目录>`。只下载一个包时，可用 PowerShell `Get-FileHash -Algorithm SHA256 <zip>` 与 SHA256SUMS 对照。

解压 `grove-v2-qrcode-pruned-sram.zip`，在包内 PowerShell 中执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode fixed -Port COM9
.\.venv\Scripts\python.exe .\viewer.py --port COM9 --headless
```

COM9 替换为实际串口。按照提示进入 BOOT 烧录，采集时短按 Reset。跨模型切换必须同时烧写模型；同一目标包 fixed/perf/preview 切换才可考虑 `-FirmwareOnly`。相机测试使用 OV5647、QVGA。原始记录见 [实板操作](BOARD_YOLO_REPRO.md)。历史包自身 manifest 的“待实板验证”文字是当时打包模板；本次 Release 的 manifest 与 evidence/board 对应的 12 月 2 日测量才是基线说明。

## 2. Linux / WSL 环境

```bash
git clone https://github.com/mokurOo/himax-u55-experiment.git
cd himax-u55-experiment
# 使用 Release 指定的 tag；本次准备的候选 tag 为 v2026.12.03-we2-board
# git checkout <实际已发布的 tag>
python3 tools/check_repro.py
sudo apt-get update
sudo apt-get install -y git curl patch cmake make ninja-build build-essential \
  python3 python3-venv python3-dev unzip xterm libx11-6 libxext6 libsm6 libice6
bash scripts/setup.sh
export HIMAX_GCC="$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin"
export HIMAX_FVP="$HOME/FVP_Corstone_SSE-300"
```

GNU 工具链和 FVP 按自己的安装目录设置；安装包不放入仓库。setup.sh 固定上游 commit、校验 MLEK 22.02 下载包并应用补丁。首次构建的上游第三方依赖可能继续下载；完整离线环境需要另行缓存，不能只靠这个源码包。

## 3. 用保存的编译模型构建（无需先跑 FVP）

```bash
# 新剪枝构建默认使用 192 KiB arena
bash scripts/reproduce-board.sh qrcode-pruned-sram fixed baseline
# 包位置：artifacts/board-yolo/qrcode-pruned-sram/grove-v2-qrcode-pruned-sram.zip
# 相机性能模式（不在新构建中宣称已有板上实测）
bash scripts/reproduce-board.sh qrcode-pruned-sram perf baseline
# 只复现历史 320 KiB arena 的布局时显式设置：
WE2_QR_ARENA_KIB=320 bash scripts/reproduce-board.sh qrcode-pruned-sram fixed baseline
```

支持 pose、qrcode、qrcode-pruned、qrcode-pruned-sram、membw；membw 只支持 fixed。每次可只构建和打包一个目标、一个模式。模型与 fixture 默认来自仓库，生成固件旁边的 build-inputs.json 保存模型 hash、源码 commit、arena 配置和内存监测边界；打包器拒绝固件-模型不配对。

历史 Release 固件直接保留 12 月 2 日已有文件，未用新构建替换它们。192 KiB 与历史 320 KiB 结果不要混称为同一实测配置。arena_used 是已有可用用量指标；独立 NPU scratch、堆和栈高水位目前未采集，不能拿预留代替峰值。

## 4. 从源模型经 Vela / FVP 完整复现

```bash
# 只跑数值核验：
bash scripts/qrcode-pruned/run-fvp.sh
bash scripts/qrcode-pruned-sram/run-fvp.sh
# 或运行源模型核验 + 固件构建 + 打包：
bash scripts/reproduce-board.sh qrcode-pruned-sram fixed rebuild
```

脚本默认使用 `.himax-deps/venv-reference/bin/python`，不依赖原作者的 yolo_hand 环境。可用 QRCODE_PYTHON、QRCODE_PRUNED_MODEL、QRCODE_PRUNED_IMAGE 覆盖。通过标准为 FVP 完成标志、NPU cycles > 0、comparison.json 中 raw_outputs_identical=true / max_abs_int8_diff=0。数值一致性不等于检测精度证明；FVP 也不模拟本板 Flash 实测时序。

## 5. 学习与数据定位

- [学习路线与代码导航](docs/LEARNING_GUIDE.md)：从模型编译到板端时序、PMU 和内存。
- [二维码与存储报告](reports/we2-20261203/report-local.md)：四张图、数据口径、未测项；原 Notion 报告已另行更新。
- `models/`、`samples/`：源模型和一张标识明确的参考图；`models/compiled/` 为精确的历史 Vela 模型。
- `baselines/fixtures/`：同一参考图生成的 C 数组；`baselines/manifest.json` 为不可变输入和原始证据的 SHA-256。
- `evidence/board/measurements/`：12021702 与 12021737 的原始串口和 CSV；`evidence/fvp/` 为参考输出和已存仿真结果。
- `scripts/board-yolo/`：非侵入 SDK overlay、PMU 钩子、带宽微基准、Windows viewer 与打包。
- [Wav2Letter ASR 部署与复现](WAV2LETTER_ASR_REPRO.md)：`scripts/tiny-wav2letter/`（Alif 极简剪枝模型 + 共享 CMSIS-DSP 前端 / PDM DMA 驱动）、`scripts/wav2letter-pruned/`（Arm MLEK 22.02 完整剪枝版 @ `0x200000` / 800 KiB Arena）与 [ASR 验证证据](evidence/asr/)。
- `dependencies.lock.json`、`patches/`、`requirements/`：依赖版本与本地差异；SDK、venv、缓存和构建树均不提交。
- 原 Pose、Person Detection、ExecuTorch、U85 学习记录仍保留；额外实验依赖见 EXPERIMENTS.md，不能视为本次五个实板目标都已覆盖。

## 6. 校验、提交与 Release

```bash
python3 tools/check_repro.py
# FILES.sha256 对应受跟踪的交付文件（不含其自身）
sha256sum -c FILES.sha256
# 仅在源码已提交且工作树干净后，为已有历史固件生成发布附件：
python3 tools/make_release.py --prebuilt-root /path/to/original/artifacts/board-yolo
python3 tools/verify_release.py dist/v2026.12.03-we2-board
```

Release 资产含源码 tar.gz、完整 Git bundle、五份历史烧录 ZIP、ELF / readelf 布局归档、发布说明和校验值。源码通过 git archive 导出，包含关键数据和报告；用 repository.bundle 也能离线 clone。发布说明见 [RELEASE_NOTES.md](RELEASE_NOTES.md)，本次实际执行的验证见 [VALIDATION.md](VALIDATION.md)。

第三方许可证见 licenses/ 与 ATTRIBUTION.md；模型和样图来源见清单。保留原授权边界，不能因为打包而推定新增公开许可。`.aws`、`.codex`、`.agents`、本机虚拟环境及个人配置不进入仓库。
