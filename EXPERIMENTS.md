# U85 和 ExecuTorch 实验补充

本文件保存需要额外依赖的实验入口。日常 U55 TFLite 复现从 README 开始。

## MLEK-MC 依赖

`dependencies.lock.json` 记录了 MLEK-MC 的 URL、完整 commit、实际使用的 ExecuTorch 和核心依赖 commit。获取工程后应按该清单对齐版本，并按其自带说明建立 Python 环境及第三方依赖。

`configs/u85-512-build.json` 和 `configs/executorch-u55-build.json` 从实际构建缓存中提取。文件中的原始绝对路径用于追溯，换机器时将工程路径改到新的 checkout，将输出路径改到当前 `artifacts/`。它们是配置记录，尚未包装为自动构建脚本。

## U85-512

构建选择 `mps4` / `sse-320`、`Z512`、`Shared_Sram`、TFLM、动态加载 inference runner、2 MiB arena，并开启 TA。TA 文件选择 `configs/u85-512/ta_512.cmake`。

以两个源模型分别运行 Vela，使用 `--accelerator-config ethos-u85-512 --config configs/u85-512/vela.ini --system-config Experiment_OSPI --memory-mode Shared_Sram`。把编译结果保存到 `artifacts/u85-512/hand-pose/model_int8_pixel_split_branchwise_vela.tflite` 和 `artifacts/u85-512/qrcode/model_int8_vela.tflite`。文件名与运行脚本的约定一致。

先运行 U55 的 Pose 和二维码脚本准备输入，构建得到的 AXF 放到 `artifacts/u85-512/build/bin/mlek_inference_runner.axf` 后执行。

```bash
bash scripts/run-u85-512-fvp.sh hand-pose
bash scripts/run-u85-512-fvp.sh qrcode
```

## ExecuTorch Pose

`source/executorch-use-cases/yolov8_pose/` 包含外置 PTE 指针、DDR 中 CPU 方法池以及四路输出导出代码。构建将 `USE_CASES_SEARCH_DIR_LIST` 指向 `source/executorch-use-cases`，`yolov8_pose_LABELS_YAML_FILE` 指向同目录下的 `hand_pose.yaml`。CPU 方法池为 2 MiB，NPU scratch 起始地址为 `0x31000000`、大小为 1 MiB。

`models/hand_pose_mixed.pt2` 是原混合精度 PT2。`source/pt2pte/compile_quantized.py` 及其相对导入模块保存了当时的本地工具实现。该工具还需要兼容的 Torch、TorchAO、ExecuTorch Python 后端和 CMSIS-NN 绑定，原工具环境为 Torch 2.13.0+cpu、TorchAO 0.18.0+cpu、ExecuTorch 1.4.1+e4d02f4。后端源码 commit 另见 lock 文件。整个 Python 工具环境的重建尚未自动化。

PTE 编译选 `ethos-u55-64`、`My_Sys_Cfg`、`My_Mem_Mode_Parent` 和 `--optimise Size`。编译报告记录在 `artifacts/pose-deployment/executorch/` 下，原始命令、编译版本和模型大小可供核对。

已有一对匹配的 AXF / PTE 时，可显式指定路径运行，避免依赖旧构建缓存。

```bash
POSE_FVP_AXF=/absolute/path/mlek_yolov8_pose.axf \
POSE_FVP_PTE=/absolute/path/pose.pte \
POSE_FVP_OUT="$PWD/artifacts/pose-deployment/executorch/rerun" \
  bash scripts/hand-pose/run-executorch-fvp.sh
```

三轮直接编译都能结束应用，但存在 NPU 类型错误和张量偏差，检查脚本应返回失败。只有这些直接编译的结果纳入阶段结论。未完成的 CPU 算子回退尝试没有纳入整理。
