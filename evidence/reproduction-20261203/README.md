# 本次迁移验证证据

两种剪枝模式均执行了 Vela、独立 FVP 构建和 raw INT8 输出对比。board-build 为 192 KiB SRAM-only fixed 的编译/打包验证，没有进行烧录或新板测。

构建时位于待提交工作树，build-inputs.json 的 source_commit 是当时 HEAD（父提交），不能单凭该字段把新固件追溯到父提交。最终源码提交由 Release 的 release-manifest.json 指定；此处保留原记录不回写伪造历史。新构建工具会进一步记录工作树差异状态。

环境复用了本机已安装的 SDK、GNU、FVP、MLEK 与 Python 环境，输出目录为导出仓库自己的 artifacts；未做全新联网下载/安装验证。
