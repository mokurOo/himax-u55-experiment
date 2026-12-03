# WE2 实板复现基线（候选 v2026.12.03-we2-board）

包含源模型、精确 Vela 产物、单张参考图与 fixture、固定依赖、构建/烧录脚本、原始 UART/CSV、FVP 参考输出、存储与 NPU 性能图表和学习路线。

## 资产用途

- source.tar.gz：当前提交的完整受跟踪源码、关键数据和报告，可解压后按 README 使用。
- repository.bundle：完整本地 Git 历史，可用 `git clone repository.bundle himax-u55-experiment` 离线恢复；依赖工具链仍需单独准备。
- grove-v2-{pose,qrcode,qrcode-pruned,qrcode-pruned-sram,membw}.zip：12 月 2 日历史实测配对固件、模型与 Windows 工具，文件保留原样。
- firmware-debug.zip：各模式对应 ELF 与 readelf section / segment 布局，支持后续内存分析。
- release-manifest.json：精确源码 commit、包 hash、历史 arena 与新构建 arena 的区别。
- SHA256SUMS：所有发布附件的校验值；下载后用 tools/verify_release.py 校验。

## 核心数据与口径

剪枝模型 Flash / SRAM-only NPU 分别为 13.599 / 8.626 ms。SRAM-only 常驻模型含对齐 357,696 B、arena 实用 185,024 B；这些不是整机 SRAM 同时峰值。历史剪枝包 arena 容量 320 KiB。源码新剪枝构建默认 192 KiB；没有新增实板验证，不能宣称它已达到历史数据。heap、stack、独立 scratch 高水位未测。

已有包 manifest 的实板“待验证”是原打包模板的历史文字；真实测量范围见 evidence/board、BOARD_YOLO_RESULTS.md 与本说明，不能将其扩展成所有模式、所有新构建均已板测。固定输入数值一致性的 FVP 证据也不替代检测精度或实板所有输出的校验。

## 发布前检查

本次本地整理与验证情况见 VALIDATION.md。GitHub 远端上传和 Release 发布不由 make_release.py 自动执行。确认要发布的仓库可见性及模型/样图许可后，先推送对应源码提交及 tag，再将本目录全部资产作为同一 Release 上传。不要用当前 main 的自动源码快照代替 release-manifest.json 指定的提交。
