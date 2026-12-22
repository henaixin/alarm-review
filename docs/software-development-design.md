# 视觉结果复核与判定回写系统软件开发文档

## 1. 文档目的

本文档定义视觉结果复核与判定回写系统的技术架构、模块边界、接口契约、数据模型、异常处理、部署配置和开发约定。系统以图片和上游视觉结果为输入，调用可配置的大模型复核服务，将结构化结果交给 Agent，并通过独立的判定回写适配器对接业务系统。

默认复核服务按照 TypeSafe 教程实现。该教程约定使用 `POST https://api.apikey.fan/v1/systemone`，请求字段为 `model`、`state`、`questions`，图片通过 `assets` 使用 Base64 传入。图片 URL 需要先由本系统读取为图片字节。参考：[TypeSafe 使用教程](https://apikey.fan/docs/typesafe)

## 2. 总体架构

```text
上游算法/业务系统
        |
        v
  接入 API / 消息消费者
        |
        v
  输入校验与标准化
        |
        +--> 图片读取、格式检查、Base64 编码
        |
        +--> 视觉结果统一模型
        |
        v
  复核编排器
        |
        v
  Review Provider 接口
        |
        +--> TypeSafe Provider（默认）
        +--> 其他模型 Provider（后续扩展）
        |
        v
  结果校验与审计持久化
        |
        v
  Agent 结果查询 / 回调
        |
        v
  判定回写路由器
        |
        +--> 业务系统 A Adapter
        +--> 业务系统 B Adapter
        +--> 自定义 HTTP Adapter
        |
        v
  判定写回结果与审计记录
```

## 3. 推荐目录结构

以下目录结构把复核服务和判定写回接口分开，后续修改回写逻辑时不需要改动图片处理和大模型复核模块。

```text
src/
├─ api/
│  ├─ review_routes.py              # 复核提交、查询、结果回调
│  └─ writeback_routes.py           # 判定写回触发和查询
├─ application/
│  ├─ review_service.py             # 复核业务编排
│  ├─ result_service.py             # 结果查询和结果组装
│  └─ writeback_service.py          # 回写业务编排
├─ domain/
│  ├─ models.py                     # 领域数据模型
│  ├─ enums.py                      # 状态和类型枚举
│  └─ errors.py                     # 领域错误
├─ ingestion/
│  ├─ image_loader.py               # URL、文件、Base64 读取
│  ├─ image_normalizer.py           # 旋转、尺寸、格式标准化
│  └─ visual_result_normalizer.py   # 框、分类、分割、关键点统一
├─ review/
│  ├─ provider.py                   # ReviewProvider 抽象接口
│  ├─ typesafe_provider.py          # TypeSafe 默认实现
│  ├─ question_builder.py           # questions 构造器
│  ├─ response_parser.py            # answers 解析
│  └─ review_policy.py              # 复核规则加载
├─ writeback/                       # 独立的判定回写目录
│  ├─ adapter.py                    # WritebackAdapter 抽象接口
│  ├─ router.py                     # 按配置选择适配器
│  ├─ models.py                     # 统一回写请求和响应
│  ├─ retry.py                      # 回写重试与退避
│  ├─ adapters/
│  │  ├─ business_a.py              # 业务系统 A
│  │  ├─ business_b.py              # 业务系统 B
│  │  └─ generic_http.py            # 通用 HTTP 回写
│  └─ mappers/
│     ├─ business_a_mapper.py       # 字段映射
│     └─ business_b_mapper.py
├─ infrastructure/
│  ├─ http_client.py
│  ├─ object_storage.py
│  ├─ repository.py
│  ├─ secrets.py
│  └─ telemetry.py
└─ config/
   ├─ settings.py
   └─ review_policies/
      └─ default.yaml

tests/
├─ ingestion/
├─ review/
├─ writeback/
└─ contract/
```

## 4. 核心领域模型

### 4.1 ReviewRequest

```json
{
  "request_id": "req_20261218_000001",
  "alert": {
    "alert_id": "alert_001",
    "source_id": "camera_01",
    "alert_type": "person_intrusion",
    "alert_level": "high",
    "occurred_at": "2026-12-18T10:00:00+08:00",
    "description": "检测到人员进入禁入区域",
    "metadata": {}
  },
  "image": {
    "source_type": "url",
    "image_url": "https://example.com/image.jpg",
    "format": "jpg",
    "width": 1920,
    "height": 1080
  },
  "visual_results": [
    {
      "result_type": "detection",
      "items": [
        {
          "object_id": "obj_001",
          "label": "person",
          "score": 0.96,
          "box": {"left": 0.20, "top": 0.10, "right": 0.45, "bottom": 0.80},
          "coordinate_system": "normalized"
        }
      ]
    },
    {
      "result_type": "classification",
      "items": [
        {"label": "helmet_missing", "score": 0.91}
      ]
    },
    {
      "result_type": "segmentation",
      "items": [
        {
          "segment_id": "seg_001",
          "label": "intrusion_region",
          "score": 0.88,
          "polygon": [[0.10, 0.10], [0.80, 0.10], [0.80, 0.70], [0.10, 0.70]],
          "coordinate_system": "normalized"
        }
      ]
    },
    {
      "result_type": "keypoints",
      "items": [
        {
          "keypoint_id": "kp_001",
          "name": "left_shoulder",
          "x": 0.31,
          "y": 0.34,
          "score": 0.93,
          "visibility": 1,
          "coordinate_system": "normalized"
        }
      ]
    }
  ],
  "review_policy_id": "person_intrusion_v1",
  "writeback_profile": "business_a_default"
}
```

### 4.2 ReviewResult

```json
{
  "request_id": "req_20261218_000001",
  "alert_id": "alert_001",
  "review_status": "SUCCEEDED",
  "confirmed": true,
  "final_label": "confirmed_intrusion",
  "final_score": 0.94,
  "answers": {
    "is_alert_valid": {
      "type": "noul",
      "noul": 0.94,
      "confidence": 0.91
    },
    "alert_category": {
      "type": "choice",
      "choice": "confirmed_intrusion",
      "confidence": 0.90,
      "probabilities": {}
    },
    "target_box": {
      "type": "box",
      "box": {"left": 0.20, "top": 0.10, "right": 0.45, "bottom": 0.80},
      "confidence": 0.88
    }
  },
  "normalized_visual_results": {},
  "model": "jev-1.14.0",
  "usage": {
    "input_tokens": 0,
    "output_tokens": 0
  },
  "review_reason": "大模型复核摘要",
  "writeback_hint": {
    "adapter": "business_a",
    "decision": "confirmed_intrusion",
    "profile": "business_a_default"
  },
  "created_at": "2026-12-18T10:00:30+08:00"
}
```

## 5. ReviewProvider 设计

### 5.1 抽象接口

```python
class ReviewProvider(Protocol):
    def review(self, request: ReviewRequest) -> ReviewResult:
        ...
```

Provider 只负责把标准化的业务输入转换为模型请求并解析模型响应。Provider 不负责调用业务判定回写接口。

### 5.2 TypeSafeProvider 请求组装

典型请求结构如下。`asset_id` 使用 UUID，`data_base64` 必须是纯 Base64，不包含 `data:image/...` 前缀和换行。

```json
{
  "model": "jev-1.14.0",
  "state": {
    "image": "asset_001",
    "alert": "检测到人员进入禁入区域",
    "visual_results": {
      "detections": [
        {"label": "person", "score": 0.96, "box": {"left": 0.20, "top": 0.10, "right": 0.45, "bottom": 0.80}}
      ],
      "classifications": [{"label": "helmet_missing", "score": 0.91}],
      "segments": [{"label": "intrusion_region", "polygon": [[0.10, 0.10], [0.80, 0.10], [0.80, 0.70], [0.10, 0.70]]}],
      "keypoints": [{"name": "left_shoulder", "x": 0.31, "y": 0.34, "score": 0.93}]
    }
  },
  "questions": {
    "is_alert_valid": {
      "type": "noul",
      "instructions": "判断图片和视觉结果是否确认该报警。"
    },
    "alert_category": {
      "type": "choice",
      "instructions": "从候选类别中选择最终类别。",
      "criteria": {"confirmed_intrusion": "确认入侵", "false_alarm": "误报"}
    },
    "target_box": {
      "type": "box",
      "instructions": "定位图片中确认报警的人员目标。"
    }
  },
  "assets": [
    {"id": "asset_001", "data_base64": "<base64>", "format": "jpg"}
  ]
}
```


TypeSafe Provider 的处理步骤如下。

1. 读取图片字节并检测 PNG、JPEG 或 JPG 格式。
2. 对图片做方向校正和尺寸检查。
3. 为图片生成唯一 UUID 作为 `asset_id`。
4. 将图片转为不带前缀、不带换行的纯 Base64。
5. 在 `state` 中引用 `asset_id`，在 `assets` 中传入图片数据。
6. 由 `question_builder` 根据复核规则生成 `questions`。
7. 默认使用 `jev-latest`，需要 Box 时使用 `jev-1.14.0`。
8. 发送 JSON POST 请求，超时和重试策略由基础 HTTP 客户端管理。
9. 解析 `answers`、`model` 和 `usage`。
10. 通过结果校验器检查题型、枚举、概率和坐标。

TypeSafe 的 Box 坐标范围为 0 到 1，原点在图片左上角。若需要在原图绘制框，应按 `x1 = left × W`、`y1 = top × H`、`x2 = right × W`、`y2 = bottom × H` 换算，并限制在图片边界内。参考：[TypeSafe 使用教程](https://apikey.fan/docs/typesafe)

### 5.3 questions 映射建议

| 业务用途 | TypeSafe 题型 | 题目 ID 示例 |
|---|---|---|
| 是否确认报警 | `noul` | `is_alert_valid` |
| 最终类别 | `choice` | `alert_category` |
| 风险等级 | `score` | `risk_level` |
| 定位目标 | `box` | `target_box` |

如果需要多个目标框，应为每个目标类型创建明确的 Box 题目。系统不能把 Box 结果直接视为“目标存在”，应使用独立的 `noul` 题或结合原始检测结果进行存在性判断。参考：[TypeSafe 使用教程](https://apikey.fan/docs/typesafe)

## 6. 图片处理设计

### 6.1 输入策略

- URL 输入由后端 HTTP 客户端读取。
- 文件输入直接读取流，不必先写入临时目录。
- Base64 输入先去除非法空白，再校验格式和长度。
- 图片格式统一为 PNG、JPG 或 JPEG。
- 超出尺寸时按照配置进行缩放或补边，保留原图宽高和变换记录。

TypeSafe 教程要求图片宽高各为 280 至 1568 像素，单图最多 16 MiB，请求体最多 32 MiB。生产配置应取本系统限制、上游限制和复核服务限制中的较小值。参考：[TypeSafe 使用教程](https://apikey.fan/docs/typesafe)

### 6.2 SSRF 防护

图片 URL 读取器应执行以下校验。

- 只允许 HTTP 和 HTTPS。
- 默认拒绝本机、内网、链路本地和云元数据地址。
- 限制重定向次数。
- 限制连接超时、读取超时和最大响应体大小。
- 校验响应的实际图片格式，不能只相信扩展名或 Content-Type。

## 7. 判定回写模块设计

### 7.1 适配器接口

```python
class WritebackAdapter(Protocol):
    adapter_name: str

    def writeback(self, command: WritebackCommand) -> WritebackResult:
        ...
```

### 7.2 统一写回命令

```json
{
  "idempotency_key": "req_20261218_000001:alert_001:v1",
  "request_id": "req_20261218_000001",
  "alert_id": "alert_001",
  "decision": "confirmed_intrusion",
  "decision_score": 0.94,
  "review_status": "SUCCEEDED",
  "source": "agent",
  "profile": "business_a_default",
  "payload": {}
}
```

### 7.3 路由和映射

`writeback/router.py` 根据 `writeback_profile` 找到适配器和字段映射。适配器只接收统一的 `WritebackCommand`，不直接依赖 TypeSafe 的原始响应结构。这样更换大模型或调整复核题目时，不会影响业务回写接口。

字段映射应配置化。每个业务适配器可定义目标 URL、HTTP 方法、请求模板、认证类型、字段映射、成功判定规则和超时。

### 7.4 重试和幂等

- 网络超时、连接失败、429、502、503、504 视为可重试错误。
- 参数错误、认证失败、业务拒绝视为最终失败，除非业务适配器明确声明可重试。
- 读取 `Retry-After`，没有该字段时使用指数退避和最大重试次数。
- 写回前先按幂等键查询本地记录。
- 同一个幂等键只能产生一个成功业务结果。

## 8. 对外接口建议

### 8.1 提交复核

`POST /api/v1/reviews`

- 请求体：`ReviewRequest`
- 同步模式返回：`ReviewResult`
- 异步模式返回：`202 Accepted`、`request_id` 和查询地址

### 8.2 查询复核结果

`GET /api/v1/reviews/{request_id}`

### 8.3 触发判定回写

`POST /api/v1/writebacks`

- 请求体：`WritebackCommand`
- 返回：`WritebackResult`

### 8.4 查询回写状态

`GET /api/v1/writebacks/{idempotency_key}`

## 9. 配置示例

```yaml
ai:
  provider: typesafe
  providers:
    typesafe:
      api_key_env: TYPESAFE_API_KEY
      model: jev-latest
      endpoint: https://api.apikey.fan/v1/systemone
    alibaba:
      api_key_env: ALIBABA_API_KEY
      model: qwen-vl-max
      endpoint: https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions
  timeout_seconds: 120
  max_retries: 3
  default_policy_id: default

image:
  max_bytes: 16777216
  max_request_bytes: 33554432
  min_width: 280
  min_height: 280
  max_width: 1568
  max_height: 1568
  allow_remote_url: true
  retain_original: false

writeback:
  default_profile: business_a_default
  idempotency_ttl_days: 30
  adapters:
    business_a_default:
      adapter: business_a
      endpoint: https://business.example.com/api/decisions
      auth_env: BUSINESS_A_TOKEN
      timeout_seconds: 30
      max_retries: 3
```

## 10. 错误模型

统一错误响应建议如下。

```json
{
  "request_id": "req_20261218_000001",
  "code": "IMAGE_TOO_LARGE",
  "message": "图片超过允许大小",
  "retryable": false,
  "details": {}
}
```

建议错误码包括。

- `INVALID_REQUEST`
- `IMAGE_FETCH_FAILED`
- `IMAGE_FORMAT_UNSUPPORTED`
- `IMAGE_TOO_LARGE`
- `IMAGE_DIMENSION_INVALID`
- `VISUAL_RESULT_INVALID`
- `REVIEW_PROVIDER_AUTH_FAILED`
- `REVIEW_PROVIDER_RATE_LIMITED`
- `REVIEW_PROVIDER_TIMEOUT`
- `REVIEW_PROVIDER_INVALID_RESPONSE`
- `WRITEBACK_PROFILE_NOT_FOUND`
- `WRITEBACK_AUTH_FAILED`
- `WRITEBACK_RETRYABLE_FAILED`
- `WRITEBACK_FINAL_FAILED`
- `IDEMPOTENCY_CONFLICT`

## 11. 持久化建议

至少保存以下实体。

### 11.1 review_requests

保存请求标识、报警标识、输入摘要、规则版本、Provider、模型、状态和时间。

### 11.2 review_results

保存结构化 answers、统一判定、模型版本、Token 使用量、结果摘要和审计关联。

### 11.3 writeback_records

保存幂等键、适配器、请求摘要、响应摘要、状态、重试次数和最后错误。

### 11.4 audit_events

保存输入接收、图片处理、复核发送、结果解析、Agent 获取、回写发送和回写完成事件。

原图、完整 Base64 和敏感业务字段应按照保留策略单独存储或不落盘。

## 12. 测试计划

### 12.1 单元测试

- URL、文件、Base64 三种图片输入。
- 图片格式、尺寸和大小校验。
- 像素坐标与归一化坐标互转。
- 分割点位自动闭合和越界校验。
- TypeSafe 请求体生成。
- TypeSafe 响应解析和字段校验。
- 回写字段映射。
- 幂等键判断和重试次数计算。

### 12.2 契约测试

- 使用固定图片和固定复核规则验证 Provider 请求结构。
- 验证 `state`、`questions`、`assets` 引用关系。
- 验证 TypeSafe 的 `noul`、`choice`、`score`、`box` 结果映射。
- 验证各判定回写适配器的成功和失败响应。

### 12.3 集成测试

- 从提交复核到 Agent 查询的完整链路。
- 复核成功、回写失败后的恢复流程。
- 重复请求和重复回写的幂等行为。
- 429、503、超时和响应字段缺失场景。

## 13. 部署和运行

建议将服务拆分为以下运行单元，规模较小时也可以先部署在同一个应用进程中。

- API 服务：接收提交和查询请求。
- Review Worker：执行图片读取和大模型复核。
- Writeback Worker：执行判定回写和重试。
- 数据库：保存请求、结果和审计记录。
- 消息队列：承载异步复核和回写任务。
- 对象存储：按策略保存图片或中间文件。

环境变量至少包括。

```text
TYPESAFE_API_KEY
BUSINESS_A_TOKEN
DATABASE_URL
OBJECT_STORAGE_ENDPOINT
OBJECT_STORAGE_BUCKET
```

## 14. 开发约定

- 领域模型不直接依赖第三方 SDK。
- Provider 只负责模型调用和模型结果解析。
- Agent 只处理复核结果和回写提示，不拼接第三方模型请求。
- 回写适配器不得读取 TypeSafe 原始响应中的内部字段，应使用统一 `WritebackCommand`。
- 所有外部请求必须设置超时、日志关联 ID 和可配置重试。
- 新增回写系统时，只新增适配器、映射器和配置，并补充对应契约测试。
- 生产环境固定记录实际返回的模型版本和复核规则版本。

## 15. 版本演进建议

第一阶段完成图片输入、视觉结果统一、TypeSafe 复核、Agent 结果返回和一个回写适配器。

第二阶段增加异步队列、人工复核、多个回写适配器、规则管理和结果检索。

第三阶段增加多 Provider 路由、模型效果评估、回放测试、成本统计和多租户隔离。

## 16. 参考资料

- APIKEY.FAN TypeSafe 使用教程：`https://apikey.fan/docs/typesafe`
- TypeSafe 官方参考由教程页面列出，实际接入参数以运行环境和服务端返回为准。





