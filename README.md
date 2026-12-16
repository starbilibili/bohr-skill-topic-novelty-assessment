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
若要保留结果，在包根目录执行以下命令，选择新的空目录作为工作区。

```sh
S="$PWD"
I="$S/examples/minimal_case"
D=$(mktemp -d)
W="$D/work"
O="$D/output"
mkdir -p "$W" "$O"
python3 -B - "$W" <<'PY'
import json,sys
from pathlib import Path
w=Path(sys.argv[1])
for k,x in json.loads(Path("examples/minimal_case_replay.json").read_text()).items():
    if k=="draft_report":
        (w/"draft.md").write_text(x)
    else:
        (w/(k+".json")).write_text(json.dumps(x))
PY
```

## 五步 CLI

用于新案例时，改用实际 S、I、W、O，跳过上面的重放代码。
按 SKILL.md 在相应步骤前准备三个工作 JSON 和 draft.md。用 schemas 中的 required 和 properties 检查字段。
步骤 1 盘点，步骤 2 冻结协议，步骤 3 核验比较，步骤 4 审创新和前提，步骤 5 编译并签发。

```sh
python3 -B "$S/scripts/topic_digest.py" --input "$I" --case "$I/case.json" --work "$W" --output "$O"
python3 -B "$S/scripts/topic_protocol.py" --work "$W" --protocol "$W/topic_protocol.json"
python3 -B "$S/scripts/prior_work_auditor.py" --work "$W" --matrix "$W/prior_work_matrix.json"
python3 -B "$S/scripts/novelty_and_feasibility_auditor.py" --work "$W" --payload "$W/novelty_feasibility.json"
python3 -B "$S/scripts/contract_compiler.py" --case "$I/case.json" --work "$W" --output "$O" --draft-report "$W/draft.md" --append-missing-claims
python3 -B "$S/scripts/consistency_auditor.py" --case "$I/case.json" --work "$W" --output "$O"
cat "$O/final_reply_brief.md"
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
不要把工作区复用于无关案例。修订条款必须升版并留变更原因。
仅处理可信的本地材料。标准库 PDF 支持有限，复杂字体、扫描图、加密文件可能不可读。
不联网，不执行实证实验。工具日志核对执行记录，不能替代科学审稿。
维护规则时同步更新 config、schemas、示例与 SKILL.md，并在两个模式复跑自检。
