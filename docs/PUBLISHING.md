# 上传已准备的源码和 Release

本次本地输出位于 dist/v2026.12.03-we2-board，实际源码提交见该目录 release-manifest.json。发布前先确认 origin 属于你预期的 GitHub 仓库、可见性与访问权限；本次连接器返回 404，未执行远程写入。

从 github-export 目录，使用已配置好认证的 Git/GitHub CLI：

```bash
git remote -v
git status --short
git push origin codex/we2-board-repro-20261203
# 本地 tag 已指向最终源码提交，核对后上传：
git push origin v2026.12.03-we2-board
# 如需先在 GitHub 检查附件，创建草稿 Release：
gh release create v2026.12.03-we2-board dist/v2026.12.03-we2-board/* \
  --repo mokurOo/himax-u55-experiment --verify-tag --draft \
  --title 'WE2 实板复现基线 2026-12-03' --notes-file RELEASE_NOTES.md
```

若该远程不是目标仓库，先修改 origin，再推送；不要推送到不确定的仓库。GitHub CLI 是可选的，也可在 GitHub 网页选择已上传的同一 tag，手动上传 dist 中全部文件。不要上传 dist 之外的 artifacts、SDK、venv、本机配置或缓存。

提交分支可通过 PR 合入主分支，Release 必须绑定 release-manifest.json 指定的源码提交。本次默认分支不被强推或重写。新电脑可直接使用 Release 的 source.tar.gz，或 `git clone repository.bundle` 后按 README 操作，不需要等主分支合并。
