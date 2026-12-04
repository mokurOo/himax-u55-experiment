# 2026-12-03 整理验证

## 已通过

- Python AST / Bash 语法检查。
- 基线 manifest 的源模型、编译模型、单张样图、fixtures、原始 UART/CSV、FVP 参考与配置共 120 个文件的 SHA-256。
- 剪枝 Shared 与 Sram_Only 两条源模型 → Vela → 独立 CMake 构建 → Corstone-300 FVP → 参考输出对比流程：raw_outputs_identical=true，max_abs_int8_diff=0。
- 两条重新生成的 Vela 模型 SHA-256 均与仓库 models/compiled 的历史基线完全一致。
- 默认 192 KiB arena 的 qrcode-pruned-sram fixed 经 SDK overlay 编译和镜像生成完成；生成源中的 arena 常量为 196608 B。
- 单目标/单模式 Windows ZIP 生成、ZIP 完整性、manifest 逐文件 hash 校验。
- 故意给打包器不同模型时，固件/模型配对检查按预期拒绝。

结果摘录见 evidence/reproduction-20261203。所有过程在 WSL 内进行，误放 Windows 的本次审阅文件已迁出并清理。

## 验证边界

使用了本机已有的 GNU 13.3.1、FVP 11.27.42、SDK/MLEK 及 Python 环境缓存，通过仓库自身的默认路径入口复用。没有重新下载完整依赖或运行全新机器安装；setup.sh 的联网重建仍依赖外网与上游可用性。SDK 原 checkout 未被重写，验证输出在 github-export/artifacts。

本次没有连接开发板、烧录或运行新固件。192 KiB 仅通过编译/打包，未获得新的 arena 初始化结果、NPU 耗时、heap/stack/scratch 高水位；现有 8.626 ms 等数据属于 12 月 2 日 320 KiB arena 历史固件。新源码保持可用 arena_used_bytes 输出并明确其余组件未测，不把预留容量称为运行峰值。

本次没有重新运行所有 Pose、Person Detection、ExecuTorch 或 U85 实验；原始记录与脚本仍保留，其额外依赖见 EXPERIMENTS.md。Release 工具对五个历史烧录包逐项核对原 manifest、ZIP 内容和 ELF/image 对应关系，不宣称完成新板测。

本地生成 Release 后还会进行源码 archive 解包校验、离线 Git bundle 恢复、全部发布附件 SHA-256 与 ZIP 完整性检查。完整性检查不等价于在全新电脑构建。

GitHub 连接器查询当前远程返回 404，WSL 的限时 ls-remote 未获得分支信息；这不足以判断仓库不存在或是私有授权问题。本次不远程推送，也不创建 GitHub Release，本地提交和发布资产可直接用于后续上传。
