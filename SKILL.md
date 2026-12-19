---
name: research-topic-novelty-assessment
description: "Evaluates topic novelty, falsifiable questions, isolated search protocols, verbatim prior-work matrices, anti-inflation boundaries, and 4D feasibility preconditions via Python 3.9+ stdlib over /input into /app/work and /app/output (科研选题可检验拆解、检索隔离、正反比较、创新划界与四维可行性评估). Use when tasks evaluate topic novelty, testable hypotheses, prior-work comparison, or study feasibility. Do not use for live database search, full-text translation, or standalone plotting."
---

# 科研选题与创新性评估

只读 `/input`，中间态写 `$W`，终稿写 `$O`。禁读 `$S/scripts`、`$S/examples` 或 `$W/chunks.json`；禁 `cd`、`set -e`、裸 `cat`。
**<=8 条命令、零报错、低 Token 准则**：
1. **单轨指南**：`--guide --stage protocol|matrix|novelty`（每段 <=3100 字符）与 1 页 `--skeleton-hints` 已含全部键与枚举，**禁读 `$S/schemas/`/`$S/resources/` 或打印完整 `*_skeleton.json`**。勿设 `--max-chars` < `3200`。
2. **`Sxx`/`Rxx` 与正则 ID**：`*_source_id` 填 `Sxx`（如 `S01` 勿填 `R01`）；`subquestion` 填 `Q01`（`^Q\d+$`）；**`failure_risks[].risk_id` 填 `R01`/`R02`（`^R\d+$`，勿填 `FR01`）**；`r2` 仅填 `include|exclude|not_applicable`（边界设 `exclude`+`boundary_comparison: true`）。
3. **精炼写盘与防数字报错**：**每个 JSON 值简明扼要（一句短话、短引句复用变量，避免冗长文本）**；散文（`reason`/`claims.text`/`uncertainty`）**禁写无来源阿拉伯数字**；`python3` 写 `$W/*.json` 后 `assert` 字符串非空再同命令调 `skill_runner.py`。缺依赖加 `--stdlib-only`。

## Step 1 盘点、证据行与协议指南（2-3 条命令）

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" inventory --work "$W" --input "$I" --output "$O" --bootstrap
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --task
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --records
```

`inventory --bootstrap` 已写合法 `partial` `result.json` 与三套 `*_skeleton.json`。随后读 `--evidence`（`has_more=true` 按 `next_cmd` 续页）及 `--guide --stage protocol`（`--search <关键词>` 须带检索词）：

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --evidence
```

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --guide --stage protocol
```

亦支持 `--case`/`--summary`/`--proposals`/`--fixtures`/`--source`/`--record`/`--cluster`/`--search <词>`/`--state` 与 `probe --work "$W" -- ...`。同簇不重复计权。

## Step 2 冻结可检验协议并预取矩阵指南（1 条命令）

**同命令内** `python3` 改写 `$W/topic_protocol_skeleton.json` 为 `$W/topic_protocol.json`，随即 `plan` + `--guide --stage matrix`：无提案时 `proposal_anchor` 填 `derived_from_task_prompt` 且 `proposal_source_id` 同填 `derived_from_task_prompt`（有提案可省或填 `S01` 勿填 `R01`）；`subquestion` 仅填 `Q01`（`^Q\d+$`），`queries` 用 `--evidence` 短原文子串（含负向词）；`prospective_protocol` >=2 库且 `executed: false`、`hits: null`、合法布尔式。

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" plan --work "$W" --plan "$W/topic_protocol.json"
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --guide --stage matrix
```

## Step 3 双轮筛选、逐格比较并预取创新指南（1 条命令）

**同命令内** `python3` 改写 `$W/prior_work_matrix_skeleton.json`（保留已锁 `criteria_version`/`criteria_sha256`）为 `$W/prior_work_matrix.json`，随即 `execute` + `--guide --stage novelty`：`screening` 覆全部合格记录（`r1="exclude"` <=> `r2="not_applicable"`；`perspective_a`/`b` 仅 `"include"`/`"exclude"`）；纳入与边界填简明六维（`limitations_and_non_comparability` 必填 `is_directly_comparable` 与 `non_comparability_reasons`）；`contradictory_evidence` 覆反例与 `required_contradictory_records`（该条目字典内必填 `fixture_ids`、`target_question_or_assumption=opinion.novelty_id` 与 `arbitration`）。

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" execute --work "$W" --matrix "$W/prior_work_matrix.json"
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --guide --stage novelty
```

## Step 4–5 创新划界、可行性与一键签发（1 条命令完成全部终审）

**同命令内** `python3` 改写 `$W/novelty_feasibility_skeleton.json`（`proposal_source_id` 填 `Sxx`，`coverage_boundary` 含 `本地`/`local`，`risk_id` 填 `R01` 勿 `FR01`，`conflicts.counter_record_id` 被 `left`/`right` 引用；写前 `assert` 非空、全引与无裸数字）为 `$W/novelty_feasibility.json`，立即执行 `run-auto --resume-from reconcile` 自动串联 **`reconcile -> compile -> audit`**（直接输出 `gates` 8/8 与 `brief_preview`，**禁分开调 `reconcile`/`compile`/`audit`**）：

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
python3 -B "$S/scripts/skill_runner.py" run-auto --work "$W" --payload "$W/novelty_feasibility.json" --resume-from reconcile
```

确认 `gate_status="complete"`、`result_status="complete"`、`gates_passed=8` 后直接 finish（终答仅含 `brief_preview` 与 `$O` 六文件）。
