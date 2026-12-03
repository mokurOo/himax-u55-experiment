# Himax WE2（Grove Vision AI V2）实板存储基准与模型推理效率分析报告

> 测试平台：Seeed Grove Vision AI Module V2（Himax WE2 HX6538，Cortex-M55 + Ethos-U55-64 @ 400 MHz，OV5647 QVGA 摄像头，16 MiB W25Q128JW Quad XIP Flash）
> 数据来源：12021702 归档（固定输入、PMU 组轮询与基础访存）及 12021737 归档（端到端实时摄像头、SRAM-Only 全模式、32 位拷贝基线）

---

## 一、平台核心存储基准与模型效率摘要

### 1.1 主系统 SRAM 与片外 QSPI Flash 基准（纯数据与理论上限）

| 存储层级 | 物理容量与地址区间 | 实测持续带宽（400 MHz） | 实测单次访问延迟 | 调研理论值（规格书 / 总线计算） |
| :--- | :--- | :--- | :--- | :--- |
| **主系统 SRAM0 + SRAM1** | 2,048 KiB（1,924 KiB 应用可用，0x34000000 起） | CPU 512 KiB 冷顺序读 672.41 MB/s / 写 533.15 MB/s；32 位对拷 510.36 MB/s；标准 memcpy 122.98 MB/s | 64B 步长随机指针追逐 20.0 ns（8.0 cyc） | HX6538 标称芯片级片上聚合带宽最高 15 GB/s；Ethos-U55 单 64-bit AXI0 端口 @ 400 MHz 理论峰值 3.2 GB/s；Cortex-M55 单 32-bit 端口理论上限 1.6 GB/s；内部总线具体等待周期理论值未调研到 |
| **片外 QSPI Flash（W25Q128JW）** | 16 MiB（XIP 映射 0x3A000000 起） | CPU 32 位顺序读 26.22 MB/s；Flash 至 SRAM 32 位搬运 25.80 MB/s；标准 memcpy 2.03 MB/s；NPU AXI1 突发峰值约 47.5 MB/s | 顺序读 152.5 ns（61 cyc/4B）；跨步随机读 600.0 ns（240 cyc/次） | W25Q128JW 芯片本身支持最高 133 MHz Quad SPI（66.5 MB/s）；受 WE2 主控 QSPI 接口 0.9 V 下最高 100 MHz 四线规格约束，板级理论持续传输峰值为 50.0 MB/s（0.8 V 降频模式下为 50 MHz / 25.0 MB/s）；XIP 随机访问等待周期理论值未调研到 |

**简要测试方法**：

- 测试代码独立编译并运行于 400 MHz（QSPI 控制器时钟 200 MHz），以 Cortex-M55 SysTick 精确计时，取多轮均值（详情见 7.1 节源码归档）。
- **冷区间顺序读写**：选用远超 32 KiB L1 D-Cache 容量的 512 KiB 缓冲区（SRAM 测试前执行整块 L1 缓存无效化），使用 8 路展开的 32 位整型读累加（SeqRead32）与写入（SeqWrite32）统计持续吞吐。
- **随机延迟**：SRAM 采用 64 字节步长指针追逐链表消除硬件预取与乱序并行，实测每次解引用周期；QSPI Flash XIP 采用 64 字节与 4 KiB 跨步单字读取测算每次阻塞延迟。
- **NPU 突发带宽推算**：通过 Ethos-U55 硬件 PMU 统计 AXI1 读数据拍数与读请求阻塞周期，按有效传输窗推算（3.383 MB / 约 71 ms）。

### 1.2 各模型 SRAM 占用、纯 NPU 与端到端效率摘要

> 注：本表仅列出主系统 SRAM（SRAM0 + SRAM1）占用、纯 NPU 核心效率及摄像头实测端到端帧率；完整硬件指标、ITCM/DTCM 占用及对照反例见第七节补充与备注。

| 模型与部署配置 | 主系统 SRAM 实占 / 总分配 | 纯 NPU 耗时与理论帧率（芯片核心算力） | 端到端单帧周期与实测帧率（含 OV5647 采集） |
| :--- | :--- | :--- | :--- |
| **手部关键点 Pose（Shared-SRAM）** | Arena 1,110.4 KiB / 应用分配 1,523.9 KiB | 110.23 ms（9.07 FPS） | 187.37 ms（5.34 FPS） |
| **未剪枝二维码（Shared-SRAM）** | Arena 460.9 KiB / 应用分配 883.9 KiB | 38.07 ms（26.27 FPS） | 124.89 ms（8.01 FPS） |
| **剪枝二维码（Shared-SRAM）** | Arena 181.4 KiB / 应用分配 563.9 KiB | 13.60 ms（73.53 FPS） | —（未单独运行实时相机流） |
| **剪枝二维码（SRAM-Only，AXI0 单口）** | **模型 349.3 KiB + Arena 180.7 KiB / 应用分配 913.2 KiB** | **8.63 ms（115.93 FPS）** | **62.40 ms（16.02 FPS）** |

---

## 二、片上 SRAM 与片外 Flash 分用途空间占用

### 2.1 主系统 SRAM（SRAM0 + SRAM1 = 2,048 KiB）占用明细

![主系统 SRAM 分用途空间占用](reports/we2_benchmark_figures/fig1_sram_only_breakdown.png)

主系统 SRAM（共 2,048 KiB）起始 124 KiB 由二级 Bootloader 固定保留，剩余 1,924 KiB 供应用程序按需分配：

- **摄像头固定缓冲占用**：OV5647 在 QVGA 实时运行下需分配 243.85 KiB（包含 320×240 RGB 平面缓冲 230,400 B、JPEG 缓冲 19,200 B 与控制块 100 B）。
- **模型运行时与权重占用**：
  - Pose 模型仅张量区（TFLM Arena）即实占 1,110.38 KiB（预留 1,280 KiB），总分配达 1,523.9 KiB，空闲余量仅 400.1 KiB，无法再容纳其 3.22 MiB 模型权重。
  - 剪枝版二维码在 SRAM-Only 模式下将模型权重（349.30 KiB / 357,680 B）与运行时 Arena（实占 180.69 KiB / 185,024 B，预留 320 KiB）全部放入主 SRAM，在保留完整 QVGA 摄像头缓冲的前提下，主系统 SRAM 依然剩余 1,010.8 KiB（超过一半的应用空间空闲）。

### 2.2 片外 16 MiB QSPI Flash 分区布局

![16 MiB 片外 QSPI Flash 分区布局与各模型空间占用](reports/we2_benchmark_figures/fig2_flash_memory_breakdown.png)

- **固件与模型槽隔离**：0x000000 起存放 Bootloader 与应用程序映像，perf/preview 固件打包体积固定为 328 KiB（335,872 B）；偏移 0x3BB000（3,820 KiB）起存放独立量化模型。
- **Flash 余量统计**：剪枝二维码模型（349.3 至 352.6 KiB）、未剪枝二维码（1,183.5 KiB）与 Pose 模型（3,298.0 KiB）部署后，16 MiB Flash 尾部仍分别空闲 11.93 MiB、11.11 MiB 与 9.05 MiB。

---

## 三、单次模型推理（Invoke）CPU / NPU 拆分与仿真对照

![单次模型推理 Invoke CPU 与 NPU 耗时拆分与 FVP 仿真对照](reports/we2_benchmark_figures/fig3_invoke_cpu_npu_fvp.png)

单次推理（Invoke）反映芯片在纯推理阶段的算力与数据供给效率，不受外设摄像头节拍影响，是同类硬件平台横向评估的核心基准：

- **CPU 量化与反量化开销**：
  - Pose 模型由于输入、输出均保留 FP32 张量，Invoke 内部在 NPU 之外额外产生了 12.44 ms CPU 前序量化与 5.32 ms 后序反量化（CPU 共占 Invoke 的 13.9%）。
  - 未剪枝二维码输入已量化为 INT8，但 4 个检测输出张量仍含反量化算子，占用 4.92 ms CPU 时间（占 12.1%）。
  - 剪枝二维码采用全 INT8 输入输出契约，CPU 前后调度与处理合计压缩至 0.12 ms（SRAM-Only 下仅占 1.4%）。
- **纯 NPU 耗时对比理论下限与 FVP 仿真**：
  - 按 400 MHz、每周期 64 次 MAC 计算，Pose、未剪枝二维码与剪枝二维码的理论算力下限分别为 23.01 ms、12.79 ms 与 4.80 ms。
  - 权重位于 Flash 时，实板纯 NPU 耗时分别为 FVP 仿真的 1.98 倍（Pose 110.19 ms）、1.77 倍（未剪枝 38.07 ms）与 1.57 倍（剪枝 Shared 13.60 ms）。
  - 剪枝模型采用 SRAM-Only 单口 AXI0 后，实板纯 NPU 耗时降至 **8.626 ms（115.9 FPS）**，Invoke 总耗时降至 **8.747 ms（114.3 FPS）**，优于 Corstone-300 FVP 默认 SRAM 时序仿真的 9.42 ms 与 Vela 编译器估算的 9.65 ms。

---

## 四、端到端单帧耗时与 OV5647 摄像头节拍影响

![端到端单帧分阶段耗时与 OV5647 摄像头帧节拍分布](reports/we2_benchmark_figures/fig4_e2e_pipeline_breakdown.png)

端到端数据来自连续 300 至 700 帧实板摄像头实时流测试，用于说明板级外设接入后的系统级表现：

- **OV5647 帧节拍对齐效应**：在当前 QVGA 配置下，OV5647 传感器硬件输出固定帧节拍约为 **31.22 ms（约 32 FPS）**。由于固件主循环采用「等待帧就绪 → 预处理 → 推理 → 后处理 → 重新触发下一帧采集」的串行顺序，每帧端到端周期必须对齐至 31.22 ms 的向上整数倍：
  - **手部关键点 Pose**：计算合计 156.20 ms，对齐至 6 × 31.23 ms = 187.37 ms（实测 5.34 FPS）。
  - **未剪枝二维码**：计算合计 68.44 ms，对齐至 4 × 31.22 ms = 124.89 ms（实测 8.01 FPS）。
  - **剪枝二维码（SRAM-Only）**：纯计算合计仅 **22.61 ms**（CPU 预处理 13.41 ms + 模型推理 8.75 ms + 检测后处理 0.45 ms），已小于单个 31.22 ms 摄像头周期；但由于计算完成后才重触发传感器采集，错过当前节拍后需等待下一帧到来（wait 阶段占 **39.79 ms**，占比 63.8%），因此端到端实测周期锁定在 2 × 31.20 ms = 62.40 ms（**16.02 FPS**）。
- **口径区分**：摄像头 31.2 ms 节拍仅限制连接了串行传感器的端到端循环周期；前文第三节中的 **单次推理（8.75 ms / 114.3 FPS）与纯 NPU 耗时（8.63 ms / 115.9 FPS）均完全独立于摄像头输出节拍**，可直接用于跨芯片计算效能横向对比。

---

## 五、二维码模型瓶颈剖析：硬件性能计数器与屋顶线模型

为剥离模型尺寸与精度差异、清晰定位「访存受限」与「计算受限」的边界条件，本节仅以同任务的 **三组二维码模型配置** 进行两步对照剖析。

### 5.1 硬件性能计数器（PMU）拆解：剪枝与全片上部署的两步效果

![二维码三组模型 NPU 耗时、有效算力与硬件 PMU 停顿对照](reports/we2_benchmark_figures/fig5_qrcode_pmu_bottleneck.png)

通过对比图 5 中的三组测量结果，可以观察到两步变化存在本质区别：

1. **第一步（未剪枝 Flash XIP → 剪枝 Flash XIP）：仅缩小了总计算量，未解除带宽瓶颈**
   - 剪枝后网络乘加运算量（MACs）从 3.274 亿次降至 1.229 亿次（减少 62.5%），纯 NPU 耗时相应由 38.07 ms 缩短至 13.60 ms；但实测有效算力仅从 **8.60 GMAC/s 微增至 9.04 GMAC/s**，64 路 MAC 单元活跃率仅从 46.1% 升至 51.4%。
   - 硬件 PMU 显示片外 Flash 通道（AXI1）的请求阻塞依然高达 **60.0%**，且剪枝压缩后每层计算时间更短，反而使权重解码器（WD）等待源端数据的周期比例从 1.55% 暴露上升至 **34.85%**。
2. **第二步（剪枝 Flash XIP → 剪枝 SRAM-Only）：解除带宽瓶颈，释放计算单元**
   - 将 349.3 KiB 权重常驻片上 SRAM 并由单口 AXI0 统一取数后，片外 AXI1 流量与阻塞同时降至 **0.0%**，权重解码等待由 34.85% 降至 **0.79%**。
   - 纯 NPU 耗时进一步由 13.60 ms 降至 **8.63 ms**，实测有效算力提升至 **14.25 GMAC/s**，MAC 有效计算率达到 **81.1%**（剩余约 16.8% 为片上 AXI0 特征图与权重读写仲裁及累加器切换固有停顿）。

### 5.2 屋顶线模型（Roofline）定量判定

![Ethos-U55-64 屋顶线模型瓶颈定性分析——二维码三组模型](reports/we2_benchmark_figures/fig6_qrcode_roofline_zh.png)

图 6 按各模式实际依赖的存储通路建立了对应的屋顶线模型（Ethos-U55-64 @ 400 MHz 理论算力顶板为 25.6 GMAC/s，考虑本网络各卷积层通道与步长形状的 64 路几何折算上限约为 17.6 GMAC/s）：

- **左图（片外 Flash 通道屋顶线，带宽上限 47.5 MB/s）**：未剪枝二维码（Flash 算术强度 271 次乘加/字节，8.60 GMAC/s）与剪枝 Shared-SRAM（Flash 算术强度 323 次乘加/字节，9.04 GMAC/s）两点均位于 47.5 MB/s 斜坡下方紧邻上限处，表明**只要权重留存在片外 Flash XIP，即使大幅剪枝，系统仍处于片外访存受限区**。
- **右图（片上 SRAM 通道屋顶线，理论斜坡 3.2 GB/s，带宽/算力拐点 8.0 次乘加/字节）**：剪枝 SRAM-Only 模式下，全部读写均通过片上 AXI0 完成，总数据流量 5.405 MB（读 508,773 拍 + 写 166,808 拍，每拍 8 字节），对应的**算术强度达到 22.74 次乘加/字节**，处于拐点 8.0 右侧近 3 倍位置；实测算力 **14.25 GMAC/s** 已达到该网络结构在 64 路硬件上的 81.1% 几何有效上限。
- **结论判定**：剪枝版模型配合 SRAM-Only 部署在 WE2 上**明确处于计算受限区（Compute-Bound）**，此时片上 SRAM 通道（平均仅使用 626.6 MB/s，不足 3.2 GB/s 峰值的 20%）已不再构成瓶颈。

---

## 六、固件与模型解耦及 SRAM-Only 运行机制

![固件与模型物理地址解耦及 SRAM-Only 启动加载架构](reports/we2_benchmark_figures/fig7_decoupling_and_sram_arch.png)

### 6.1 固件与模型物理地址解耦

PC 端烧录工具将固件映像写入 Flash 0x000000，将编译后的独立模型写入固定偏移 0x3BB000；固件侧直接通过固定的 XIP 内存映射地址 0x3A3BB000 访问模型，从而支持独立替换固件而不重传数 MB 模型文件。

```powershell
# scripts/board-yolo/flash.ps1：固件（0x000000）与独立模型槽（0x3BB000）解耦烧录
$arguments = @(
    '.\xmodem_send.py', '--port', $Port, '--baudrate', '921600',
    '--protocol', 'xmodem', '--file', $image
)
if (!$FirmwareOnly -and (Test-Path '.\model.tflite')) {
    $arguments += @('--model', '.\model.tflite 0x3BB000 0x00000')
}
& $python @arguments
```

```c
// common_config.h 与模型初始化入口：固定模型槽位 XIP 映射
#define YOLOV8_POSE_FLASH_ADDR 0x3A3BB000

constexpr uint32_t kFlashModelAddress = BASE_ADDR_FLASH1_R_ALIAS + 0x3BB000;
```

### 6.2 启动期 32 位展开搬运与 D-Cache 清洗

在模型初始化阶段从主 SRAM 申请 32 字节对齐空间，调用 8 路展开的 32 位读取完成 Flash 至 SRAM 搬运，并执行 L1 数据缓存清洗以确保 NPU 看到最新写入的权重数据：

```cpp
// scripts/board-yolo/experiment.hpp + scripts/qrcode-pruned-sram/we2_fixed_qrcode_pruned_sram.cpp
inline void CopyWords32(void* destination, const void* source, size_t bytes)
{
    auto* dst = reinterpret_cast<uint32_t*>(destination);
    const auto* src = reinterpret_cast<const uint32_t*>(source);
    const size_t words = bytes / 4;
    size_t i = 0;
    for (; i + 7 < words; i += 8) {
        dst[i + 0] = src[i + 0]; dst[i + 1] = src[i + 1];
        dst[i + 2] = src[i + 2]; dst[i + 3] = src[i + 3];
        dst[i + 4] = src[i + 4]; dst[i + 5] = src[i + 5];
        dst[i + 6] = src[i + 6]; dst[i + 7] = src[i + 7];
    }
    for (; i < words; ++i) dst[i] = src[i];
    // ... 处理尾部不足 4 字节部分
}

const uint32_t sramModelAddr = mm_reserve_align((kModelBytes + 31U) & ~31U, 32);
experiment::CopyWords32(reinterpret_cast<void*>(sramModelAddr),
                        reinterpret_cast<const void*>(address), kModelBytes);
hx_CleanDCache_by_Addr(reinterpret_cast<void*>(sramModelAddr),
                       static_cast<int32_t>((kModelBytes + 31U) & ~31U));
__DSB();
```

### 6.3 Ethos-U55 PMU 采样钩子与 AXI0 路由切换

利用强符号钩子在每次 NPU 调度前配置总线路由控制寄存器并轮询四组 PMU 计数器：

```cpp
// scripts/board-yolo/experiment.hpp：Ethos-U55 硬件路由与 PMU 采样
extern "C" void ethosu_inference_begin(struct ethosu_driver* drv, void* /*user_arg*/)
{
    const uint32_t t = experiment::Now();
    if (experiment::npuCalls == 0) experiment::npuFirstStart = t;
    experiment::npuCurrentStart = t;

    volatile uint32_t* qcfgReg = reinterpret_cast<volatile uint32_t*>(BASE_ADDR_APB_U55_CTRL_ALIAS + 0x001CU);
    volatile uint32_t* rcfgReg = reinterpret_cast<volatile uint32_t*>(BASE_ADDR_APB_U55_CTRL_ALIAS + 0x003CU);
    if (experiment::axiMode == 1U) {
        *qcfgReg = 0U;                 // 全走 AXI0 单口
        *rcfgReg = (*rcfgReg & ~0x3U);
    } else {
        *qcfgReg = 2U;                 // AXI1 + AXI0 双口（Sram_Only 默认配置）
        *rcfgReg = (*rcfgReg & ~0x3U) | 3U;
    }
    __DSB();
    ETHOSU_PMU_Enable(drv);
    ETHOSU_PMU_CYCCNT_Reset(drv);
    ETHOSU_PMU_EVCNTR_ALL_Reset(drv);
    for (uint32_t i = 0; i < 4; ++i) {
        ETHOSU_PMU_Set_EVTYPER(drv, i, experiment::kPmuGroups[experiment::activePmuGroup][i]);
    }
    ETHOSU_PMU_CNTR_Enable(drv, ETHOSU_PMU_CCNT_Msk | ETHOSU_PMU_CNT1_Msk |
                                ETHOSU_PMU_CNT2_Msk | ETHOSU_PMU_CNT3_Msk | ETHOSU_PMU_CNT4_Msk);
}
```

### 6.4 端到端串行重触发采样点

```c
// scripts/board-yolo/prepare.py 注入的主循环采集-推理顺序
experiment_mark_frame_ready();           // 记录自上次重触发至本帧就绪的 wait 周期
cisdp_get_jpginfo(&jpeg_sz, &jpeg_addr);
if (cv_yolov8_pose_run(&algoresult_yolov8_pose) != 0) {
    xprintf("WE2_ERROR frame inference stopped\r\n");
    return;
}
experiment_mark_retrigger();             // 当前帧计算完毕后再启动下一帧采集
sensordplib_retrigger_capture();
```

---

## 七、补充与备注

### 7.1 完整硬件存储层级带宽与延迟基准（含 DTCM / L1 D-Cache / 标准 memcpy 对照）

![WE2 全存储层级实测带宽与单次访问延迟基准](reports/we2_benchmark_figures/fig8_we2_membw_full.png)

| 存储层级 | 物理容量与地址区间 | 用途定位 | 实测持续带宽（400 MHz） | 单次访问延迟 |
| :--- | :--- | :--- | :--- | :--- |
| ITCM（指令紧耦合内存） | 256 KiB（0x10000000） | 固件代码段与中断向量表 | 同主频单周期取指 | — |
| DTCM（数据紧耦合内存） | 256 KiB（0x30000000） | 静态常量、系统堆（180 KiB）、栈（12 KiB） | 顺序读 742.19 MB/s / 写 790.92 MB/s；标准 memcpy 133.07 MB/s | 5.05 ~ 5.38 ns（2.02 ~ 2.15 cyc/4B） |
| L1 D-Cache（CPU 缓存） | 32 KiB | 主 SRAM 与 Flash 缓存加速 | 16 KiB 命中读 661.51 MB/s | 6.03 ns（2.41 cyc/4B） |
| 主系统 SRAM0 + SRAM1 | 2,048 KiB（1,924 KiB 应用可用） | 帧缓冲、TFLM Arena、SRAM-Only 权重 | 冷读 672.41 MB/s / 冷写 533.15 MB/s；32 位对拷 510.36 MB/s；标准 memcpy 122.98 MB/s | 64B 随机追逐 20.0 ns（8.0 cyc） |
| 低功耗 SRAM2（CM55S 域） | 384 KiB（0x36000000） | 低功耗协处理器域内存 | 本应用未占用 | — |
| 片外 QSPI Flash（W25Q128JW） | 16 MiB（XIP 0x3A000000 起） | Bootloader、固件与独立模型槽 | CPU 顺序读 26.22 MB/s；Flash→SRAM 32 位 25.80 MB/s；标准 memcpy 2.03 MB/s；AXI1 突发 ~47.5 MB/s | 顺序 152.5 ns（61 cyc）；跨步随机 600.0 ns（240 cyc） |

### 7.2 片上存储完整视图（含 ITCM 256 KiB 与 DTCM 256 KiB）

![WE2 片上存储完整视图（含 ITCM 与 DTCM）](reports/we2_benchmark_figures/fig9_sram_itcm_dtcm_full.png)

- **ITCM（256 KiB）**：perf/preview 实时固件代码段占用 133.7 至 135.2 KiB（约 52.4%），尚余约 121 KiB；fixed 固定张量固件占用约 96.2 至 97.0 KiB。
- **DTCM（256 KiB）**：链接脚本预留系统堆 180.0 KiB 与主栈 12.0 KiB；perf 模式下只读常量与全局变量占用 42.9 至 44.2 KiB（余约 20 KiB），fixed 模式下占用 26.0 至 27.1 KiB（余约 37 KiB）。

### 7.3 各部署方案全指标明细与对照备注

| 方案与模式 | Flash 模型体积 | SRAM 实占 / 总分配（perf） | 端到端帧率与周期 | wait / pre / post | 总 Invoke / 纯 NPU / CPU 量化 | MAC 有效率 | AXI1 阻塞 | 备注说明 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Pose（Shared-SRAM） | 3,298.0 KiB | 1,110.4 / 1,523.9 KiB | 5.34 FPS（187.4 ms） | 31.17 / 28.17 / 0.02 ms | 128.00 / 110.23 / 17.76 ms | 29.7% | 63.5% | 含 FP32 输入量化与 4 路反量化 |
| 未剪枝二维码（Shared-SRAM） | 1,183.5 KiB | 460.9 / 883.9 KiB | 8.01 FPS（124.9 ms） | 56.43 / 23.87 / 1.26 ms | 43.32 / 38.07 / 5.25 ms | 46.1% | 66.0% | 输出含浮点反量化算子 |
| 剪枝二维码（Shared-SRAM） | 352.6 KiB | 181.4 / 563.9 KiB | — | — / 0.05（固定） / 0.59 ms | 13.75 / 13.60 / 0.15 ms | 51.4% | 60.0% | 权重解码等待达 34.9% |
| 反例：SRAM-Only 模型滞留 Flash | 349.3 KiB | — | 8.01 FPS（124.9 ms） | 70.26 / 13.42 / 0.47 ms | 40.72 / 40.56 / 0.16 ms | 17.2% | 95.3% | 错误将无片外缓冲约束编译的权重留置 Flash 跑 XIP，AXI1 读增至 1.70 MB（4.48 倍） |
| 剪枝二维码（SRAM-Only，双口 AXI） | 349.3 KiB | 530.0 / 913.2 KiB | — | — | 8.77 / 8.65 / 0.12 ms | 80.8% | 6.1% | AXI0 + AXI1 同指 SRAM，性能较单口 AXI0 慢 0.024 ms |
| 剪枝二维码（SRAM-Only，单口 AXI0） | 349.3 KiB | 530.0 / 913.2 KiB | 16.02 FPS（62.4 ms） | 39.79 / 13.41 / 0.45 ms | 8.75 / 8.63 / 0.12 ms | 81.1% | 0.0% | 权重与 Arena 合并走 AXI0，开机搬运 357,680 B 耗时 13.98 ms |

---

## 八、附录：归档索引与模型包复现步骤

### 8.1 归档原始数据与脚本索引

- 12021702 固定输入与 PMU 归档：[artifacts/board-yolo/measurements/12021702](artifacts/board-yolo/measurements/12021702)
- 12021737 实板端到端、SRAM-Only 与存储基线归档：[artifacts/board-yolo/measurements/12021737](artifacts/board-yolo/measurements/12021737)
  - 存储微基准原始数据：[membw.csv](artifacts/board-yolo/measurements/12021737/membw/20261202-174048/membw.csv)
  - 剪枝 SRAM-Only 静态模式（单口 vs 双口）：[pmu.csv](artifacts/board-yolo/measurements/12021737/qrcode-pruned-sram/20261202-173853/pmu.csv)、[serial.log](artifacts/board-yolo/measurements/12021737/qrcode-pruned-sram/20261202-173853/serial.log)
  - 剪枝 SRAM-Only 实时性能日志：[performance.csv](artifacts/board-yolo/measurements/12021737/qrcode-pruned-sram/20261202-173937/performance.csv)
  - Pose 实时性能与 PMU：[performance.csv](artifacts/board-yolo/measurements/12021737/pose/20261202-174739/performance.csv)、[pmu.csv](artifacts/board-yolo/measurements/12021737/pose/20261202-174739/pmu.csv)
  - 未剪枝二维码实时性能与 PMU：[performance.csv](artifacts/board-yolo/measurements/12021737/qrcode/20261202-174449/performance.csv)、[pmu.csv](artifacts/board-yolo/measurements/12021737/qrcode/20261202-174449/pmu.csv)
  - 反例对照（Sram_Only 模型滞留 Flash）：[performance.csv](artifacts/board-yolo/measurements/12021737/qrcode-pruned/20261202-174225/performance.csv)、[pmu.csv](artifacts/board-yolo/measurements/12021737/qrcode-pruned/20261202-174225/pmu.csv)
- 图表生成脚本：[generate_report_figures.py](scripts/board-yolo/generate_report_figures.py)

### 8.2 模型包实板复现步骤与命令

五套即烧即测的 Windows 压缩包分别位于以下路径：

- 手部关键点 Pose：[grove-v2-pose.zip](artifacts/board-yolo/pose/grove-v2-pose.zip)
- 未剪枝二维码：[grove-v2-qrcode.zip](artifacts/board-yolo/qrcode/grove-v2-qrcode.zip)
- 剪枝二维码 Shared-SRAM：[grove-v2-qrcode-pruned.zip](artifacts/board-yolo/qrcode-pruned/grove-v2-qrcode-pruned.zip)
- 剪枝二维码真 SRAM-Only：[grove-v2-qrcode-pruned-sram.zip](artifacts/board-yolo/qrcode-pruned-sram/grove-v2-qrcode-pruned-sram.zip)
- 存储带宽微基准：[grove-v2-membw.zip](artifacts/board-yolo/membw/grove-v2-membw.zip)

**标准操作流程**（先将对应压缩包解压并在解压目录下打开 PowerShell，如串口非 COM9 请替换端口号）：

1. **首次烧录某模型或切换不同模型任务时**（不要加 FirmwareOnly，以同步更新 0x3BB000 模型权重槽）：当终端提示等待进入 XMODEM 模式时，按住板载 BOOT 键、短按一下 Reset 键后松开 BOOT 键。
2. **同一模型包内切换模式时**（从 fixed 切换至 perf 或 preview），可附加 FirmwareOnly 参数跳过大体积模型重传，几秒内完成固件更新。
3. **启动采集**：先运行 viewer.py 监听串口，再短按一下 Reset 键触发启动；所有串口日志、帧率统计、PMU 数据与带宽结果均会自动保存在当前目录的 measurements 文件夹下。

```powershell
# 1. 固定输入基准测试 + PMU 四组轮询（membw 包同样使用 -Mode fixed）
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode fixed -Port COM9
.\.venv\Scripts\python.exe .\viewer.py --port COM9 --headless
# 启动脚本后短按 Reset；见 HAND_POSE_COMPLETE / QRCODE_COMPLETE / WE2_MEMBW_COMPLETE 后 Ctrl+C 结束

# 2. 同模型切换至实板摄像头端到端性能测试（每 100 帧输出一条汇总与四组 PMU）
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode perf -Port COM9 -FirmwareOnly
.\.venv\Scripts\python.exe .\viewer.py --port COM9 --headless
# 如需同步在浏览器看实时曲线，去掉 --headless 后打开 http://127.0.0.1:8765 并短按 Reset

# 3. 同模型切换至摄像头图像预览（确认模型视野与裁剪区域）
powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Mode preview -Port COM9 -FirmwareOnly
.\.venv\Scripts\python.exe .\viewer.py --port COM9
# 打开 http://127.0.0.1:8765 并短按 Reset 即可看到实时缩略图与最高分预测框
```

如需在本地 Linux/WSL 环境从零重新构建固件、FVP 核验与打包：

```bash
bash scripts/qrcode-pruned/run-fvp.sh
bash scripts/qrcode-pruned-sram/run-fvp.sh
bash scripts/board-yolo/build.sh qrcode-pruned-sram fixed
bash scripts/board-yolo/build.sh qrcode-pruned-sram perf
python3 scripts/board-yolo/package.py
```
