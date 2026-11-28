# 业务模块与回归证据

AI/ML / 传统ML · 中型

## 功能模块

| 编号 | 业务模块 | 交付内容 | 核心文件 | 测试文件 |
| --- | --- | --- | --- | --- |
| M1 | `furnace_orders` | 验签、换版与隔离 | `src/glassflush/furnace_orders/contracts.py` `src/glassflush/furnace_orders/parsing.py` `src/glassflush/furnace_orders/service.py` | `tests/test_furnace_orders.py` |
| M2 | `change_evidence` | 按可见时点冻结样本和结果 | `src/glassflush/change_evidence/contracts.py` `src/glassflush/change_evidence/revisions.py` `src/glassflush/change_evidence/service.py` | `tests/test_change_evidence.py` |
| M3 | `melt_context` | 形成训练与当班共用的领域特征 | `src/glassflush/melt_context/contracts.py` `src/glassflush/melt_context/indicators.py` `src/glassflush/melt_context/service.py` | `tests/test_melt_context.py` |
| M4 | `flush_survival` | 估计业务结果并输出本地归因 | `src/glassflush/flush_survival/contracts.py` `src/glassflush/flush_survival/estimator.py` `src/glassflush/flush_survival/service.py` | `tests/test_flush_survival.py` |
| M5 | `color_confirm` | 逐窗校准并与历史基线比较 | `src/glassflush/color_confirm/contracts.py` `src/glassflush/color_confirm/calibration.py` `src/glassflush/color_confirm/service.py` | `tests/test_color_confirm.py` |
| M6 | `glass_cohorts` | 识别缺测、未建档与分布变动 | `src/glassflush/glass_cohorts/contracts.py` `src/glassflush/glass_cohorts/distribution.py` `src/glassflush/glass_cohorts/service.py` | `tests/test_glass_cohorts.py` |
| M7 | `assay_bridge` | 按业务规则锁定和分派资源 | `src/glassflush/assay_bridge/contracts.py` `src/glassflush/assay_bridge/domain.py` `src/glassflush/assay_bridge/service.py` | `tests/test_assay_bridge.py` |
| M8 | `transition_bins` | 按版本发布、导出、回查与对账 | `src/glassflush/transition_bins/contracts.py` `src/glassflush/transition_bins/storage.py` `src/glassflush/transition_bins/service.py` | `tests/test_transition_bins.py` |
| M9 | `sample_roster` | 生存分位分层取样时点、台位排程、整单交下一班、交班保留与不可变签样 | `src/glassflush/sample_roster/contracts.py` `src/glassflush/sample_roster/stratify.py` `src/glassflush/sample_roster/planner.py` `src/glassflush/sample_roster/storage.py` `src/glassflush/sample_roster/service.py` | `tests/test_sample_stratify.py` `tests/test_sample_roster.py` `tests/test_sample_storage.py` `tests/test_sample_http.py` |

## 高风险边界

| 编号 | 可观察后果 | 处理位置 | 回归用例 |
| --- | --- | --- | --- |
| TRAP-14 | 同版互斥读数隔离后继续处理其他单据 | `src/glassflush/change_evidence/service.py` | `tests/test_change_evidence.py::test_exact_resends_and_conflicts` |
| TRAP-19 | 单据锁定优先于排队和默认动作 | `src/glassflush/assay_bridge/service.py` | `tests/test_assay_bridge.py::test_locked_cannot_book` |
| TRAP-23 | 可见日等于截止的单据属于下一个窗口 | `src/glassflush/change_evidence/service.py` | `tests/test_change_evidence.py::test_at_cut_is_future` |
| TRAP-26 | 陈旧发布请求保留已生效的派工版 | `src/glassflush/transition_bins/service.py` | `tests/test_transition_bins.py::test_stale_leaves_head` |
| TRAP-32 | 恒定训练轴避免除零和新偏移误放 | `src/glassflush/melt_context/service.py` | `tests/test_melt_context.py::test_constant_axis` |
| TRAP-42 | 未来修订绝不替换前序训练证据 | `src/glassflush/change_evidence/service.py` | `tests/test_change_evidence.py::test_late_revision_cannot_revise_past` |
| TRAP-43 | 回放没有正例时说明指标不可定义 | `src/glassflush/color_confirm/service.py` | `tests/test_color_confirm.py::test_no_positive_average_precision` |
| TRAP-44 | 未建档片区会拒识，异常流量高时禁止发布 | `src/glassflush/glass_cohorts/service.py` | `tests/test_glass_cohorts.py::test_unseen_blocks_when_majority` |
| TRAP-53 | 批中相邻样本不改变单条评分 | `src/glassflush/flush_survival/service.py` | `tests/test_flush_survival.py::test_point_invariance` |
| TRAP-54 | 账簿参数变化会改变模型摘要并重算 | `src/glassflush/flush_survival/service.py` | `tests/test_flush_survival.py::test_fitted_signature_tracks_source` |
| TRAP-61 | 取样点越出服务窗即整单交下一班，禁止部分排班 | `src/glassflush/sample_roster/stratify.py` `src/glassflush/sample_roster/planner.py` | `tests/test_sample_roster.py::test_window_truncation_rolls_over_whole_orders` |
| TRAP-62 | 同一化验台位半开区间不得重叠，冲突顺移失败则整单交下一班 | `src/glassflush/sample_roster/planner.py` | `tests/test_sample_roster.py::test_bench_exhaustion_rolls_over_whole_orders_without_overlap` |
| TRAP-63 | 已签样点是冻结锚点，重排保留且不可被改点覆盖 | `src/glassflush/sample_roster/planner.py` `src/glassflush/sample_roster/storage.py` | `tests/test_sample_roster.py::test_signed_point_cannot_be_overwritten_on_replan` |
| TRAP-64 | 交班未签样炉次保留最晚一次取样，已签样则不再保留 | `src/glassflush/sample_roster/planner.py` | `tests/test_sample_roster.py::test_handover_keeps_latest_sample_for_unsigned_order` |
| TRAP-65 | 已发布取样单不可改写，签样只追加，迟到记录只进后续排班 | `src/glassflush/sample_roster/storage.py` | `tests/test_sample_storage.py::test_late_record_only_affects_future_revision` |
