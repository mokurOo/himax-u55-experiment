# 手部 Pose 的 U55 仿真与 WE2 固件复现

固定图像 `test03.jpg` 已在 Corstone-300 FVP 上跑完 Ethos-U55-64 推理。四个输出张量共 279,888 字节，与原始 TFLite 在主机上的 LiteRT CPU 输出逐字节一致。两边都选中候选框 885，得分 0.942878，并输出 21 个关键点。WE2 的官方 Pose 和自定义固定图像固件均已构建并打包。上板启动和串口结果待验证。

[骨架叠加图](artifacts/hand-pose/fvp-pose.png) · [逐点对比](artifacts/hand-pose/comparison.json) · [FVP UART 日志](artifacts/hand-pose/fvp/uart.log)

## 模型和固定输入

源模型取自 WSL 的 `~/documents/python/yolo_hand/results/runs/yolo_hand_pose_224/export/model_int8_pixel_split_branchwise.tflite`。FlatBuffer 算子表无 `ethos-u`，SHA-256 为 `888c1757d780746594bd1a11185759609d6eef03dbb87fdafd8e6e5770efbdf9`。模型主体已量化，外部接口仍为 FP32。检测框和关键点坐标以 **224 × 224 输入图像里的像素**为单位，分数为概率。

| 张量 | 形状和布局 | 含义 |
| --- | --- | --- |
| 输入 | `[1,3,224,224]`，NCHW | RGB 中心方形裁剪和双线性缩放后除以 255 |
| 输出 0 | `[1,4,1029]` | `cx,cy,w,h` |
| 输出 1 | `[1,1,1029]` | 候选手框的分数 |
| 输出 2 | `[1,42,1029]` | 21 个交错排列的 `x,y` |
| 输出 3 | `[1,21,1029]` | 21 个关键点的分数 |

测试图来自 Windows `mlek-client` 的 `resources/yolov8_pose/samples/test03.jpg`。主机生成的 `input.png`、FVP 的 `input-f32.bin` 和板端内置 RGB 样例使用同一份裁剪与缩放结果。首版验证场景只取分数最高且达到 0.25 的一个手框。

## Corstone-300 FVP

在当前 Ubuntu 24.04 工作区执行。依赖沿用 [Person Detection FVP 笔记](FVP_REPRO.md) 中的 MLEK 22.02、FVP 11.27.42、Arm GNU 13.3.1 和 Vela 5.2.0。主机参考使用 `~/documents/python/yolo_hand/.venv/bin/python` 中的 LiteRT、NumPy 和 Pillow。

```bash
cd ~/documents/himax_test
bash scripts/hand-pose/run-fvp.sh
```

可以通过 `HAND_POSE_MODEL`、`HAND_POSE_IMAGE`、`HAND_POSE_PYTHON` 指定来源。替换模型须保持上面的四输出契约，替换测试图须含有可检出的手。FVP 与编译器路径沿用 `HIMAX_FVP` 和 `HIMAX_GCC`。复用已有构建目录时，本机完整复跑约 2 分 30 秒，`HAND_POSE_INVOKE_BEGIN` 与完成日志之间可能有几分钟无输出。

脚本先执行主机 CPU 基线，再以 `ethos-u55-64`、`My_Sys_Cfg`、`My_Mem_Mode_Parent` 和 Himax 仿真 INI 配置编译源模型。Vela 报告中的 301 个 NPU 算子合并为一个 `ethos-u` 节点。TFLM 实际执行一次 CPU `QUANTIZE`、一次 NPU 调用和四次 CPU `DEQUANTIZE`。实测 tensor arena 使用 1,137,040 字节，FVP 记录的 NPU active cycles 为 22,296,845。 [Vela 报告](artifacts/hand-pose/vela/compile.log)

MLEK `inference_runner` 使用外置模型。FVP 在 `0x90000000` 注入 TFLite，在 `0x92000000` 注入输入，并从 `0x93000000` 导出四个连续张量。脚本显式传入 IFM 和 OFM 地址，并在产物目录生成去除 LCD 文本绘制的副本，启动 headless FVP。终端结束后即可打开骨架 PNG。图像坐标和输出内容应从 `comparison.json` 查看。

## ExecuTorch PT2 → PTE → Corstone-300 FVP

用 MLEK-MC 的 `yolov8_pose` 应用复用上面的固定图和四路输出契约。固件在构建时从 PTE 生成 CPU 算子列表，仿真启动时再把原 PTE 注入 `0x90000000`。在后处理前从 `0x93000000` 导出四个 FP32 张量，与对应 PT2 的主机输出比对。编译使用 `ethos-u55-64`、`My_Sys_Cfg`、`My_Mem_Mode_Parent` 和 `--optimise Size`。FVP 开启原 U55 `ta_config_u55_high_end`，采用 Shared SRAM；Vela 频率假设为 400 MHz。

在当前工作区中复用已经配置好的构建目录。下面的命令选择已编出的 INT8 对照 PTE 并重新链接匹配的 AXF。运行日志和 `output.bin` 写到单独的复跑目录。脚本在检测数或 FVP 错误检查未通过时返回非零退出码。

```bash
cd ~/documents/himax_test
out="$PWD/artifacts/pose-deployment/executorch/fvp"
mlek="$HOME/documents/mlek_mc/ml-embedded-evaluation-kit"
gcc="${HIMAX_GCC:-$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin}"
export PATH="$mlek/resources_downloaded/env/bin:$gcc:$PATH"
export VIRTUAL_ENV="$mlek/resources_downloaded/env" PYTHONDONTWRITEBYTECODE=1
pte=$(find "$out/int8-control" -type f -name '*.pte' -print -quit)
cmake -S "$mlek" -B "$out/build" -Dyolov8_pose_MODEL_PATH:FILEPATH="$pte"
cmake --build "$out/build" --target mlek_yolov8_pose -j 8
POSE_FVP_OUT="$out/rerun-int8" bash scripts/hand-pose/run-executorch-fvp.sh
```

| PT2 激活量化 | Vela | 主机最高分 | FVP 最高分 | FVP 检测数 | FVP 报错 |
| --- | --- | ---: | ---: | ---: | --- |
| INT8/INT16 | 5.1.0 | 0.9422 | 0.2299 | 0 | `Invalid data type, ifm=5 ofm=3` |
| INT8/INT16 | 5.2.0 | 0.9422 | 0.2299 | 0 | 同上，外加 17 条 activation 与 OFM 类型不一致 |
| INT8 对照 | 5.2.0 | 0.9347 | 0.2073 | 0 | `Invalid data type, ifm=5 ofm=1` |

三轮都加载了外置 PTE、进入包含三个 Ethos-U delegate 的 `forward`，并导出 279,888 字节的原始输出。四个张量与各自的主机参考均存在明显差异，因此直接 lowering 的 PTE 在当前 FVP 配置下未通过功能验证。这些运行的周期仅用于诊断。INT8 对照也复现了类型错误，具体出错算子还未定位。 [混合精度输出对照](artifacts/pose-deployment/executorch/fvp/comparison.json) · [INT8 输出对照](artifacts/pose-deployment/executorch/fvp/int8-control/comparison.json)

## WE2 固件构建和烧写

```bash
cd ~/documents/himax_test
bash scripts/hand-pose/build-we2.sh official
bash scripts/hand-pose/build-we2.sh fixed
```

`official` 生成可接摄像头的原版 256 × 256、17 点 Pose 固件，配套模型由 SDK 提供。`fixed` 生成 224 × 224、21 点的固定图像固件，使用 FVP 脚本生成的 `hand_pose_fixture.inc`，并从外置 QSPI Flash 加载同一份 U55 TFLite。固定图像版复用 SDK 的 Bootloader、XIP 和 NPU 驱动。它在启动时执行一次，直接在 UART 打印结果，不启动摄像头管线。当前固件镜像分别为 360,448 和 438,272 字节。固定图像版在 SRAM 为 TFLM 预留 1.25 MiB，镜像中只有固件和 RGB 样例，模型仍单独写入。

板卡串口可在 WSL 访问后，准备独立的 XMODEM 环境。先确认 `port` 指向 WE2。关闭占用该串口的监听器，每条烧写命令启动后根据 SDK 提示短按 Reset。建议先跑官方固件和官方模型验证板卡和摄像头，然后烧写固定图像版和它的配套模型。

```bash
cd ~/documents/himax_test
sdk="$PWD/Seeed_Grove_Vision_AI_Module_V2"
out="$PWD/artifacts/hand-pose"
port=/dev/ttyACM0
python3 -m venv .himax-deps/venv-xmodem
xmodem_python="$PWD/.himax-deps/venv-xmodem/bin/python"
"$xmodem_python" -m pip install -r "$sdk/xmodem/requirements.txt"

"$xmodem_python" "$sdk/xmodem/xmodem_send.py" \
  --port="$port" --baudrate=921600 --protocol=xmodem \
  --file="$out/firmware/official/output.img" \
  --model="$sdk/model_zoo/tflm_yolov8_pose/yolov8n_pose_256_vela_3_9_0x3BB000.tflite 0x3BB000 0x00000"

"$xmodem_python" "$sdk/xmodem/xmodem_send.py" \
  --port="$port" --baudrate=921600 --protocol=xmodem \
  --file="$out/firmware/fixed/output.img" \
  --model="$out/vela/model_int8_pixel_split_branchwise_vela.tflite 0x3BB000 0x00000"
```

两组模型写入相同的 Flash 偏移 `0x3BB000`，应用通过映射地址 `0x3A3BB000` 读取。固定图像模型 3,377,184 字节，写入范围为 `[0x3BB000, 0x6F3820)`。两套模型和固件按组使用，该范围内已有的其他模型会被覆盖。 [Himax 官方 Pose 烧写说明](Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S/app/scenario_app/tflm_yolov8_pose/README.md)

烧写进程退出后，先开监听再按一次 Reset，避免错过固定图像版的启动输出。

```bash
"$xmodem_python" -m serial.tools.miniterm --raw "$port" 921600
```

检查 UART 是否出现 `HAND_POSE_READY`、`HAND_POSE_BOX`、21 行 `HAND_POSE_POINT` 和 `HAND_POSE_COMPLETE points=21`。框的 `cx_milli`、`cy_milli` 等字段除以 1000 后为像素坐标，`score_milli` 除以 1000 后为置信度。实板首轮对照值为候选 885、框中心约 `(55.25, 121.73)`、得分约 0.943。板子的启动、NPU 驱动兼容性和最终输出以串口实测为准。

## 二维码 OBB 源模型

下一个用例可从 WSL 的 `~/documents/python/zint_gen/usr_quant_nhwc_angle3d/tflite/model_int8.tflite` 起步。这份未经过 Vela 的模型无 `ethos-u` 算子，与 Windows 库同名的 `usr_quant_nhwc_angle3d/tflite/model_int8.tflite` 逐字节一致。其输入为 INT8 `[1,256,256,1]`，输出为三个 FP32 47 通道检测头和一个 FP32 `[1,1,1344]` 角度张量。

该二维码 OBB 模型已完成 U55 Vela 编译、Corstone-300 FVP 数值比对和 WE2 固定图像固件打包。复现命令和结果见 [QRCODE_REPRO.md](QRCODE_REPRO.md)。
