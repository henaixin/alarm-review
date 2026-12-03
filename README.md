# Alarm Review · CRIP 报警复核 Demo

从 CRIP 平台（默认 `http://172.19.11.152:8081`）只读拉取报警与抓拍图，调用 TypeSafe
（`https://api.apikey.fan/v1/systemone`，模型 `jev-1.14.0`）判断正报/误报并给出 Box 定位，
在 Web 界面叠加定位框，由人工做最终复核。Demo 独立于 coglink，未并入其主仓库。

## 数据流

浏览器 → FastAPI (`app.py`) → CRIP（登录 / `POST /cb/log/search` / 取图 / 摄像头列表）
→ 抓拍图 + 报警描述 → TypeSafe（`target_present`=noul、`target_box`=box、`scene`=choice）
→ AI 结果与人工复核写入本地 SQLite（`.data/reviews.sqlite3`，表 `alarm_state`，含 `ai_json`/`ai_at`）。

阈值：`noul >= 0.7` 正报，`<= 0.3` 误报，其间存疑。误报时置信度取 `1 - noul`。
仅正报时 Box 作为依据（实线）；误报/存疑的 Box 以虚线显示并标“不作为依据”。

## 环境变量

| 变量 | 说明 |
|---|---|
| `CRIP_USERNAME` | 平台用户名，默认 `admin` |
| `CRIP_PASSWORD` | 平台登录口令（必填，勿写入仓库） |
| `TYPESAFE_API_KEY` | TypeSafe Key，可选（也可在界面填） |
| `TYPESAFE_POSITIVE_THRESHOLD` / `TYPESAFE_NEGATIVE_THRESHOLD` | 阈值，默认 0.7 / 0.3 |

指纹密钥 `FINGERPRINT_SECRET` 是应用常量（取自 coglink `crip_call.py`），已内置于 `config.py`，无需设置。

## 启动

```bash
export CRIP_PASSWORD='...'
../../.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8090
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
../../.venv/bin/python -m pytest -q tests      # 离线，全部 mock
../../.venv/bin/ruff check .
```

Live smoke（只读；口令取自 `/tmp/crip_test.env` 第一行 `CRIP_PASSWORD='...'`）：

```bash
../../.venv/bin/python tools/live_probe.py
```

登录 → 最近 7 天 3 条（无则不带日期）→ 打印摄像头/时间/类型 → 保存首图到 `.data/live-first.jpg` 并校验 JPEG。
未设 `TYPESAFE_API_KEY` 时打印 `TYPESAFE_KEY_REQUIRED`。

## 已知限制

- 平台只读，复核结果不回写平台。
- TypeSafe 图片需 280–1568 像素范围，超出可能被拒或效果差。
- 无 Key 时 AI 不可用；真实模型调用尚未验证，仅 mock 测试。
- Demo 未并入 coglink。
