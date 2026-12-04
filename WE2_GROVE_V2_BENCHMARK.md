# Himax WE2（Grove Vision AI V2）｜YOLO 与剪枝二维码的 Flash 与 SRAM-only 实板性能

实测日期 2026年12月2日。本次记录 Grove Vision AI V2 上手部关键点 Pose、未剪枝二维码与剪枝二维码（Flash Shared-SRAM 与 SRAM-only）的推理耗时、PMU 读写流量、端到端摄像头帧率及片上内存占用基准。

## 开发板配置

| 部件 | 型号与容量 | 端口、时钟与换算 |
| --- | --- | --- |
| 主控与 CPU | Seeed Grove Vision AI V2，Himax WE2（HX6538） | Cortex-M55 **400 MHz**，执行图像预处理、TFLM 推理调度、后处理与串口通讯。SysTick 计时配置为 400 MHz（每周期 2.5 ns）。 |
| NPU | Arm Ethos-U55-64，**64 INT8 MAC/周期** | **400 MHz**，理论峰值 **25.6 GMAC/s**，按乘、加各计 1 次为 51.2 GOPS。两个 64 位 AXI 主口，AXI0 读写、AXI1 只读。 |
| 片上 SRAM | 芯片主系统 SRAM0+SRAM1 **2,048 KiB**（应用可用 **1,924 KiB**）；另有 ITCM 256 KiB、DTCM 256 KiB、CM55S 低功耗 SRAM2 384 KiB | SRAM-only（AXI0 单口模式）下仅通过 AXI0 访问片上 SRAM，在本模型中的折算带宽为读 **471.851 MB/s**、写 **154.703 MB/s**；512 KiB 冷区间 CPU 32 位顺序读实测 **672.41 MB/s**、写 **533.15 MB/s**、64 B 随机指针追逐 **20.0 ns**。官方手册标称芯片级片上聚合带宽最高 **15 GB/s**，单一 64 位 AXI0 端口 @ 400 MHz 理论峰值 **3.2 GB/s**；内部总线等待周期未调研到。 |
| 外部 Flash | Winbond W25Q128JW，**16 MiB**（128 Mbit） | **1 路** 4 线 QSPI XIP，映射基址 `0x3A000000`，独立模型槽固定位于偏移 `0x3BB000`（`0x3A3BB000`）。W25Q128JW 器件额定 133 MHz Quad STR（66.5 MB/s）；受 WE2 主控 QSPI 接口 0.9 V 供电下最高 **100 MHz** 四线规格限制，板级理论持续峰值为 **50.0 MB/s**（0.8 V 下 50 MHz / 25.0 MB/s）。实测 NPU AXI1 突发读取峰值约 **45.9 ~ 47.6 MB/s**，CPU 32 位顺序读 **26.22 MB/s**，跨步随机读 **6.66 MB/s**（**600.0 ns/次**）；XIP 随机等待周期理论值未调研到。 |
| 片内程序与紧耦合区 | **ITCM 256 KiB** + **DTCM 256 KiB** | 固件代码段加载于 ITCM（`0x10000000`），静态常量与堆栈位于 DTCM（`0x30000000`），不与模型及激活张量争抢主系统 SRAM0+SRAM1。 |

带宽统一使用十进制 MB/s（每 beat 按 8 B 换算，推理流量按 `读 beats × 8 B ÷ NPU 时间` 计算）。本工程链接器在主系统 SRAM 上预留了从 `0x34000000` 起总长 2,048 KiB 的窗口，其中前 124 KiB（`0x34000000 ~ 0x3401F000`）由二级 Bootloader 保留，应用程序实际可分配内存池从 `0x3401F000` 起共 1,924 KiB。

[Himax WiseEye2 产品概要（2.5 MB 片上 SRAM 与 15 GB/s 标称带宽）](https://www.himax.com.tw/products/intelligent-sensing/always-on-ai-processor/) · [Grove Vision AI V2 硬件与 QSPI 规格（Seeed Studio）](https://wiki.seeedstudio.com/grove_vision_ai_v2/) · [Winbond W25Q128JW 数据手册](https://www.winbond.com/hq/product/code-storage-flash-memory/serial-nor-flash/?__locale=en&partNo=W25Q128JW) · [Arm Ethos-U55 技术参考手册](https://documentation-service.arm.com/static/60b5e972e022752339b44b4c#page=22)

## 实测推理速度

固定输入模式使用嵌入式内置校准测试集（Pose 224×224 RGB FP32、未剪枝二维码 256×256 灰度 INT8、剪枝二维码 192×160 灰度 INT8），实时摄像头模式使用 OV5647 QVGA 数据流。模型经 Vela 5.2.0 编译，Shared-SRAM 使用 `My_Mem_Mode_Parent` 策略将权重留置外部 Flash，SRAM-only 使用 `Sram_Only` 策略在启动阶段由 `CopyWords32` 一次性搬入片上 SRAM。各模型在 Corstone-300 FVP 核验下输出张量均与参考值完全一致（`max_abs_int8_diff = 0`）。

| 模型与模式 | NPU 读模型的位置 | 模型缓冲区起始地址 | 张量 arena 地址（动态池） | 模型大小（B） | 模型 CRC32 |
| --- | --- | --- | --- | ---: | --- |
| 手部关键点 Pose（Flash） | 外部 W25Q128JW | `0x3A3BB000` | `0x34043C00` | 3,377,184 | `e9b21b9e` |
| 未剪枝二维码（Flash） | 外部 W25Q128JW | `0x3A3BB000` | `0x3402F000` | 1,211,904 | `0b61c062` |
| 剪枝二维码（Flash） | 外部 W25Q128JW | `0x3A3BB000` | `0x34026800` | 361,008 | `e1371171` |
| 剪枝二维码（SRAM-only） | 片上 SRAM | `0x3401F000` | `0x34076520` | 357,680 | `cf157e4f` |

![WE2 实板单次推理延迟](reports/we2_titan_style_figures/we2-model-latency.png)

WE2 实板单次推理延迟，横轴为对数刻度

| 模型与模式 | NPU ACTIVE（cycles） | NPU Inference（ms） | 单次 Invoke 总时间（ms） | Invoke 内 CPU 耗时（ms） | 后处理（ms） | 实测端到端周期与帧率 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Pose（Flash） | 44,076,706 | 110.193 | 127.951 | 17.758 | 0.045 | 187.37 ms / 5.337 FPS |
| 未剪枝二维码（Flash） | 15,225,977 | 38.066 | 43.317 | 5.250 | 1.300 | 124.89 ms / 8.007 FPS |
| 剪枝二维码（Flash） | 5,439,312 | 13.599 | 13.753 | 0.153 | 0.588 | — |
| 剪枝二维码（SRAM-only，AXI0） | 3,449,959 | **8.626** | **8.747** | 0.120 | 0.562 | 62.40 ms / 16.024 FPS |

- **NPU Inference** 取实板 Ethos-U55 驱动回调 `ethosu_inference_begin/end` 包裹的纯 NPU 硬件执行壁钟，与 PMU `NPU_ACTIVE` 换算值（`cycles ÷ 400,000` ms）逐微秒吻合，包含 NPU 执行期间的存储等待。
- **单次 Invoke 总时间** 取 `MicroInterpreter::Invoke()` 完整壁钟，覆盖 TFLM 调度以及内部未被 Ethos-U55 接管的 CPU 量化（FP32 输入）/ 反量化（4 路输出）算子；该口径**独立于外设摄像头帧率**，直接反映芯片核心推理效率。
- **实测端到端周期与帧率** 取 OV5647 QVGA 连续 300 至 700 帧批量统计均值。由于 OV5647 输出硬件节拍固定约 31.22 ms（32 FPS）且当前固件采用串行重触发采样，剪枝 SRAM-Only 虽然预处理（13.408 ms）+ Invoke（8.752 ms）+ 后处理（0.448 ms）合计仅 **22.608 ms**，周期末尾仍需空等 **39.789 ms** 对齐至 2 倍传感器节拍（62.40 ms / 16.024 FPS）。

**仅看模型推理核心效率，剪枝模型切换至 SRAM-only 后 NPU 耗时由未剪枝 Flash 的 38.066 ms 缩短至 8.626 ms（缩短至 1/4.41），单次 Invoke 总时间由 43.317 ms 缩短至 8.747 ms（缩短至 1/4.95，等效 114.3 FPS）；相对手部关键点 Pose 提速 14.6 倍。**

### 二维码部署模式与瓶颈对照

下表汇总同源二维码网络在四种不同存储位置与 AXI 路由配置下的实测 NPU PMU 数据（192×160 INT8，122,891,190 MACs，全整型 0 个 CPU 算子）：

| 模式与存储位置 | 乘加计算量（MACs） | NPU Inference（ms） | 实测有效算力（GMAC/s） | MAC 有效率 | 片外 AXI1 阻塞 | 权重解码等待源端 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 未剪枝二维码 · Flash XIP | 327,418,176 | 38.066 | 8.601 | 46.06% | 65.98% | 1.55% |
| 剪枝二维码 · Flash XIP | 122,891,190 | 13.599 | 9.037 | 51.42% | 59.99% | 34.85% |
| 剪枝二维码 · SRAM-only（AXI0 单口） | 122,891,190 | **8.626** | **14.247** | **81.07%** | **0.00%** | **0.79%** |
| 剪枝二维码 · SRAM-only（双口 AXI） | 122,891,190 | 8.650 | 14.207 | 80.84% | 6.12%（SRAM） | 0.40% |
| 反例 · SRAM-only 模型滞留 Flash | 122,891,190 | 40.559 | 3.030 | 17.24% | 95.33% | 84.03% |

![二维码部署模式与实板性能](reports/we2_titan_style_figures/we2-qrcode-mode-performance.png)

二维码部署模式与实板性能，包含 MAC 有效率、片外阻塞率与推理耗时

- **两步瓶颈演变**：第一步剪枝将计算量缩减 62.5%，耗时降至 13.599 ms，但因权重仍驻留 Flash XIP，有效算力仅从 8.601 微增至 9.037 GMAC/s，片外 AXI1 阻塞仍占 59.99%；第二步将模型搬入片上 SRAM 并由全单口 AXI0 取数后，片外阻塞归零，算术强度达到 **22.74 MAC/B**（超出片上 SRAM 屋顶拐点 8.0 MAC/B 近 3 倍），实测有效算力升至 **14.247 GMAC/s**（占网络卷积结构有效上限的 81.1%），由 Flash 访存受限明确转入**计算受限**。
- **反例复盘**：若仅更新固件而错误将 `Sram_Only` 编译产物留置外部 Flash 通过 XIP 执行，由于命令流假定权重具备片上高带宽而未保留缓冲余量，AXI1 读总数会从 Shared-SRAM 的 0.380 MB 暴增 4.48 倍至 1.700 MB（212,529 beats），导致 95.33% 阻塞与 40.559 ms 耗时退化。

### 带宽实测与推理读流量

通过独立 `we2_membw` 固件在 400 MHz 主频、无 L1 缓存干扰的 512 KiB 冷区间上直接测算片上存储与外置 Flash 基准（`12021737` `membw.csv`），同时由各模型 4 组轮询 PMU 实测读取与写入拍数反推实际总线流量：

| 模式 | AXI0 读（beats / MB/s） | AXI0 写（beats / MB/s） | AXI1 读（beats / MB/s） | AXI1 数据位置 |
| --- | ---: | ---: | ---: | --- |
| Pose（Flash） | 3,635,141 / 263.911 | 1,805,889 / 131.107 | 422,928 / 30.705 | 外部 Flash |
| 未剪枝二维码（Flash） | 1,935,297 / 406.725 | 546,476 / 114.848 | 151,156 / 31.767 | 外部 Flash |
| 剪枝二维码（Flash） | 508,380 / 299.069 | 188,134 / 110.675 | 47,465 / 27.923 | 外部 Flash |
| 剪枝二维码（SRAM-only，AXI0 单口） | 508,773 / 471.851 | 166,808 / 154.703 | 0 / 0.000 | —（全部合并入 AXI0） |
| 剪枝二维码（SRAM-only，双口 AXI） | 296,244 / 273.983 | 166,808 / 154.273 | 212,529 / 196.559 | 片上 SRAM |
| 反例 · SRAM-only 模型滞留 Flash | 296,244 / 58.432 | 166,808 / 32.902 | 212,529 / 41.920 | 外部 Flash |

![片上 SRAM 与外置 Flash 实测带宽及延迟](reports/we2_titan_style_figures/we2-storage-bandwidth.png)

片上存储与外置 Flash 实测带宽及延迟汇总（含 32 位展开拷贝与 Newlib memcpy 对比）

推理流量按 `读 beats × 8 B ÷ NPU 时间` 计算。剪枝 SRAM-only 在单口（AXI0 读 508,773 beats）与双口（AXI0 296,244 + AXI1 212,529 = 508,773 beats）下总读拍数完全一致；合并走单口 AXI0 平均带宽 **626.554 MB/s**（读 471.851 + 写 154.703 MB/s），不足 3.2 GB/s 物理总线峰值的 20%，且较双口模式略快 0.024 ms。

## 内存占用

![运行内存与模型存放](reports/we2_titan_style_figures/we2-memory-footprint.png)

片上主系统 SRAM 实占分项，以及外部 QSPI Flash 上的固件与模型原件

| 内存项目（B） | Pose（Flash） | 未剪枝二维码（Flash） | 剪枝二维码（Flash） | 剪枝二维码（SRAM-only） |
| --- | ---: | ---: | ---: | ---: |
| 外部 Flash · 固件映像（0x000000 起） | 335,872 | 335,872 | 335,872 | 335,872 |
| 外部 Flash · 模型原件（0x3BB000 起） | 3,377,184 | 1,211,904 | 361,008 | 357,680 |
| 片上 SRAM · 模型副本（含 32 B 对齐） | 0 | 0 | 0 | 357,696 |
| 片上 SRAM · NPU 张量 arena（实测使用） | 1,137,024 | 471,968 | 185,712 | 185,024 |
| 片上 SRAM · NPU 张量 arena（代码预留） | 1,310,720 | 655,360 | 327,680 | 327,680 |
| 片上 SRAM · OV5647 QVGA 摄像头缓存 | 249,700 | 249,700 | 249,700 | 249,700 |
| 片上 SRAM · 二级 Bootloader 固定保留 | 126,976 | 126,976 | 126,976 | 126,976 |
| **片上 SRAM · 有效实占总计** | **1,513,700 B / 1,478.22 KiB** | **848,644 B / 828.75 KiB** | **562,388 B / 549.21 KiB** | **919,380 B / 897.83 KiB** |
| **片上 SRAM · 预留总计（含 arena 余量）** | **1,687,396 B / 1,647.85 KiB** | **1,032,036 B / 1,007.85 KiB** | **704,356 B / 687.85 KiB** | **1,062,052 B / 1,037.16 KiB** |
| 片上 ITCM · 实时固件代码段（上限 256 KiB） | 138,468 | 136,864 | 137,108 | 137,464 |
| 片上 DTCM · 静态数据 + 180 KiB 堆 + 12 KiB 栈 | 240,672 | 240,540 | 241,400 | 241,496 |

### SRAM-only 片上 SRAM 分项

| SRAM-only 分项 | 占用（含对齐 / 实占） | 包含内容 |
| --- | --- | --- |
| 模型编码权重及数据 | 305,808 B / 298.64 KiB | Vela 编码压缩后权重（原始权重 773,712 B） |
| 模型 FlatBuffer 元数据与命令流 | 51,872 B / 50.66 KiB | 模型文件内其余头部与调度流，以上两项合计 357,680 B |
| 模型副本 32 B 对齐填充 | 16 B / 0.02 KiB | 启动搬运区按 32 字节向上对齐至 357,696 B（`0x3401F000` 起） |
| NPU 张量 arena | 185,024 B 实占 / 327,680 B 预留 | 输入、输出及中间激活张量共用此区 |
| OV5647 QVGA 摄像头缓存 | 249,700 B / 243.85 KiB | 320×240 RGB 三平面 230,400 B + JPEG 缓冲 19,200 B + 控制块 100 B |
| 二级 Bootloader 保留区 | 126,976 B / 124.00 KiB | `0x34000000 ~ 0x3401F000`，由启动引导占用 |
| **主系统 SRAM · 实占 / 预留合计** | **919,380 B 实占 / 1,062,052 B 预留** | **总物理空间 2,097,152 B（2,048 KiB），仍剩余 1,010.8 KiB 可用池空间** |

外部 16 MiB Flash 通过固定偏移 `0x3BB000` 存放独立量化模型，SRAM-only 在初始化阶段调用 8 路展开的 `CopyWords32`（25.59 MB/s）一次性将 357,680 B 模型搬运至 `0x3401F000` 处的片上 SRAM，耗时 **13.979 ms** 并执行 L1 D-Cache 清洗。若沿用 GCC 新版精简标准库 `std::memcpy`，逐字节循环仅能达到 2.03 MB/s（耗时约 176 ms）。

SRAM-only 模式的模型副本加实测 NPU 张量 arena 为 **542,704 B（529.98 KiB）**，全部置于 `SRAM0 + SRAM1`；固件指令代码（137,464 B）与静态数据/堆栈（241,496 B）完全独立驻留于各 256 KiB 的 ITCM 与 DTCM 中，未占用主系统 SRAM 空间。16 MiB 外部 Flash 在放置完固件与剪枝模型后仍剩余约 11.93 MiB。

## 原始记录

工程脚本与源码位于当前工作区 `/home/mokuroo/documents/himax_test`，实板串口原始日志及结构化 CSV 归档于 `artifacts/board-yolo/measurements/`：

- `12021702/pose.log`、`12021702/qrcode.log`、`12021702/qrcode-pruned.log`（固定输入单帧拆解与 4 组 PMU 轮询）
- `12021737/qrcode-pruned-sram/20261202-173853/`（SRAM-only 单口 AXI0 与双口 AXI 启动搬运及 PMU 对照）
- `12021737/qrcode-pruned-sram/20261202-173937/`、`pose/20261202-174739/`、`qrcode/20261202-174449/`（OV5647 QVGA 实时端到端 `performance.csv` 与 `pmu.csv`）
- `12021737/qrcode-pruned/20261202-174225/`（反例对照：`Sram_Only` 模型滞留 Flash 跑 XIP）
- `12021737/membw/20261202-174048/membw.csv`（400 MHz 片上存储与 QSPI Flash 带宽/延迟微基准）

计时钩子、PMU 轮询与 `CopyWords32` 见 [experiment.hpp](scripts/board-yolo/experiment.hpp)，工程构建覆写见 [prepare.py](scripts/board-yolo/prepare.py)，SRAM-only 入口见 [we2_fixed_qrcode_pruned_sram.cpp](scripts/qrcode-pruned-sram/we2_fixed_qrcode_pruned_sram.cpp)，链接内存窗口见 [TFLM_yolov8_pose_S_only.ld](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_pose/TFLM_yolov8_pose_S_only.ld)。

同平台深度剖析与完整补充附图见 [WE2_BENCHMARK_REPORT.md](WE2_BENCHMARK_REPORT.md)。
