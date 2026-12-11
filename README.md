![ci](https://github.com/c3l3st3maple7-netizen/clawhunt-2547-sai-lead-scorecard/actions/workflows/ci.yml/badge.svg)

# 线索初判评分卡配置与程序算分（S5-SAI-013）

会员空间平台 · Stage v AI 辅助工具 · 招商 AI。AI 只给每个维度的等级（1–5），**分数永远由程序按版本化评分卡计算**；评分卡改版生成新版本，历史结果不重算。

- 后端：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（不依赖 pgvector、不装任何扩展）
- 表：`sai_scorecard`（版本化评分卡）、`sai_output`（AI 原始输出与程序算分分开存放）
- 测试：59 例，含属性测试（Hypothesis）；真实 PostgreSQL 16.4 上运行
- 交付物：本仓库（代码 + 迁移 + 默认评分卡种子 + README + `docs/test-results.txt`）

---

## 1. 快速开始

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

export DATABASE_URL='postgresql+psycopg://user:password@127.0.0.1:5432/sai'
python -m alembic upgrade head          # 建表（升级脚本 alembic/versions/0001_lead_scorecard.py）
python -m app.seed --org 00000000-0000-0000-0000-0000000f0001   # 默认评分卡 = version 1
python -m uvicorn app.main:app --port 8080
```

一条命令跑完整门禁（起本机 PostgreSQL 16 → 迁移 → 迁移差异检查 → ruff → mypy → pytest）：

```sh
sh scripts/test.sh
```

CI 里数据库由服务容器提供时（`DATABASE_URL` 已设置），同一脚本跳过本机集群：

```sh
sh scripts/ci.sh
```

`scripts/test.sh` 本机模式使用 `scripts/pg_start.sh`（PostgreSQL 16.4，TCP + SCRAM-SHA-256，端口 55706），可用 `PG_BASE` / `PG_BIN` / `PG_PORT` 覆盖；已经设置 `PIC_TEST_DSN` 时不会另起集群。

评审不需要数据库也能读懂的离线部分：`docs/test-results.txt`（原始门禁输出）、`tests/`（每个 AC 对应测试名见第 6 节）。

---

## 2. 评分算法（`app/scoring.py`，纯函数，无时钟、无随机、无 I/O）

| 步骤 | 规则 |
| --- | --- |
| 等级映射 | level 1/2/3/4/5 → 0/25/50/75/100 分；只接受整数 1–5 或 `null`（`true`、`"3"`、`2.5`、`0`、`6` 一律 422） |
| 加权 | 分 = `round_half_up( Σ(分ᵢ × 权重ᵢ) / Σ参与计算的权重 )`，四舍五入（不是 Python 的银行家舍入：12.5→13、2.5→3） |
| 默认权重 | industry_fit 25、need_clarity 20、scale_fit 15、urgency 15、decision_access 15、source_quality 10，**合计 100，保存时校验** |
| null | 默认 `null_policy=zero`：该维计 0 分、权重仍留在分母，并置 `incomplete=true`、`null_dimensions=[…]`；`skip`：该维从分子分母同时剔除，其余权重重新归一 |
| 停用 | `enabled=false` 的维度不参与计算（不占分母） |
| 分档 | A ≥ 80，B 60–79，C 40–59，D < 40 |
| 确定性 | 同输入 + 同评分卡版本 ⇒ 同分数；`scoring.py` 里没有 `os.environ`、没有 `datetime`（`tests/test_privacy.py` 断言） |

默认评分卡（`DEFAULT_WEIGHTS`）由 `POST /api/sai/scorecards/seed` 或 `python -m app.seed --org <uuid>` 写入为 version 1，幂等：已有评分卡的组织不会被覆盖。

---

## 3. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/sai/scorecards` | 新建一个评分卡版本；权重合计≠100 → **422** |
| POST | `/api/sai/scorecards/seed` | 安装默认评分卡为 version 1（幂等） |
| GET | `/api/sai/scorecards?org_id=` | 版本列表（新→旧） |
| GET | `/api/sai/scorecards/{version}?org_id=` | 读一个版本 |
| POST | `/api/sai/scorecards/{version}/simulate` | 用最近 200 条线索的 AI 输出，按**该版本**的权重重算分档分布；仅主管及以上 |
| POST | `/api/sai/leads/{lead_id}/score` | 算分并写入 `sai_output`（默认用最新版本） |
| GET | `/api/sai/leads/{lead_id}/history?org_id=` | 该线索的历次算分（新→旧），版本与分数都保留 |
| GET | `/api/sai/dimensions` | 六维目录、等级映射、分档表 |
| GET | `/healthz` | 健康检查 |

### 3.1 新建评分卡

```sh
curl -sS -X POST localhost:8080/api/sai/scorecards -H 'content-type: application/json' -d '{
  "org_id": "00000000-0000-0000-0000-0000000f0001",
  "weights": {"industry_fit": 25, "need_clarity": 20, "scale_fit": 15,
              "urgency": 15, "decision_access": 15, "source_quality": 10},
  "null_policies": {"urgency": "skip"},
  "enabled": {"source_quality": true}
}'
```

`201` 返回 `{"version": 1, "weights": {...}, "total_weight": 100, "dimensions": [...], "created_at": ...}`。

错误（统一 `{"detail": {"error": "<CODE>", "message": "..."}}`）：

| HTTP | CODE | 触发 |
| --- | --- | --- |
| 422 | `WEIGHT_SUM_INVALID` | 合计 ≠ 100、单维超出 0–100、非整数 |
| 422 | `MISSING_DIMENSION` | 缺少六个维度之一 |
| 422 | `UNKNOWN_DIMENSION` | 出现六维以外的键（新建、算分、模拟都校验） |
| 422 | `INVALID_NULL_POLICY` | `null_policy` 不是 `zero`/`skip` |
| 422 | `INVALID_LEVEL` | 算分时等级不是 1–5 或 null |
| 404 | `SCORECARD_NOT_FOUND` | 组织没有任何评分卡，或指定版本不存在 |
| 403 | `FORBIDDEN` | 模拟接口调用者角色不是 supervisor/group_admin/admin |

### 3.2 算分

```sh
curl -sS -X POST localhost:8080/api/sai/leads/11111111-1111-1111-1111-111111111111/score \
  -H 'content-type: application/json' -d '{
  "org_id": "00000000-0000-0000-0000-0000000f0001",
  "dimensions": {"industry_fit": 5, "need_clarity": 4, "scale_fit": 5,
                 "urgency": 3, "decision_access": 4, "source_quality": 5}
}'
```

`201` 返回 `score=84`、`grade="A"`、`breakdown`（每维等级、分数、权重、贡献）、`scorecard_version`、`incomplete`。请求体的 `raw` 可带 AI 的原始输出（模型名、理由等），原样落到 `sai_output.raw`；不给时由 `dimensions` 生成 `{"dimensions":[{"dimension_key":…,"level":…}]}` 形状的 raw。

`computed` 列固定包含 `score`、`grade`、`breakdown`、`scorecard_version`，另加 `incomplete`、`null_dimensions`；**AI 原始输出不进 computed**，两者分列存放。

### 3.3 模拟（招商主管调参）

```sh
curl -sS -X POST 'localhost:8080/api/sai/scorecards/2/simulate' \
  -H 'content-type: application/json' -H 'X-Role: supervisor' \
  -d '{"org_id": "00000000-0000-0000-0000-0000000f0001", "sample_size": 200}'
```

```json
{"version": 2, "sample_size": 200, "counts": {"A": 41, "B": 73, "C": 62, "D": 24},
 "total": 200, "distribution": {"A": {"count": 41, "ratio": 0.205}, "...": {}},
 "incomplete": 6, "score_mean": 63.42, "weights": {"industry_fit": 30, "...": 0}}
```

- 样本 = 该组织最近 `sample_size`（默认 200，最多 2000）条 `sai_output` 的 **raw** 等级，按路径里的 `{version}` 权重重算，不改写任何已存分数。
- 排序为 `created_at DESC, lead_id DESC`：同一批次写入的 `created_at` 相同，用 `lead_id` 作确定性次序，同一数据集重跑得到同一份样本与分布（`tests/test_demo.py` 断言）。
- `counts` 恒含 A/B/C/D 四档，**合计 = sample_size**（无样本时 0/0/0/0）。
- raw 里读不出的等级按 `null` 处理（走 `null_policy`，计入 `incomplete`），不会猜。
- 角色来自网关注入的 `X-Role` 头；缺省视为 `sales`（默认拒绝），`supervisor`/`group_admin`/`admin` 放行。

---

## 4. 数据模型与迁移

`alembic/versions/0001_lead_scorecard.py`（`alembic check` 与模型零差异）：

| 表 | 关键列 | 约束 / 索引 |
| --- | --- | --- |
| `sai_scorecard` | version、dimension_key、weight、enabled、null_policy | `(org_id, version, dimension_key)` 部分唯一索引（`deleted_at IS NULL`）、weight 0–100、null_policy ∈ {zero,skip}、version ≥ 1 |
| `sai_output` | lead_id、raw(JSONB)、computed(JSONB)、scorecard_version、score、grade | score 0–100、grade ∈ {A,B,C,D}、scorecard_version ≥ 1、`(org_id, lead_id, created_at)`、`(org_id, created_at)` |

两表都含统一字段 `id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）。查询一律带 `org_id` 且过滤 `deleted_at`。

**版本不可变**：没有修改接口；改评分卡只能新建版本（`POST /api/sai/scorecards`），版本号在同一 `org_id` 内由 `pg_advisory_xact_lock` 串行分配，两人同时保存不会撞号变成 500。历史 `sai_output` 保存 `scorecard_version` 与分数，永不被重算。

金额不涉及（本单无金额字段）；配置与密钥只从环境变量读取（`DATABASE_URL`）。

---

## 5. 目录

```
app/scoring.py     常量、等级映射、compute_lead_score（纯函数）、错误类型
app/service.py     评分卡校验/保存/版本分配、算分落库、模拟、默认种子
app/models.py      sai_scorecard / sai_output（统一字段 + CHECK + 部分唯一索引）
app/api.py         路由与 422/403/404 映射
app/db.py          DATABASE_URL → engine / session
app/seed.py        python -m app.seed --org <uuid>
alembic/           迁移（0001_lead_scorecard）
tests/             AC1–AC4、属性测试、迁移、数据安全
scripts/           test.sh（完整门禁）、ci.sh、pg_start.sh / pg_stop.sh / env.sh
docs/test-results.txt  真实运行输出
.github/workflows/ci.yml  Python 3.11 / 3.12 × PostgreSQL 16 服务容器
```

---

## 6. 验收标准 → 测试

| AC | 要求 | 实现 | 测试 |
| --- | --- | --- | --- |
| 1 | 权重合计≠100 保存返回 422 | `service.validate_weights` 在写库前校验，`allocate_version` 也不会被烧掉 | `test_api.py::test_ac1_weight_sum_99_is_422`、`::test_ac1_weight_sum_101_is_422`、`::test_ac1_missing_unknown_and_out_of_range_are_422`、`::test_rejected_save_does_not_burn_a_version`、`test_scoring.py::test_save_rejects_weights_that_do_not_total_100` |
| 2 | 任意 6 维组合 0–100，任一维提高总分不下降 | 整数加权 + 半进位，单维单调 | `test_properties.py::test_ac2_range_and_monotonic_with_default_weights`（300 例）、`::test_ac2_holds_for_every_scorecard_that_totals_100`（250 例，随机权重）、`::test_ac2_also_holds_with_missing_dimensions`（200 例） |
| 3 | 改版后历史 score / scorecard_version 不变 | 版本来回新增、`sai_output` 只插不改 | `test_history.py::test_ac3_stored_output_is_untouched_by_a_new_version`、`::test_ac3_history_endpoint_shows_both_versions`、`::test_ac3_revision_creates_a_new_version_not_an_update` |
| 4 | simulate 返回 A/B/C/D 四档数量，合计 = 样本数 | `service.simulate` 逐条重算后汇总 | `test_api.py::test_ac4_simulate_counts_add_up_to_the_sample_size`、`::test_ac4_simulate_uses_at_most_200_of_the_latest_leads`、`::test_ac4_simulate_on_an_empty_org_returns_zero_counts`、`::test_simulate_uses_the_version_in_the_path`、`::test_simulate_is_supervisor_only` |

实测：`59 passed in 18.78s`，ruff `All checks passed!`，mypy `Success: no issues found in 17 source files`，`alembic check` → `No new upgrade operations detected.`（原始输出见 `docs/test-results.txt`）。

---

## 7. 与其他工单的对接点

- **S2-IAM（身份、角色、数据范围）**——本单不实现登录。角色由网关在 `X-Role` 头注入（`supervisor`/`group_admin`/`admin` 可调模拟），操作者由 `X-User-Id` 注入并写入 `created_by`；接入真实 IAM 时替换 `app/api.py` 的两处取值即可，业务代码不动。`org_id` 来自请求体，所有 SQL 都带 `org_id`，服务层不信任跨租户读取。
- **线索与 AI 输出**——本单只负责"给等级 → 算分"。AI 侧的线索打分调用、线索主数据、工作台 UI 属其他工单；`POST /api/sai/leads/{lead_id}/score` 与 `GET …/history` 即对接面，`lead_id` 只要求是 UUID，不依赖线索表存在（用接口桩先行）。

## 8. 数据与保密

- 仓库内全部为虚构数据：组织/线索 UUID 是固定测试常量，权重是业务默认值，没有任何真实个人信息或企业信息，也不出现客户名称。
- 不引入向境外发送数据的第三方 SDK：`app/` 下没有 `requests`/`httpx`/`aiohttp`/云厂商或分析 SDK（`tests/test_privacy.py` 断言，且 `alembic` 与 `psycopg` 只连 `DATABASE_URL`）。
- 密钥只从环境变量读取；仓库内没有 DSN、口令或 token。
- 上传/文件处理不在本单范围，无文件解析面。

## 9. 范围外与已知限制

- 只做"程序算分"这一件：不含线索导入、AI 提示词、评分卡编辑 UI、驾驶舱图表、向量检索（因此迁移不装 `vector`/`pg_trgm`）。
- 等级来自调用方（AI 或人工）；本单不校验 AI 输出质量，读不出的等级按 null 处理并标记 `incomplete`。
- 停用某维时其余权重按剩余权重重新归一（分数仍在 0–100），README 与本表均已写明；如客户要求"停用即不得分"而不归一，属策略变更，可另开工单。
- 模拟样本上限 2000（默认 200，工单要求 200）；分档统计不含置信区间，属主管调参参考值。
