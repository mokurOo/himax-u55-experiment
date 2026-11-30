# Himax / Seeed 的固件与模型解耦

Himax SDK 已有两条实板实现。YOLOv8 样例从映射 Flash 加载 Vela 编译后的 `.tflite`，MobileNetV2 样例从同一个 Flash 地址加载 ExecuTorch `.pte`。二者都可以把固件镜像和模型作为独立文件部署。Seeed 的 SSCMA 又提供了一层模型目录、模型选择和算法适配，这一层才决定一份应用能支持哪些模型和任务。对 MLEK-MC，建议先在 Corstone-320 + U85 的 `img_class` 上用同一份 AXF 加载两份兼容 PTE，随后再验证实板的持久化更新和运行时切换。

核对范围包括 Himax SDK `d3265e2`、SSCMA-Micro `e830d54`、本地 MLEK-MC `f0a115a` 和它的 ExecuTorch `v1.5.1`（`3b60683923`）。出厂镜像仅做了字符串检查。本次没有执行实板烧写或改造后的 FVP 推理。已有的 [Himax 固件复现笔记](HIMAX_FIRMWARE_REPRO.md) 和 [FVP 复现笔记](FVP_REPRO.md) 分别覆盖此前验证的固件构建和 Person Detection 仿真。

## 1. WE2 如何独立部署固件和模型

```text
应用 ELF ── WE2 Image Generator ── output.img ── XMODEM ── Bootloader ── 固件区
TFLite / PTE ── 地址前导包 + 模型文件 ─────────── XMODEM ── Bootloader ── 模型区
复位后 ── 应用初始化 QSPI XIP ── 读取映射后的模型 ── 初始化 runtime ── 推理
```

### 固件打包和模型写入

以 SDK 的 case1 Secure WLCSP 打包为例，`partition_case1_secboot_blp_wlcsp_nodiv.json` 列出一级和二级 Bootloader、内存描述符和 CM55M Secure 应用 ELF。独立模型由主机脚本在 `--model` 阶段发送。若应用自己链接了模型数组，数组仍会随 ELF 打包。此前构建的 `allon_sensor_tflm` 就属于这一类，其默认 `FLASH_XIP_MODEL=0`，切到 `1` 才从 `0x3A180000` 读取。 [镜像配置](Seeed_Grove_Vision_AI_Module_V2/we2_image_gen_local/input_case1_secboot/json/partition_case1_secboot_blp_wlcsp_nodiv.json) · [Person Detection 配置](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/allon_sensor_tflm/common_config.h) · [加载分支](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/allon_sensor_tflm/cvapp.cpp)

主机脚本等待板子复位进入 Bootloader 菜单，发送 `1` 进入接收。若指定 `--file`，则先传固件。每个 `--model="文件 Flash位置 offset"` 对应两次 XMODEM 传输，先发地址前导包，再发模型原始字节。前导包布局如下，按 XMODEM 模式补齐到 128 或 1024 字节。脚本在文件之间用 `n` 继续，在最后用 `y` 重启。单独提供 `--model` 在主机脚本中有执行路径，实板只刷模型的行为仍待验证。 [XMODEM 发送脚本](Seeed_Grove_Vision_AI_Module_V2/xmodem/xmodem_send.py)

```text
C0 5A | Flash 位置 uint32 LE | model_offset uint32 LE | 5A C0 | FF 填充
```

前导包没有显式模型长度、类型、版本或签名字段。示例的 `model_offset` 为 `0`，脚本可以编码其他值。此处可核实的是主机发送格式，Bootloader 对非零偏移、擦除范围、回读和原子更新的处理仍待查证。打包工程直接使用预编译的 Bootloader 文件。 [XMODEM 发送脚本](Seeed_Grove_Vision_AI_Module_V2/xmodem/xmodem_send.py) · [镜像配置](Seeed_Grove_Vision_AI_Module_V2/we2_image_gen_local/input_case1_secboot/json/partition_case1_secboot_blp_wlcsp_nodiv.json)

板上已有配套 `tflm_yolov8_od` 固件时，可以从 SDK 根目录用下面的命令验证只更新模型。串口名按实机修改，模型文件旁会生成临时前导包。 [SDK 样例命令](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/README.md) · [可选 `--file` 参数](Seeed_Grove_Vision_AI_Module_V2/xmodem/xmodem_send.py)

```bash
python3 xmodem/xmodem_send.py --port=/dev/ttyACM0 --baudrate=921600 --protocol=xmodem \
  --model="model_zoo/tflm_yolov8_od/yolov8n_od_192_delete_transpose_0xB7B000.tflite 0xB7B000 0x00000"
```

### Flash 偏移与运行地址

在 YOLOv8 和 ExecuTorch MobileNetV2 样例中，烧录命令用的是 **Flash 偏移 `0x00B7B000`**。应用启用 QSPI XIP 后用 **CPU 映射地址 `0x3AB7B000`**，即实板读取别名 `BASE_ADDR_FLASH1_R_ALIAS = 0x3A000000` 加上该偏移。这个地址属于 WE2 的实板地址图。另一个例子 `tflm_fd_fm` 用三次 `--model` 写入 `0x200000`、`0x280000`、`0x32A000`，对应人脸检测、脸部关键点和虹膜关键点的三个应用预设位置。多个固定位置可以服务同一个管线。 [芯片地址定义](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/device/inc/WE2_device_addr.h) · [YOLOv8 烧录说明](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/README.md) · [多模型样例](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_fd_fm/README.md)

## 2. 两种运行时如何消费模型

### TFLM 的直接映射

在 `tflm_yolov8_od` 中，应用先启用 QSPI XIP，再把固定地址交给 `cv_yolov8n_ob_init()`。后者调用 `tflite::GetModel()` 从该地址解析 FlatBuffer 根对象、检查 schema 版本、注册 `TRANSPOSE` 和 `ETHOS-U`，从 SRAM 申请 32 字节对齐的 1053 KiB tensor arena，再建立静态解释器并调用 `AllocateTensors()`。推理阶段仍通过 `Invoke()`，同一个模型内可以有 CPU 运算和多个 NPU 子图。 `GetModel()` 直接读取映射字节，无需先复制整份模型。可写张量、临时缓冲区及具体算子可能需要的拷贝仍由运行时处理。 [应用初始化](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/tflm_yolov8_od.c) · [解释器和推理](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/cvapp_yolov8n_ob.cpp) · [TFLM Arena 文档](https://github.com/tensorflow/tflite-micro/blob/main/tensorflow/lite/micro/docs/memory_management.md)

这印证了网页版说明的核心判断。C 数组与 Flash 映射都能提供同一种 TFLite 字节内容，解释器的调用方式相同。Issue #49 的主题是自定义算子注册失败，讨论可作为上下文。核实直接加载和 Ethos-U 注册时，以当前 SDK 的可编译样例为准。该样例的静态解释器、固定预处理和检测输出处理意味着启动时可以装入兼容模型，扩展到运行中切换需要另外管理解释器及其内存的生命周期。 [Himax Issue #49](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2/issues/49) · [YOLOv8 初始化及推理](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_od/cvapp_yolov8n_ob.cpp)

### ExecuTorch 的现成 WE2 样例

`torch_mb_cls` 使用 Himax 的 `torchtag1_0_0_u55tag2502` 库，其 README 提供用 Vela 4.5.0 生成的配套 PTE。应用启用 QSPI XIP，向 `cv_mb_cls_init()` 传入地址与长度。初始化显式链接 Ethos-U delegate 和样例的 CPU kernels，建立 `BufferDataLoader(addr, size)` 与 `Program`，取第一个方法，读取 `method_meta()`。随后用各 planned buffer 的大小分配 SRAM，并建立 method、planned、temp 三类内存的 `MemoryManager`，通过 `load_method()` 创建 `Method`。摄像头预处理完成后调用 `set_input()` 和 `execute()`。应用上下文持有 loader，模型本体可留在 Flash。 [样例构建与烧录](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/README.md) · [库选择](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/torch_mb_cls.mk) · [ExecuTorch 初始化与推理](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/cvapp_mb_cls.cpp)

这里有一个直接影响迁移的限制。常规分支把地址固定为 `0x3AB7B000`，长度固定为 **3,516,944 字节**。实测这和 ImageNet INT8 PTE 的文件大小一致，但默认 `MB_CLS_CIFAR10=1` 对应的 CIFAR-10 PTE 实际只有 **1,364,640 字节**。因此传给 loader 的值可能覆盖文件以外的映射空间。样例也会在 `Program::load()` 出错后继续访问结果，并用固定常量处理图像和分类。迁移时应当让模型描述符提供真实长度，加载失败后直接停止该模型初始化，并检查方法的 I/O 契约。 [常量和编译分支](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/common_config.h) · [随附 PTE](Seeed_Grove_Vision_AI_Module_V2/model_zoo/torch_mb_cls) · [加载出错分支](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/torch_mb_cls/cvapp_mb_cls.cpp)

## 3. Seeed 的模型选择在哪一层

本地源码可以验证通用 SSCMA-Micro 的应用层。板级 `Device` 提供 `getModels()`，表项 `ma_model_t` 包含 `id`、`addr`、`size` 和 `type`。`AT+MODELS?` 列出目录，`AT+MODEL?` 返回当前项，`AT+MODEL=<id>` 按 ID 找表项，走 POSIX 文件路径或内存地址加长度调用 `engine->load()`。加载成功后更新当前 ID，必要时写入 KV Storage，启动时再读取该 ID。KV 持久化的是**选择结果**，平台移植负责提供实际模型目录和存储位置。 [设备接口](SSCMA-Micro/sscma/porting/ma_device.h) · [表项结构](SSCMA-Micro/sscma/core/ma_types.h) · [AT 协议](SSCMA-Micro/docs/protocol/at-protocol-en_US.md) · [模型回调](SSCMA-Micro/sscma/server/at/callback/model.hpp)

`AT+INVOKE` 的准备阶段可再次加载当前模型，之后由 `ModelFactory::create()` 构造算法对象。这个版本实际把 `current_model_id` 作为工厂选择参数，工厂用分支和各算法的 `isValid(engine)` 检查张量契约。内存版 TFLite 引擎先解析模型，再删除旧解释器并用同一块内存池重建解释器。其 `load(data, size)` 实现没有使用传入的 `size` 做边界校验。加载失败时也可能已经销毁旧解释器。它提供了模型选择和重建的参考实现，可靠更新和失败回退需要额外实现。 [推理准备](SSCMA-Micro/sscma/server/at/callback/invoke.hpp) · [算法工厂](SSCMA-Micro/sscma/core/model/ma_model_factory.cpp) · [TFLite 引擎](SSCMA-Micro/sscma/core/engine/ma_engine_tflite.cpp)

Seeed 的公开文档确认 SenseCraft 可在 WE2 上通过 USB 选择并部署模型。`sscma-example-we2` 是 Himax SDK 的板级 fork，包含恢复 SenseCraft 工厂镜像的说明。本地 SDK 的 `Seeed_SenseCraft_AI_2023_12_19T183401_402.img` 中可找到 `MODELS?`、`MODEL_ID`、`sscma#conf#model_id` 和 XMODEM 相关字符串。公开协议示例的 `address=5242880` 只说明返回字段的形式。这里仍缺少可对应到该出厂镜像的板级目录实现和部署会话，因而出厂固件可存放和选择的模型数量、浏览器发送的具体包装以及实际地址布局未确认。 [Seeed 部署说明](https://wiki.seeedstudio.com/sensecraft-ai/grove-vision-ai-v2-workspace/) · [Web Toolkit 板级目录](https://github.com/Seeed-Studio/SenseCraft-Web-Toolkit/tree/main/src/sscma) · [板级 fork 与恢复说明](https://github.com/Seeed-Studio/sscma-example-we2) · [本地 SDK 恢复说明](Seeed_Grove_Vision_AI_Module_V2/README.md#how-to-restore-to-the-original-factory-settings)

## 4. 迁移到 ExecuTorch 和 MLEK-MC

| 现有路径 | 可复用的实现 | 迁移时需处理的环节 |
| --- | --- | --- |
| WE2 `torch_mb_cls` | Flash 映射、独立 PTE 写入、loader 和 Ethos-U 初始化 | 从模型描述符读取真实长度和应用契约，处理切换与加载失败 |
| MLEK 22.02 / MLEK-MC 的 `inference_runner` | FVP 启动时用 `--data` 注入 TFLite，应用按地址取模型，可另行注入 IFM 和导出 OFM | 本地 MLEK-MC 的 CMake 仍只允许 TFLM，该路径使用预留区大小作为模型范围 |
| MLEK-MC 的 `img_class`、`yolov8_pose`、`kws_zh` | 应用把模型地址和长度构造成 `MemoryRegion`，ExecuTorch 封装据此加载 | 让该区域来自模型槽位或 FVP 注入，保留构建期 CPU 算子选择和运行时 I/O 契约 |
| ExecuTorch `DataLoader` | 连续的映射内存可直接包装为 `BufferDataLoader` | 非映射存储需要按段读取的 loader 或临时映射缓冲，另测读写、对齐和内存开销 |

MLEK-MC 源码可从本机的 `../mlek_mc/ml-embedded-evaluation-kit` 目录查看。动态加载使用 `0x90000000` 模型区、`0x92000000` 输入区和 `0x93000000` 输出区。FVP 在启动时填充这些区域，适合验证“模型与 AXF 分开交付”，持久化烧写属于实板的另一层。复用时要核对当前 FVP 的链接脚本、模型区容量和 LCD 缓冲位置。 [动态加载文档](../mlek_mc/ml-embedded-evaluation-kit/docs/use_cases/inference_runner.md) · [框架限制](../mlek_mc/ml-embedded-evaluation-kit/source/app/use_case/inference_runner/usecase.cmake) · [Corstone-320 内存配置](../mlek_mc/ml-embedded-evaluation-kit/source/hal/source/platform/mps4/CMakeLists.txt) · [GNU 链接脚本](../mlek_mc/ml-embedded-evaluation-kit/scripts/cmake/platforms/mps4/sse-320/mps4-sse-320.gnu.ld)

### 模型地址好改，loader 生命周期要先修

`img_class` 现有入口把 `GetModelPointer()` 和 `GetModelLen()` 传给 `Init(computeMem, modelMem)`。最小改造点就是这两个值的来源。保留原本的模型生成路径供默认构建使用，加一个外部模型模式从预留区获取基址和实际长度。CMake 里的 `generate_model_code()` 和 `generate_pte_ops_lib()` 分别负责**嵌入模型字节**和**生成需要链接的 CPU 算子库**。外部模型模式可以关闭前者，保留后者或提供一份覆盖候选模型的固定算子清单。这个区别决定了未来换模型时是否还要更新固件。 [图像分类入口](../mlek_mc/ml-embedded-evaluation-kit/source/app/use_case/img_class/src/MainLoop.cc) · [图像分类 CMake](../mlek_mc/ml-embedded-evaluation-kit/source/app/use_case/img_class/usecase.cmake)

本地 `EtModel::Init()` 创建了栈上的 `BufferDataLoader` 并把指针交给保存在成员里的 `Program`。ExecuTorch 的 API 要求 loader 在 `Program` 的整个生命期内有效，某些分段或可写数据加载路径会再次解引用这个指针。另一个问题是 `load_method()` 的返回值由函数内的 `static auto method` 持有，只初始化一次。设备启动后再次调用 `Init()`，推理仍会引用第一次加载的方法，首次加载失败的结果也会被保留。首阶段应修正 loader 所有权，做运行时切换前还需把 `Method` 改为每个模型上下文独立持有。仓库内 `EtProgram` 已有持久 loader 和方法对象的实现可参考。销毁时先释放张量视图，再释放 `Method`、`Program`、loader 和模型映射或缓冲，随后回收所属内存池。 [EtModel 初始化](../mlek_mc/ml-embedded-evaluation-kit/source/lib/mlek/fwk/executorch/EtModel.cc) · [EtProgram 实现](../mlek_mc/ml-embedded-evaluation-kit/source/lib/mlek/fwk/executorch/EtProgram.cc) · [Program API 注释](../mlek_mc/ml-embedded-evaluation-kit/dependencies/executorch/runtime/executor/program.h) · [运行时分段读取](../mlek_mc/ml-embedded-evaluation-kit/dependencies/executorch/runtime/executor/program.cpp)

### 一份固件能接受哪些 PTE

- **编译目标和内存配置**。WE2 配套 PTE 面向 U55。MLEK-MC 的 U85 默认选 Corstone-320，U55 用 Corstone-300。换板时要重新核对 Ethos-U 型号和 MAC 配置、Vela `system_config` 和 `memory_mode`、常量与 scratch 的区域和 NPU base pointer 映射、TA 的配置及 driver/delegate 版本。U85 PTE 迁往 WE2 时应从导出流程为 U55 重新生成并验证。若复用 PT2，需先确认量化与算子图满足 U55 lowering。CPU 能读取 Flash 只验证了 CPU 的访问路径，还要验证 NPU 能访问该放置区域、满足对齐，并按平台处理缓存。 [Arm Ethos-U 后端](https://docs.pytorch.org/executorch/stable/embedded-arm-ethos-u.html) · [本地平台选择](../mlek_mc/ml-embedded-evaluation-kit/build_default.py)
- **程序格式、内存和 CPU 运算**。`BufferDataLoader::load()` 返回原缓冲区的受限视图，`load_into()` 则会复制。可写张量、method allocator、planned buffers、temp 及 delegate scratch 仍需预算。运行时应检查真实 PTE 长度、方法存在性、内存用量和 CPU kernel 覆盖。当前 MLEK-MC 的 selective build 可以从参考 PTE 生成算子库。扩展到多个模型时，算子及 dtype 覆盖也要一起扩大。新版 Arm 后端可以把 Vela 命令或权重输出为外置 PTD，可以留作后续优化，先用完整 PTE 即可验证固件与模型解耦。 [BufferDataLoader 源码](../mlek_mc/ml-embedded-evaluation-kit/dependencies/executorch/extension/data_loader/buffer_data_loader.h) · [算子生成逻辑](../mlek_mc/ml-embedded-evaluation-kit/scripts/cmake/executorch.cmake) · [Arm 后端 PTD 配置](https://docs.pytorch.org/executorch/stable/embedded-arm-ethos-u.html)
- **应用契约**。形状和 dtype 一致也要检查维度布局、量化 scale/zero point、标签及输出语义。MobileNetV2 分类、YOLO 检测或姿态、KWS 音频分别有各自的输入源和前后处理。可以共用模型目录、加载与推理控制，想在一份固件上切换这些任务还需要把对应的应用适配代码和 CPU kernels 链接进去，切换时重置摄像头或音频流的状态。首版用同一个 MobileNetV2 分类契约的两份 PTE，便于单独验证加载机制。 [图像分类](../mlek_mc/ml-embedded-evaluation-kit/source/app/use_case/img_class) · [YOLOv8 姿态](../mlek_mc/ml-embedded-evaluation-kit/source/app/use_case/yolov8_pose) · [中文 KWS](../mlek_mc/ml-embedded-evaluation-kit/source/app/use_case/kws_zh)

## 5. 建议的验证顺序

| 阶段 | 实现范围 | 验收条件 |
| --- | --- | --- |
| 1. U85 FVP 固定位置 | 从 `img_class` 开始，复用 EtModel 和预留模型区。用一份描述符加完整 PTE 生成独立 blob，分别通过 `--data model_a.bin@0x90000000` 和 `--data model_b.bin@0x90000000` 启动。先修 loader 生命周期，使用两份同契约的 U85 PTE | 两次使用相同 SHA-256 的 AXF。分别对照相同输入下各自的参考结果，检查 NPU delegate 确实执行，并记录 planned、method 和 temp 用量 |
| 2. 两个候选模型 | 加槽位表和选择入口。先支持启动时选择，再做显式运行时切换。切换时暂停采集、排空推理和 DMA、释放旧上下文，然后重建并复位应用状态 | 完成 A → B → A，检查结果、内存回收与失败处理。验证错误型号、截断或越界模型、缺算子、内存不足和 I/O 不匹配 |
| 3. WE2 Flash 持久化 | 用 SDK 的 `torch_mb_cls` 验证 U55 路线，核对固件区、模型区、擦除粒度与 XIP 可用性。先烧固件和模型，再测试 Bootloader 的 model-only 更新及断电重启 | 应用固件区域校验值相同，模型区域校验值改变，断电重启后运行新模型；与同一模型的已有基线对照，并记录推理时延和内存差异 |

原型描述符建议包含格式版本、模型 ID、实际长度、目标配置标识、应用契约 ID 和校验值。板级代码维护允许使用的槽位范围，先验证地址、长度和对齐，再构造 loader。CRC 或散列可以发现传输或存储损坏，需要验证来源时可加签名。若实板要在写入中断后仍能启动，可写入非活动槽，验证后原子提交活动槽索引，并保留已验证模型作为回退。固件与模型分别更新、同类模型的运行时切换、不同任务共用固件，这三项应分别验收。
