# Git 使用约定

RC-Lab 的 Git 工作树通过 `origin` 对应 [GitHub 公开仓库](https://github.com/tuosenTH/jlc-ai-rc-lab)。主分支首条提交记录的是 2026 年 12 月 10 日入库时的基线。后续实际开发按轮次提交或开 PR。早期工作见[开发日志](../CHANGELOG.md)与[源码快照索引](source-checkpoints.md)，索引保留源码留档时间及恢复提交的对应关系。

## 开始下一轮

```powershell
git status -sb
git switch main
git pull --ff-only
git switch -c feature/short-name
```

保留现有未提交修改。先跑相关复验，按文件加入变更（不盲目用 `git add .`），说明这轮做了什么、验证了什么、还没覆盖什么。

```powershell
git add -- CHANGELOG.md <本轮代码文件>
git diff --cached --check
git diff --cached --stat
git commit -m "feat: describe the actual change"
git push -u origin HEAD
```

GitHub 上可将该分支用 PR 合入 `main`。只读查看用 `git log --oneline --decorate`、`git show <提交号>`。共享分支已推送的错误，用 `git revert <提交号>` 生成反向提交，校验后再推送，不用强推重写记录。大改前先做独立工作副本或本地备份。

`runs`、`work`、`models`、`generated_models` 和目录中的私有原始记录不纳入版本控制。新复验脚本、外部样例或证据文件单独核对来源、授权与隐私，必要时只记录来源、哈希和复现方法。不要提交账号凭据、用户的私有工程、厂商原始模型包或模型权重。
