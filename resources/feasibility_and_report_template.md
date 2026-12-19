# 把立项判断拆成可停止的小试

每项前提写成单一可核验命题。设备存在与设备能在预算内完成训练分列。
数据列授权、总量与有效样本。算力列设备型号、配额和实测吞吐。方法列分布假设、噪声与基线对齐。
工程列责任人、最晚决策日、费用、伦理审批或安全限制。材料没给的量不要填写成事实。

## 裁决顺序

1. 存在 critical 阻碍时判 infeasible_or_blocked。列全部关键阻碍 ID 与重启条件。
2. 维度不足、缺关键定义或无可读证据时判 indeterminate。补查优先于推荐。
3. 剩余假设或非关键限制判 conditionally_feasible_pending_assumptions。逐条列待验 ID。
4. 四维齐备且关键前提已证实、没有待验项时判 feasible_with_verified_preconditions。

pending_verification_gates 覆盖全部未证实项，blocking_precondition_ids 仅列关键阻碍。空集用 []。
每个风险写触发事件、后果与停止措施。计划实验只能作为建议。先做成本最低且最可能否决选题的一项。

## 报告草稿

开头一段给出是否启动、首个验证动作和停止线。用已核验原句和 [C01] 接原始定位。
编译器从审计记录生成下列六章。草稿重点补充思考过程，避免重复表格。

1. 研究问题、对照、指标单位和失败判据。
2. 检索范围、前瞻计划、实际查询、条款版本与筛选守恒。
3. 可比性、相反结果、直接性与偏倚。
4. 每个创新点的相似处、差异、剩余限制和分类取舍。
5. 四维条件、风险、负责人和决策节点。
6. 事实、推断、未知、争议、研究空白与下一步验证。

## 最终摘要

首行案例号和发布状态。接着概括可检验目标、正反结论、局部增量、待验证条件、材料限制和文件位置。
区分评估完成与研究可行。已有关键阻碍仍可以形成一份完整的否决意见。

## 断点续跑与错误聚合

- `skill_runner.py` 状态机统一管理 `bootstrap -> inventory -> plan -> execute -> reconcile -> compile -> audit`，进度落盘于 `$W/state.json`。
- 任意阶段校验失败时，错误聚合器一次性输出全部阻塞项与 `fix_hint` 至 `$W/*_errors.json`（及 `gate_report.json`），不覆盖已有富内容 `result.json`。
- 修复后可用 `skill_runner.py run-auto --work "$W" --resume-from <step>` 续跑，或用 `execute --rollback-to <step>` 清理下游状态后重算。
- 仅 `consistency_auditor` 8/8 门禁全部通过后将 `result.json`、`partial_diagnostics.json` 与 `state.json` 同步刷新为 `complete`，同时保证 `$O/final_reply_brief.md` 严格 <= 400 tokens（<= 1100 字符）且全包运行态零 `.jsonl`。
