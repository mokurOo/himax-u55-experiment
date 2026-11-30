# Himax Person Detection 的 FVP 复现

本工程在 Corstone-300 FVP 上用 Cortex-M55 和 Ethos-U55-64 运行 Himax Person Detection。已验证 Ubuntu 24.04 x86-64、Arm MLEK 22.02、Vela 5.2.0、Arm GNU 13.3.1 和 FVP 11.27.42。

## 环境

- `ML_FVP_EVALUATION/` 提供 Himax 样例源码、官方模型、Vela 配置和七张 BMP。
- `.himax-deps/mlek-22.02/` 是按 Himax 说明准备并应用源码覆盖的 MLEK。其 `dependencies/` 中应有 CMSIS、Ethos-U core driver、core platform 和 TFLite Micro 源码。
- `.himax-deps/venv-mlek/` 用于生成 C++ 输入与模型代码，需能导入 `PIL`、`numpy` 和 `jinja2`。`.himax-deps/venv-vela/` 提供 Vela 5.2.0。
- 脚本默认从 `~/FVP_Corstone_SSE-300` 查找 FVP，从 `~/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin` 查找编译器。路径有变可设 `HIMAX_FVP` 和 `HIMAX_GCC`。脚本会清理构建过程的 FVP 库路径，只在启动 FVP 时加载它的运行环境。

在新工作区准备 MLEK 22.02 和源码覆盖时，参照 [Himax 的 Prerequisites](https://github.com/HimaxWiseEyePlus/ML_FVP_EVALUATION#prerequisites)。已有工作区可直接执行下一节。

## 批量运行

在 WSL Bash 中运行以下命令。默认会构建并运行三组，每组处理七张相同的图。

```bash
cd ~/documents/himax_test
bash scripts/run-person-detection.sh
```

只验证本次重新编译的模型可运行 `bash scripts/run-person-detection.sh rebuilt-npu`。脚本以 `ethos-u55-64`、`My_Sys_Cfg` 和 `My_Mem_Mode_Parent` 编译原始 INT8 `.tflite`，再将各组模型链接进对应的 MLEK AXF。

| 参数 | 模型和运行方式 |
| --- | --- |
| `official-npu` | Himax 仓库随附的 U55-64 模型 |
| `rebuilt-npu` | 本次由 Vela 5.2.0 编译的 U55-64 模型 |
| `cpu` | 原始 INT8 模型，由 Cortex-M55 执行 |

通过时，每组打印 `passed (7 images)`。已验证三组的逐图 INT8 分数一致。两组 NPU 运行均有非零 NPU 活跃周期，CPU 对照为零。

## LCD 查看

从支持图形显示的 WSL 终端运行：

```bash
bash scripts/run-person-detection.sh --lcd
```

它默认运行 `rebuilt-npu`，自动推理第一张图，并保留图片、分类和分数。无需连接 Telnet。查看完毕后，在启动终端按 `Ctrl+C`。Corstone-300 自带的面板仍会显示 VGA 和 Terminal 占位区。

如果 Windows 任务栏只有空白缩略图，并出现 `[WARN:COPY MODE]`，可先保存 WSL 中正在进行的工作，在 PowerShell 用 `wsl --shutdown` 重启 WSL。重新打开 WSL，先用 `xterm` 检查窗口能否显示，再启动 FVP。 [WSLg 问题记录](https://github.com/microsoft/wslg/issues/1456)

## 产物和排查

输出位于 [`artifacts/person-detection/`](artifacts/person-detection/)。

- `vela/person_int8_model_vela.tflite` 和 `vela/compile.log` 是编译产物和报告。已验证的报告显示 57 个算子分配到 NPU、CPU 回退为零、SRAM 用量 72.73 KiB。
- `build-<variant>-batch/bin/ethos-u-img_person_detect.axf` 和 `<variant>.uart.log` 是对应的批量测试镜像和串口日志。LCD 版使用 `build-<variant>-lcd/` 和 `<variant>.lcd.uart.log`。
- [`results.csv`](artifacts/person-detection/results.csv) 是已验证的逐图结果快照。[`versions.txt`](artifacts/person-detection/versions.txt) 记录参考版本。

若首次构建停在 FlatBuffers 等第三方库下载，在能联网的 WSL Bash 中，从工作区执行下面的命令。Make 会从 `PATH` 里调用 Python，因此需要把已装 Pillow 的虚拟环境放在最前面。

```bash
(
  unset LD_LIBRARY_PATH PYTHONHOME
  cd ~/documents/himax_test || exit 1
  export PATH="$PWD/.himax-deps/venv-mlek/bin:$PATH"
  cd .himax-deps/mlek-22.02/dependencies/tensorflow || exit 1
  make -f tensorflow/lite/micro/tools/make/Makefile third_party_downloads
)
```
