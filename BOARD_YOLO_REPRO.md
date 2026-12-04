> 2026-12-03 可迁移入口：按 [README](README.md) 先准备环境，使用 `scripts/reproduce-board.sh <target> <mode> baseline|rebuild`。
> 以下为 12 月 2 日原始操作记录；直接执行旧 build.sh 不会自动准备模型/fixture。原历史剪枝固件 arena 320 KiB，新构建默认 192 KiB，尚待实板复测。

# WE2 手部 Pose / 二维码 OBB / 剪枝 OBB（Shared-SRAM 与 SRAM-Only）与访存测速

本工程支持四套模型模式与一套片上内存/Flash 测速微基准在 Grove Vision AI V2（Himax WE2）上构建与打包，并通过 `viewer.py` 在 localhost 网页或无界面模式实时采集日志与 CSV：

1. **手部 Pose (`pose`)**：224×224 RGB FP32 NCHW（`1× QUANTIZE` + `1× ethos-u` + `4× DEQUANTIZE`），589.0M MAC。
2. **二维码 OBB (`qrcode`)**：256×256 灰度 INT8 NHWC（`1× ethos-u` + `4× DEQUANTIZE`），327.4M MAC。
3. **剪枝折中版 OBB — Shared-SRAM (`qrcode-pruned`)**：192×160 灰度 INT8 NHWC（4 路 INT8 直出，**0 个 CPU 算子**，122.9M MAC），Vela `My_Mem_Mode_Parent`，权重经 AXI1 走片外 QSPI Flash XIP。
4. **剪枝折中版 OBB — 真 SRAM-Only (`qrcode-pruned-sram`)**：同一 `v9_routeA_mse` 源模型按 Vela `Sram_Only`（`const/arena/cache` 全 `Axi0`）编译（`357,680 B`）。固件启动时以 32-bit 展开循环从 Flash `0x3A3BB000` 整包搬入片上 SRAM（规避 Newlib-nano `std::memcpy` 逐字节慢速路径），再通过 `QCONFIG=0 / REGIONCFG.region0=0`（`axi_mode=1`）强制单口 AXI0 访问片上 SRAM。`fixed` 模式还会连跑 `axi_mode=1`（单口 AXI0）与 `axi_mode=0`（双口 AXI0+AXI1 同访 SRAM）两轮 4 组 PMU 对照。
5. **SRAM / QSPI Flash 测速基准 (`membw`)**：无需摄像头和模型，实测 DTCM、L1 DCache、SRAM（512 KiB 顺序读/写/`memcpy`/`CopyWords32`/64B 指针追逐）与 QSPI Flash XIP（512 KiB/1 MiB 冷读、Flash→SRAM `memcpy` 与 `CopyWords32`、64B/4K 随机跨步延迟）。

## Windows 烧写与采集（`viewer.py` 已修复 `ClearCommError` 断连）

分别解压对应 zip 后在解压目录打开 PowerShell（切任务不要加 `-FirmwareOnly`，同任务切换 `fixed / perf / preview` 可加 `-FirmwareOnly`；`membw` 无模型文件会自动跳过 `--model`）：

- **新版 `viewer.py` 稳定性修复**：移除易在 Windows USB-CDC 复位时触发 `PermissionError(13, 'ClearCommError failed ...')` 的 `in_waiting` 轮询，改用直接阻塞读 + 断线自动重连；新增 `--headless` 无界面采集模式，自动将完整输出写入 `measurements/<时间>/serial.log`、`performance.csv`、`pmu.csv` 与 `membw.csv`。

### 1. 运行 `fixed` 或 `membw`（自动落盘到 `measurements/`）

```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode fixed -Port COM9
.\.venv\Scripts\python.exe .\viewer.py --port COM9 --headless
```

启动后短按 Reset，等待终端输出 `HAND_POSE_COMPLETE` / `QRCODE_COMPLETE` / `WE2_MEMBW_COMPLETE` 后按 Ctrl+C 结束，结果已自动保存至 `measurements/<时间>/`。

### 2. 运行摄像头端到端性能模式（`perf`）

```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode perf -Port COM9 -FirmwareOnly
.\.venv\Scripts\python.exe .\viewer.py --port COM9
```

打开 `http://127.0.0.1:8765` 并短按 Reset。先预热 3 帧，每 100 帧输出 1 行 `WE2_PERF` 与 4 行 `WE2_PMU`（标注 `axi_mode`，每组 25 帧）。若只采集数据不看网页，也可加 `--headless`。

### 3. 运行摄像头预览模式（`preview`）

```powershell
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode preview -Port COM9 -FirmwareOnly
.\.venv\Scripts\python.exe .\viewer.py --port COM9
```

正方形模型回传 `112×112` 缩略图，`192×160` 剪枝模型回传 `120×100` 灰度缩略图。

## 本地构建与 FVP 复现

```bash
# Shared-SRAM 与 SRAM-Only 剪枝模型 FVP 核对
bash scripts/qrcode-pruned/run-fvp.sh
bash scripts/qrcode-pruned-sram/run-fvp.sh

# 构建 5 套烧写包
bash scripts/board-yolo/build.sh pose fixed && bash scripts/board-yolo/build.sh pose perf && bash scripts/board-yolo/build.sh pose preview
bash scripts/board-yolo/build.sh qrcode fixed && bash scripts/board-yolo/build.sh qrcode perf && bash scripts/board-yolo/build.sh qrcode preview
bash scripts/board-yolo/build.sh qrcode-pruned fixed && bash scripts/board-yolo/build.sh qrcode-pruned perf && bash scripts/board-yolo/build.sh qrcode-pruned preview
bash scripts/board-yolo/build.sh qrcode-pruned-sram fixed && bash scripts/board-yolo/build.sh qrcode-pruned-sram perf && bash scripts/board-yolo/build.sh qrcode-pruned-sram preview
bash scripts/board-yolo/build.sh membw fixed
python3 scripts/board-yolo/package.py
```
