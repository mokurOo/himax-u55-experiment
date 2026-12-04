# Himax WE2｜存储实测与二维码 NPU 性能

基于 2026-12-02 已有实板记录整理；2026-12-03 重新核对原始日志、CSV、代码和 ELF 并重绘。平台为 Grove Vision AI V2 / Himax WE2，Cortex-M55 与 Ethos-U55-64 均为 400 MHz。本次没有重烧固件或产生新一轮实测。

> 
剪枝二维码权重搬入 SRAM 后，纯 NPU 耗时为 **8.626 ms**；相同剪枝模型任务的 Flash 部署为 **13.599 ms**，耗时降低 **36.6%**。常驻模型副本含对齐 **349.31 KiB**，arena 实用 **180.69 KiB**，两项合计 **530.00 KiB**。这不是整机 SRAM 峰值；历史固件 arena 仍预留 320 KiB。


## 1. 芯片与板子的 SRAM / Flash 实际性能

![we2-storage-benchmark](we2-storage-benchmark.png)

| 测试通路 | 已有实测 | 含义与边界 |
| --- | --- | --- |
| CPU → 主系统 SRAM，512 KiB 冷区间顺序读 / 写 | **672.41 / 533.15 MB/s** | 32 位展开访问，缓冲远大于 32 KiB L1 D-Cache；对应测试代码与缓存处理 |
| SRAM → SRAM，32 位展开拷贝 | **510.36 MB/s** | 包含读写；标准 memcpy 为 122.98 MB/s，反映实现差异 |
| SRAM，64 B 指针追逐 | **20.0 ns / 次，8 cycles** | 依赖访问链上的 CPU 可见延迟，不等于 NPU AXI 延迟 |
| CPU → QSPI Flash XIP，512 KiB / 1 MiB 顺序读 | **26.22 MB/s** | CPU 32 位读取路径 |
| Flash → SRAM，32 位展开拷贝 | **25.80 MB/s** | 标准 memcpy 仅 2.03 MB/s；部署采用 CopyWords32 |
| Flash XIP，64 B / 4 KiB 跨步随机读取 | **约 600 ns / 次，240 cycles** | 与 SRAM 指针追逐访问方法不同，不能直接当成相同总线负载 |
| NPU → SRAM-only，模型推理期间 AXI0 读 / 写 | **471.851 / 154.703 MB/s** | 合计 626.554 MB/s；由 PMU beats × 8 B / NPU 耗时折算，为该模型负载均值 |
| NPU → Flash，二维码 Shared 模式 | **27.923–31.767 MB/s** | 剪枝 / 未剪枝推理全时窗读带宽 |
| Flash PMU 有效传输窗口推算 | **约 45.9–47.6 MB/s** | 从流量和请求阻塞推算，不能与独立持续带宽测试或器件额定值混为一谈 |

主系统 SRAM 窗口为 **[0x34000000, 0x34200000)**，共 2,048 KiB；前 124 KiB 为 Bootloader 固定保留，应用池为 **[0x3401F000, 0x34200000)**，共 1,924 KiB。另有 ITCM / DTCM，各 256 KiB，下面单独统计。

板载 QSPI Flash 为 **16 MiB**，XIP 基址 0x3A000000。日志记录控制器 qspi_hz=200000000，但 **qspi_sck_hz=0**，因此该日志不能证明线上 SCK 为 200 MHz；Flash 器件额定速度也不能替代板级实测。本页不以器件理论峰值作为实测性能。**Flash 写入、擦除和耐久未测**，当前数据只回答运行读性能。

## 2. 二维码模型的 NPU 耗时

![we2-qr-performance](we2-qr-performance.png)

| 配置 | 输入与计算量 | NPU ACTIVE cycles | NPU 壁钟 | Invoke 壁钟 | Invoke 内 CPU 其余时间 |
| --- | --- | --- | --- | --- | --- |
| 未剪枝 · Flash Shared | 256×256 灰度 INT8；327.418M MAC | 15,225,977 | **38.066 ms** | 43.317 ms | 约 5.250 ms |
| 剪枝 · Flash Shared | 192×160 灰度 INT8；122.891M MAC | 5,439,312 | **13.599 ms** | 13.753 ms | 约 0.153 ms |
| 剪枝 · SRAM-only / AXI0 | 同一剪枝源模型，Sram_Only 重新编译 | 3,449,959 | **8.626 ms** | 8.747 ms | 约 0.120 ms |

**NPU 壁钟**由 ethosu_inference_begin/end 钩子包裹，包含推理期间的存储等待，不包含摄像头、预处理、后处理或开机模型搬运。PMU NPU_ACTIVE 与其近似吻合，但两者是独立口径，钩子和计数器启停存在微小差异。**Invoke 已包含 NPU，图中两条柱不能相加。**

剪枝 Flash → 剪枝 SRAM-only 是同源模型任务的部署对照；Vela 编译模式及权重位置共同变化。未剪枝 → 剪枝还改变了输入尺寸、网络和输出类型，耗时减少不能全部归因于剪枝，更不能由这张性能表推断检测精度。

| NPU 指标 | 未剪枝 Flash | 剪枝 Flash | 剪枝 SRAM-only / AXI0 |
| --- | --- | --- | --- |
| MAC_ACTIVE / NPU_ACTIVE | 46.06% | 51.42% | 81.07% |
| AXI1 读请求阻塞 / NPU_ACTIVE | 65.98% | 59.99% | 0.00% |
| 权重解码等待源端 / NPU_ACTIVE | 1.55% | 34.85% | 0.79% |
| 有效吞吐，MACs / NPU 时间 | 8.601 GMAC/s | 9.037 GMAC/s | 14.247 GMAC/s |

这些事件可能重叠，不按堆叠图相加。81.07% 是硬件活跃周期比例，不是 25.6 GMAC/s 理论峰值的利用率；14.247 / 25.6 约为 55.7%。PMU 支持“搬入 SRAM 后 Flash 等待明显解除”的判断；仅凭平均带宽低于 AXI 理论峰值，不能证明所有片上访存瓶颈已经消失。

## 3. 二维码 SRAM 占用：实用、容量与峰值分别看

![we2-qr-sram](we2-qr-sram.png)

### 相机性能固件的主系统 SRAM

以下统计适用于 perf 相机固件，不把 fixed 的内置样图叠加进来。相机缓冲是已分配容量，arena_used_bytes 是解释器分配器用量；均不冒充整机瞬时峰值。

| 分项（B） | 未剪枝 Flash | 剪枝 Flash | 剪枝 SRAM-only |
| --- | --- | --- | --- |
| 模型副本（32 B 对齐） | 0 | 0 | **357,696** |
| TFLM arena 实用 | **471,968** | **185,712** | **185,024** |
| TFLM arena 历史预留容量 | 655,360（640 KiB） | 327,680（320 KiB） | 327,680（320 KiB） |
| 相机缓冲分配容量 | 249,700 | 249,700 | 249,700 |
| Bootloader 固定保留 | 126,976 | 126,976 | 126,976 |
| 上图已知分项合计（含 Bootloader） | **848,644 / 828.75 KiB** | **562,388 / 549.21 KiB** | **919,396 / 897.85 KiB** |
| 按 arena 容量计算的窗口占位（含 Bootloader） | 1,032,036 / 1,007.85 KiB | 704,356 / 687.85 KiB | 1,062,052 / 1,037.16 KiB |
| 相对 2,048 KiB 窗口的容量余量 | 1,040.15 KiB | 1,360.15 KiB | 1,010.84 KiB |

- 相机 249,700 B = RGB 平面 230,400 B + JPEG 缓冲 19,200 B + 控制块 100 B。
- SRAM-only 模型文件为 357,680 B：编码权重 305,808 B、其余元数据与命令流 51,872 B；分配时加 16 B 对齐。模型副本 + arena 实用为 **542,720 B（530.00 KiB）**。旧版合计漏了这 16 B，本版修正。
- arena 内含输入、输出、中间张量及复用的 NPU scratch，**不另加一份 Vela scratch**。目前没有独立 scratch 高水位，也没有证明这些分项构成整机同时峰值。
- 当前剪枝性能固件要求预留 **192 KiB**；与历史 320 KiB 不同。本次只重整报告，没有重编验证。SRAM-only 相对已有 arena 实用量仅余 **11.31 KiB**，剪枝 Flash 余 **10.64 KiB**，须经初始化及实际运行验证后才能更新交付容量和余量。

### ITCM / DTCM 与 fixed 样图另列

本次直接核对 SRAM-only 的 perf/firmware.elf：

| 地址窗口 / 项目 | 链接或文件数据 | 测量状态 |
| --- | --- | --- |
| ITCM，[0x10000000, 0x10040000) | 代码、向量和相关表合计 **137,464 B（134.24 KiB）**；余量 124,680 B | ELF 链接占用 |
| DTCM，[0x30000000, 0x30040000) | 静态段及对齐至 heap 起点 **44,888 B（43.84 KiB）** | 含 rodata 22,780 B、data 1,316 B、bss 20,784 B 及 8 B 对齐 |
| DTCM heap | **184,320 B（180 KiB）** | 预留；**未测运行高水位** |
| DTCM stack | **12,288 B（12 KiB）** | 预留；**未测运行高水位** |
| DTCM 总占位 / 链接余量 | **241,496 B / 20,648 B** | 不能称为实测使用或峰值 |
| fixed 固件内置参考图 | **30,720 B（30 KiB）**，.algo 位于 0x3401F000 | 占主系统 SRAM；perf 无此段，不与相机预算混用 |

fixed 模型副本地址为 **0x34026800**，perf 为 **0x3401F000**。两种模式内存布局不同，不能把 fixed 耗时表中的地址与 perf 相机预算拼成一份“完整实测”。

## 4. Flash 容量、文件载荷与启动搬运

![we2-qr-flash](we2-qr-flash.png)

| 配置 | 独立模型文件 | CRC32 | 固件文件（perf / preview） | 两份文件载荷合计 |
| --- | --- | --- | --- | --- |
| 未剪枝 Flash | 1,211,904 B（1,183.50 KiB） | 0b61c062 | 335,872 B（328 KiB） | 1,547,776 B |
| 剪枝 Flash | 361,008 B（352.55 KiB） | e1371171 | 335,872 B（328 KiB） | 696,880 B |
| 剪枝 SRAM-only | 357,680 B（349.30 KiB） | cf157e4f | 335,872 B（328 KiB） | 693,552 B |

模型槽偏移 **0x3BB000**，映射地址 **0x3A3BB000**；固件和模型分开烧写。图中只画文件载荷，固件末尾至模型槽之间 **3,492 KiB** 不算有效数据。模型槽尾部到 16 MiB 边界的余量约为 11.11 / 11.93 / 11.93 MiB，不能把这段尾部余量等同于全部可重分配空间。

SRAM-only 启动搬运 357,680 B 耗时 **13.979 ms**，随后清洗 D-Cache；Flash 模型原件保留。模型副本占 SRAM，Flash 原件占 Flash，这是两个物理副本。固件本身运行于 ITCM / DTCM；不能把此部署称为“CPU 代码 Flash XIP”。

## 5. 补充对照与摄像头结果

| 配置 | NPU / Invoke | 说明 |
| --- | --- | --- |
| SRAM-only 双口访问 SRAM | 8.650 / 8.771 ms | AXI0 读 296,244 + AXI1 读 212,529 = 508,773 beats，与单口读总量一致；0.024 ms 差异缺少重复独立实验，暂不当作显著优势 |
| 反例：Sram_Only 编译模型仍留 Flash | NPU 40.559 ms | AXI1 阻塞 95.33%，权重解码等待 84.03%；“编译模式名”不能证明权重实际驻留 SRAM |
| Pose Flash，224×224 RGB FP32 | 110.193 / 127.951 ms | 作为平台补充，非二维码同任务对照；模型 3,377,184 B，arena 1,137,024 B / 1,310,720 B 预留 |

相机 perf 的已有结果：未剪枝二维码 **124.89 ms / 8.007 FPS**；剪枝 SRAM-only **62.40 ms / 16.024 FPS**；剪枝 Flash 未单独测实时流。SRAM-only 的 wait 39.789 ms、预处理 13.408 ms、Invoke 8.752 ms、后处理 0.448 ms。端到端包含 OV5647 与串行重触发等待，**16 FPS 不是 NPU 极限**；8.626 ms 的倒数约 115.9 次/s 也不是相机系统的实测 FPS。

## 6. 原始证据与复现定位

工程：/home/mokuroo/documents/himax_test。原始 UART / CSV 均在 artifacts/board-yolo/measurements：

| 证据 | 相对路径 |
| --- | --- |
| 固定输入 Flash 三模型 | 12021702/pose.log、qrcode.log、qrcode-pruned.log |
| SRAM-only 固定输入 / 双口对照 | 12021737/qrcode-pruned-sram/20261202-173853/serial.log |
| SRAM-only 相机 400 帧 | 12021737/qrcode-pruned-sram/20261202-173937/performance.csv、pmu.csv |
| 未剪枝相机 | 12021737/qrcode/20261202-174449/ |
| Pose 相机 | 12021737/pose/20261202-174739/ |
| 错误驻留 Flash 反例 | 12021737/qrcode-pruned/20261202-174225/ |
| 存储微基准 | 12021737/membw/20261202-174048/membw.csv |

计时 / PMU / CopyWords32：scripts/board-yolo/experiment.hpp；构建覆盖：prepare.py；SRAM-only 入口：scripts/qrcode-pruned-sram/we2_fixed_qrcode_pruned_sram.cpp；固件配对与校验：scripts/board-yolo/package.py。FVP 的 comparison.json 记录剪枝两种编译模式与主机参考 max_abs_int8_diff=0；这是现有仿真证据，不替代实板全输出一致性或检测精度验证。

更完整的平台历史分析见父报告：[261203-Himax实机部署](https://www.notion.so/42be7d012ed68127819bd5d10b916931)。父页尚保留原分析口径，本子页已按原始证据澄清容量、峰值、固定输入与相机布局。附件 MPS4 报告只借用视觉风格，不混入其 Ethos-U85 / DDR / Flash 测量值。
