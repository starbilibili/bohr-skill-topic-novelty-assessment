# report.md 摘录（ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY）

本文件为合成示例摘录，仅展示六章报告的版式与句链形态，不对应任何真实评测。完整报告由 contract_compiler.py 自动生成，含精确六个二级章节与 Mermaid 依赖图。

## 1 研究问题与可检验判据

我们想让冷库测温更准。

### 可检验研究问题

|question_id|framework|research_subject|expected_direction|falsification_criteria|
|---|---|---|---|---|
|TQ01|PICO|按噪声切换窗口的冷库测温|低噪声段漂移下降|低噪声段漂移不降或高噪声段恶化超过预算即否决|

## 2 前瞻检索隔离与本地筛选

仅在本地执行子串检索。外部数据库策略均未执行。

### 前瞻检索隔离表

|strategy_id|database|executed|hits|recall_risk_note|
|---|---|---|---|---|
|DB01|Scopus|False|None|仅计划，未执行，命中数未知|
|DB02|Web of Science|False|None|字段语法差异可能漏检同义词|

## 3 已有工作与相反证据

逐格对比覆盖六维；未报告格标 not_reported_in_source 并写明影响。反例登记：R05 高噪声段失败结果与提案预期相反，已记录取舍与停止条件。

## 4 创新点增量边界

NOV01 判 supported_incremental_delta：相对 R02 固定窗口存在切换机制增量。
NOV02 判 domain_transfer_only：换部署场所不构成方法突破。

## 5 四维可行性与停止条件

P01 数据许可与 P03 排期为 explicit_assumption，需先验证再扩大投入。

## 6 综合判断、冲突与空白

固定窗口对照在低噪声段更稳 [C01] S02:p1:l6
高噪声段切换窗口失败 [C04] S05:p1:l4
