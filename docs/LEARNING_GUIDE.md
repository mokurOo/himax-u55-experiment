# 从模型到实板的学习路线

## 一、先看可核对的结果

运行 `python3 tools/check_repro.py`，打开 `reports/we2-20261203/report-local.md`。先理解 NPU wall time、Invoke、摄像头端到端时间三种口径；读取 `evidence/board/measurements/12021737/qrcode-pruned-sram/20261202-173853/serial.log`，对应查找 WE2_SRAM_LOAD、QRCODE_READY、WE2_SINGLE、WE2_PMU。

## 二、模型如何变成 NPU 命令

源模型位于 models/qrcode_pruned.tflite，样图位于 samples/qrcode_pruned.bmp。`scripts/qrcode-pruned/validate.py` 生成灰度 INT8 输入、参考输出和 fixture。两个 run-fvp.sh 对同源模型分别执行 Shared 和 Sram_Only 的 Vela 编译，配置见 configs/u55；编译后的 FlatBuffer 包含编码权重、命令流与元数据，不只是原始权重。

```mermaid
flowchart LR
  A[源 TFLite 与参考图] --> B[主机 LiteRT 参考输出]
  A --> C[Vela 编译模型]
  C --> D[Corstone-300 FVP]
  B --> E[逐元素比较]
  D --> E
  C --> F[WE2 独立模型槽]
  F --> G[Flash Shared 或启动搬入 SRAM]
  G --> H[实板 PMU 与 UART]
```

## 三、移植与内存

`scripts/board-yolo/prepare.py` 从固定 SDK 创建 overlay，原 SDK 不被重写。fixed 将单张图数组放入 .algo；perf/preview 改为相机输入。源码入口是 scripts/qrcode-pruned-sram/we2_fixed_qrcode_pruned_sram.cpp，关注 mm_reserve_align、CopyWords32、D-Cache clean、MicroInterpreter 与 arena_used_bytes。该工程的 application code 在 ITCM、静态数据和堆栈在 DTCM，不要把全部代码体积塞进主系统 SRAM 图。

arena 预留与实用不同；scratch 在共享 arena 内部不能重复计数。heap/stack 目前只有预留，无运行高水位。固定样图和相机缓冲属于不同模式，模型指针地址也不同。先用历史 320 KiB 显式回放，再研究默认 192 KiB 构建；后者必须经过实板初始化与运行验证才能形成新性能结论。

## 四、研究访存瓶颈

在 experiment.hpp 对照 PMU 4 组事件；每个数据 beat 按 8 B 换算，带宽为流量除以对应 NPU 时间。阻塞、权重等待、MAC 活跃可能重叠，不能相加成时间占比。we2_membw.cpp 用 CPU 冷区间测试存储，与 NPU 模型负载均值不同。不要把器件理论频率、控制器频率与 SPI 线上 SCK 混为一谈。

## 五、做一个能追溯的新实验

一次只改变模型、存储策略或 AXI 路由中的一项；保留源模型与编译模型 SHA、Vela 配置、固件 ELF、build-inputs.json、样图、串口原文和 CSV。用新的实验 ID 归档，保留原基线。相机 perf 与 fixed 各自记录，不用摄像头帧率推导 NPU 极限；重复运行并保留分布后再讨论微小差异。

## 六、继续拓展

从 README 中的 Pose / Person Detection 文档入手学习多输入输出和 CPU 回退。ExecuTorch 与 U85 是额外学习分支，已有运行日志不代表所有 lowering、板端或源码重建路径已通过；边界见 EXPERIMENTS.md。
