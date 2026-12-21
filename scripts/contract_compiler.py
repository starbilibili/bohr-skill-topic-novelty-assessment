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
    fa = obj(n.get("feasibility_assessment"))
    verdict = string(fa.get("feasibility_verdict")) or "indeterminate"
    pending = [string(x) for x in arr(fa.get("pending_verification_gates")) if string(x)]
    blocking = [string(x) for x in arr(fa.get("blocking_precondition_ids")) if string(x)]
    nov_verdicts = [string(r.get("novelty_verdict")) for r in docs(n, "novelty_claims") if string(r.get("novelty_verdict"))]
    stop_rules = [string(r.get("mitigation_or_stop_rule")) for r in docs(n, "failure_risks") if string(r.get("mitigation_or_stop_rule"))]
    comps = docs(m, "prior_work_comparisons")
    sup_rids = [string(r.get("record_id")) for r in comps if r.get("evidence_polarity") == "supporting"]
    con_rids = [string(r.get("record_id")) for r in comps if r.get("evidence_polarity") in ("contradictory", "mixed")]
    rows = [
        "# 评估草稿：" + (string(p.get("original_topic")) or string(d.get("case_id"))),
        "建议（" + verdict + "）：在全部关键前提证实前仅开展最小可停止验证，不向本地语料外总体外推；创新裁决为 " + ("、".join(nov_verdicts) or "待定") + "。",
        "停止条件：" + ("；".join(stop_rules[:3]) if stop_rules else "关键前提被反证、数据许可未获批或预算排期越界时立即停止并复盘。"),
        "首验优先：优先核验待验前提（" + ("、".join(pending) or "无") + "）及关键阻碍（" + ("、".join(blocking) or "无") + "）。",
        "跨文献对比：正反证据分布为支持记录（" + ("、".join(sup_rids) or "无") + "）与相反/混合记录（" + ("、".join(con_rids) or "无") + "），所有结论均限于当前本地输入语料。",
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
    pol_map = {}
    for comp in m["prior_work_comparisons"]:
        pol = string(comp.get("evidence_polarity")) or "neutral_contextual"
        pol_map.setdefault(pol, []).append(string(comp.get("record_id")))
    non_comp_rids = [
        string(comp.get("record_id"))
        for comp in m["prior_work_comparisons"]
        if obj(comp.get(DIMS[-1])).get("is_directly_comparable") is False
    ]
    out += [
        "",
        "## 3 已有工作与相反证据",
        "证据极性分布："
        + "；".join(k + " (" + "、".join(v) + ")" for k, v in pol_map.items())
        + "。非直接可比记录："
        + ("、".join(non_comp_rids) if non_comp_rids else "无")
        + "。",
    ]
    table(
        "逐格对比",
        [dict(记录=r["record_id"], 维度=k, **r[k]) for r in m["prior_work_comparisons"] for k in DIMS],
    )
    table("正反证据", m["prior_work_comparisons"], ["record_id", "evidence_polarity", "polarity_rationale"])
    table("反例与取舍", m["contradictory_evidence"])
    reclassified = [
        string(r.get("novelty_id")) + " (" + string(r.get("claimed_novelty_type")) + " -> " + string(r.get("audited_novelty_type")) + ")"
        for r in n["novelty_claims"]
        if r.get("claimed_novelty_type") != r.get("audited_novelty_type")
    ]
    out += [
        m.get("no_contradictory_evidence_reason") or "",
        "## 4 创新点增量边界",
        "反膨胀重分类：" + ("；".join(reclassified) if reclassified else "申报类型与核验一致，结论限于本地输入语料。"),
    ]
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
    fa_obj = obj(n.get("feasibility_assessment"))
    out += [
        "",
        "## 5 四维可行性与停止条件",
        "裁决状态：" + string(fa_obj.get("feasibility_verdict"))
        + "；待验前提：" + ("、".join(strings(fa_obj, "pending_verification_gates")) or "无")
        + "；关键阻碍：" + ("、".join(strings(fa_obj, "blocking_precondition_ids")) or "无") + "。",
        fmt(n["feasibility_assessment"]),
    ]
    table("原子前提", n["feasibility_preconditions"])
    table("失败风险", n["failure_risks"])
    dim_claims = {}
    for cl in n["claims"]:
        dim_claims.setdefault(string(cl.get("dimension")), []).append(string(cl.get("claim_id")))
    out += [
        "",
        "## 6 综合判断、冲突与空白",
        "六维依据覆盖：" + "；".join(k + " (" + "、".join(v) + ")" for k, v in dim_claims.items())
        + "；已登记冲突：" + ("、".join(string(cf.get("conflict_id")) for cf in n["conflicts"]) or "无")
        + "；研究空白：" + ("、".join(string(gp.get("gap_id")) for gp in n["gaps"]) or "无") + "。",
    ]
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



RESULT_HARD_BYTES = 72000
RESULT_TARGET_BYTES = 64000
FULL_RESULT_REL = "_index/result_full.json"
_KEEP_META_KEYS = (
    "title",
    "year",
    "doi",
    "arxiv",
    "eprint",
    "type",
    "venue",
    "journal",
    "author",
    "authors",
)
_KEEP_SOURCE_KEYS = ("source_id", "path", "source_role", "sha256", "status", "issues")


def json_bytes(value):
    return len(dump(value).encode("utf8"))


def clip_text(text, limit):
    if not isinstance(text, str) or limit <= 0 or len(text) <= limit:
        return text
    head = text[: max(1, limit - 1)].rstrip() or text[: max(1, limit - 1)]
    out = head + "…"
    if (not overclaim(text) and overclaim(out)) or (not has_placeholder(text) and has_placeholder(out)):
        return text
    return out


def clip_quote_verbatim(text, limit):
    if not isinstance(text, str) or limit <= 0 or len(text) <= limit:
        return text
    prefix = text[:limit]
    for sep in ("。", ".", "；", ";", "，", ",", " "):
        idx = prefix.rfind(sep)
        if idx >= max(12, limit // 2):
            cand = prefix[:idx].rstrip()
            if len(cand) >= 8:
                return cand
    return prefix.rstrip() or text[:limit]


def _schema_required(schema):
    try:
        flat = obj(flatten_schema(schema, schema))
        return set(arr(flat.get("required")))
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        return set(arr(obj(schema).get("required")))


def compact_result(result, schema, target_bytes=RESULT_TARGET_BYTES, hard_bytes=RESULT_HARD_BYTES):
    if not isinstance(result, dict) or json_bytes(result) <= hard_bytes:
        return result, None

    orig_bytes = json_bytes(result)
    full_snapshot = copy.deepcopy(result)
    work = copy.deepcopy(result)
    pre_errors = set(validate_against_contract(result, schema, []))
    req_keys = _schema_required(schema)
    is_closed = closed(schema)
    lock_keys = (
        "criteria_sha256",
        "criteria_version",
        "eligibility_criteria",
        "prospective_protocol",
        "local_corpus_only",
        "case_id",
    )
    locks = {k: copy.deepcopy(result[k]) for k in lock_keys if k in result}
    trimmed_fields = []
    orig_counts = {
        k: len(work[k])
        for k in (
            "sources",
            "records",
            "local_results",
            "screening",
            "prior_work_comparisons",
            "contradictory_evidence",
            "novelty_claims",
            "claims",
        )
        if isinstance(work.get(k), list)
    }

    closest_rids = {
        string(pw.get("prior_record_id"))
        for nc in arr(work.get("novelty_claims"))
        if isinstance(nc, dict)
        for pw in arr(nc.get("closest_prior_works"))
        if isinstance(pw, dict) and string(pw.get("prior_record_id"))
    }
    contra_rids = {
        string(ce.get("record_id"))
        for ce in arr(work.get("contradictory_evidence"))
        if isinstance(ce, dict) and string(ce.get("record_id"))
    }
    included_rids = {
        string(s.get("record_id"))
        for s in arr(work.get("screening"))
        if isinstance(s, dict) and (s.get("r2") == "include" or s.get("boundary_comparison"))
    }
    mixed_or_contra_rids = {
        string(p.get("record_id"))
        for p in arr(work.get("prior_work_comparisons"))
        if isinstance(p, dict) and p.get("evidence_polarity") in ("contradictory", "mixed")
    }
    conflict_claim_ids = {
        cid
        for cf in arr(work.get("conflicts"))
        if isinstance(cf, dict)
        for cid in (string(cf.get("left")), string(cf.get("right")))
        if cid
    }
    conflict_rids = {
        string(cf.get("counter_record_id"))
        for cf in arr(work.get("conflicts"))
        if isinstance(cf, dict) and string(cf.get("counter_record_id"))
    }
    gap_queries = {
        (string(gp.get("subquestion")), string(gp.get("query")).casefold())
        for gp in arr(work.get("gaps"))
        if isinstance(gp, dict) and string(gp.get("query"))
    }
    proposal_rids = {
        string(r.get("record_id"))
        for r in arr(work.get("records"))
        if isinstance(r, dict) and r.get("source_role") in ("research_proposal", "constraint_or_resource_doc")
    }
    core_priority_rids = closest_rids | contra_rids | mixed_or_contra_rids | proposal_rids | conflict_rids
    priority_rids = core_priority_rids | included_rids
    core_priority_sids = {
        string(r.get("source_id"))
        for r in arr(work.get("records"))
        if isinstance(r, dict) and string(r.get("record_id")) in core_priority_rids and string(r.get("source_id"))
    }
    priority_sids = {
        string(r.get("source_id"))
        for r in arr(work.get("records"))
        if isinstance(r, dict) and string(r.get("record_id")) in priority_rids and string(r.get("source_id"))
    } | {
        string(c.get("source_id"))
        for cl in arr(work.get("claims"))
        if isinstance(cl, dict)
        for c in arr(cl.get("citations"))
        if isinstance(c, dict) and string(c.get("source_id"))
    }
    cluster_by_rid = {
        string(r.get("record_id")): string(r.get("study_cluster_id"))
        for r in arr(work.get("records"))
        if isinstance(r, dict) and string(r.get("record_id"))
    }

    norm_pre = {re.sub(r"\[\d+\]", "[*]", e) for e in pre_errors}

    def valid_candidate(cand):
        if not isinstance(cand, dict):
            return False
        for k, v in locks.items():
            if k not in cand or cand[k] != v:
                return False
        for k in req_keys:
            if k in result and k not in cand:
                return False
        if "uncertainty" in result and result["uncertainty"]:
            if not cand.get("uncertainty"):
                return False
        cand_errs = {re.sub(r"\[\d+\]", "[*]", e) for e in validate_against_contract(cand, schema, [])}
        return cand_errs <= norm_pre

    def try_update(mutator, label):
        nonlocal work
        cand = copy.deepcopy(work)
        mutator(cand)
        if cand != work and valid_candidate(cand):
            work = cand
            if label not in trimmed_fields:
                trimmed_fields.append(label)
            return True
        return False

    eff_target = max(1024, target_bytes - 320)

    def apply_step(label, mutator):
        if json_bytes(work) <= eff_target:
            return False
        return try_update(mutator, label)

    notice = "完整未裁剪结果已保存至 " + FULL_RESULT_REL
    if isinstance(work.get("uncertainty"), list) and notice not in work["uncertainty"]:
        try_update(lambda d: d["uncertainty"].append(notice), "uncertainty_notice")
    if not is_closed:
        meta = dict(
            compacted=True,
            full_result_path=FULL_RESULT_REL,
            original_bytes=orig_bytes,
            target_bytes=target_bytes,
            hard_limit_bytes=hard_bytes,
            original_counts=orig_counts,
            trimmed_fields=[],
        )
        if not try_update(
            lambda d: d.update(full_result_path=FULL_RESULT_REL, _compaction=copy.deepcopy(meta)),
            "compaction_pointer",
        ):
            try_update(lambda d: d.update(full_result_path=FULL_RESULT_REL), "compaction_pointer")

    # Phase A: lossless-structure slimming (dedup + clip verbose excerpts) before Top-K reduction
    def stratified_pick(items, strata_fns, limit):
        """Pick up to `limit` items preserving proportional representatives across all salience strata."""
        if limit is None or len(items) <= limit:
            return list(items)
        if limit <= 0:
            return []
        buckets = [[] for _ in range(len(strata_fns) + 1)]
        for idx, item in enumerate(items):
            placed = False
            for bi, fn in enumerate(strata_fns):
                if fn(item):
                    buckets[bi].append((idx, item))
                    placed = True
                    break
            if not placed:
                buckets[-1].append((idx, item))
        chosen = []
        chosen_idx = set()
        # First pass: guarantee at least 1 representative from every non-empty stratum
        for b in buckets:
            if b and len(chosen) < limit:
                idx, item = b.pop(0)
                chosen.append((idx, item))
                chosen_idx.add(idx)
        # Second pass: fill high-priority strata first (core salience buckets 0..N-2), then round-robin tail
        for bi in range(len(buckets) - 1):
            for idx, item in buckets[bi]:
                if len(chosen) >= limit:
                    break
                if idx not in chosen_idx:
                    chosen.append((idx, item))
                    chosen_idx.add(idx)
        # Round-robin across any remaining items
        rem = [item_pair for b in buckets for item_pair in b if item_pair[0] not in chosen_idx]
        for idx, item in rem:
            if len(chosen) >= limit:
                break
            chosen.append((idx, item))
            chosen_idx.add(idx)
        chosen.sort(key=lambda pair: pair[0])
        return [item for _, item in chosen]

    def slim_local_results(d, anchor_cap=8, limit=None):
        rows = d.get("local_results")
        if not isinstance(rows, list):
            return
        seen = set()
        out = []
        for r in rows:
            if not isinstance(r, dict):
                out.append(r)
                continue
            key = (string(r.get("subquestion")), string(r.get("query")).casefold())
            if key in seen:
                continue
            seen.add(key)
            nr = dict(r)
            if isinstance(nr.get("anchors"), list):
                nr["anchors"] = nr["anchors"][:max(1, anchor_cap)] if nr.get("reused") else nr["anchors"][:anchor_cap]
            out.append(nr)
        if limit is not None and len(out) > limit:
            out = stratified_pick(
                out,
                [
                    lambda r: isinstance(r, dict) and (string(r.get("subquestion")), string(r.get("query")).casefold()) in gap_queries,
                    lambda r: isinstance(r, dict) and bool(r.get("negative_probe")),
                    lambda r: isinstance(r, dict) and bool(r.get("anchors")),
                    lambda r: isinstance(r, dict) and not r.get("reused"),
                ],
                limit,
            )
        d["local_results"] = out

    def slim_record_metadata(m, title_cap=160):
        if not isinstance(m, dict):
            return m
        out = {}
        for k in _KEEP_META_KEYS:
            if k not in m or m[k] is None:
                continue
            v = m[k]
            if k == "title":
                v = clip_text(string(v), title_cap)
            elif k in ("author", "authors"):
                if isinstance(v, list):
                    v = [clip_text(string(x), 48) for x in v[:2] if string(x)]
                else:
                    v = clip_text(string(v), 100)
            elif isinstance(v, str):
                v = clip_text(v, 100)
            out[k] = v
        return out

    def slim_records(d, limit=None, title_cap=160, drop_meta=False):
        rows = d.get("records")
        if not isinstance(rows, list):
            return
        seen = set()
        out = []
        for r in rows:
            if not isinstance(r, dict):
                out.append(r)
                continue
            rid = string(r.get("record_id"))
            if rid and rid in seen:
                continue
            if rid:
                seen.add(rid)
            nr = dict(r)
            if drop_meta:
                nr.pop("metadata", None)
                nr.pop("sha256", None)
            elif "metadata" in nr:
                nr["metadata"] = slim_record_metadata(nr["metadata"], title_cap=title_cap)
            if isinstance(nr.get("conflicts"), list):
                nr["conflicts"] = [clip_text(string(x), 80) for x in nr["conflicts"][:3]]
            out.append(nr)
        if limit is not None and len(out) > limit:
            out = stratified_pick(
                out,
                [
                    lambda r: isinstance(r, dict) and string(r.get("record_id")) in proposal_rids,
                    lambda r: isinstance(r, dict) and string(r.get("record_id")) in (closest_rids | contra_rids),
                    lambda r: isinstance(r, dict) and string(r.get("record_id")) in included_rids,
                    lambda r: isinstance(r, dict) and bool(r.get("duplicate_of")),
                ],
                limit,
            )
        d["records"] = out

    src_item_req = set(arr(obj(obj(field(schema, "sources")).get("items")).get("required")))

    def slim_sources(d, limit=None):
        rows = d.get("sources")
        if not isinstance(rows, list):
            return
        seen = set()
        out = []
        keep_keys = unique(list(_KEEP_SOURCE_KEYS) + sorted(src_item_req))
        for s in rows:
            if not isinstance(s, dict):
                out.append(s)
                continue
            sid = string(s.get("source_id"))
            if sid and sid in seen:
                continue
            if sid:
                seen.add(sid)
            ns = {k: s[k] for k in keep_keys if k in s}
            if isinstance(ns.get("issues"), list):
                ns["issues"] = [clip_text(string(x), 80) for x in ns["issues"][:3]]
            out.append(ns)
        if limit is not None and len(out) > limit:
            out = stratified_pick(
                out,
                [
                    lambda s: isinstance(s, dict) and s.get("source_role") in ("research_proposal", "constraint_or_resource_doc"),
                    lambda s: isinstance(s, dict) and string(s.get("source_id")) in core_priority_sids,
                    lambda s: isinstance(s, dict) and string(s.get("source_id")) in priority_sids,
                ],
                limit,
            )
        d["sources"] = out

    def slim_screening(d, reason_cap=100, limit=None):
        rows = d.get("screening")
        if not isinstance(rows, list):
            return
        out = []
        for s in rows:
            if not isinstance(s, dict):
                out.append(s)
                continue
            ns = dict(s)
            for k in ("reason", "arbitration"):
                if isinstance(ns.get(k), str):
                    ns[k] = clip_text(ns[k], reason_cap)
            out.append(ns)
        if limit is not None and len(out) > limit:
            out = stratified_pick(
                out,
                [
                    lambda s: isinstance(s, dict) and string(s.get("record_id")) in core_priority_rids,
                    lambda s: isinstance(s, dict) and (bool(s.get("boundary_comparison")) or s.get("perspective_a") != s.get("perspective_b")),
                    lambda s: isinstance(s, dict) and s.get("r2") == "include",
                    lambda s: isinstance(s, dict) and (s.get("r1") == "exclude" or s.get("r2") == "exclude"),
                ],
                limit,
            )
        d["screening"] = out

    def slim_comparisons(d, val_cap=110, quote_cap=90, limit=None):
        rows = d.get("prior_work_comparisons")
        if not isinstance(rows, list):
            return
        seen = set()
        out = []
        for comp in rows:
            if not isinstance(comp, dict):
                out.append(comp)
                continue
            rid = string(comp.get("record_id"))
            if rid and rid in seen:
                continue
            if rid:
                seen.add(rid)
            nc = dict(comp)
            if isinstance(nc.get("polarity_rationale"), dict):
                pr = dict(nc["polarity_rationale"])
                for k, cap in (("reason", val_cap), ("quote", quote_cap)):
                    if isinstance(pr.get(k), str):
                        pr[k] = clip_quote_verbatim(pr[k], cap) if k == "quote" else clip_text(pr[k], cap)
                nc["polarity_rationale"] = pr
            for dim in DIMS:
                if isinstance(nc.get(dim), dict):
                    cell = dict(nc[dim])
                    for k, cap in (("value", val_cap), ("quote", quote_cap), ("not_reported_impact", val_cap)):
                        if isinstance(cell.get(k), str):
                            cell[k] = clip_quote_verbatim(cell[k], cap) if k == "quote" else clip_text(cell[k], cap)
                    if isinstance(cell.get("non_comparability_reasons"), list):
                        cell["non_comparability_reasons"] = [
                            clip_text(string(x), val_cap) for x in cell["non_comparability_reasons"][:2]
                        ]
                    nc[dim] = cell
            out.append(nc)
        if limit is not None and len(out) > limit:
            seen_clusters = set()
            ranked = []
            for idx, comp in enumerate(out):
                rid = string(comp.get("record_id")) if isinstance(comp, dict) else ""
                cid = cluster_by_rid.get(rid, rid)
                new_cluster = bool(cid) and cid not in seen_clusters
                if cid:
                    seen_clusters.add(cid)
                pol = string(comp.get("evidence_polarity")) if isinstance(comp, dict) else ""
                tier = (
                    0 if rid in closest_rids else 1,
                    0 if (rid in contra_rids or pol in ("contradictory", "mixed")) else 1,
                    0 if new_cluster else 1,
                    idx,
                )
                ranked.append((tier, comp))
            ranked.sort(key=lambda x: x[0])
            out = [comp for _, comp in ranked[:limit]]
        d["prior_work_comparisons"] = out

    def slim_claims(d, text_cap=160, quote_cap=80, cit_cap=6, limit=None):
        rows = d.get("claims")
        if not isinstance(rows, list):
            return
        out = []
        for cl in rows:
            if not isinstance(cl, dict):
                out.append(cl)
                continue
            nc = dict(cl)
            if isinstance(nc.get("text"), str):
                nc["text"] = clip_text(nc["text"], text_cap)
            if isinstance(nc.get("citations"), list):
                cits = []
                seen_cit = set()
                for cit in nc["citations"]:
                    if not isinstance(cit, dict):
                        cits.append(cit)
                        continue
                    ckey = (string(cit.get("source_id")), string(cit.get("anchor")), string(cit.get("end_anchor")))
                    if ckey in seen_cit:
                        continue
                    seen_cit.add(ckey)
                    cc = dict(cit)
                    if isinstance(cc.get("quote"), str):
                        cc["quote"] = clip_quote_verbatim(cc["quote"], quote_cap)
                    cits.append(cc)
                if cit_cap is not None and len(cits) > cit_cap:
                    cits = sorted(
                        cits,
                        key=lambda x: 0 if isinstance(x, dict) and string(x.get("source_id")) in core_priority_sids else (1 if isinstance(x, dict) and string(x.get("source_id")) in priority_sids else 2),
                    )[:cit_cap]
                nc["citations"] = cits
            out.append(nc)
        if limit is not None and len(out) > limit:
            seen_dk = set()
            ranked = []
            for idx, cl in enumerate(out):
                cid_str = string(cl.get("claim_id")) if isinstance(cl, dict) else ""
                is_conf = cid_str in conflict_claim_ids
                dk = (string(cl.get("dimension")), string(cl.get("kind"))) if isinstance(cl, dict) else ("", "")
                fresh = dk not in seen_dk
                seen_dk.add(dk)
                ranked.append(((0 if is_conf else 1, 0 if fresh else 1, idx), cl))
            ranked.sort(key=lambda x: x[0])
            out = [cl for _, cl in ranked[:limit]]
        d["claims"] = out

    def slim_novelty(d, str_cap=100, pair_cap=None):
        rows = d.get("novelty_claims")
        if not isinstance(rows, list):
            return
        out = []
        for nc in rows:
            if not isinstance(nc, dict):
                out.append(nc)
                continue
            item = dict(nc)
            for k in ("statement", "reclassification_rationale", "proposal_quote", "no_prior_reason"):
                if isinstance(item.get(k), str):
                    item[k] = clip_text(item[k], str_cap)
            if isinstance(item.get("closest_prior_works"), list):
                pws = []
                for pw in item["closest_prior_works"][: pair_cap if pair_cap is not None else len(item["closest_prior_works"])]:
                    if not isinstance(pw, dict):
                        pws.append(pw)
                        continue
                    npw = dict(pw)
                    for k in (
                        "overlap_or_similarity",
                        "claimed_delta",
                        "unresolved_limitations",
                        "proposal_quote",
                        "prior_similarity_quote",
                        "prior_delta_quote",
                        "proposal_delta_quote",
                    ):
                        if isinstance(npw.get(k), str):
                            npw[k] = clip_text(npw[k], str_cap)
                    pws.append(npw)
                item["closest_prior_works"] = pws
            out.append(item)
        d["novelty_claims"] = out

    def slim_aux_list(d, key, str_cap=90, limit=None):
        rows = d.get(key)
        if not isinstance(rows, list):
            return
        out = []
        for row in rows[: limit if limit is not None else len(rows)]:
            if isinstance(row, dict):
                nr = dict(row)
                for k, v in nr.items():
                    if isinstance(v, str) and not k.endswith("_id") and k not in ("anchor", "end_anchor", "status", "dimension", "criticality", "framework"):
                        nr[k] = clip_text(v, str_cap)
                out.append(nr)
            elif isinstance(row, str):
                out.append(clip_text(row, str_cap))
            else:
                out.append(row)
        d[key] = out

    # Phase A: slim excerpts & deduplicate across all tiers first (preserve 100% of items)
    apply_step("local_results", lambda d: slim_local_results(d, anchor_cap=8))
    apply_step("records", lambda d: slim_records(d, limit=None, title_cap=140))
    apply_step("sources", lambda d: slim_sources(d, limit=None))
    apply_step("screening", lambda d: slim_screening(d, reason_cap=100))
    apply_step("prior_work_comparisons", lambda d: slim_comparisons(d, val_cap=100, quote_cap=80))
    apply_step("claims", lambda d: slim_claims(d, text_cap=150, quote_cap=70, cit_cap=4))

    # Phase B1: slim bulky search/record caches WITHOUT popping arrays (always keep stratified records & local_results)
    apply_step("local_results", lambda d: slim_local_results(d, anchor_cap=2, limit=12))
    apply_step("local_results", lambda d: slim_local_results(d, anchor_cap=1, limit=8))
    apply_step("records", lambda d: slim_records(d, limit=None, title_cap=80, drop_meta=True))
    for cap in (24, 16):
        apply_step("records", lambda d, c=cap: slim_records(d, limit=c, title_cap=80, drop_meta=True))

    # Phase B2: tighten quotes before dropping items
    apply_step("prior_work_comparisons", lambda d: slim_comparisons(d, val_cap=68, quote_cap=54))
    apply_step("claims", lambda d: slim_claims(d, text_cap=105, quote_cap=44, cit_cap=2))

    # Phase B3: stratified salience-preserving Top-K ladder (keep lightweight records/sources/screening >= 16 while shrinking heavy comparisons first!)
    for cap in (24, 16):
        apply_step("sources", lambda d, c=cap: slim_sources(d, limit=c))
        apply_step("screening", lambda d, c=cap: slim_screening(d, reason_cap=60, limit=c))
        apply_step("prior_work_comparisons", lambda d, c=cap: slim_comparisons(d, val_cap=64, quote_cap=52, limit=c))
        apply_step("claims", lambda d, c=cap: slim_claims(d, text_cap=100, quote_cap=40, cit_cap=2, limit=c))
    apply_step("prior_work_comparisons", lambda d: slim_comparisons(d, val_cap=60, quote_cap=48, limit=12))
    for cap in (12, 8, 6):
        apply_step("records", lambda d, c=cap: slim_records(d, limit=c, title_cap=80, drop_meta=True))
        apply_step("sources", lambda d, c=cap: slim_sources(d, limit=c))
        apply_step("screening", lambda d, c=cap: slim_screening(d, reason_cap=60, limit=c))
        apply_step("prior_work_comparisons", lambda d, c=cap: slim_comparisons(d, val_cap=60, quote_cap=48, limit=c))
        apply_step("claims", lambda d, c=cap: slim_claims(d, text_cap=100, quote_cap=40, cit_cap=2, limit=c))
    apply_step("sources", lambda d: slim_sources(d, limit=4))
    apply_step("screening", lambda d: slim_screening(d, reason_cap=48, limit=4))
    apply_step("records", lambda d: slim_records(d, limit=4, title_cap=60, drop_meta=True))
    apply_step("prior_work_comparisons", lambda d: slim_comparisons(d, val_cap=48, quote_cap=40, limit=4))
    apply_step("claims", lambda d: slim_claims(d, text_cap=80, quote_cap=32, cit_cap=1, limit=6))

    # Tier 7: novelty_claims verbose quotes & auxiliary arrays (never zeroed)
    apply_step("novelty_claims", lambda d: slim_novelty(d, str_cap=100))
    apply_step("novelty_claims", lambda d: slim_novelty(d, str_cap=64, pair_cap=4))
    apply_step("novelty_claims", lambda d: slim_novelty(d, str_cap=48, pair_cap=2))
    for aux_key in (
        "contradictory_evidence",
        "failure_risks",
        "conflicts",
        "gaps",
        "feasibility_preconditions",
        "testable_questions",
    ):
        apply_step(aux_key, lambda d, ak=aux_key: slim_aux_list(d, ak, str_cap=90))
    for cap in (12, 6, 4):
        for aux_key in (
            "contradictory_evidence",
            "failure_risks",
            "conflicts",
            "gaps",
            "feasibility_preconditions",
            "testable_questions",
        ):
            apply_step(aux_key, lambda d, ak=aux_key, c=cap: slim_aux_list(d, ak, str_cap=64, limit=c))

    # Tier 8: Emergency clamp for extreme corpora (never zeroing core arrays)
    if json_bytes(work) > eff_target:
        def trim_unc(d):
            u = d.get("uncertainty")
            if isinstance(u, list) and len(u) > 4:
                kept = [clip_text(string(x), 100) for x in u[:3]]
                if notice not in kept:
                    kept.append(notice)
                d["uncertainty"] = kept

        apply_step("uncertainty", trim_unc)
        for k in sorted(work.keys()):
            if k in locks or k in (
                "status",
                "summary",
                "feasibility_assessment",
                "novelty_claims",
                "uncertainty",
                "change_records",
                "full_result_path",
                "_compaction",
                "funnel",
                "kappa",
                "review_mode",
                "scope_note",
                "original_topic",
                "case_sha256",
                "task_sha256",
                "records",
                "sources",
                "screening",
                "prior_work_comparisons",
                "claims",
                "local_results",
                "local_search_subquestions",
            ):
                continue
            if isinstance(work.get(k), list):
                for cap in (4, 2, 1):
                    apply_step(k, lambda d, key=k, c=cap: slim_aux_list(d, key, str_cap=48, limit=c))

    if isinstance(work.get("_compaction"), dict):
        def set_meta(d):
            d["_compaction"] = dict(d["_compaction"], trimmed_fields=list(trimmed_fields), compacted_bytes=0)
            for _ in range(2):
                d["_compaction"]["compacted_bytes"] = json_bytes(d)

        try_update(set_meta, "compaction_pointer")
        if json_bytes(work) > target_bytes:
            try_update(lambda d: d.pop("_compaction", None), "compaction_pointer")

    return work, full_snapshot


def compile_data(case, data, draft, append, projection):
    d, p, m, n = data
    notes = list(d["advisory_issues"])
    schema = discover_output_contract(case, notes)
    errors = unique([e for x in data for e in x["blocking_issues"]])
    verified = unique(sum([x["verified_anchors"] for x in data[1:]], []))
    if not valid_draft(draft, verified):
        errors.append("invalid draft anchors or scope")
    else:
        funnel = obj(m.get("funnel"))
        counts = dict(
            funnel,
            excluded=funnel.get("r1_excluded", 0) + funnel.get("r2_excluded", 0),
            comparisons=len(m.get("prior_work_comparisons") or ()),
            contradictory=len(m.get("contradictory_evidence") or ()),
            novelty_claims=len(n.get("novelty_claims") or ()),
            preconditions=len(n.get("feasibility_preconditions") or ()),
            pending_gates=len(obj(n.get("feasibility_assessment")).get("pending_verification_gates") or ()),
            blocking_preconditions=len(obj(n.get("feasibility_assessment")).get("blocking_precondition_ids") or ()),
            claims=len(n.get("claims") or ()),
            conflicts=len(n.get("conflicts") or ()),
            gaps=len(n.get("gaps") or ()),
            unassessable=0,
        )
        claim_map = {r["claim_id"]: r for r in n.get("claims") or () if isinstance(r, dict) and r.get("claim_id")}
        all_rows = readlines(chunks_path(ROOT.parent / "dummy")) if False else []
        for line in draft.splitlines():
            ids = re.findall(r"\[(C\d+)\]", line)
            segs = re.split(r"(?=\[C\d+\])", line) if len(ids) > 1 else [line]
            for seg in segs:
                if not seg.strip():
                    continue
                seg_ids = re.findall(r"\[(C\d+)\]", seg)
                q_list = []
                for cid in seg_ids:
                    if cid in claim_map:
                        q_list.extend(string(c_item.get("quote")) for c_item in docs(claim_map[cid], "citations") if string(c_item.get("quote")))
                if not q_list:
                    for c_item in claim_map.values():
                        q_list.extend(string(cit.get("quote")) for cit in docs(c_item, "citations") if string(cit.get("quote")))
                for tq in docs(p, "testable_questions"):
                    if string(tq.get("proposal_quote")):
                        q_list.append(string(tq.get("proposal_quote")))
                seg_clean = seg.replace(string(p.get("original_topic")), " ") if string(p.get("original_topic")) else seg
                seg_verified = extract_verified_numbers((), q_list) | set(arr(n.get("verified_numbers")))
                for err in verify_prose_numbers(seg_clean, counts, quotes=q_list, verified=seg_verified):
                    errors.append("draft prose number " + err)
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
    result, result_full = compact_result(result, schema)
    parts = make_brief(d, p, m, n, unc, notes)
    brief = render_brief(
        parts["head"], parts["details"], ["不确定性/阻断: " + parts["note"], "产物: " + parts["artifacts"]]
    )
    compiled = dict(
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
    if result_full is not None:
        compiled["result_full"] = result_full
    return compiled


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
    topic_txt = string(p["original_topic"]).replace("\n", " ")
    if len(topic_txt) > 90:
        topic_txt = topic_txt[:87].rstrip() + "…"
    details = [
        f"筛选: total={f['total']} r1排除={f['r1_excluded']} r2筛={f['r2_screened']} 纳入={f['included']} κ={m['kappa']}",
        "选题: " + topic_txt,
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
    full_path = o / FULL_RESULT_REL
    if isinstance(c.get("result_full"), dict):
        write(full_path, c["result_full"])
    elif "fingerprints" in c and full_path.exists():
        full_path.unlink(missing_ok=True)
        try:
            full_path.parent.rmdir()
        except OSError:
            pass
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
    write_partial_diagnostics(
        w,
        dict(
            case_id=data[0]["case_id"],
            stage="compile",
            status="partial",
            pipeline_status="compiled_pending",
            blocking_issues=c["blocking_issues"],
            advisory_issues=c["advisory_issues"],
            uncomputed_required_fields=[],
            bootstrap_only=False,
            bootstrap_placeholder_only=False,
            next_action="运行 consistency_auditor 完成 8 项门禁签发",
        ),
    )
    TraceLogger(w).log("contract_compiler", c, signature(c["fingerprints"]))
    write(o / "tool_trace.json", readlines(trace_path(w)))
    view = dict(
        status="blocked" if c["blocking_issues"] else "ok",
        blocking_count=len(c["blocking_issues"]),
        blocking_issues=c["blocking_issues"][a.offset : a.offset + a.limit],
        artifacts=ARTIFACTS,
    )
    if c.get("result_full"):
        view["full_result_path"] = FULL_RESULT_REL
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
    p.add_argument("--max-chars", type=int, default=3200)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
