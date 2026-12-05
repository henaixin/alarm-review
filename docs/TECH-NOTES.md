## 8 核心代码索引

> 行号基于 commit `2a1ddb9`（P0 修复后）的 `fix/p0-cache-and-alarm-key` 分支。

| 符号 | 位置 |
|---|---|
| `crip.alarm_key` | `crip.py:24` |
| `crip.row_matches` | `crip.py:99` |
| `crip.search_total` | `crip.py:204` |
| `crip.update_status` | `crip.py:338` |
| `crip.image` | `crip.py:368` |
| `typesafe.normalize_photo` | `typesafe.py:18` |
| `typesafe.parse` | `typesafe.py:43` |
| `typesafe.analyze` | `typesafe.py:70` |
| `app.snapshot_db` / `save_snapshots` / `alarm_snapshot` / `saved_results` | `app.py:28` / `38` / `49` / `59` |

## 9 已知限制与未验证项

- 状态写（archived/handle）**未拿到平台真实响应**，仅有代码路径，未经验证。
- TypeSafe 真实调用在本环境**未拿到 verdict**。
- 本地扫描最坏约 410 页（任务交接时的实测估计，对应 page_size≈100）；按代码，过滤模式 page_size=200，按 total=41097 计算为 206 页，且受 `max_pages`（默认 500）限制。
- 平台地址与指纹常量写死在 `config.py`（便携化改造将改为配置文件来源，见 `docs/PLAN-PORTABLE.md`）。
- `ai_review.py` 的 `--alert-id` 仍用旧键（`id or alert_id`）二次过滤，未统一到 `crip.alarm_key`。
- 图片接口沿用最近一次搜索的内存缓存，跨标签页搜索后旧列表图片可能 404。
- `alarm_snapshot` 表随不同报警数量增长，无清理策略。

## 10 下次重建时需保留的核心

1. 三段逻辑：本地并发扫描 + `row_matches`；图片归一化 + TypeSafe 三题 + 阈值判定；`data_id` 为键的两段式状态写。
2. 第 6、7 节全部平台事实（尤其是服务端过滤无效、total 恒定、id 不唯一、图片 retry、像素窗口）。

## 11 P0 修复记录（commit 2a1ddb9）

- **缓存并发**：原 `app.py` 的全局 `cache` 在每次搜索时 `clear()` 后整体替换，并发搜索会互相清空，
  导致复核/分析返回 404 且已保存的 AI 结果在界面丢失。改为将报警快照持久化到 SQLite
  `alarm_snapshot` 表，复核/分析按 key 读取持久化快照。
- **alarm key 统一**：原 `app.py` 与 `crip.py` 的搜索路径用 `id or alert_id`，而 `update_status` 用
  `data_id or id or alert_id`，三者不一致。现统一为 `crip.alarm_key()`（`data_id > id > alert_id`），
  三处共用。
- **日志脱敏**：`crip.update_status` 的 `print` 改为 `logging`，且不再输出平台响应体（原实现打印前 500 字节）。

## 12 便携化改造

方案与进度见 **`docs/PLAN-PORTABLE.md`**（Web 形态、便携包、连接配置持久化、三平台打包、CI/CD）。
