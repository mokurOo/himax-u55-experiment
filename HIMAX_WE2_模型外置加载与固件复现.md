# Himax WiseEye2：固件复现与模型外置加载调研

> **研究对象**：Himax WiseEye2（WE2）/ Seeed Grove Vision AI V2，Cortex-M55 + Ethos-U55  
> **技术路线**：TFLite Micro（TFLM）、ExecuTorch、QSPI Flash XIP、SSCMA-Micro  
> **延伸目标**：借鉴 WE2 的模型独立部署机制，在 Corstone-320 / Ethos-U85 的 MLEK-MC 中实现同一固件加载不同 PTE。  
> **资料基准**：Himax WE2 SDK `d3265e2`；SSCMA-Micro `e830d54`；本地 MLEK-MC `f0a115a`；2026-11-20。

## 1. 研究目的与主要结论

Grove Vision AI V2 支持通过 SenseCraft 选择和部署模型。其核心并不是**在板端重新编译任意 AI 模型**，而是将模型离线转换为目标 NPU 支持的格式，再通过独立存储、Flash 映射、推理运行时和应用适配层完成部署。理解这一机制，有助于改造目前主要通过 C 数组链接模型的 MLEK-MC 工程。

目前可以得出四点结论：

1. **模型与固件可以分离**：Himax SDK 的 `tflm_yolov8_od` 与 `torch_mb_cls` 分别示范从 QSPI Flash 加载 `.tflite` 和 `.pte`，不需要将模型字节编译进应用 ELF。[H1][H2]
2. **“模型可更新”不等于“任意模型可运行”**：固件仍需预先具备对应的推理运行时、CPU 算子、NPU 配置、输入输出和预后处理逻辑。
3. **SSCMA-Micro 提供更高一层的模型管理**：模型目录、模型选择、持久化配置和算法工厂实现的是应用层的“可选模型”，与单纯 Flash 外置存储不同。[S1][S2]
4. **向 U85 迁移的首要任务是修正运行时生命周期**：模型基址可以替换，但 `DataLoader`、`Program`、`Method` 的持有关系、真实文件长度与内存配置必须先处理。

**验证边界**：已完成 Corstone-300 Person Detection 三组实验、WE2 默认固件的主机侧编译打包，以及手部 Pose 和二维码 OBB 在 U55、U85 上的 TFLite 外置加载仿真。WE2 实板 model-only 更新、U85 外置 PTE 推理和运行中热切换仍待验证。

## 2. WE2 的固件与模型解耦机制

### 2.1 整体流程

```text
模型训练 / 导出 → 量化与 NPU 编译 → .tflite / .pte
                                    │
应用源码 + Runtime → ELF → output.img │
                │                   │
             固件部署            模型独立部署
                │                   │
                └────── WE2 Flash ──┘
                            │
                     QSPI XIP 映射
                            │
                    Runtime 加载模型
                            │
                 预处理 → 推理 → 后处理
```

需要区分三种能力：

| 层次 | 实际解决的问题 | 对应实现 |
| --- | --- | --- |
| **存储解耦** | 固件和模型分别打包、烧录、更新 | Himax Image Generator、XMODEM、Flash 模型区 |
| **运行时加载/选择** | 从地址或目录选择模型并创建执行上下文 | TFLM / ExecuTorch Loader、SSCMA `getModels()` |
| **任务通用** | 一份固件支持分类、检测、KWS 等不同任务 | CPU 算子合集、任务适配、预后处理与状态管理 |

前两层可在兼容模型范围内实现“更换模型无需重编固件”；第三层还需要通用应用框架，不能只依靠 Flash XIP。

### 2.2 独立烧录：Image Generator 与 XMODEM

WE2 SDK 先编译 CM55 应用 ELF，再使用 `we2_image_gen_local` 生成 `output.img`。若模型是链接到程序里的 C 数组，仍随固件更新；若应用从外部地址读取模型，则可单独传输。[H1]

`xmodem/xmodem_send.py` 主要有两类参数：

- `--file`：发送固件镜像。
- `--model="模型路径 Flash偏移 model_offset"`：向预定位置发送模型；可重复指定多个模型。

每个 `--model` 的传输先发送**地址前导包**，再发送模型本体。前导包格式为：

```text
C0 5A | Flash 位置（uint32 LE）| model_offset（uint32 LE）| 5A C0 | FF 填充
```

它不含显式长度、模型格式、版本号和签名。主机脚本支持省略 `--file`、单独提供 `--model`，但**Bootloader 对擦除、完整性检查和中断恢复的处理尚未实板核实**。[H3]

已有适配固件时，可以按 SDK 示例尝试单独发送 YOLOv8 模型（串口根据实机修改）：

```bash
cd Seeed_Grove_Vision_AI_Module_V2
python3 xmodem/xmodem_send.py --port=/dev/ttyACM0 \
  --baudrate=921600 --protocol=xmodem \
  --model="model_zoo/tflm_yolov8_od/yolov8n_od_192_delete_transpose_0xB7B000.tflite 0xB7B000 0x00000"
```

### 2.3 Flash 偏移与读取地址

Himax 示例中，主机烧录偏移和 CPU 读取地址并不相同：

| 含义 | 地址 | 说明 |
| --- | --- | --- |
| Flash 偏移 | `0x00B7B000` | `--model` 指定的写入位置 |
| Flash XIP 映射基址 | `0x3A000000` | WE2 `BASE_ADDR_FLASH1_R_ALIAS` |
| CPU 读取地址 | `0x3AB7B000` | 基址 + Flash 偏移 |

两者对应**同一份存储内容**，不是两份模型。`tflm_fd_fm` 还使用多个固定偏移保存不同模型，说明一份应用可引用多个外置模型，但不能因此推断存在通用的动态分区管理。[H4]

### 2.4 TFLM 与 ExecuTorch 如何加载

| 机制 | TFLM：`tflm_yolov8_od` | ExecuTorch：`torch_mb_cls` |
| --- | --- | --- |
| 模型 | Vela 编译的 `.tflite` | 面向 U55 的 `.pte` |
| 入口 | `tflite::GetModel(address)` | `BufferDataLoader(address, size)` |
| 初始化 | 检查 schema、注册算子、创建 `MicroInterpreter`、分配 Tensor Arena | `Program::load()`、读取 method meta、创建 `MemoryManager` 与 `Method` |
| 执行 | `Invoke()` | `set_input()`、`execute()` |
| SRAM | Tensor Arena、可写张量、临时数据 | planned / method / temp / delegate scratch 等 |

这两种方式都能使**模型只读内容保留在 CPU 可寻址的 Flash 映射区**，而不是先复制完整文件到 SRAM；但中间张量和执行缓冲仍占用运行内存。NPU 还必须能访问它需要的权重和命令流区域，CPU 能读取并不能代替这一检查。[H5][H6]

`torch_mb_cls` 的示例实现还存在值得注意的工程约束：原记录中的模型读取地址固定为 `0x3AB7B000`，长度硬编码为 **3,516,944 B**；而检查的 CIFAR-10 PTE 为 **1,364,640 B**。若不按实际 PTE 长度构造 Loader，可能访问文件边界外的映射空间。改造时还应确保加载失败后立即返回、检查方法与 I/O 契约，不能沿用示例的固定常量。[H6]

## 3. Seeed SSCMA 的“通用固件”多做了什么

SenseCraft 提供网页端部署入口；SSCMA-Micro 在设备端增加模型目录、切换协议和算法适配层。这两部分与 Himax 的 Flash 外置加载可以组合，但**不能把通用 SSCMA-Micro 源码直接等同于某一版 WE2 出厂固件的完整实现**。[S1][S3]

```text
网页 / 主机部署
      ↓
板级存储 + 模型目录：id / addr / size / type
      ↓
AT+MODELS? / AT+MODEL? / AT+MODEL=<id>
      ↓
Engine::load() 加载模型
      ↓
ModelFactory::create() 选择兼容算法
      ↓
推理执行与结果输出
```

在 `e830d54` 版本中，`Device::getModels()` 提供模型表项，`AT+MODEL=<id>` 根据 ID 找到模型并调用引擎加载；当前模型 ID 可以保存到 KV Storage 并在启动时恢复。**KV 存的是选择配置，模型文件仍由板级存储管理**。[S2]

算法工厂根据模型选择和张量契约判断其适用任务，内存 TFLM 引擎通过重建解释器实现重新加载。这提供了“同一固件切换兼容模型”的参考设计，但加载失败回退、长度边界校验和高可靠更新仍需单独实现。[S4]

因此，最值得复用的并不是网页界面本身，而是以下分层：**模型目录 → 通用 Loader → 算法适配 → 模型选择持久化**。有关出厂固件的具体 Flash 分区、可存储模型数量和浏览器上传包格式，现有资料还不足以确定。

## 4. 已完成的复现实验

### 4.1 Corstone-300：Person Detection FVP

**环境**：Ubuntu 24.04 x86-64、MLEK 22.02、Vela 5.2.0、Arm GNU 13.3.1、FVP 11.27.42；Cortex-M55 + Ethos-U55-64。[F1]

原工作区包含 `ML_FVP_EVALUATION/`、`.himax-deps/mlek-22.02/`、两套 Python 虚拟环境及 `scripts/run-person-detection.sh`（后者是原工作区脚本，不是官方仓库自带脚本）。在已准备好的工作区执行：

```bash
cd ~/documents/himax_test
bash scripts/run-person-detection.sh
# 仅执行重新编译的 NPU 版本：
bash scripts/run-person-detection.sh rebuilt-npu
# 查看 LCD：
bash scripts/run-person-detection.sh --lcd
```

| 变体 | 运行方式 | 结果 |
| --- | --- | --- |
| `official-npu` | Himax 随附 U55-64 模型 | 7/7 通过，NPU 活跃周期非零 |
| `rebuilt-npu` | 原始 INT8 模型经 Vela 5.2.0 重新编译 | 7/7 通过，NPU 活跃周期非零 |
| `cpu` | 原始 INT8 模型在 M55 上执行 | 7/7 通过，NPU 活跃周期为零 |

三组的逐图 INT8 分数一致。重新编译使用 `ethos-u55-64`、`My_Sys_Cfg`、`My_Mem_Mode_Parent`；Vela 报告记录 **57 个算子分配到 NPU、CPU 回退为 0、SRAM 72.73 KiB**。产物保存在 `artifacts/person-detection/`，含日志、AXF、`results.csv` 与版本信息。

这验证了 Person Detection 的 FVP 推理与模型重编译路径，**不等于验证了外置模型更新**。

### 4.2 WE2：默认固件的编译和打包

已在 Ubuntu 24.04 x86-64、WE2 SDK `d3265e2`、Arm GNU 13.3.1 下构建默认 `allon_sensor_tflm` 并打包。此应用默认内置 Person Detection（`FLASH_XIP_MODEL=0`），本次构建不属于外置模型实验。

关键操作如下（完整的环境准备及日志处理见原始 `HIMAX_FIRMWARE_REPRO.md`）：

```bash
cd ~/documents/himax_test
sdk="$PWD/Seeed_Grove_Vision_AI_Module_V2"
out="$PWD/artifacts/himax-firmware/allon_sensor_tflm"
export PATH="$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin:$PATH"
unset LD_LIBRARY_PATH PYTHONHOME

# 先初始化子模块，并复制预编译库，避免 SDK Make 回写原件
git -C "$sdk" submodule update --init --recursive
mkdir -p "$out/prebuilt"
cp -a "$sdk/EPII_CM55M_APP_S/prebuilt_libs/gnu/." "$out/prebuilt/"

make -C "$sdk/EPII_CM55M_APP_S" -j8 APP_TYPE=allon_sensor_tflm \
  OUT_DIR_ROOT="$out" PREBUILT_LIB="$out/prebuilt/" \
  > "$out/build.log" 2>&1
```

编译后，将实际生成的 `EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf` 放入 Image Generator 的 `input_case1_secboot/`，执行 `./we2_local_image_gen project_case1_blp_wlcsp.json`，得到 `output_case1_sec_wlcsp/output.img`。原记录使用临时目录打包以避免污染 SDK；建议沿用该方式，而非直接在源码目录内改动。可通过 `sha256sum` 记录 ELF 与镜像校验值。[H1]

**已记录产物**：`output.img` 大小为 **569,344 B（556 KiB）**。编译、镜像打包与哈希校验完成，但**尚未执行 WE2 实板烧写和启动验证**。

### 4.3 Ethos-U55-64 与 Ethos-U85-512 仿真对照

每款模型从同一份源 TFLite 出发，用 Vela 5.2.0 分别编译到 U55 和 U85，再用相同的固定输入运行。两端均使用 TFLM `inference_runner` 加载外置模型，U85 两款模型复用同一份 AXF。每款模型的四个输出张量在 U55、U85 和主机 CPU 参考之间均逐字节一致。 [输出比对](artifacts/u85-512/output-comparison.json)

| 模型 | U55 NPU 周期 / 400 MHz 耗时 | U85 NPU 周期 / 400 MHz 耗时 | NPU 加速比 | U85 完整 `Invoke` @ 400 MHz | TFLM arena 实测，U55 / U85 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 手部 Pose | 22,297,066 / **55.74 ms** | 5,055,089 / **12.64 ms** | **4.41×** | 19.34 ms | 1,137,040 / 1,137,024 B（约 1,110 KiB） |
| 二维码 OBB | 8,603,066 / **21.51 ms** | 2,084,089 / **5.21 ms** | **4.13×** | 6.54 ms | 471,984 / 471,968 B（约 461 KiB） |

耗时用 FVP 实测周期除以 `400,000` 得到。U55 沿用原有日志和 TA，已有日志只记录 NPU 周期。U85 启动参数设置为 400 MHz，两轮的 NPU 和 `Invoke` 周期一致。固件因 SCC 时钟寄存器读零，UART 的 `DURATION` 仍以默认 25 MHz 计算，因此表中使用原始计数。完整 `Invoke` 含模型内 CPU 量化或反量化及等待 NPU，输入准备和后处理在计时区间外。以上为仿真周期换算值，实板耗时仍待测。 [实测数据](artifacts/u85-512/results.csv) · [Pose UART](artifacts/u85-512/hand-pose/uart.log) · [OBB UART](artifacts/u85-512/qrcode/uart.log)

| 配置 | U55-64，Corstone-300 | U85-512，Corstone-320 |
| --- | --- | --- |
| Vela 目标与时钟 | `ethos-u55-64`，400 MHz，`My_Sys_Cfg / My_Mem_Mode_Parent` | `ethos-u85-512`，400 MHz，`Experiment_OSPI / Shared_Sram` |
| Vela 存储假设 | AXI0 为 SRAM，放 arena。AXI1 按外部 Flash 建模，放模型常量 | AXI0 为 SRAM，放 arena。AXI1 按 DRAM 建模并用 OSPI 带宽参数，放模型常量。外存时钟比例 0.026，2 个端口，burst 16 |
| FVP 运行时 | MLEK 22.02，`Shared_Sram`，模型注入模拟 DDR | MLEK-MC `f0a115a`，`Shared_Sram`，独立 fast cache 为 0，关闭 `--fast` |
| Timing Adapter（延迟单位为周期） | 启用原 `ta_config_u55_high_end`。AXI0 读写延迟 32/32、最大并发 8/8。AXI1 读写延迟 64/0、最大并发参数 2/0，`PULSE_ON/OFF=320/80`，`BWCAP=50` | 启用 `ta_512`，UART 已回读。SRAM 读写延迟 32/32、最大并发 8/8。EXT 读写延迟 54/54、最大并发 2/2，`PULSE_ON/OFF=15999/1`，`BWCAP=832` |

两端 arena 实测每款只差 16 B，U85 的主要收益是缩短执行时间。本次 Vela 对 U85 周期的估算分别比 FVP 实测高约 25% 和 22%。加速比反映表中的两套 NPU 与存储配置。 [U55 Vela INI](ML_FVP_EVALUATION/vela/himax_vela.ini) · [U55 TA 构建配置](artifacts/qrcode/fvp-build/CMakeCache.txt) · [U85 Vela INI](artifacts/u85-512/vela.ini) · [U85 TA 配置](artifacts/u85-512/ta_512.cmake) · [U85 复跑脚本](scripts/run-u85-512-fvp.sh)

## 5. 向 MLEK-MC / Ethos-U85 迁移

### 5.1 优先实现“同一 AXF + 两份兼容 PTE”

建议从 `img_class` 进入，而不是立即将分类、YOLO 和 KWS 全部合并为一份固件。选取两份**均针对 U85 编译、且具有相同分类输入输出契约**的 PTE，分别加载、对照结果，以便将实验变量集中在模型存储和加载过程。

现有 `img_class` 使用 `GetModelPointer()` / `GetModelLen()` 构造模型内存区域，最小改动是让这两个值由外部模型描述符提供。需要区分两项构建功能：

- `generate_model_code()`：把模型内容嵌入固件，外置模式下可禁用。
- `generate_pte_ops_lib()`：生成/链接 CPU 算子库。**外置模型并不意味着可以删除该部分**；多模型情况下需确保候选模型所需 kernels 的合集已链接。

FVP 可在启动时用 `--data` 填充预留内存，原工程记录的地址为：

| 地址 | 作用 |
| --- | --- |
| `0x90000000` | 模型区 |
| `0x92000000` | 输入数据区 |
| `0x93000000` | 输出数据区 |

可分别用 `model_a.bin@0x90000000` 和 `model_b.bin@0x90000000` 启动**同一份 AXF**。具体 FVP 参数、内存区容量、链接脚本和 LCD 地址冲突应以当前工程为准；FVP 注入与实板 Flash 持久化是两个不同层面的实验。

### 5.2 先修复运行时生命周期

根据本地 `EtModel.cc` 审查记录，当前实现存在两个重要问题：

1. 栈上创建的 `BufferDataLoader` 指针被长期保存进 `Program`，可能在 `Init()` 返回后成为悬空指针。
2. `load_method()` 结果通过函数内 `static auto method` 保存，再次加载模型时可能继续引用首次创建的 `Method`。

建议将模型的全部执行资源纳入独立上下文：

```text
ModelContext
├─ Descriptor（模型地址、真实长度、目标配置、I/O 契约、校验值）
├─ 持久 DataLoader + Program
├─ MemoryManager（method / planned / temp / delegate 内存）
├─ 每个模型独立的 Method
└─ 输入输出视图及应用状态
```

基本顺序为**校验描述符 → 创建 Loader / Program → 检查 Method 元信息与内存 → 运行推理**。切换模型时先停止采集与执行、排空 DMA / 回调，释放旧执行资源，再创建新上下文。应参考本地 `EtProgram` 的对象持有方式，确保加载失败后不会留下无效指针。

建议外置文件采用自定义的“描述符 + PTE”格式，至少保存 `magic`、版本、模型 ID、**PTE 实际长度**、目标 NPU 配置、应用契约和 CRC / SHA-256。此描述符是新设计，**不是** Himax XMODEM 前导包。若需防伪和身份验证，还应采用签名而非仅依靠哈希。

### 5.3 外置 PTE 兼容性检查

| 检查项 | 关键要求 |
| --- | --- |
| NPU 目标 | U85 / U55 型号、MAC 配置与 Vela 编译目标匹配 |
| 存储与内存 | `system_config`、`memory_mode`、NPU 地址映射、scratch、对齐与缓存策略正确 |
| Runtime / Delegate | PTE 格式和 ExecuTorch、Ethos-U 驱动版本兼容 |
| CPU 算子 | 固件包含所需 kernel、dtype 实现和 CPU 回退路径 |
| 模型接口 | 输入输出 shape、dtype、layout、量化参数及预后处理语义匹配 |
| 安全性 | 长度与槽位范围不越界、校验通过，失败时可控回退 |

**U85 PTE 不能直接视为 WE2 / U55 的可用模型**；从导出和 Vela 编译阶段就必须面向正确目标重新生成，并独立核对 NPU 能否访问权重及中间缓冲。ExecuTorch 的 PTD 外置能力可作为后续优化，不建议与第一阶段混在一起验证。[E1]

## 6. 推荐验证顺序

| 阶段 | 工作内容 | 验收标准 |
| --- | --- | --- |
| **1. U85 FVP 外置模型** | 两份同契约 U85 PTE，分别通过 FVP 注入同一地址 | **AXF SHA-256 相同**；结果与参考一致；NPU 确实执行 |
| **2. 模型选择和切换** | 描述符与槽位表；启动选择，再测试运行中 A → B → A | 推理结果正确；内存能回收；损坏文件与缺算子可控失败 |
| **3. WE2 实板持久化** | 基于 `torch_mb_cls` 核验 Flash 分区与 model-only 更新 | 固件区未变；模型区已更新；断电重启后推理正常 |
| **4. 多任务扩展（可选）** | 增加模型目录、算法工厂、分类/检测/KWS 适配 | 模型任务契约匹配，切换后状态与输出正确 |

对于有掉电安全要求的实板产品，可进一步设计双槽写入、写后验证、活动槽原子切换与失败回退；这**并非已经证明 Himax 默认 Bootloader 具备的能力**。

## 7. 总结

Himax WE2 公开工程已经提供了**固件与模型独立部署、Flash XIP 读取和 TFLM / ExecuTorch 加载**的可参考实现。SSCMA-Micro 在此基础上展示了模型目录、选择和算法适配的架构，使设备能在预设兼容范围内实现模型切换。两者共同解释了 Grove Vision AI V2 “上传模型使用”的主要技术路径，但不能推导为任意模型即插即用。

当前最合理的下一步是：**先在 MLEK-MC / U85 FVP 上固定一份 `img_class` AXF，通过描述符加载两份兼容 PTE**；优先处理 Loader 生命周期和运行时资源重建。确认模型与程序真正解耦后，再考虑实板持久化与多任务通用固件。

---

## 参考源码与原始记录

| 编号 | 资料与用途 |
| --- | --- |
| H1 | [Himax WE2 SDK `d3265e2`](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/tree/d3265e2)：固件构建、Image Generator、外置模型示例 |
| H2 | [WE2 `torch_mb_cls/README.md`](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/README.md)：ExecuTorch 模型部署 |
| H3 | [WE2 `xmodem_send.py`](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/xmodem/xmodem_send.py)：固件/模型发送协议 |
| H4 | [WE2 地址定义](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/device/inc/WE2_device_addr.h)：Flash 映射；另见 SDK `tflm_fd_fm/README.md` |
| H5 | [WE2 TFLM YOLOv8 实现](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/cvapp_yolov8n_ob.cpp)：解释器初始化 |
| H6 | [WE2 ExecuTorch MobileNet 实现](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/cvapp_mb_cls.cpp)：`BufferDataLoader` / `Program` / `Method` |
| S1 | [Seeed SSCMA-Micro `e830d54`](https://github.com/Seeed-Studio/SSCMA-Micro/tree/e830d54)：模型管理和推理框架 |
| S2 | [SSCMA 模型 AT 回调](https://github.com/Seeed-Studio/SSCMA-Micro/blob/e830d54/sscma/server/at/callback/model.hpp)：模型列表和选择 |
| S3 | [Seeed SenseCraft WE2 部署说明](https://wiki.seeedstudio.com/sensecraft-ai/grove-vision-ai-v2-workspace/)：网页部署体验 |
| S4 | [SSCMA TFLite Engine](https://github.com/Seeed-Studio/SSCMA-Micro/blob/e830d54/sscma/core/engine/ma_engine_tflite.cpp)：重新加载模型 |
| F1 | [Himax ML_FVP_EVALUATION](https://github.com/HimaxWiseEyePlus/ML_FVP_EVALUATION)：Person Detection FVP 样例 |
| E1 | [ExecuTorch Arm Ethos-U Backend](https://docs.pytorch.org/executorch/stable/embedded-arm-ethos-u.html)：目标配置及模型部署 |

原始复现文档包括 `FVP_REPRO.md`、`HIMAX_FIRMWARE_REPRO.md`、`HIMAX_MODEL_STORAGE.md`、[手部 Pose](HAND_POSE_REPRO.md) 和 [二维码 OBB](QRCODE_REPRO.md)。详细调研原版为 `HIMAX_WE2_模型外置加载与固件复现_整合报告.md`。第 4.3 节引用已有的 FVP 日志与实测数据。

[H1]: https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/tree/d3265e2
[H2]: https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/README.md
[H3]: https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/xmodem/xmodem_send.py
[H4]: https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/device/inc/WE2_device_addr.h
[H5]: https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/cvapp_yolov8n_ob.cpp
[H6]: https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/blob/d3265e2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/cvapp_mb_cls.cpp
[S1]: https://github.com/Seeed-Studio/SSCMA-Micro/tree/e830d54
[S2]: https://github.com/Seeed-Studio/SSCMA-Micro/blob/e830d54/sscma/server/at/callback/model.hpp
[S3]: https://wiki.seeedstudio.com/sensecraft-ai/grove-vision-ai-v2-workspace/
[S4]: https://github.com/Seeed-Studio/SSCMA-Micro/blob/e830d54/sscma/core/engine/ma_engine_tflite.cpp
[F1]: https://github.com/HimaxWiseEyePlus/ML_FVP_EVALUATION
[E1]: https://docs.pytorch.org/executorch/stable/embedded-arm-ethos-u.html
