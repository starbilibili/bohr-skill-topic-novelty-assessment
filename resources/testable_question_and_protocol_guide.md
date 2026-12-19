# 从意图到反证

先抄录提案中的目标句，区分作者已给的量与评估者建议的量。没有给定阈值时，可提出待确认阈值并注明推断依据。
PICO 适合干预与对照，PCC 适合人群、概念与情境的范围题。机制题写出能推翻预测的观察结果。
在保留样本、基线、指标和时间窗不变的条件下只更换待验证因素。把比较单位写清楚，例如逐库平均与逐分钟平均可能导向相反结论。
缺少对照时先定义最低可用基线。若无法定义，列为阻碍并保留部分结果。

## 两种检索分开记录

先写概念块。块内用 OR 展开同义词，块间用 AND。对缺少受控词的库用空数组，并说明自由词漏检风险。
字段、语言、时间窗和切分条件单独保留。避免用 NOT 排掉撤回、失败或负结果线索。
外部策略只列待执行表达式，数据库语法上线前需复核。本地检索用单独词组逐项匹配，重复词复用命中。
例如先搜系统与方法，再沿依赖关系搜失败条件、稳定性和替代方法，最后回查每个命中的前后文。
零命中时先确认可读性、词形和同义词。把缺材料、未知结果和提取失败分别记录。

## 冻结纳排

明确纳入最低信息量、排除优先级、重复版本选择及冲突处理。R1 看主题，R2 看比较条件和证据完整度。
同一候选可保留多个排除理由，首要原因按 priority 从小到大排序。条件改变后声明新版本，并重新筛选全部候选。

## 协议与骨架字段细则

- `testable_questions[]` 每项必填：`question_id`（`TQ01`）、`framework`（`PICO`/`PCC`/`HYPOTHESIS_FALSIFICATION`/`CUSTOM`）、`research_subject`、`key_variables_or_intervention`、`comparator_baseline`、`observable_metrics`（含单位、分母、聚合与评测切分的非空数组）、`expected_direction`、`falsification_criteria`、`proposal_anchor` 与 `proposal_quote`。仅当语料无提案文档时，`proposal_anchor` 与 `proposal_source_id` 同时填 `derived_from_task_prompt`。
- `prospective_protocol[]` 覆盖至少两个不同数据库，分别适配字段语法；每项列 `strategy_id`（`DB01`）、`database`、`fields`、`query_string`、`boolean_blocks`（`concept`、`controlled_terms`、`synonyms` 非空、`field_tag`、`intent`）、`time_window`、`languages`、`execution_note`、`recall_risk_note`，并固定 `executed: false` 与 `hits: null`。
- `eligibility_criteria` 从 `criteria_version: v1.0` 起，用 `I1` 与 `E1` 编号，排除条款附互异整数 `priority`，并写 `precedence_and_conflict_rules` 与 `criteria_changelog`。修改条款必须升版并追加变更记录。
- `local_search_subquestions[]` 使用 `Q01` 等编号、`depends_on` DAG 与独立子串 `queries`（包含负结果、无显著差异、局限及其领域同义词）。
