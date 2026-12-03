# Alarm Review 技术笔记

> 行号基于 commit c904e65 之后的 `main`，改代码后请重新核对。

## 1 项目定位与当前状态

- 独立应用：CRIP 平台告警的 AI 复核工具（FastAPI Web + CLI），**未并入 coglink**，**暂停开发**。
- 原位于 coglink-py 的 `demo/alarm_review`，现迁出为 `/home/corerain/env/DevForge/products/alarm-review`。
- `config.py` 中 `FINGERPRINT_SECRET` 原注释指向 `../../src/coglink/actions/crip_call.py`，脱离 coglink 后该相对路径失效（`tools/live_probe.py` 同样依赖该路径）。

## 2 架构与数据流

登录 → 搜日志 → 取图 → TypeSafe 三题 → 阈值判定 → 可选写状态

| 步骤 | 函数 |
|---|---|
| 登录（get_public_key → SM2 加密密码 → /um/user/login） | `crip.Crip.login` (`crip.py:129`)，`session` 缓存 token (`crip.py:164`)，`request` 遇 401 重登一次 (`crip.py:170`) |
| 搜日志 | `crip.Crip.search_total` (`crip.py:192`)，本地过滤 `row_matches` (`crip.py:87`) |
| 取图 | `crip.Crip.image` (`crip.py:355`) |
| 图片预处理 | `typesafe.normalize_photo` (`typesafe.py:18`) |
| TypeSafe 三题 | `typesafe.analyze` (`typesafe.py:70`)：target_present(noul) / target_box(box) / scene(choice) |
| 阈值判定 | `typesafe.parse` (`typesafe.py:43`) |
| 可选写状态 | `crip.Crip.update_status` (`crip.py:325`)；CLI 在 `ai_review.run` 中仅 `--apply` 时调用 |

判定：`target_present.noul >= positive` → positive；`<= negative` → negative；否则 uncertain。positive 且 box 合法（left<right, top<bottom）时 `box_used=True`。CLI 映射：positive→degree 1，negative→degree 2（`ai_review.to_degree`）。

## 3 目录与模块职责

| 路径 | 职责 |
|---|---|
| `crip.py` | CRIP 平台客户端：登录、搜索、列表、取图、状态写 |
| `sm2.py` | 登录密码 SM2 加密 |
| `typesafe.py` | TypeSafe 请求构造、图片归一化、响应解析 |
| `models.py` | pydantic：`Search`、`Review` |
| `config.py` | `Config` dataclass，环境变量与阈值校验 |
| `store.py` | SQLite 存储（`.data/reviews.sqlite3`）：人工复核与 AI 结果、CSV 导出行 |
| `app.py` | FastAPI 应用与 HTTP API |
| `ai_review.py` | CLI |
| `static/` | 前端 index.html / app.js / app.css |
| `tools/live_probe.py` | 只读实测探针（读 /tmp/crip_test.env，不打印密码） |
| `tests/test_demo.py` | 单元测试 |
| `docs/` | 本文档 |

## 4 运行方式

环境变量：`CRIP_USERNAME`（默认 admin）、`CRIP_PASSWORD`、`TYPESAFE_API_KEY`、`TYPESAFE_POSITIVE_THRESHOLD`（默认 0.7）、`TYPESAFE_NEGATIVE_THRESHOLD`（默认 0.3）。要求 `0 <= negative < positive <= 1`，否则 `ValueError`。平台地址 `Config.base` 写死为 `http://172.19.11.152:8081`。

Web（在应用目录下，模块为顶层导入）：

```bash
uvicorn app:app --host 127.0.0.1 --port 8000
```

CLI（默认 dry-run）：

```bash
python ai_review.py [--list-algorithms] [--list-tasks] [--algorithm 子串 | --algorithm-id ID]
  [--task T] [--camera C] [--start "YYYY-MM-DD HH:MM:SS"] [--end ...] [--limit 5]
  [--max-pages 500] [--alert-id ID] [--degree 1|2] [--status-path PATH] [--dry-run | --apply]
```

- 默认算法关键词：烟火 / smoke。
- `--apply` 要求 `--alert-id` 且恰好命中一条；无 TypeSafe key 且无 `--degree` 时拒绝。

## 5 HTTP API（`app.py`）

| 方法 路径 | 说明 |
|---|---|
| `GET /` | 前端页面 |
| `GET /api/health` | 平台 / TypeSafe 是否已配置（`platform_configured`、`typesafe_configured`） |
| `GET /api/options` | 摄像头/算法/任务选项（平台列表为空时从最近日志推导） |
| `POST /api/alarms/search` | 搜索（body 为 `Search`），返回 `{items,total}`，并刷新内存缓存 |
| `GET /api/alarms/{key}/image` | 取缓存告警的图片（未缓存 404） |
| `POST /api/alarms/{key}/analyze` | TypeSafe 分析；key 取 `X-TypeSafe-Key` 头或环境变量 |
| `POST /api/alarms/{key}/review` | 保存人工复核（`Review`：verdict、note） |
| `GET /api/reviews` | 复核列表 |
| `GET /api/export.csv` | CSV 导出（带 BOM） |
| `/static/*` | 静态资源 |

告警 key = `str(row.get("id") or row["alert_id"])`。上游失败统一返回 502。

## 6 CRIP 平台实测事实与坑

- `/cb/log/search` **忽略** `algorithm_ids`、`algorithm_id`、`analysis_job_ids`、`algorithms`、`algorithm_names`；`total` 恒为 41097（未过滤总量），因此只能**本地并发扫描**后用 `row_matches` 过滤（并发 8，`page_size` 过滤时 200，`max_pages` 默认 500）。
- 图片为同源相对路径，需 Bearer token；偶发连接中断，`image` 重试一次（`crip.py:355`）。图片 URL 校验：必须以 `/` 开头，禁止 `//`、反斜杠、fragment、`/um/` `/usm/` `/cb/log/` 前缀；响应须为 image/jpeg 且有 JPEG 头尾。
- `alert_id` **不唯一**，唯一键是 `data_id` / `id`（写状态取 `data_id or id or alert_id`）。
- 状态写分两个端点：`/gq/log/archived`（`archived`）与 `/gq/log/handle`（`handle_status`），都以 `snowflake_id_list` 传 id。
- httpx 需 `trust_env=False`（CLI 已设 `ai_review.py:61`；注意 `app.py` 的 `httpx.AsyncClient(timeout=30)` 未设，走代理环境时需自行处理）。
- 登录返回 400 / 210020030 表示账号密码被拒；UA 对登录无影响，指纹只限制 get_public_key。

## 7 TypeSafe 事实

- `POST https://api.apikey.fan/v1/systemone`，`Authorization: Bearer <key>`，model `jev-1.14.0`。
- 请求体：`state`（photo、alarm）+ `assets` + `questions`。
- 图片像素窗口 640..1280（观察到 1920x1080 与 480x270 会裸 400，1280x720..1440x1080 通过），`normalize_photo` 缩放并重编码 JPEG（quality 88）。
- base64 **不带** `data:` 前缀，`format: "jpg"`。
- 题型：`noul` 给 0–1 概率；`box` 给归一化坐标 left/top/right/bottom；`choice` 给场景选项与置信度。
- 阈值 0.7 / 0.3；box 即使无目标也可能返回，所以只有 positive 才使用 box。

## 8 核心代码索引

| 符号 | 位置 |
|---|---|
| `crip.search_total` | `crip.py:192` |
| `crip.row_matches` | `crip.py:87` |
| `crip.image` | `crip.py:355` |
| `crip.update_status` | `crip.py:325` |
| `typesafe.normalize_photo` | `typesafe.py:18` |
| `typesafe.parse` | `typesafe.py:43` |
| `typesafe.analyze` | `typesafe.py:70` |

## 9 已知限制与未验证项

- 状态写（archived/handle）**未拿到平台真实响应**，仅有代码路径，未经验证。
- TypeSafe 真实调用在本环境**未拿到 verdict**。
- 本地扫描最坏约 410 页（任务交接时的实测估计，对应 page_size≈100）；按代码，过滤模式 page_size=200，按 total=41097 计算为 206 页，且受 `max_pages`（默认 500）限制。
- 平台地址与指纹常量写死在 `config.py`。

## 10 下次重建时需保留的核心

1. 三段逻辑：本地并发扫描 + `row_matches`；图片归一化 + TypeSafe 三题 + 阈值判定；`data_id` 为键的两段式状态写。
2. 第 6、7 节全部平台事实（尤其是服务端过滤无效、total 恒定、id 不唯一、图片 retry、像素窗口）。
