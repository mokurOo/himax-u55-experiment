# QR Code OBB 的 U55 FVP 与 WE2 固件复现

灰度二维码与条码 OBB 模型已由 Vela 5.2.0 编译为 Ethos-U55-64 模型，并在 Corstone-300 FVP 上使用 MLEK 22.02 的 TFLM `inference_runner` 成功推理。固定输入 `01.bmp` 的四个原始输出共 258,048 字节，与原始 TFLite 的 LiteRT CPU 输出逐字节一致。MLEK 的 DFL、角度解码和旋转 NMS 在该输入上输出一个 BARCODE 框，得分 0.762。WE2 固定图像固件和独立模型已构建、打包，当前环境没有枚举出可用串口，因此尚未烧写或验证板端 UART。

[FVP 检测可视化](artifacts/qrcode/qrcode-fvp.png) · [逐张量比较](artifacts/qrcode/comparison.json) · [FVP UART 日志](artifacts/qrcode/fvp/uart.log)

## 模型、输入和输出

源模型来自 WSL 的 `~/documents/python/zint_gen/usr_quant_nhwc_angle3d/tflite/model_int8.tflite`，SHA-256 为 `a29a4f56fc3994046a1024d86d61646a594d260c3e144f8b0d4009769f283784`。源模型没有 `ethos-u` 自定义算子。Vela 编译结果在 `artifacts/qrcode/vela/model_int8_vela.tflite`，SHA-256 为 `1786a47dad01c69b3eabd8b47949a4f6e201ec3c8930f70331eafbdbeca10778`。

| 张量 | 形状 | 类型和说明 |
| --- | --- | --- |
| 输入 | `[1,256,256,1]` | INT8，scale=`1/255`，zero point=`-128`，灰度像素映射为 `pixel - 128` |
| 检测头 0 | `[1,32,32,47]` | FP32，4×8 个 DFL bins 和 15 个类别分数 |
| 检测头 1 | `[1,16,16,47]` | 同上 |
| 检测头 2 | `[1,8,8,47]` | 同上 |
| 角度 | `[1,1,1344]` | FP32 原始角度 logits，按三个特征图顺序拼接 |

固定输入取自 MLEK Windows clone 的 `resources/qrcode/smaples/01.bmp`。样例本身是 256 × 256、8-bit 灰度图。主机参考直接运行源 TFLite，输入量化沿用模型参数。检测头的类别、DFL 和角度后处理实现对应 MLEK 的 `YoloV8NewPostProcess`，包括 class sigmoid、8-bin DFL、旋转框解码和旋转 NMS。这个单图验证用于检查工具链和数值一致性，不代表模型整体精度评估。

## Corstone-300 FVP

环境依赖沿用 [Person Detection FVP 笔记](FVP_REPRO.md) 和 [Hand Pose 复现笔记](HAND_POSE_REPRO.md)：MLEK 22.02、FVP Corstone SSE-300、Arm GNU Toolchain 13.3.1、Vela 5.2.0，以及含 LiteRT、NumPy 和 Pillow 的 `yolo_hand` Python 环境。

从工作区根目录运行：

```bash
cd ~/documents/himax_test
bash scripts/qrcode/run-fvp.sh
```

脚本先运行 CPU 基线并准备 INT8 输入，再以 `ethos-u55-64`、`My_Sys_Cfg`、`My_Mem_Mode_Parent` 和 Himax Vela INI 编译模型。之后它将 MLEK `inference_runner` 复制到 artifacts 下的 overlay，打开动态模型、输入和输出缓冲区，在 headless Corstone-300 FVP 中调用一次推理，并对比结果。脚本不改动 MLEK 或 Himax SDK 的源文件。

关键实测值：

- Vela 统计 327,418,176 MAC，报告 227 个 NPU 运算和 4 个 CPU `DEQUANTIZE` 运算。FVP TFLM 运算表对应一个 `ethos-u` 节点和四个 `DEQUANTIZE` 节点。
- TFLM tensor arena 实际使用 471,984 字节。固件分配 2 MiB arena，模型常量和输入分别从 FVP 地址 `0x90000000` 与 `0x92000000` 读取，输出从 `0x93000000` 导出。
- FVP 报告 NPU active cycles 为 8,602,010，四个输出张量共 258,048 字节。
- 所有 FVP 输出和 LiteRT CPU 输出逐字节相同，最大误差为 0。检测结果为 `class_id=0`、BARCODE、得分 `0.762041`、中心 `(139.66,137.05)`、宽高 `(43.10,22.27)`、角度约 `90.50°`。

`artifacts/qrcode/qrcode-fvp.png` 是主机使用原图和 FVP 输出生成的可视化，包含灰度原图和旋转框。FVP 自动运行模式关闭仿真器图形面板，便于自动比较原始张量。

可通过环境变量替换源模型、样例和 LiteRT Python：

```bash
QRCODE_MODEL=/path/to/model_int8.tflite \
QRCODE_IMAGE=/path/to/input.bmp \
QRCODE_PYTHON=/path/to/python \
bash scripts/qrcode/run-fvp.sh
```

替换模型需要继续满足此文列出的一个 INT8 灰度输入、三个 47 通道 FP32 NHWC 检测头和一个 1,344 元素 FP32 角度输出契约。

## WE2 固定图像固件

运行 `run-fvp.sh` 会生成板端程序内置的灰度 fixture：`artifacts/qrcode/qrcode_fixture.inc`。使用固定样例构建和打包 WE2 固件：

```bash
cd ~/documents/himax_test
bash scripts/qrcode/build-we2.sh
```

自定义固件复用 SDK `tflm_yolov8_pose` 的 TrustZone Secure-only 启动和 U55 驱动设置，通过独立 overlay 替换 TFLM 推理代码。固件在启动时把内置灰度图量化为 INT8，调用模型一次，并输出最高分候选的类别、置信度、框和角度。为避免把样例 C++ 解码器误当成完整 MLEK 后处理，此固件只打印最高分候选，未加入 MLEK 的旋转 NMS。完整旋转框检测结果以 FVP/MLEK 验证为准。

构建产物：

- `artifacts/qrcode/firmware/fixed/output.img`：344 KiB 的打包固件镜像。
- `artifacts/qrcode/vela/model_int8_vela.tflite`：独立 U55 模型，约 1.2 MiB。
- `artifacts/qrcode/firmware/fixed/build.log`、`package.log` 和 `SHA256SUMS`：构建、打包记录及校验值。

模型仍独立写入 QSPI Flash。模型偏移为 `0x3BB000`，应用映射地址为 `0x3A3BB000`；本次 Vela 模型大小为 1,211,904 字节，写入范围 `[0x3BB000, 0x4E2E00)`。先按 [Himax 固件复现笔记](HIMAX_FIRMWARE_REPRO.md) 准备 XMODEM Python 环境。烧写示例如下，执行前将 `port` 改为 WE2 的实际串口，XMODEM 发送过程中按 SDK 提示短按 Reset：

```bash
cd ~/documents/himax_test
sdk="$PWD/Seeed_Grove_Vision_AI_Module_V2"
out="$PWD/artifacts/qrcode"
port=/dev/ttyACM0
xmodem_python="$PWD/.himax-deps/venv-xmodem/bin/python"

"$xmodem_python" "$sdk/xmodem/xmodem_send.py" \
  --port="$port" --baudrate=921600 --protocol=xmodem \
  --file="$out/firmware/fixed/output.img" \
  --model="$out/vela/model_int8_vela.tflite 0x3BB000 0x00000"
```

烧写结束后先打开 UART 监听，再按 Reset：

```bash
"$xmodem_python" -m serial.tools.miniterm --raw "$port" 921600
```

预期日志包含 `QRCODE_READY`、`QRCODE_TOP` 和 `QRCODE_COMPLETE top_candidate=1`。当前环境没有 `/dev/ttyACM*` 或 `/dev/ttyUSB*` 设备，因此此处只完成固件构建与打包，尚未执行烧写。
