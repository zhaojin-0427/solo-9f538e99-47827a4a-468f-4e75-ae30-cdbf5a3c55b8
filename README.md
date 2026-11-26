# 双屏电子谱翻页试排（FastAPI）

两块电子谱屏（A / B）共用一个翻页控制器，为“共用段 + 分岔后两条路线（再奏一遍 / 接尾声）”
求解逐拍翻页安排，并支持在 `/docs` 里逐拍试走。

## 业务规则（实现口径）

1. 全场最多 **8 页**；每页有换入耗时 `durations[页号]`，取值 **1～3 拍**。
2. 两屏各有起始页。一拍可要求看见 0～2 个页号；要求两页时必须由两块空闲屏分别显示。
3. **一次只换一屏**：任一屏在换页时控制器忙，不能再启动换页。
4. 换页期间该屏**不可读**；拍首启动的换页，本拍就不可读。
5. 新页从换完后的**下一拍**起可见（拍尾结算剩余拍数，归零即换完）。
6. 换页一旦启动**不可中断**，口令到达也照常换完。
7. 口令在**分岔首拍开始时**给出（`repeat` 再奏一遍 / `coda` 接尾声）；
   分岔首拍之前两条路线必须共用同一份换页指令（共用段只有一份动作序列）。
8. 每条路线（含共用段）至多 **24 拍**。
9. 存在满足两条路线逐拍读谱要求的安排才创建试排；无解返回 `409` 并说明卡点。

求解方法：共用段 BFS 枚举分岔首拍开始时的全部可达状态（带父指针可重建动作）；
对每个分岔状态分别用备忘录 DFS 验证两条后段；两条都可行即得到方案。

## 启动（Docker Compose）

```bash
docker compose up --build
# API:  http://localhost:8000
# 文档: http://localhost:8000/docs   （Swagger 表单，可直接填参调试）
```

## 本地开发（无 Docker 时）

```bash
python3 -m venv --without-pip .venv   # 精简系统可先 bootstrap pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --reload --port 8000
.venv/bin/python -m pytest tests/     # 21 个测试
```

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/rehearsals` | 填两屏起始页、各页换入耗时、共用段与两条后段逐拍要求，创建试排；无解 `409` |
| GET | `/rehearsals` | 列出试排 |
| GET | `/rehearsals/{id}` | 查看方案：共用段/两条路线的逐拍可见性与动作 |
| POST | `/rehearsals/{id}/sessions` | 开始一次逐拍试走 |
| POST | `/rehearsals/{id}/recover` | 掉线找回：录入 2～6 条两屏画面记录，返回吻合的候选；唯一候选且未到末拍时建续走会话 |
| POST | `/sessions/{sid}/step` | 走一拍；分岔首拍必须在 body 给 `{"command": "repeat"|"coda"}` |
| GET | `/sessions/{sid}` | 查看试走历史与状态 |
| GET | `/health` | 健康检查 |

每拍返回：`visible_pages`（本拍可见谱页）、`turning`（正在换页、不可读的屏）、
两屏各自快照（当前页/目标页/剩余拍数/是否可见）、本拍启动的动作、要求是否满足。

### 试走流程（curl）

```bash
# 1. 创建试排（示例场景：分岔拍 B 屏正在换页）
curl -s localhost:8000/rehearsals -H 'Content-Type: application/json' \
  -d @examples/inflight_fork.json

# 2. 新建试走会话，拿到 session_id 与 fork_beat
curl -s -X POST localhost:8000/rehearsals/<id>/sessions

# 3. 走到分岔前都用空 body
curl -s -X POST localhost:8000/sessions/<sid>/step -H 'Content-Type: application/json' -d '{}'

# 4. 分岔首拍不给口令会收到 409 command_required；给口令后才能继续
curl -s -X POST localhost:8000/sessions/<sid>/step -H 'Content-Type: application/json' \
  -d '{"command": "coda"}'
```

`examples/infeasible.json` 是无解示例（第 2 拍要求同拍看见 1、3 页，但 3 页换入需 3 拍）。

### 掉线找回（试走终端掉线、找不到会话号时）

在 `/docs` 里先 `GET /rehearsals` 选原试排，再调 `POST /rehearsals/{id}/recover`，
按先后录入 **2～6 条**两屏画面记录：每屏填看到的页号（`page`）或选正在换页
（`turning: true`），**不填拍号和口令**；整段记录中间**至多漏记一拍**。

```bash
curl -s -X POST localhost:8000/rehearsals/<id>/recover \
  -H 'Content-Type: application/json' -d '{
    "scenes": [
      {"a": {"page": 3}, "b": {"turning": true}},
      {"a": {"page": 3}, "b": {"page": 4}},
      {"a": {"turning": true}, "b": {"page": 4}},
      {"a": {"page": 5}, "b": {"turning": true}}
    ]
  }'
```

找回规则：

1. 在原方案两条路线的完整时间线上对齐画面记录，**记录可以跨过分岔**；
   返回所有吻合的候选（结束拍 + 已选口令，**分岔前的口令为空**）。
2. 多种对齐落在同一结束拍和口令时**只算一个候选**。
3. **只有唯一候选且未到末拍时才建续走会话**（响应里给 `session_id`）；
   多解或没有吻合时只返回候选清单与原因，不建会话。
4. 续走会话**以该拍结束时的状态接着走**，保留在途换页的目标页和剩余拍数；
   之后照常 `POST /sessions/{sid}/step`（分岔前恢复的会话走到分岔首拍仍要给口令）。
5. 续走会话的**历史只记恢复后实际走过的拍**。

`examples/recovery_demo.json` 是找回演示场景：coda 路线第 7 拍结束时 B 屏正在
换页（4→6，还剩 1 拍），上面的示例记录跨过分岔首拍（第 4 拍）、漏记第 6 拍，
唯一吻合第 7 拍 + 口令 coda，可建续走会话。

## 目录

```
app/
  engine.py    拍状态机、共用段 BFS、后段 DFS、无解诊断
  planner.py   顶层规划（组合共用段与两条路线）
  recovery.py  掉线找回：画面记录对齐、候选去重、恢复点状态重放
  models.py    请求/响应模型与输入校验
  store.py     进程内存储（试排、试走会话）
  main.py      FastAPI 路由
tests/         21 个端到端与引擎测试（含“口令来时仍在换页”“跨分岔找回续走”场景）
examples/      可行 / 无解 / 找回演示请求样例
```
