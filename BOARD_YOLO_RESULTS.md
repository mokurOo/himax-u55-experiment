# WE2 实板测量结果、PMU 剖析与访存基线

> **完整可视化分析报告**：请查阅 [WE2_BENCHMARK_REPORT.md](WE2_BENCHMARK_REPORT.md)（含端到端耗时、NPU PMU、Roofline、SRAM/Flash 分用途占用、存储速度基线及核心代码架构图）。

## 1. 实板 `Invoke` CPU vs NPU 拆分与 Ethos-U55 硬件 PMU（`12021702` 归档，400 MHz）

原始串口日志归档于 `artifacts/board-yolo/measurements/12021702/`（`pose.log`、`qrcode.log`、`qrcode-pruned.log`、`membw.log`）。实板硬件 PMU 的 AXI0 / AXI1 beat 计数与 Corstone-300 FVP 100% 逐拍一致。

| 指标（pass 1–3 干净均值） | `pose` (224×224 RGB) | `qrcode` (256×256 Gray) | `qrcode-pruned` (192×160 Gray, Shared-SRAM) |
| --- | ---: | ---: | ---: |
| **总 `Invoke`** | 127.951 ms (7.82 FPS) | 43.317 ms (23.09 FPS) | **13.753 ms (72.71 FPS)** |
| ├ `cpu_pre_us` (`QUANTIZE`+调度) | **12.443 ms (9.7%)** | 0.333 ms (0.8%) | 0.152 ms (1.1%) |
| ├ **`npu_us`（纯 NPU 壁钟）** | **110.193 ms (86.1%)** | **38.066 ms (87.9%)** | **13.599 ms (98.9%)** |
| └ `cpu_post_us` (`4× DEQUANTIZE`) | **5.315 ms (4.2%)** | **4.917 ms (11.4%)** | **0.001 ms (0.0%)** |
| 后处理 `post_us` | 0.045 ms | 1.300 ms | 0.588 ms |
| 实板 `ccntr` vs FVP NPU Active | 44.08M vs 22.30M (1.98×) | 15.23M vs 8.60M (1.77×) | 5.44M vs 3.47M (1.57×) |
| 64-MAC 算力下限 (`MACs/64`) | 23.01 ms | 12.79 ms | 4.80 ms |
| `MAC_ACTIVE / NPU_ACTIVE` | 29.7% | 46.1% | 51.4% |
| `AXI1_RD_TRAN_REQ_STALLED` 占比 | **63.5% (70.01 ms)** | **66.0% (25.12 ms)** | **60.0% (8.16 ms)** |
| `MAC_STALLED_BY_WD` / `WD_STALLED_BY_WS` | 17.1% / 19.1% | 0.9% / 1.5% | **27.6% / 34.9%** |
| AXI0 (SRAM) 读写总量 / 均带宽 | 43.53 MB / 395 MB/s | 19.85 MB / 522 MB/s | 5.57 MB / 410 MB/s |
| AXI1 (Flash) 读总量 / 推算峰值带宽 | 3.383 MB / 47.61 MB/s | 1.209 MB / 47.43 MB/s | 0.380 MB / 45.88 MB/s |

- **关键发现**：在 `Shared_Sram`（权重放片外 Flash XIP）下，三套模型的 `AXI1_RD_STALL` 均达 **60%–66%**，均受片外 Flash 带宽（实测 NPU 峰值 **~47.5 MB/s**，约 100 MHz Quad XIP）严重制约；且 Pose / 未剪枝 QRCode 的 CPU 量化/反量化额外占用 **17.76 ms / 5.25 ms**。

## 2. WE2 SRAM 与 QSPI Flash 实测带宽与延迟（`12021702/membw.log`，400 MHz）

| 存储层级 | 测试项 | 实测带宽 | 延迟 / 每操作周期 |
| --- | --- | ---: | ---: |
| DTCM (`0x30000000`) | 8 KiB 顺序读 / 写 | **742.2 / 790.9 MB/s** | 2.15 / 2.02 cyc per 4B |
| L1 DCache (32 KiB) | 16 KiB 命中顺序读 | **661.5 MB/s** | 2.41 cyc per 4B |
| 片上 SRAM (`0x34xxxxxx`) | 512 KiB 冷顺序读 / 写 | **672.4 / 533.2 MB/s** | 2.37 / 3.00 cyc per 4B |
| 片上 SRAM (`0x34xxxxxx`) | 512 KiB `64 B` 随机指针追逐 | — | **8.00 cycles = 20.0 ns** |
| QSPI Flash XIP (`0x3A3BB000`) | 512 KiB / 1 MiB 冷顺序读（CPU 32-bit） | **26.22 MB/s** | 61.0 cyc = 152.5 ns / 4B |
| QSPI Flash XIP (`0x3A3BB000`) | `64 B` / `4 KiB` 跨步随机读 | **6.66 MB/s** | **240 cyc = 600.0 ns / 次** |
| Newlib-nano `std::memcpy` | DTCM / SRAM / Flash→SRAM | **133.1 / 123.0 / 2.03 MB/s** | 逐字节循环（`membw` 与 SRAM-Only 加载已改用 32-bit 展开拷贝） |

## 3. 首轮端到端帧率与分块预览归档

- 首轮 `perf`（含每帧调试打印，`20261202-151227` / `145258`）：Pose `5.335 FPS`（187.45 ms/帧）、QRCode `8.003 FPS`（124.95 ms/帧）。
- 分块预览（`20261202-154800` / `155327`）：Pose 87 帧 / 55 检出（最高 0.954）；QRCode 213 帧 / 54 检出（最高 0.933）。

## 4. Phase 2：`qrcode-pruned-sram` (`Sram_Only`) FVP 核验与 `12021737` 实板全量归档

- 完整实板测量原始数据已归档至 `artifacts/board-yolo/measurements/12021737/`：
  - **剪枝 QRCode SRAM-Only 静态模式（`20261202-173853`）**：开机 `CopyWords32` 搬运 `357,680 B` 耗时 `13.979 ms`（`25.59 MB/s`），`arena_used=185,024 B`。`axi_mode=1`（全 AXI0）实测 `invoke=8.747 ms`（**114.3 FPS**）、`npu=8.626 ms`（**115.9 FPS**）、`MAC_ACTIVE=81.07%`、`AXI1_RD=0`、`AXI1_RD_STALL=0`；`axi_mode=0`（双口 SRAM）为 `8.771 / 8.650 ms`。
  - **剪枝 QRCode SRAM-Only 实时 `perf`（`20261202-173937`，400 帧）**：`wait=39.789 ms`、`pre=13.408 ms`、`invoke=8.752 ms`（`npu=8.626 ms`）、`post=0.448 ms`，端到端 **`16.024 FPS`**（`62.40 ms` = 2× OV5647 VSYNC）。
  - **对照组（`Sram_Only` 权重滞留 Flash，`20261202-174225`）**：`AXI1_RD_STALL=95.33%`，`npu=40.559 ms`，端到端跌至 `8.007 FPS`。
  - **Pose / 未剪枝 QRCode 无调试打印 `perf`（`20261202-174739` / `20261202-174449`）**：Pose `5.337 FPS`（187.37 ms/帧）、QRCode `8.007 FPS`（124.89 ms/帧）。
  - **32 位展开搬运基准（`20261202-174048/membw.csv`）**：Flash→SRAM `CopyWords32` **`25.80 MB/s`**（vs Newlib `std::memcpy` `2.03 MB/s`，**12.7×**），SRAM→SRAM `CopyWords32` **`510.36 MB/s`**（vs `122.98 MB/s`，**4.15×**）。
