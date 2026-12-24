# CRIP 告警复核客户端

本项目面向 Windows 10 x86，提供 CRIP 告警查询、复核批次、AI 辅助分析和人工复核能力。桌面客户端与本地 MCP 服务共用同一套核心逻辑。

当前版本提供 Windows x86 便携 ZIP。解压后双击 `AlarmReview.exe`，在页面中填写 CRIP 和 TypeSafe 连接信息即可开始使用。旧版 Demo 已完整归档到 `old_project/`。

## 支持环境

- Windows 10 x86，即 32 位 Windows 10
- 运行环境需要能够访问配置中的 CRIP 地址

## 配置

真实密码和 API Key 可使用环境变量提供。当前配置只支持 `ai.providers`，旧配置不会读取或迁移，升级后需要重新配置。

```yaml
platform:
  base_url: "http://172.19.11.152:8081"
  username: "admin"
  password_env: "CRIP_PASSWORD"

ai:
  provider: typesafe
  providers:
    typesafe:
      api_key_env: "TYPESAFE_API_KEY"
      model: "jev-latest"
      endpoint: "https://api.apikey.fan/v1/systemone"
    alibaba:
      api_key_env: "ALIBABA_API_KEY"
      model: "qwen-vl-max"
      endpoint: "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"
  positive_threshold: 0.8
  negative_threshold: 0.7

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

将 `ai.provider` 设为 `alibaba` 可启用 Alibaba。每个 Provider 的 Key、模型和 Endpoint 都配置在对应的 `ai.providers.<name>` 下。

## 目录约定

- `old_project/` 保存旧版 Demo，仅用于迁移参考和回归测试。
- `docs/` 保存当前产品需求、软件设计、安装和操作文档。
- `.github/` 保存 GitHub Actions、Issue 模板和 PR 模板。

## 安全要求

真实密码、API Key、token 和平台响应中的敏感信息不得提交到 Git。平台状态回写默认关闭，并需要明确授权。

正式版本只发布 Windows x86 ZIP。解压后双击 `AlarmReview.exe` 启动，配置文件默认读取 exe 同目录的 `config.yaml`。
