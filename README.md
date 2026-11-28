# 玻璃窑炉换色清线

玻璃工厂换色班长每日核对换色炉次。用右截尾换色记录估计等待时间，为过渡料留仓并安排分层取样。未得到稳定化验结果的炉次保留为右截尾，过渡料隔离到签样结束。
内置数据是模拟业务单据，带历史结果、迟到回报、失校与缺测等情况，供本地复盘。

## 启动与跑一班

```sh
docker compose up --build -d --wait
curl -fsS http://127.0.0.1:19282/health
docker compose exec -T app python -m glassflush.cli validate
docker compose exec -T app python -m glassflush.cli preview --budget 26 --reserve 1
docker compose exec -T app python -m glassflush.cli roster --budget 26 --reserve 1
docker compose exec -T app python -m glassflush.cli replay
docker compose exec -T app pytest -q -p no:cacheprovider
```

用命令行或业务 API 检查导入、模型回放、派工和归档。 [接口说明](http://127.0.0.1:19282/docs)由 OpenAPI 生成，可离线获取 `/openapi.json`。
查询 `/api/decisions?limit=5` 可快速查看当班处置，`/api/replay` 返回近窗实测对照，`/api/compare` 同时回看两个方案的处置变化和预计暴露。
`POST /api/scenario` 接收 `budget`、`reserve`、`region`、`start`、`stop`。在 `POST /api/compare` 中将两份参数分别放进 `baseline`、`proposal`。发布时把预览的摘要、版号与当时参数交给 `/api/publish`。

### 当班分层取样单

`roster` 在沿用现有炉况特征训练的分层 Kaplan–Meier 生存模型和独立校准（`/api/replay` 的误差带）基础上，把每炉清线过程翻译成**具体取样时点**，而不只是取样次数：早段探点、中段包围预测稳定点、尾段盯长尾炉次，避免平均铺点占掉长尾空档或只围稳定点漏掉提前/拖后炉次。

- 每炉取样点都落在自己的服务窗 `[max(start,arrival), min(stop,arrival+window))` 内；窗放不下全部取样点或化验台位无完整空档时，**整单交下一班**，不做部分排班。
- 台位按 `(片区, pool)` 分 lane，半开区间相邻不重叠；同一时点重跑不重复占台。
- 交班时未签样的当班炉次保留最晚一次取样（`held`）；已签样点是冻结锚点，重排保留且不能被后来改点覆盖。
- 取样单一经发布即不可变，签样回执只追加；迟到记录只进入后续排班，已发布取样单不改写。

`GET /api/roster` 预览，`POST /api/roster` 发布（带 `expected_revision` 与可选 `handover_keys`），`POST /api/roster/ledger/{revision}/sign` 对已发布时点签样。命令行对应 `roster`、`roster-publish`、`roster-sign`、`roster-ledger`。当前预览的取样单也随 `/api/snapshot` 的 `sample_roster` 字段一并返回。

通过 `SOURCE_FILE` 指定自备 CSV，在隔离环境中使用 `DISPATCH_STORE` 指向独立归档目录。
`docker compose down` 停止服务，已发布记录保存在 Compose 的归档卷中。

[数据和模型契约](docs/SPEC.md) · [操作与处置流程](docs/OPERATIONS.md) · [回归索引](docs/DEPTH.md)
