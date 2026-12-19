# 科研选题与创新性评估

Python 3.9+。无外链或安装步骤。标准库可跑全流程。
默认若本机已有 PDF 解析器，会依次尝试 PyMuPDF、pdftotext、pypdf、pdfminer、pdfplumber，再尝试标准库。传 --stdlib-only 仅用标准库。

## 从合成演练开始

```sh
python3 -B examples/run_minimal_demo.py
python3 -B examples/run_minimal_demo.py --stdlib-only
python3 -B scripts/self_check.py
```

演练脚本读取 examples/minimal_case，逐步重放 minimal_case_replay.json，打印摘要和指纹并清理临时目录。sample_outputs 只展示部分字段。
加 --keep-out DIR 可把 work 与 output 两套文件持久留存（产物统一 0o644），便于逐份查看。

```sh
python3 -B examples/run_minimal_demo.py --stdlib-only --keep-out /tmp/s9_demo
```

## 3 步替换自己的选题材料

1. 建一个输入目录：放入 task.md（原始任务）、case.json（case_id 与 output_contract）和原文/提案/约束材料。
2. 设定四个环境变量并自举：S 指向本包安装目录，I 指向输入目录，W/O 指向可写工作区与交付区。
3. 按 SKILL.md 五步执行：先 --bootstrap 保底，再盘点生成三套空骨架，复制骨架填实后逐级审计签发。

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2
I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
```

## 单入口与五步 CLI

每段命令独立自举上面的 S/I/W/O，无状态可分段执行。
按 SKILL.md 在相应步骤前准备三个工作 JSON 和 draft.md。用 schemas 中的 required 和 properties 检查字段。
步骤 1 盘点，步骤 2 冻结协议，步骤 3 核验比较，步骤 4 审创新和前提，步骤 5 编译并签发。
盘点支持 --bootstrap（先行保底）、--inspect-input（分页读任务与案例）、--emit-skeleton（三套空骨架）。
全部查询与审核 stdout 支持 --summary --max-chars 3200 --offset --limit；inspect_corpus 另有 --char-offset 字符级单调续读。
编译支持 --scaffold-draft（缺草稿时生成诚实初稿，不覆写已有非空草稿）。

```sh
# 单入口 Card A 状态机（推荐）：
python3 -B "$S/scripts/skill_runner.py" inventory --work "$W" --input "$I" --output "$O" --bootstrap
python3 -B "$S/scripts/skill_runner.py" run-auto --work "$W" --resume-from plan

# 或兼容分步调用：
python3 -B "$S/scripts/topic_digest.py" --bootstrap --input "$I" --case "$I/case.json" --task "$I/task.md" --work "$W" --output "$O" --max-chars 3200
python3 -B "$S/scripts/topic_digest.py" --input "$I" --case "$I/case.json" --task "$I/task.md" --work "$W" --output "$O" --emit-skeleton --max-chars 3200
python3 -B "$S/scripts/topic_protocol.py" --work "$W" --protocol "$W/topic_protocol.json" --summary --max-chars 3200
python3 -B "$S/scripts/prior_work_auditor.py" --work "$W" --matrix "$W/prior_work_matrix.json" --summary --max-chars 3200
python3 -B "$S/scripts/novelty_and_feasibility_auditor.py" --work "$W" --payload "$W/novelty_feasibility.json" --summary --max-chars 3200
python3 -B "$S/scripts/contract_compiler.py" --case "$I/case.json" --work "$W" --output "$O" --draft-report "$W/draft.md" --scaffold-draft --append-missing-claims --max-chars 3200
python3 -B "$S/scripts/consistency_auditor.py" --case "$I/case.json" --work "$W" --output "$O" --summary --max-chars 3200
head -c 2400 "$O/final_reply_brief.md"
```

## 交付与维护

|文件|用途|
|---|---|
|result.json|案例契约优先，封闭对象只放允许字段|
|report.md|六章评估、句链、比较表和 Mermaid 图|
|prior_work_matrix.csv|筛选、引句、近邻与判断反查|
|novelty_feasibility_matrix.csv|问题、配对、条件与风险|
|tool_trace.json|本地命令、输入输出摘要和状态|
|final_reply_brief.md|发布状态、判断、待核条件与边界|

投影支持 --projection '{"custom":"$.summary"}' 或 JSON 文件，数组下标用点分数字。
不支持的 Schema 注解会提示人工核对。遇到退出码 2，读 W 的拒绝文件或 gate_report.json。
任何不可恢复退出 2 都不覆盖已有更完整的 result.json；诊断见 W/partial_diagnostics.json。
不要把工作区复用于无关案例。修订条款必须升版并留变更原因。
config/*.yaml 实际是 JSON 子集（可直接 json.loads），修改规则后请在两个模式复跑自检。
发布前可运行 scripts/self_check.py --strict-github 匿名校验仓库页与 raw SKILL.md 双 HTTP 200。
仅处理可信的本地材料。标准库 PDF 支持有限，复杂字体、扫描图、加密文件可能不可读。
不联网，不执行实证实验。工具日志核对执行记录，不能替代科学审稿。
维护规则时同步更新 config、schemas、示例与 SKILL.md，并在两个模式复跑自检。
