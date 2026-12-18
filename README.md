# CRIP 告警复核客户端

本项目面向 Windows 10 x86，提供 CRIP 告警查询、复核批次、AI 辅助分析和人工复核能力。桌面客户端与本地 MCP 服务共用同一套核心逻辑。

当前仓库正在从旧版 Demo 迁移到新架构。旧版 Demo 已完整归档到 `old_project/`，包括运行代码、静态页面、测试和依赖文件。根目录只保留当前产品文档、工程配置和后续新架构代码。

## 支持环境

- Windows 10 x86，即 32 位 Windows 10
- 运行环境需要能够访问配置中的 CRIP 地址

## 配置

真实密码和 API Key 使用环境变量提供。

```yaml
platform:
  base_url: "http://172.19.11.152:8081"
  username: "admin"
  password_env: "CRIP_PASSWORD"

ai:
  api_key_env: "TYPESAFE_API_KEY"
  positive_threshold: 0.7
  negative_threshold: 0.3

storage:
  directory: "%LOCALAPPDATA%/AlarmReview"
```

## 开发运行

```bash
python -m pip install -r old_project/requirements.txt
python -m pytest -q old_project/tests
ruff check old_project
cd old_project
uvicorn app:app --host 127.0.0.1 --port 8090
python ai_review.py --config config.yaml --doctor
python ai_review.py --version
python mcp_entry.py
```

## 文档

- [需求规格](docs/requirements-spec.md)
- [软件开发设计](docs/software-development-design.md)
- [内网 Runner 配置](docs/内网Runner配置.md)

## 目录约定

- `old_project/` 保存旧版 Demo，仅用于迁移参考和回归测试。
- `docs/` 保存当前产品需求、软件设计、安装和操作文档。
- `.github/` 保存 GitHub Actions、Issue 模板和 PR 模板。

## 安全要求

真实密码、API Key、token 和平台响应中的敏感信息不得提交到 Git。平台状态回写默认关闭，并需要明确授权。
