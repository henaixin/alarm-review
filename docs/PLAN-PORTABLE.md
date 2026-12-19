# Alarm Review 便携化改造方案（已定 · 待执行）

> 记录时间：2026-12-05
> 记录时仓库状态：分支 `fix/p0-cache-and-alarm-key`，HEAD `2a1ddb9`，工作区干净
> 本文档是跨会话交接依据。**方案已拍板，代码尚未开始第二步。**

## 0 一句话背景

把当前 Demo 级 Web 应用改造成**便携版 Web 应用**：打包成可执行文件，终端打印网址点击即用，
连接参数（地址/端口/账号/密码）首次在页面填写并持久化，支持 Windows x86 / Linux x86 / Linux ARM。
**不采用 Qt 客户端方案**（已论证并否决，理由见 §7）。

## 1 已拍板的决策

| 决策项 | 结论 | 确认方 |
|---|---|---|
| 应用形态 | Web 服务，**不做 Qt** | 用户 |
| 部署形态 | 便携包（自带 Python 运行时，解压即用） | 用户 |
| 发布方式 | 打包成可执行文件 → 终端打印网址 → 点击访问 | 用户 |
| 启动方式 | 脚本启动 `start.sh` / `start.bat`；**端口冲突改配置不改脚本** | 用户 |
| 绑定地址 | **默认 `127.0.0.1`**，可在 `config.ini` 改为 `0.0.0.0` | 用户 |
| 账号密码 | **明文存储不加密** | 用户明确确认 |
| 目标平台 | Windows x86_64、Linux x86_64、Linux ARM64 | 用户 |
| 发布渠道 | 上传 GitHub，用 GitHub Actions 做 CI/CD | 用户 |
| 使用形态 | 单机使用，但**存在无图形环境的情况**（这是选 Web 的决定性理由） | 用户 |

## 2 连接配置设计

三级来源优先级：**配置文件 > 环境变量 > 默认值**

```
# config.ini（放在 .data/ 下，已被 .gitignore 覆盖，不进仓库、不打包）
[crip]
base = http://172.19.11.152:8081
port = 8081
username = admin
password = ***

[server]
host = 127.0.0.1    # 改为 0.0.0.0 即对外提供服务

[typesafe]
key = ***
```

### 交互流程

1. 便携包首次启动：`config.ini` 不存在 → 任意页面进入都显示**连接表单**
2. 表单字段：IP 地址、端口（默认 8081）、账号、密码 → 保存
3. 后续启动：自动读取 `config.ini`，**不再要求重新输入**
4. 随时可在 Web 页面修改连接信息，保存后触发重新登录

## 3 API 设计

| 接口 | 方法 | 说明 | 限制 |
|---|---|---|---|
| `/api/settings` | GET | 返回 `base` / `port` / `username` / `password_set` | **永不回传密码明文** |
| `/api/settings` | PUT | 更新连接配置并持久化 | **仅限本机 127.0.0.1** |
| `/api/connect` | POST | 校验地址合法性并测试连通性 | **仅允许 `http`/`https`** |

### 两条硬性安全约束（明文存储下的兜底，不得省略）

1. `GET /api/settings` 只返回 `password_set: true/false`，**永不回传密码值**
2. 所有写操作（保存复核、修改配置）**仅允许本机访问**，否则 403

### 已知安全风险（用户知情并接受）

绑定 `0.0.0.0` 且无鉴权时，同网段任意主机可**匿名读取报警列表、抓拍图并修改复核结论**。
这是用户明确接受的取舍，不是缺陷。若后续需要，应补最小访问令牌而非回退到 `127.0.0.1`。

## 4 打包方案

| 目标 | 构建方式 | 可行性 |
|---|---|---|
| Linux x86_64 | 当前环境直接构建 | 可在此验证 |
| Linux ARM64 | Docker `--platform linux/arm64` | 需 qemu，构建慢 |
| Windows x86_64 | **必须在 Windows 机器上构建** | PyInstaller/Nuitka **无法交叉编译** |

**依赖现状（已实测）**：`fastapi`/`uvicorn`/`httpx`/`starlette`/`anyio`/`h11`/`certifi`/`idna`
全部 `py3-none-any` 纯 Python，跨架构成本低；仅 `pydantic-core` 与 `pillow` 是 C 扩展，需对应架构 wheel。
`uv` 0.12.22 可用、PyPI 可达、`~/.cache/uv` 约 1023M 缓存。

**产物目录结构（建议）**：

```
alarm-review-portable/
├── config.ini          # 连接配置（用户只改这个）
├── start.sh / start.bat# 读 config.ini 并启动
├── runtime/            # 自带 Python
├── app/                # 现有代码
└── .data/              # SQLite + 日志
```

## 5 执行步骤与进度

| 步骤 | 内容 | 状态 |
|---|---|---|
| **0. P0 修复** | 缓存并发、alarm key 统一、日志脱敏 | ✅ **已完成** `2a1ddb9`，47 测试通过，`flow_verify` 通过 |
| **1. 连接可配置化** | `settings.py` + `GET/PUT /api/settings` + `POST /api/connect` + 前端连接表单 | ⏸️ **阻塞在 secret_operation 审批** |
| **2. 启动器** | `run.py` + `start.sh` / `start.bat`，终端打印可点击网址 | ⏳ 待做 |
| **3. 打包（Linux x86_64）** | PyInstaller onefile，在干净环境验证二进制 | ⏳ 待做 |
| **4. Windows / ARM64 + CI** | 各平台分别构建；GitHub Actions 覆盖 pytest+ruff+三平台 | ⏳ 待做 |

### 步骤 0 实际改动（已完成，可回滚参考）

- 提交：`2a1ddb9 Persist alarm snapshots and normalize alarm keys`，基线 `d2bc8ff`
- 文件：`app.py` +81 / `crip.py` +27 / `tests/test_demo.py` +131
- 内容：
  1. 报警快照持久化到 SQLite `alarm_snapshot` 表，复核/分析不再依赖会被并发搜索 `clear()` 的全局 `cache`
  2. 新增 `crip.alarm_key()`，按 `data_id > id > alert_id`，`app.py` 与 `crip.py` 共用
  3. `crip.update_status` 的 `print` 改为 `logging`，且不再输出平台响应体
- 验证：47 passed、ruff 0 告警

## 6 阻塞项：secret_operation 审批（换会话后必须先解决）

### 现象

运行步骤 1 的任务时返回：

```
secret_operation 需要本地管理员审批（LOCAL_APPROVAL_REQUIRED）
```

### 根因（已查明）

`secret_operation` 闸门**不走 DSH 图形审批卡**，而走**本地管理员密钥签名**：
密钥文件 `~/.config/agent-flow/approval.key`（已存在，权限 600）。DSH 侧没有配置审批应答器，
所以用户在 GUI 看不到卡片、请求直接失败。

`skip_gates` **不能**跳过 `secret_operation`（插件对此有硬限制）。

### 三个可选方案

| 方案 | 做法 | 代价 |
|---|---|---|
| **A. 本地签名审批** | 先 `flow_run` 拿到 blocked + task_id，再由**用户本人**运行签名命令，然后 `flow_run(task_id=...)` 重试 | 需要用户执行一次命令 |
| **B. 缩小范围** | 配置不含密码字段，密码继续走环境变量 → 不触发 `secret_operation` | 密码无法在页面修改 |
| **C. 暂不做** | 保持现状 | 无法推进便携化 |

**用户当前选择：C（暂不做，仅定方案）。**

### 方案 A 的签名命令（换会话后如需推进可直接用）

```bash
cd /home/corerain/dsh-workspace/agent-flow-plugin && \
node bin/agent-flow-approve.mjs \
  --project /home/corerain/env/DevForge/products/alarm-review \
  --task <flow_run 返回的 task_id> \
  --reason "新增 /api/settings 与 /api/connect，密码明文存 config.ini（用户已确认不加密）；GET 不回传明文，写操作仅限本机" \
  --expires 2026-12-19T00:00:00+08:00
```

审批绑定 task/goal/scope/expiry，签名后审计标记 `identity_verified: false`、`source: local-admin`。
**不要由代理代签**——那等于自己给自己授权。

## 7 为什么不选 Qt（已论证，勿重复讨论）

用户的三个条件同时指向 Web：

| 条件 | Qt 客户端 | 便携 Web |
|---|---|---|
| 单机使用 | 可行 | 可行 |
| **无图形环境** | ❌ 直接不可用 | ✅ 浏览器访问 |
| **多架构多系统** | ❌ 每平台单独打安装包 | ✅ 只解决服务端 Python |
| 便携 | 一般 | ✅ 单目录双击 |

另外当前 host 为 `XDG_SESSION_TYPE=tty`、`DISPLAY` 未设置，**无法验证 Qt UI**，
UI 验证成本将成为主要风险。

若将来仍要 Qt：应复用 `crip.py` / `typesafe.py` / `store.py` 作为内核，用 PySide6（LGPL），
**不要**做成「Qt 壳 + 另起 FastAPI」的双进程结构。

## 8 遗留问题清单

| 项 | 说明 | 影响 |
|---|---|---|
| `ai_review.py --alert-id` | CLI 仍用旧键 `id or alert_id` 过滤，未统一为 `crip.alarm_key` | `data_id` 与 `id` 不同时匹配可能不一致 |
| 图片缓存 | 跨标签页搜索后，旧列表的图片请求仍可能 404（复核/分析已修复） | 体验问题 |
| SQLite 增长 | `alarm_snapshot` 随不同报警数量增长，无清理策略 | 长期占用磁盘 |
| 状态写未验证 | `/gq/log/archived`、`/gq/log/handle` 从未拿到平台真实响应 | 写回平台能力未证实 |
| TypeSafe 真实调用 | 从未拿到真实 verdict，全部测试为 mock | AI 判定效果未证实 |
| 僵尸锁文件 | `.agent-flow/state/locks/81fa38a1e94860c6.lock`，12/3 遗留任务 | 不影响派发 |
| CI/CD | GitHub Actions 未建；需覆盖 pytest + ruff + 三平台构建 | 待步骤 4 |
| 无鉴权 | `/api/*` 全部匿名可访问 | 与 `0.0.0.0` 绑定叠加后有暴露风险 |

## 9 换会话后的第一步建议

1. 确认要推进哪一步：**优先步骤 1（连接可配置化）**，它是便捷化的核心
2. 先解决 `secret_operation` 审批：选 §6 的 A / B / C
3. 任务派发模板（方案 A 走通后）：

```json
{
  "task_spec": {
    "project_path": "/home/corerain/env/DevForge/products/alarm-review",
    "goal": "把 CRIP 连接参数改为本地配置文件持久化 + Web 可读改；新增 GET/PUT /api/settings 与 POST /api/connect；默认绑定 127.0.0.1",
    "kind": "implement",
    "risk": "medium",
    "scope": ["config.py", "app.py", "crip.py", "settings.py", "static/app.js", "static/index.html", "static/app.css", "tests/test_demo.py"],
    "target_branch": "feat/portable-connect-settings",
    "acceptance": [
      "settings 模块读写本地 JSON 配置（.data/ 下，已 gitignore）",
      "Config 的 base/username/password/port 支持 配置文件 > 环境变量 > 默认值，端口默认 8081",
      "GET /api/settings 不返回密码明文，只返回 password_set",
      "PUT /api/settings 更新并持久化，仅限 127.0.0.1",
      "POST /api/connect 校验地址仅允许 http/https 并测连通",
      "前端连接表单：未配置时显示，已配置显示已连接",
      "全部现有 47 个测试通过，新增测试覆盖掩码/协议校验/持久化/本机限制",
      "ruff check 无告警"
    ]
  }
}
```

## 10 环境要点（换会话时直接复用）

| 项 | 值 |
|---|---|
| 项目路径 | `/home/corerain/env/DevForge/products/alarm-review` |
| venv | `/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python`（项目无独立 venv） |
| 测试 | `<venv>/python -m pytest -q tests` |
| Lint | `<venv>/ruff check .` |
| 平台地址 | `http://172.19.11.152:8081`（容器内只读探测返回 403） |
| TypeSafe | `https://api.apikey.fan/v1/systemone`，模型 `jev-1.14.0` |
| agent-flow 插件 | `/home/corerain/dsh-workspace/agent-flow-plugin`（含 `bin/agent-flow-approve.mjs`） |

> 环境事实：`/tmp/crip_test.env` 不存在，README 中所有 live smoke 结论在当前环境**不可复现**。
