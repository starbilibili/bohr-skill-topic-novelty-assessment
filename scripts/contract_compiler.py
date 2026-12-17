"""Generate all views from the same frozen audit data."""

from common import *
from novelty_and_feasibility_auditor import claim_line, claim_text

ARTIFACTS = [
    "result.json",
    "report.md",
    "prior_work_matrix.csv",
    "novelty_feasibility_matrix.csv",
    "tool_trace.json",
    "final_reply_brief.md",
]
FILES = ["topic_digest", "protocol", "prior_work_audit", "assessment_audit"]


def stages(w):
    return [load(w / (k + ".json")) for k in FILES]


def csvs(d, p, m, n):
    prior = {r["record_id"]: r for r in m["prior_work_comparisons"]}
    records = {r["record_id"]: r for r in d["records"]}

    def links(anchors):
        return [r["claim_id"] for r in n["claims"] if any(l["anchor"] in anchors for l in r["citations"])]

    first = []
    for s in m["screening"]:
        rid = s["record_id"]
        rec = records[rid]
        row = prior.get(rid) or {}
        nov = [
            r["novelty_id"]
            for r in n["novelty_claims"]
            if any(l["prior_record_id"] == rid for l in r["closest_prior_works"])
        ]
        anchors = {
            l["anchor"]
            for r in n["claims"]
            for l in r["citations"]
            if rec["first_anchor"].split(":")[0] == l["source_id"]
            and (
                tuple(map(int, re.findall(r"\d+", rec["first_anchor"])))
                <= tuple(map(int, re.findall(r"\d+", l["anchor"])))
                <= tuple(map(int, re.findall(r"\d+", rec["last_anchor"])))
            )
        }
        first.append(
            dict(
                s,
                source_id=rec["source_id"],
                path=rec["path"],
                study_cluster_id=rec["study_cluster_id"],
                availability=rec["availability"],
                **{k: row.get(k) for k in DIMS + ["evidence_polarity", "polarity_rationale"]},
                counter=[l for l in m["contradictory_evidence"] if l["record_id"] == rid],
                is_closest=bool(nov),
                linked_novelty=nov,
                linked_claims=links(anchors),
            )
        )
    keys = (
        "record_id source_id path study_cluster_id availability r1 r2 clause_ids reason perspective_a perspective_b arbitration".split()
        + DIMS
        + " evidence_polarity polarity_rationale counter is_closest linked_novelty linked_claims".split()
    )
    second = []
    cols = "entry_kind item_id dimension_or_type target_or_prior_id verdict_or_status evidence_classification similarity_or_verified_condition delta_or_assumption limitation_or_failure_risk anchor quote linked_claims".split()

    def add(values, refs):
        anchors = [l[0] for l in refs]
        second.append(
            dict(zip(cols, values + [compact_anchors(anchors), [l[1] for l in refs], links(anchors)]))
        )

    for r in p["testable_questions"]:
        add(
            [
                "subquestion",
                r["question_id"],
                r["framework"],
                r["research_subject"],
                r["expected_direction"],
                "proposed",
                r["comparator_baseline"],
                [r["key_variables_or_intervention"], r["observable_metrics"]],
                r["falsification_criteria"],
            ],
            [(r["proposal_anchor"], r.get("proposal_quote"))],
        )
    for r in n["novelty_claims"]:
        for l in r["closest_prior_works"] or [{}]:
            refs = [
                (
                    l.get("proposal_anchor") or r["proposal_anchor"],
                    l.get("proposal_quote") or r["proposal_quote"],
                )
            ]
            if l:
                refs.append((l["prior_similarity_anchor"], l["prior_similarity_quote"]))
            add(
                [
                    "novelty_pair",
                    r["novelty_id"],
                    r["audited_novelty_type"],
                    l.get("prior_record_id"),
                    r["novelty_verdict"],
                    l.get("pair_coverage_verdict"),
                    l.get("overlap_or_similarity"),
                    l.get("claimed_delta"),
                    l.get("unresolved_limitations") or r.get("no_prior_reason"),
                ],
                refs,
            )
    for r in n["feasibility_preconditions"]:
        pid = r["precondition_id"]
        add(
            [
                "precondition",
                pid,
                r["dimension"],
                pid,
                r["status"],
                r["criticality"],
                r["statement"],
                [r.get("assumption_rationale"), r.get("verification_plan")],
                [l for l in n["failure_risks"] if pid in l["precondition_ids"]],
            ],
            [(l["anchor"], l["quote"]) for l in docs(r, "evidence")],
        )
    return csv_text(first, keys), csv_text(second, cols)


def valid_draft(text, verified):
    return set(ANCHOR.findall(text)) <= set(verified) and not overclaim(text)


def scaffold_draft(d, p, m, n):
    rows = [
        "# 评估草稿（脚手架）",
        "建议：在全部关键前提证实前仅开展小规模验证，不外推结论。",
        "停止条件：关键前提被反证、数据许可未获批或预算与排期越界时立即停止并复评。",
        "本稿由脚本基于已核验数据生成，最终结论以六章报告与门禁签发为准。",
        "",
        "## 已核验判断依据",
    ]
    rows += [claim_line(r) for r in n["claims"]]
    return "\n".join(rows) + "\n"


def linked(line, r):
    return (
        "[" + r["claim_id"] + "]" in line
        and claim_text(r) in line
        and all(l["anchor"] in line for l in r["citations"][:12])
        and len(ANCHOR.findall(line)) <= 12
    )


def report(d, p, m, n, draft, append):
    def fmt(x):
        if isinstance(x, list):
            return "、".join(map(fmt, x))
        if isinstance(x, dict):
            return " · ".join(k + "=" + fmt(v) for k, v in x.items())
        return str(x).replace("|", "&#124;").replace("\n", "<br>")

    out = [compact(draft), "## 1 研究问题与可检验判据", p["original_topic"]]

    def table(title, rows, keys=None):
        out.extend(["", "### " + title, ""])
        if not rows:
            out.append("无登记项")
            return
        keys = keys or unique([k for r in rows for k in r])
        out.extend(["|" + "|".join(keys) + "|", "|" + "---|" * len(keys)])
        out.extend(compact("|" + "|".join(fmt(r.get(k, "")) for k in keys) + "|") for r in rows)

    table("可检验研究问题", p["testable_questions"])
    out += [
        "",
        "## 2 前瞻检索隔离与本地筛选",
        p["scope_note"],
        "仅在本地执行子串检索。外部数据库策略均未执行。",
    ]
    table(
        "前瞻检索隔离表",
        p["prospective_protocol"],
        "strategy_id database fields time_window languages executed hits query_string recall_risk_note".split(),
    )
    table(
        "本地命中",
        [
            dict(
                Q=r["subquestion"],
                词=r["query"],
                命中行=len(r["anchors"]),
                定位=compact_anchors(r["anchors"]),
            )
            for r in p["local_results"]
        ],
    )
    out += [
        "",
        fmt(p["eligibility_criteria"]),
        p["criteria_sha256"],
        fmt(m["funnel"]) + " · " + m["review_mode"] + " · κ=" + str(m["kappa"]),
    ]
    table("纳排决策", m["screening"])
    table(
        "来源与研究簇",
        d["records"],
        "record_id source_id path source_role availability study_cluster_id duplicate_of conflicts".split(),
    )
    out += ["", "## 3 已有工作与相反证据"]
    table(
        "逐格对比",
        [dict(记录=r["record_id"], 维度=k, **r[k]) for r in m["prior_work_comparisons"] for k in DIMS],
    )
    table("正反证据", m["prior_work_comparisons"], ["record_id", "evidence_polarity", "polarity_rationale"])
    table("反例与取舍", m["contradictory_evidence"])
    out += [m.get("no_contradictory_evidence_reason") or "", "## 4 创新点增量边界"]
    table(
        "申报与裁决",
        [{k: v for k, v in r.items() if k != "closest_prior_works"} for r in n["novelty_claims"]],
    )
    table(
        "近邻逐对边界",
        [
            dict(novelty_id=r["novelty_id"], **l)
            for r in n["novelty_claims"]
            for l in r["closest_prior_works"]
        ],
    )
    out += ["", "## 5 四维可行性与停止条件", fmt(n["feasibility_assessment"])]
    table("原子前提", n["feasibility_preconditions"])
    table("失败风险", n["failure_risks"])
    out += ["", "## 6 综合判断、冲突与空白"]
    if append:
        for r in n["claims"]:
            if not any(linked(line, r) for line in draft.splitlines()):
                out += ["", claim_line(r)]
    table("判断依据", n["claims"], ["claim_id", "dimension", "kind", "strength", "citations"])
    table("冲突", n["conflicts"])
    table("研究空白", n["gaps"])
    out += [
        n.get("no_conflict_reason") or "",
        n.get("no_gap_reason") or "",
        *n["uncertainty"],
        *d["blocking_issues"],
        *d["advisory_issues"],
        "",
        "### 检索依赖 DAG 与评估决策",
        "",
        chr(96) * 3 + "mermaid",
        "flowchart TD",
    ]
    for q in p["local_search_subquestions"]:
        for dep in q["depends_on"] or ["Local"]:
            out.append("  " + dep + " --> " + q["subquestion"])
        out.append("  " + q["subquestion"] + " --> Evidence")
    out += [
        "  Evidence --> Pairs --> Novelty",
        "  Evidence --> Preconditions --> " + n["feasibility_assessment"]["feasibility_verdict"],
        chr(96) * 3,
        "",
    ]
    return "\n".join(out)


def compile_data(case, data, draft, append, projection):
    d, p, m, n = data
    notes = list(d["advisory_issues"])
    schema = discover_output_contract(case, notes)
    errors = unique([e for x in data for e in x["blocking_issues"]])
    verified = unique(sum([x["verified_anchors"] for x in data[1:]], []))
    if not valid_draft(draft, verified):
        errors.append("invalid draft anchors or scope")
    text = report(*data, draft, append)
    if set(re.findall(r"\[(C\d+)\]", draft)) - {r["claim_id"] for r in n["claims"]}:
        errors.append("unknown draft claim")
    # Keep every scientific field with the stage that owns its validation.
    base = {k: d[k] for k in ("case_id", "sources", "records", "case_sha256", "task_sha256")}
    for payload, name, computed in [
        (p, "topic_protocol", ("local_results", "scope_note", "criteria_version", "criteria_sha256")),
        (m, "prior_work_matrix", ("funnel", "kappa")),
        (n, "novelty_feasibility", ()),
    ]:
        allowed = set(load(ROOT / "schemas" / (name + ".schema.json"))["properties"]).union(computed)
        for k in sorted(allowed & payload.keys()):
            if k in base and k != "uncertainty" and base[k] != payload[k]:
                errors.append("conflicting field " + k)
                continue
            base[k] = payload[k]
    summary = dict(
        topic=p["original_topic"],
        novelty=[r["novelty_verdict"] for r in n["novelty_claims"]],
        feasibility=n["feasibility_assessment"]["feasibility_verdict"],
    )
    unc = (
        [
            "缺失 " + str([x for x in errors if "missing" in x]),
            "未知 外库未检索，无法确认全球覆盖",
            "失败 " + str([x for x in errors if "missing" not in x]),
        ]
        + n["uncertainty"]
        + strings(m, "uncertainty")
    )
    base.update(
        summary=summary,
        uncertainty=unique(unc + notes),
        change_records=[
            "盘点与检索",
            "冻结 " + p["criteria_version"],
            "逐格核验和创新重分类",
            "可行性规则重算",
        ],
    )
    result = project_to_contract(schema, base, {}, projection, notes)
    for k in result.keys() & base.keys() - {"summary", "change_records", "uncertainty"}:
        if result[k] != base[k]:
            errors.append("core projection " + k)
    errors += validate_against_contract(result, schema, notes)
    if isinstance(result.get("uncertainty"), list):
        result["uncertainty"] = unique(strings(result, "uncertainty") + unc + notes)
    parts = make_brief(d, p, m, n, unc, notes)
    brief = render_brief(
        parts["head"], parts["details"], ["不确定性/阻断: " + parts["note"], "产物: " + parts["artifacts"]]
    )
    return dict(
        result=result,
        report=text,
        brief=brief,
        brief_parts=parts,
        blocking_issues=unique(errors),
        advisory_issues=unique(notes),
        fingerprints=dict(zip(FILES, map(signature, data))),
        case_sha256=d["case_sha256"],
        task_sha256=d["task_sha256"],
        draft=draft,
        append=append,
        projection=projection,
        verified_anchors=verified,
    )


def make_brief(d, p, m, n, unc, notes):
    verdicts = ", ".join(r["novelty_verdict"] for r in n["novelty_claims"]) or "无"
    fa = n["feasibility_assessment"]
    head = [
        "# " + str(d["case_id"]),
        "状态: {STATUS} | 门禁: {GATE}",
        "创新: " + verdicts,
        "可行性: "
        + fa["feasibility_verdict"]
        + " | 待验: "
        + (", ".join(fa["pending_verification_gates"]) or "无")
        + " | 阻塞: "
        + (", ".join(fa["blocking_precondition_ids"]) or "无"),
    ]
    f = m["funnel"]
    details = [
        "选题: " + p["original_topic"],
        f"筛选: total={f['total']} r1排除={f['r1_excluded']} r2筛={f['r2_screened']} 纳入={f['included']} κ={m['kappa']}",
        "可检验问题: " + (", ".join(q["question_id"] for q in p["testable_questions"]) or "无"),
        "正反证据: "
        + (", ".join(r["record_id"] + "=" + r["evidence_polarity"] for r in m["prior_work_comparisons"]) or "无"),
        "未证实条件: "
        + (
            ", ".join(
                sorted(
                    {
                        string(r.get("precondition_id"))
                        for r in n["feasibility_preconditions"]
                        if r["status"] != "grounded_in_evidence"
                    }
                )
            )
            or "无"
        ),
    ]
    meaningful = [u for u in unc if u not in ("缺失 []", "失败 []")]
    note = meaningful[0] if meaningful else (notes[0] if notes else (unc[0] if unc else "无已登记不确定性"))
    return dict(head=head, details=details, note=note, artifacts=", ".join(ARTIFACTS))


def final_brief(c, status, gate):
    parts = c.get("brief_parts")
    if not obj(parts):
        return (string(c.get("brief")) or "状态 {STATUS}").replace("{STATUS}", str(status))[:BRIEF_LIMIT]
    head = [
        l.replace("{STATUS}", str(status)).replace("{GATE}", str(gate)) for l in arr(parts.get("head"))
    ]
    tail = ["不确定性/阻断: " + string(parts.get("note")), "产物: " + string(parts.get("artifacts"))]
    return render_brief(head, arr(parts.get("details")), tail)


def publish(o, c, schema, errors=None):
    out = copy.deepcopy(c["result"])
    if errors:
        out = downgrade(out, errors, schema)
    elif errors is None:
        set_status_alias(out, schema, True)
    status = out.get("status") or ("complete" if errors == [] else "partial")
    gate = "pending" if errors is None else ("complete" if not errors else "blocked")
    write(o / "result.json", out)
    brief_path = o / "final_reply_brief.md"
    existing = brief_path.read_text("utf8") if brief_path.exists() else ""
    if obj(c.get("brief_parts")) or not existing.strip():
        write(brief_path, final_brief(c, status, gate))
    return out


def main(a):
    w, o = a.work, a.output
    case = load(a.case)
    try:
        data = stages(w)
    except (OSError, ValueError) as exc:
        write_partial_diagnostics(
            w,
            dict(
                stage="contract_compiler",
                blocking_issues=["upstream stage missing or corrupt: " + str(exc)[:200]],
                next_action="先补齐 Step 2-4 审核产物再编译；已有 result.json 保持不变",
            ),
        )
        print(bounded_json(dict(status="blocked", blocking_issues=["upstream stages missing or corrupt"]), max_chars=a.max_chars))
        return 2
    draft = ""
    if a.draft_report and a.draft_report.is_file():
        draft = a.draft_report.read_text("utf8")
    if a.scaffold_draft and a.draft_report and not draft.strip():
        draft = scaffold_draft(*data)
        write(a.draft_report, draft)
    arg = string(a.projection)
    projection = json.loads(arg) if arg.startswith("{") else load(arg) if arg else {}
    c = compile_data(case, data, draft, a.append_missing_claims, projection)
    write(w / "candidate.json", c)
    write(o / "report.md", c["report"])
    for k, v in zip(ARTIFACTS[2:4], csvs(*data)):
        write(o / k, v)
    publish(o, c, discover_output_contract(case))
    TraceLogger(w).log("contract_compiler", c, signature(c["fingerprints"]))
    write(o / "tool_trace.json", readlines(w / "tool_trace.jsonl"))
    view = dict(
        status="blocked" if c["blocking_issues"] else "ok",
        blocking_count=len(c["blocking_issues"]),
        blocking_issues=c["blocking_issues"][a.offset : a.offset + a.limit],
        artifacts=ARTIFACTS,
    )
    if a.summary:
        view["brief_chars"] = len(final_brief(c, "partial", "pending"))
    print(bounded_json(view, max_chars=a.max_chars, trim_list_keys=("blocking_issues",), full_path_hint=str(w / "candidate.json")))
    return 2 if c["blocking_issues"] else 0


if __name__ == "__main__":
    p = cli(main, "case output")
    p.add_argument("--draft-report", type=Path)
    p.add_argument("--append-missing-claims", action="store_true")
    p.add_argument("--projection")
    p.add_argument("--scaffold-draft", action="store_true")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--max-chars", type=int, default=3500)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
