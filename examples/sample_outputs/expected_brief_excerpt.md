# final_reply_brief.md 摘录（ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY）

合成示例简报形态展示：正文严格 <= 1100 字符，优先保留分级结论、门禁与产物行。

complete 形态示例：

```text
# synthetic-thermal-drift
状态: complete | 门禁: complete
创新: supported_incremental_delta, domain_transfer_only
可行性: conditionally_feasible_pending_assumptions | 待验: P01, P03 | 阻塞: 无
筛选: total=6 r1排除=1 r2筛=5 纳入=4 κ=0.666667
不确定性/阻断: 未知 外库未检索，无法确认全球覆盖
产物: result.json, report.md, prior_work_matrix.csv, novelty_feasibility_matrix.csv, tool_trace.json, final_reply_brief.md
```

partial 形态示例（门禁阻断时保留富内容，仅降级状态并给出首因）：

```text
# synthetic-thermal-drift
状态: partial | 门禁: blocked
创新: supported_incremental_delta, domain_transfer_only
可行性: conditionally_feasible_pending_assumptions | 待验: P01, P03 | 阻塞: 无
不确定性/阻断: G4 prior_work_auditor recomputation
产物: result.json, report.md, prior_work_matrix.csv, novelty_feasibility_matrix.csv, tool_trace.json, final_reply_brief.md
```
