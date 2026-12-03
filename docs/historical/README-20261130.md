# Himax WE2 与 Ethos-U 仿真实验

这个仓库保存 Person Detection、手部 Pose、二维码 OBB 的复现脚本、定制用例、配置和已有实验记录。默认环境是 Ubuntu 24.04 / WSL2、Python 3.12、Arm GNU 13.3.1。

| 用例 | 当前验证结果 | 操作笔记 |
| --- | --- | --- |
| Person Detection | U55 FVP 的 CPU / 官方 NPU / 重编 NPU 三组结果一致 | [FVP_REPRO.md](FVP_REPRO.md) |
| 21 点手部 Pose | TFLite U55 FVP 输出与主机逐字节一致；WE2 固件已构建 | [HAND_POSE_REPRO.md](HAND_POSE_REPRO.md) |
| 二维码 OBB | TFLite U55 FVP 已验证；WE2 固件已构建 | [QRCODE_REPRO.md](QRCODE_REPRO.md) |
| U85-512 对照 | 两模型已完成 Shared SRAM、400 MHz 假设下的 FVP 测试 | [综合记录](HIMAX_WE2_模型外置加载与固件复现.md) |
| ExecuTorch Pose | PTE 能执行，三轮直接 lowering 均存在类型错误和输出差异 | [阶段结果](HAND_POSE_REPRO.md#executorch-pt2--pte--corstone-300-fvp) |
| WE2 模型外置与换模 | 固件构建、模型 A/B 仿真已做；实板烧写及断电验证待做 | [模型加载分析](HIMAX_MODEL_STORAGE.md) |

## 环境和最短复现路径

系统依赖安装一次。FVP 和 GNU 工具链自行按对应发行包安装，当前 U55 基线是 FVP 11.27.42。

```bash
sudo apt-get update
sudo apt-get install -y git curl patch cmake make ninja-build build-essential \
  python3 python3-venv python3-dev unzip xterm libx11-6 libxext6 libsm6 libice6
bash scripts/setup.sh
export HIMAX_GCC="$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin"
export HIMAX_FVP="$HOME/FVP_Corstone_SSE-300"

bash scripts/run-person-detection.sh rebuilt-npu
bash scripts/hand-pose/run-fvp.sh
bash scripts/qrcode/run-fvp.sh
```

`setup.sh` 获取固定 commit 的 Himax FVP 工程及 SDK，校验 MLEK 22.02 发布包并应用保存的补丁，安装三套独立 Python 环境。初次编译可能继续下载 TFLM 的第三方依赖，需要联网。模型、样图已放在 `models/` 和 `samples/`，Pose/OBB 脚本默认使用仓库内文件。

Person Detection 应打印 `passed (7 images)`。Pose 与 OBB 的成功判定由脚本中的数值对比完成，输出放到 `artifacts/hand-pose/` 和 `artifacts/qrcode/`。这些目录中已跟踪的少量文件是历史证据，运行后可用 `git diff` 对照。

WE2 固件构建先运行对应 FVP 脚本，生成板端固定样图数组，然后执行下面的命令。

```bash
bash scripts/hand-pose/build-we2.sh fixed
bash scripts/qrcode/build-we2.sh
```

板端复现、串口和烧写命令见各用例笔记。WE2 固件当前只完成主机侧编译打包，最终结果需要实板验证。

## 文件和版本

- `dependencies.lock.json` 保存上游仓库完整 commit 和发布包校验值。SDK、MLEK、虚拟环境通过脚本获取。
- `patches/` 保存 Himax FVP 工程修改和 MLEK 22.02 相对原发布包的改动，包含 Himax 兼容性覆盖。
- `configs/u55/` 保存 U55 Vela 和 TA。运行脚本沿用已固定 commit 的 `ML_FVP_EVALUATION/vela/himax_vela.ini`，内容与这里的快照一致。
- `configs/u85-512/` 保存 `Experiment_OSPI` 和 `ta_512`。U85 runner 使用 `HIMAX_FVP_320` 指定 Corstone-320 安装目录。
- `models/manifest.json` 保存四份原始模型的来源、大小及 SHA-256，模型 B 用于同契约换模实验。
- `source/executorch-use-cases/` 保存从产物目录提取的用例覆盖。`source/pt2pte/` 保存当时本地 PT2 工具源码，其项目元数据另附。
- `artifacts/` 仅跟踪精选 JSON、CSV、图像和日志。构建缓存、AXF、固件镜像和完整中间产物由脚本生成。
- 原有专题文档保留当时的绝对路径及结果描述，迁移后的模型默认路径以本 README 和脚本为准。

U55 Vela 的频率假设是 400 MHz，原 U55 TA 保持不变。U55 脚本未显式设置 FVP 核心时钟，性能比较使用 NPU 周期除以 400 MHz。U85 runner 显式设置 400 MHz。Vela SRAM 延迟和 TA SRAM 延迟存在 16 / 32 cycles 的差异，复现时应保留并注明。

## 尚需单独准备的实验

U85 runner 和 ExecuTorch runner 是运行已有 AXF/模型的入口。它们依赖额外的 MLEK-MC 工程和编译产物。`EXPERIMENTS.md` 保存对应版本、完整 CMake 配置快照及 PTE 信息。ExecuTorch lowering 的算子回退实验在完成前已停止，现有证据只覆盖三轮直接编译。

本次整理完成源码提取、路径调整和静态检查，按要求没有执行新目录干净复现。依赖下载、安装脚本及新增配置入口尚需在实际使用时验证。

## 本地 Git 与后续上传

目录已初始化为本地 Git 仓库并暂存文件，可先运行 `git diff --cached --stat` 和 `git status` 审阅，再用自己的 Git 身份创建首个提交并连接远程仓库。

第三方源码保留原版权标记，许可证副本见 `licenses/` 和对应上游。模型及样图来自当前工作区，原始路径记在清单及笔记中，公开发布时应确认它们的授权范围。
