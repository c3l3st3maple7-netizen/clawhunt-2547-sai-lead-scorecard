# 复现步骤（评审自证，不必相信本文）

前提：PostgreSQL 16.4（本机 TCP + SCRAM-SHA-256 或容器），Python 3.11/3.12。

## 0. 一次装好

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL='postgresql+psycopg://postgres:maplesecret@127.0.0.1:5432/qa_2547'
```

## 1. 空库起迁移（含往返）

```sh
python -m alembic upgrade head
python -m alembic check      # 期望：No new upgrade operations detected.
python -m alembic downgrade base && python -m alembic upgrade head   # 往返
```

## 2. 完整门禁

```sh
sh scripts/test.sh
```

本机没有现成 PostgreSQL 时，脚本会用 `scripts/pg_start.sh` 起一个 16.4 集群（端口 55706，数据目录 `.pgdata`，退出时关掉）；容器/CI 里已给 `DATABASE_URL` 时直接复用，不另起。

期望结尾：

```
All checks passed!
Success: no issues found in 16 source files
57 passed in 19.86s
```

## 3. 手工走一遍四类验收

```sh
ORG=00000000-0000-0000-0000-0000000f0001
python -m app.seed --org $ORG
python -m uvicorn app.main:app --port 8080 &
```

AC1（合计 ≠ 100 → 422）：

```sh
curl -sS -o /dev/null -w '%{http_code}\n' -X POST localhost:8080/api/sai/scorecards \
  -H 'content-type: application/json' \
  -d '{"org_id":"'$ORG'","weights":{"industry_fit":24,"need_clarity":20,"scale_fit":15,"urgency":15,"decision_access":15,"source_quality":10}}'
# 422
```

AC2（属性测试即证）：`python -m pytest tests/test_properties.py -q`。

AC3（改版后历史不变）：按 README 3.2 给同一 `lead_id` 算一次分，再 `POST /api/sai/scorecards` 建 v2，再算一次；`GET /api/sai/leads/<lead_id>/history?org_id=$ORG` 返回两条，第一条 `scorecard_version=2`，第二条仍是 `1` 且分数未变。

AC4（四档合计 = 样本数）：

```sh
python scripts/demo.py --org $ORG
```

虚构数据、确定性复现：240 条线索（level 由固定 LCG 生成，每 17 条有 1 条缺 `source_quality`），按 v1 算分 → 建 v2（industry 30 / need 25 / scale 15 / urgency 10 / decision 10 / source 10）→ 对 v2 模拟。输出示例：

```json
{"seeded_version": 1, "default_weights": {"industry_fit": 25, "need_clarity": 20, "scale_fit": 15, "urgency": 15, "decision_access": 15, "source_quality": 10}}
{"before": {"version": 1, "sample_size": 200, "counts": {"A": 5, "B": 52, "C": 91, "D": 52}, "total": 200, "incomplete": 10, "score_mean": 49.69, ...},
 "after":  {"version": 2, "sample_size": 200, "counts": {"A": 8, "B": 57, "C": 85, "D": 50}, "total": 200, "incomplete": 12, "score_mean": 50.87, ...}}
sai_output rows=240 versions=1..1 (history kept, nothing recomputed)
```

两个版本都用同一批 raw 等级重算，权重不同所以分档不同（v2 提高了 industry/need 权重）；`counts` 四档合计都等于 `sample_size`（=200，样本上限），240 条历史分数在改版后一条没变（版本仍为 1）。

## 4. CI

`.github/workflows/ci.yml`：Python 3.11 / 3.12 两个矩阵 × PostgreSQL 16 服务容器，步骤为
`alembic upgrade head → alembic check → ruff → mypy → pytest`，最后一次运行结果见提交说明里的 Actions 链接。
