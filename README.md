# Alarm Review · CRIP 报警复核 Demo

本项目为独立应用，位于 `/home/corerain/env/DevForge/products/alarm-review`，目前**暂停开发**。
原先放在 coglink-py 的 `demo/alarm_review`，现已迁出；技术笔记见 `docs/TECH-NOTES.md`。

> 便携化改造（Web 形态 + 打包可执行文件 + 连接配置持久化 + 三平台 CI）的方案与进度见
> **`docs/PLAN-PORTABLE.md`**。P0 修复（缓存并发 / alarm key 统一 / 日志脱敏）已完成，见技术笔记第 11 节。

从 CRIP 平台（默认 `http://172.19.11.152:8081`）只读拉取报警与抓拍图，调用 TypeSafe
（默认）或阿里 DashScope Qwen-VL 兼容接口判断正报/误报并给出 Box 定位，
在 Web 界面叠加定位框，由人工做最终复核。Demo 独立于 coglink，未并入其主仓库。

## 数据流

浏览器 → FastAPI (`app.py`) → CRIP（登录 / `POST /cb/log/search` / 取图 / 摄像头列表）
→ 抓拍图 + 报警描述 → TypeSafe（`target_present`=noul、`target_box`=box、`scene`=choice）
→ AI 结果与人工复核写入本地 SQLite（`.data/reviews.sqlite3`，表 `alarm_state`，含 `ai_json`/`ai_at`）。

阈值：`noul >= 0.7` 正报，`<= 0.3` 误报，其间存疑。误报时置信度取 `1 - noul`。
仅正报时 Box 作为依据（实线）；误报/存疑的 Box 以虚线显示并标“不作为依据”。

抓拍图送 TypeSafe 前会缩放/重编码到 `MAX_SIDE=1280`、`MIN_SIDE=640` 的像素窗口：
TypeSafe 的图像编码器对过大（1920x1080）或过小（480x270）的图直接返回 `400 upstream_error`。
CRIP 取图遇到连接中断会重试一次。

## 环境变量

| 变量 | 说明 |
|---|---|
| `CRIP_USERNAME` | 平台用户名，默认 `admin` |
| `CRIP_PASSWORD` | 平台登录口令（必填，勿写入仓库） |
| `TYPESAFE_API_KEY` | TypeSafe Key，可选（也可在界面填） |
| `REVIEW_PROVIDER` | `typesafe` 或 `alibaba`，默认 `typesafe` |
| `ALIBABA_API_KEY` | 阿里 DashScope Key，可选（也可在界面填） |
| `ALIBABA_ENDPOINT` / `ALIBABA_MODEL` | 阿里兼容接口地址和模型，默认 `/v1/chat/completions` 与 `qwen-vl-max` |
| `TYPESAFE_POSITIVE_THRESHOLD` / `TYPESAFE_NEGATIVE_THRESHOLD` | 阈值，默认 0.7 / 0.3 |

指纹密钥 `FINGERPRINT_SECRET` 是应用常量（取自 coglink `crip_call.py`），已内置于 `config.py`，无需设置。

也可以复制 `config.example.yaml` 为 `config.yaml`。设置 `ALARM_REVIEW_CONFIG` 可指定 YAML 路径，
环境变量优先级高于 YAML。阿里适配器要求模型返回 JSON `{verdict, confidence, box}`，其中 `box` 无法校验时为 `null`。

## 启动

```bash
export CRIP_PASSWORD='...'
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

浏览器打开 <http://127.0.0.1:8090>。

## TypeSafe Key

在 TypeSafe（api.apikey.fan）控制台创建 API Key。两种填法：
1. 启动前设置环境变量 `TYPESAFE_API_KEY`；
2. 界面右上角“设置 Key”，仅保存在浏览器 sessionStorage，随请求头 `X-TypeSafe-Key` 发送，不落盘。

无 Key 时 `POST /api/alarms/{key}/analyze` 返回 400 `TYPESAFE_KEY_REQUIRED`，AI 不可用，不会伪造结果。

## 平台筛选

平台只收 `start_date`/`end_date`（`YYYY-MM-DD HH:MM:SS`）与可选 `log_type`（仅 `video`/`image`）。
已删除“报警类型”筛选。`camera`（uuid/id/名称）、`algorithm_id`/`algorithm_name`、`task_id`/`task_name` 可传：
选算法时请求体优先带 `algorithm_ids:[id]`（数字转 int），选任务带 `analysis_job_ids:[id]`；平台返回 400 则不带这两个
字段重试一次并回退为本地过滤（算法按日志 `algorithms` 的 id/name 匹配，任务按 `analysis_job_id/uuid/name`）。
每次搜索每页 100 条，不带过滤最多扫 50 页，带过滤最多 200 页，凑满 `limit`（1–100）即停。
空结果返回 200 与空列表；`total` 为平台总数；上游失败返回 502 并带 upstream 错误。

下拉选项来自平台真实接口（`GET /api/options`）：摄像头 `GET /usm/camera/list`，算法
`/am/algorithm/installed/list`（失败/为空再试 `/am/algorithm/library/list`；实测平台要求 GET，POST 返回 405，
代码先 GET 再 POST），任务 `GET /vam/stream/jobs`，均 `current=1&page_size=200` 并翻页；
返回 `{id,name}`（算法 id 取 algorithm_id，其次 id/uuid），下拉显示“名称 (id)”；接口失败或为空时回退为从最近 100 条日志派生。

## API

`GET /api/health` · `GET /api/options` · `POST /api/alarms/search` · `GET /api/alarms/{key}/image`
· `POST /api/alarms/{key}/analyze` · `POST /api/alarms/{key}/review` · `GET /api/reviews`
· `GET /api/export.csv`（报警元数据 + AI + 人工）。批量 AI 在前端串行，最多 5 条。

## 测试

```bash
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python -m pytest -q tests      # 离线，全部 mock
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/ruff check .
```

Live smoke（只读；口令取自 `/tmp/crip_test.env` 第一行 `CRIP_PASSWORD='...'`）：

```bash
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python tools/live_probe.py
```

登录 → 最近 7 天 3 条（无则不带日期）→ 打印摄像头/时间/类型 → 保存首图到 `.data/live-first.jpg` 并校验 JPEG。
未设 `TYPESAFE_API_KEY` 时打印 `TYPESAFE_KEY_REQUIRED`。

## 已知限制

- 平台只读，复核结果不回写平台。
- TypeSafe 图片需 280–1568 像素范围，超出可能被拒或效果差。
- 无 Key 时 AI 不可用；真实模型调用尚未验证，仅 mock 测试。
- Demo 未并入 coglink。

## 脚本用法（ai_review.py）

不启动 Web，直接命令行复核：拉取报警 → 取图 → TypeSafe 判定正报/误报与 Box → 可选写回平台状态。
需要环境变量 `CRIP_PASSWORD`。CLI 会读取 `REVIEW_PROVIDER`，默认使用 TypeSafe 并读取
`TYPESAFE_API_KEY`，设置 `REVIEW_PROVIDER=alibaba` 后读取 `ALIBABA_API_KEY`，也可用
`ALIBABA_ENDPOINT` 和 `ALIBABA_MODEL` 覆盖 DashScope 兼容接口配置。缺少对应 Key 时仍拉取并打印
`<PROVIDER>_KEY_REQUIRED`，且拒绝 `--apply`。

```bash
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python ai_review.py --list-algorithms          # 列出平台算法
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python ai_review.py --list-tasks
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python ai_review.py --algorithm 烟火 --limit 2 --dry-run
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python ai_review.py --algorithm-id <id> --camera <cam> --start "2026-12-01 00:00:00" --end "2026-12-02 00:00:00"
/home/corerain/env/DevForge/products/coglink-py/.venv/bin/python ai_review.py --alert-id <id> --degree 1 --apply   # 仅写这一条
```

- 默认算法：名称含“烟火/smoke”；找不到则用 `--algorithm`/`--algorithm-id`，仍无则报错并列出可用算法。
- `--dry-run` 为默认，只读；只有 `--apply` 才写平台，且必须配合 `--alert-id` 且只匹配一条（不做批量写）。
- 状态接口：归档走 `POST /gq/log/archived`，body `{"snowflake_id_list":[data_id],"archived":1}`；处理状态走
  `POST /gq/log/handle`，body `{"snowflake_id_list":[data_id],"handle_status":1|2}`。平台只认 `data_id`
  （缺省回退 `id`/`alert_id`），`ids`/`alert_ids` 会 500。用 `--status-path` 覆盖归档路径。
  `--degree 1|2` 可手工指定（不指定则正报=1、误报=2、存疑不写）。
