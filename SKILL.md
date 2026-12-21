---
name: research-topic-novelty-assessment
description: "Evaluates topic novelty, falsifiable questions, isolated search protocols, verbatim prior-work matrices, anti-inflation boundaries, and 4D feasibility preconditions via Python 3.9+ stdlib over /input into /app/work and /app/output (科研选题可检验拆解、检索隔离、正反比较、创新划界与四维可行性评估). Use when tasks evaluate topic novelty, testable hypotheses, prior-work comparison, or study feasibility. Do not use for live database search, full-text translation, or standalone plotting."
---

# 科研选题与创新性评估

只读 /input，中间写 $W，终稿写 $O。
禁读 $S/scripts、$S/examples、$W/chunks.json；禁 cd、set -e、裸 cat、&&。

## 隔离与方法
原文/提案/意见/推断隔离。
提案只述主张，约束证条件。
同簇不重计，保最高版。
先辨机制差，再定最小试。
草稿 "$S/resources/feasibility_and_report_template.md"。
判界 "$S/resources/prior_work_and_novelty_guide.md"。

## 铁律（<=10条命令/零错/零截断）
仅读 --guide --stage 填骨架（禁打全骨架/schema）。
单条输出 <3800 字（--evidence 与 --guide 分调）。
--max-chars >= 3200；缺依赖 --stdlib-only。
*_source_id 填 Sxx（勿 R01）；subquestion 填 Q01。
risk_id 填 R01（勿 FR01）。
r2 仅 include|exclude|not_applicable。
边界：exclude + boundary_comparison: true。
引句摘非参考区，跨行补 end_anchor。
... / … 各段 >=8 字母或 >=4 汉字。
散文数字须在引句内或与计数一致。
写 $W/*.json 先 assert 非空再跑。

## Step 1 盘点与证据（2-3条）
```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" inventory --work "$W" --input "$I" --output "$O" --bootstrap
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --task
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --records
```
单条调 `inspect --work "$W" --evidence`（has_more 续页），再 `--guide --stage protocol`。

## Step 2 协议与隔离（1条）
写 $W/topic_protocol.json：
无提案：proposal_anchor 填 derived_from_task_prompt 且 proposal_source_id 填 derived_from_task_prompt。
有提案填 Sxx；testable_questions 含基线、单位、判据。
prospective_protocol >=2 库，executed: false、hits: null。
括号平衡，勿 NOT 排负，写 recall_risk_note。
eligibility_criteria 锁版本与互异 priority。
local_search_subquestions 用 Q01 与负向词。
```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" plan --work "$W" --plan "$W/topic_protocol.json"
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --guide --stage matrix
```

## Step 3 筛选与矩阵（1条）
写 $W/prior_work_matrix.json（保 criteria_*）：
review_mode 默认 dual_perspective_agent。
screening 覆全记录；r1=exclude <=> r2=not_applicable。
边界：r2=exclude + boundary_comparison: true。
分歧或异终判填 arbitration。
纳入/边界填六维，reported 附引句；缺失填 not_reported_in_source+impact。
必写 is_directly_comparable 与原因。
contradictory_evidence 覆反例/负命中/required_contradictory_records。
夹具填 fixture_ids、target_question_or_assumption=opinion.novelty_id、arbitration。
```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" execute --work "$W" --matrix "$W/prior_work_matrix.json"
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --guide --stage novelty
```

## Step 4 划界与可行性（1条）
写 $W/novelty_feasibility.json 后 reconcile：
claimed != audited 写 reclassification_rationale。
换名/迁移/覆盖禁升格；coverage_boundary 含 本地/local。
closest_prior_works 写相似/差异锚。
四维拆命题与 critical/important/supporting。
裁决：阻碍->缺失->假设->证实。
failure_risks(R01) 覆待验 Pxx。
claims>=6 覆六维与全比较文献，含跨文献综合句。
conflicts 绑 counter_record_id；gaps 对 local_results。
禁 TODO/TBD/placeholder/待填/占位符。
```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" reconcile --work "$W" --payload "$W/novelty_feasibility.json"
```

## Step 5 定制草稿与签发（1条）
同命令 python3 读 $W/verified_claims_snippet.md 写定制 $W/draft.md（禁依脚手架）：
开头定结论、首验、量化停止线；正文 [C01] Sxx:p1:lN 锚对比划界。
跑 run-auto --resume-from compile。
确认 complete 且 gates_passed=8 后仅输出简报（<=1100 字）。
退出2禁覆写 result.json，读诊断。
```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" run-auto --work "$W" --resume-from compile
```

## 枚举速查
framework:
PICO / PCC / HYPOTHESIS_FALSIFICATION / CUSTOM
novelty:
theoretical_or_methodological_breakthrough
incremental_method_refinement
data_or_benchmark_contribution
application_domain_transfer
empirical_finding_or_revision
terminology_repackaging_only
already_covered_by_prior_work
feasibility:
infeasible_or_blocked
indeterminate
conditionally_feasible_pending_assumptions
feasible_with_verified_preconditions
dims:
data_availability
compute_and_equipment
key_method_assumptions
timeline_ethics_engineering
states:
grounded_in_evidence
explicit_assumption
blocked_or_contradicted
polarity:
supporting / contradictory / mixed / neutral_contextual
kind:
fact / inference / unknown(low)

## 八类异常与边界
扫描/缺字：标失败避缺字。
空检索：扩同义词保待检。
标签冲突：保版头升版重筛。
单向证据：反查明上限。
申报过度：核变量禁升格。
前提缺失：列未知与停止线。
不可读/异构：保 partial 禁改权。
退出2：查 *_errors.json/gate_report.json。
边界：仅本地核验；不外检/实验/OCR。
