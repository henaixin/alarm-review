# 内网 GitHub Actions Runner 配置

CRIP 冒烟任务需要访问内网平台，因此不能使用 GitHub-hosted runner。仓库工作流会选择带有以下标签的 self-hosted runner：

```text
self-hosted, linux, x64, crip-internal
```

## 注册机器要求

- Linux x64
- 可以访问配置中的 CRIP 地址和端口
- Python 3.11 可用
- 可以访问 GitHub Actions 服务
- 机器不应打印或保存 CRIP 密码

## 注册步骤

在 GitHub 仓库的 Settings → Actions → Runners → New self-hosted runner 中选择 Linux x64。GitHub 会生成一次性注册命令和令牌。

在内网机器上执行 GitHub 页面提供的命令，然后为 runner 增加标签 `crip-internal`。注册令牌只在注册时使用，不要提交到仓库或发送到聊天中。

## 验证

Runner 在线后，在 GitHub Actions 手动运行 `CI`，选择 `workflow_dispatch`。`CRIP read-only smoke` 会在内网 runner 上执行登录、摄像头、算法、任务和一页告警读取。

任务只输出数量和总量，不输出密码、token 或完整告警内容。

## 离线测试

普通 Pull Request 不依赖 CRIP self-hosted runner。Windows x86 smoke 使用 GitHub-hosted `windows-2022` runner，并通过 32 位 Python 架构检查。Release workflow 只在 tag push 时使用受保护的 `[self-hosted, Windows, X64]` runner。
