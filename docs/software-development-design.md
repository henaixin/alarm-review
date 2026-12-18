# CRIP 告警复核客户端软件开发设计

## 1. 总体架构

```text
桌面客户端 ─┐
             ├─ 本地核心服务 ─ CRIP Adapter
本地 MCP ────┘              ├─ AI Adapter
                            ├─ Review Service
                            ├─ Session Manager
                            ├─ Local Store
                            └─ Audit Service
```

桌面客户端和 MCP 不直接实现 CRIP 登录逻辑。所有平台访问、数据转换、状态流转和本地持久化由核心服务负责。

## 2. 模块职责

| 模块 | 职责 |
|---|---|
| `CripAdapter` | 登录、token、摄像头、算法、任务、告警、图片和状态回写 |
| `AiAdapter` | 图片归一化、模型请求、响应解析和重试 |
| `SessionManager` | token 缓存、过期判断、并发登录互斥和重新登录 |
| `ReviewService` | 查询、批次、AI 状态和人工复核流程 |
| `LocalStore` | SQLite 持久化和迁移 |
| `AuditService` | 记录关键操作及来源 |
| `McpServer` | 暴露稳定的 MCP 工具和 Schema |
| `DesktopClient` | 连接配置、查询选择页和复核工作台 |
| `PackageRuntime` | 配置加载、启动、健康检查和日志 |

## 3. 内部数据模型

### 告警

```text
alarm_id
platform_id
data_id
alert_id
created_at
camera_id
camera_name
algorithm_id
algorithm_name
task_id
task_name
alert_type
image_url
degree
handle_status
archived
```

### 本地分析和复核

```text
ai_status
ai_verdict
ai_confidence
ai_box
ai_scene
ai_at
human_verdict
human_note
human_at
review_source
```

### 复核批次

```text
batch_id
name
status
created_at
updated_at
selected_count
completed_count
```

建议使用 SQLite 表 `alarms`、`review_batches`、`review_items`、`analysis_jobs` 和 `audit_events`。

## 4. CRIP 适配规则

- 平台地址必须来自配置。
- 登录使用公钥和 SM2 加密密码。
- 业务请求统一附带 Bearer token。
- 401 只自动重登录一次。
- 告警稳定标识使用 `data_id`、`id`、`alert_id` 的优先级。
- 算法、任务、摄像头响应统一转换为 `{id, name}`。
- 平台筛选不可靠时进行本地过滤。
- 图片 URL 仅允许平台返回的安全相对路径。
- 图片下载失败时按配置重试。

## 5. 配置

配置模板使用 YAML，真实密钥通过环境变量或首次启动向导提供。

```yaml
platform:
  base_url: "http://172.19.11.152:8081"
  username: "admin"
  password_env: "CRIP_PASSWORD"
  timeout_seconds: 30

ai:
  endpoint: ""
  api_key_env: "TYPESAFE_API_KEY"
  model: ""
  positive_threshold: 0.7
  negative_threshold: 0.3

mcp:
  mode: "stdio"
  host: "127.0.0.1"
  port: 8090

storage:
  directory: "%LOCALAPPDATA%/AlarmReview"
```

## 6. 客户端页面

Figma 先交付以下页面和状态：

- 连接与配置页
- 查询选择页
- 复核批次页
- 复核工作台
- 加载、空结果、失败、无图和权限状态

查询选择页使用表格和多选。复核工作台使用待复核列表、图片区域和结果操作区域三栏布局。

## 7. MCP

第一版使用 `stdio`。Agent 启动可执行文件后，通过标准输入输出调用 MCP 工具。

MCP 层必须：

- 使用明确的 JSON Schema。
- 返回稳定的内部字段。
- 区分只读、分析和写入操作。
- 对平台回写提供单独工具和确认参数。
- 记录调用来源和操作结果。

### 7.2 MCP 工具契约

第一版工具使用稳定的内部字段。工具输入和输出约定如下：

| 工具 | 输入 | 输出 | 影响 |
|---|---|---|---|
| `search_alarms` | 查询条件、页码和页大小 | 告警列表、总数和分页信息 | 只读 CRIP 和本地状态 |
| `get_alarm` | `alarm_id` | 告警详情、AI 结果和人工结果 | 只读本地数据 |
| `get_alarm_image` | `alarm_id` | 图片内容或图片错误 | 只读 CRIP |
| `create_review_batch` | 批次名称、告警列表 | `batch_id` 和批次摘要 | 写入本地 SQLite |
| `get_review_batch` | `batch_id` | 批次和告警 ID | 只读本地数据 |
| `analyze_alarm` | `alarm_id` | 分析任务 ID、状态和结果 | 调用 AI，写入本地 |
| `get_review` | `alarm_id` | 人工复核结果 | 只读本地数据 |
| `submit_review` | `alarm_id`、`verdict`、`note` | 保存后的人工复核 | 写入本地 SQLite |
| `update_platform_status` | `alarm_id`、`archived` 或 `handle_status` | 平台响应摘要 | 修改单条 CRIP 告警 |

`update_platform_status` 允许 Agent 修改平台告警状态。调用必须提供稳定的 `alarm_id` 和至少一个目标状态字段，服务端将 `data_id`、`id`、`alert_id` 按优先级解析为平台 ID。每次调用写入 `audit_events`，包含工具名、告警 ID、来源、请求状态和结果状态。响应中不得包含密码、token 或 Authorization 头。

平台状态更新只允许单条告警，拒绝空 ID、无状态字段和批量 ID 列表。网络失败时保留本地审计记录并返回明确错误，不能伪造成功响应。

## 7.1 M4 工作台运行时接口

复核工作台通过以下本地接口读取和提交数据：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/review-workbench` | 读取最近复核批次 |
| `GET` | `/api/review-workbench?batch_id=...` | 读取指定批次 |
| `GET` | `/api/alarms/{alarm_id}/image` | 通过本地服务读取 CRIP 图片 |
| `POST` | `/api/alarms/{alarm_id}/analyze` | 运行注入的 AI 分析器 |
| `GET` | `/api/alarms/{alarm_id}/review` | 读取人工复核 |
| `POST` | `/api/alarms/{alarm_id}/review` | 保存人工复核 |

未配置 CRIP 或 AI 分析器时，相关接口返回明确的 503 错误。工作台不直接暴露 CRIP token、图片 URL 或 TypeSafe API Key。

TypeSafe 适配器负责图片归一化、请求构造和结果解析。运行时组合层负责注入图片提供器和 API Key，测试使用 mock 客户端。

## 8. Windows x86 构建

- 最低系统为 Windows 10 x86。
- GitHub Actions 使用 `windows-2022` runner。
- 使用 32 位 Python 3.11。
- 使用 PyInstaller `onedir` 方案优先构建。
- 显式收集静态文件、模板和配置模板。
- 构建后运行 `--version` 和 `--doctor`。
- 构建失败时检查所有依赖是否提供 win32 wheel。

## 9. CI/CD

### GitHub Actions

PR 和主分支执行：

- Ruff
- Pytest
- 配置校验
- Windows x86 构建
- 安装包冒烟
- 密钥泄漏扫描

推送 `v*` 标签时：

- 构建 ZIP
- 构建安装程序
- 生成 SHA-256
- 发布 GitHub Release

### CircleCI

CircleCI 用于夜间构建、兼容性检查和辅助诊断。正式 PR 门禁和发布以 GitHub Actions 为准。

## 10. 协作流程

1. Linear 创建任务并定义验收标准。
2. Notion 记录需求、架构决策和操作文档。
3. 主代理拆分独立子任务。
4. 子代理使用 `codex/<issue>-<slug>` 分支和独立 worktree。
5. 子代理完成代码、测试和文档后创建 PR。
6. GitHub Actions 通过后，主代理审查 diff、入口、数据兼容性和安全边界。
7. 主代理附加并合并 PR。
8. 合并后同步 Linear、Notion 和 GitHub Release notes。

子代理不能直接推送主分支。

## 11. 里程碑

- M0 需求和架构冻结
- M1 配置、数据模型、CI 和打包
- M2 CRIP 查询选择页
- M3 复核工作台
- M4 MCP stdio
- M5 正式发布和操作手册

## 12. 主要风险

- Windows x86 依赖可能缺少 32 位构建包。
- CRIP 分页和筛选行为需要持续用 mock 与只读探针验证。
- 平台 token 过期和并发登录需要专门测试。
- 平台回写必须和本地人工复核状态分离。
- 程序升级不能覆盖用户数据和配置。
