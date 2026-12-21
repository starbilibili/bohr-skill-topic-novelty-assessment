from common import *


def derive(rows, readable=True):
    rules = TAX["decision_order"]
    pending = {string(r.get("precondition_id")) for r in rows if r.get("status") != "grounded_in_evidence"}
    critical = [r for r in rows if r.get("criticality") == "critical"]
    blocks = {
        string(r.get("precondition_id")) for r in critical if r.get("status") == "blocked_or_contradicted"
    }
    if blocks:
        key = "critical_block"
    elif (
        not readable or not critical or set(TAX["dimensions"]) != {string(r.get("dimension")) for r in rows}
    ):
        key = "missing_dimension_or_critical_or_material"
    elif pending:
        key = "assumption_or_other_block"
    else:
        key = "all_grounded"
    return rules[key], pending, blocks


def claim_text(r):
    return " ".join(line.strip() for line in string(r.get("text")).splitlines() if line.strip())


def audit(w, x):
    x = normalize_skeleton_input(x, "novelty_feasibility")
    c = Check(w, "novelty_feasibility", x)
    x = obj(x)
    hit = has_placeholder(x)
    if hit:
        c.need(False, f"placeholder text in {hit[0]}: {hit[1]}")
    # Normalize the audited copy only. The original payload remains hash-verifiable.
    if isinstance(x.get("claims"), list):
        x = dict(x, claims=[dict(r, text=claim_text(r)) for r in docs(x, "claims")])
    m = load(w / "prior_work_audit.json")
    p = load(w / "protocol.json")
    prior = {r["record_id"]: r for r in m["prior_work_comparisons"]}
    nov = docs(x, "novelty_claims")
    c.ids(nov, "novelty_id")
    c.need(not overclaim(x), "global novelty assertion")
    for n in nov:
        nid = string(n.get("novelty_id"))

        def proposal(r):
            if r.get("proposal_anchor") == "derived_from_task_prompt":
                c.need(
                    n.get("proposal_source_id") == "derived_from_task_prompt"
                    and not any(l["source_role"] == "research_proposal" for l in c.records.values()),
                    nid + " missing proposal",
                )
            else:
                c.cite(
                    dict(r, proposal_source_id=n.get("proposal_source_id")),
                    prefix="proposal_",
                    role="research_proposal",
                )

        proposal(n)
        t = string(n.get("audited_novelty_type"))
        v = string(n.get("novelty_verdict"))
        if n.get("claimed_novelty_type") != t:
            c.need(
                string(n.get("reclassification_rationale")),
                nid + " reclassification",
                path=f"$.novelty_claims[{nid}].reclassification_rationale",
                fix_hint=f"{nid} audited_novelty_type!=claimed_novelty_type 时须填非空 reclassification_rationale。",
            )
        c.need(
            re.search("本地|输入语料|local|provided corpus", string(n.get("coverage_boundary")), re.I),
            nid + " local scope",
            path=f"$.novelty_claims[{nid}].coverage_boundary",
            fix_hint=f"{nid}.coverage_boundary 须包含“本地”/“输入语料”/“local”/“provided corpus”以界定结论仅限本地语料。",
        )
        c.need(
            v in (TAX["allowed_verdicts"].get(t), "unverified_beyond_local_corpus"),
            nid + " type inflation",
            path=f"$.novelty_claims[{nid}].novelty_verdict",
            fix_hint=f"{nid}.novelty_verdict 须为 {TAX['allowed_verdicts'].get(t)!r} 或 'unverified_beyond_local_corpus'。",
        )
        pairs = docs(n, "closest_prior_works")
        c.ids(pairs, "prior_record_id")
        if not pairs:
            c.need(
                not prior and v == "unverified_beyond_local_corpus" and string(n.get("no_prior_reason")),
                nid + " closest prior",
            )
        coverage = set()
        for pair in pairs:
            rid = string(pair.get("prior_record_id"))
            c.need(rid in prior, nid + " unreviewed prior")
            c.cite(pair, rid, "prior_similarity_")
            proposal(pair)
            for prefix in ("prior_delta_", "proposal_delta_"):
                if prefix + "anchor" in pair or prefix + "quote" in pair:
                    if prefix.startswith("prior"):
                        c.cite(pair, rid, prefix)
                    else:
                        c.cite(
                            dict(pair, proposal_delta_source_id=n.get("proposal_source_id")),
                            prefix=prefix,
                            role="research_proposal",
                        )
            coverage.add(string(pair.get("pair_coverage_verdict")))
        if v.startswith("supported_"):
            c.need(
                not coverage.intersection(("fully_covered", "terminology_repackaging_only"))
                and bool(coverage & {"not_covered_true_delta", "partially_covered"}),
                nid + " covered or unproven",
            )
        if v == "supported_method_breakthrough":
            c.need("not_covered_true_delta" in coverage, nid + " insufficient mechanism delta")
        if "domain_transfer_only" in coverage and "not_covered_true_delta" not in coverage:
            c.need(
                not v.startswith("supported_") and t != "theoretical_or_methodological_breakthrough",
                nid + " transfer inflation",
            )
    rows = docs(x, "feasibility_preconditions")
    ids = c.ids(rows, "precondition_id")
    for r in rows:
        pid = string(r.get("precondition_id"))
        status = r.get("status")
        ev = docs(r, "evidence")
        for ref in ev:
            c.cite(ref)
        if status == "grounded_in_evidence":
            c.need(ev, pid + " evidence")
        elif status == "explicit_assumption":
            for k in ("assumption_rationale", "verification_plan", "failure_if_violated"):
                c.need(string(r.get(k)), pid + " " + k)
        else:
            issue = string(r.get("asset_issue"))
            c.need(
                ev
                or (
                    issue in c.d["blocking_issues"]
                    and issue.startswith(tuple(prefix + " " for prefix in RULE["blocking"]))
                ),
                pid + " blocker evidence",
            )
    verdict, pending, blocks = derive(rows, bool(c.rows))
    assessment = obj(x.get("feasibility_assessment"))
    c.need(verdict == assessment.get("feasibility_verdict"), "expected " + verdict, path="$.feasibility_assessment.feasibility_verdict", fix_hint=f"feasibility_verdict 须为 {verdict}。")
    c.need(set(strings(assessment, "pending_verification_gates")) == pending, "verification gates", path="$.feasibility_assessment.pending_verification_gates", fix_hint=f"pending_verification_gates 须严格等于 {sorted(pending)}（仅填 ^P\\d+$ 编号）。")
    c.need(set(strings(assessment, "blocking_precondition_ids")) == blocks, "critical blocks", path="$.feasibility_assessment.blocking_precondition_ids", fix_hint=f"blocking_precondition_ids 须严格等于 {sorted(blocks)}。")
    risks = docs(x, "failure_risks")
    c.ids(risks, "risk_id")
    covered = {i for r in risks for i in strings(r, "precondition_ids")}
    c.need(pending <= covered <= ids, "failure risks", path="$.failure_risks", fix_hint=f"failure_risks[].precondition_ids 须覆盖全部 pending 前提 {sorted(pending)} 且 risk_id 匹配 ^R\\d+$。")
    claims = docs(x, "claims")
    claim_ids = c.ids(claims, "claim_id")
    c.need(set(TAX["claim_dimensions"]) == {string(r.get("dimension")) for r in claims}, "claim dimensions")
    citations = {}
    cited = set()
    funnel = obj(m.get("funnel"))
    counts = dict(
        funnel,
        excluded=funnel.get("r1_excluded", 0) + funnel.get("r2_excluded", 0),
        comparisons=len(m.get("prior_work_comparisons") or ()),
        contradictory=len(m.get("contradictory_evidence") or ()),
        novelty_claims=len(nov),
        preconditions=len(rows),
        pending_gates=len(pending),
        blocking_preconditions=len(blocks),
        claims=len(claims),
        conflicts=len(docs(x, "conflicts")),
        gaps=len(docs(x, "gaps")),
        unassessable=0,
    )
    all_quotes = []
    for tq in docs(p, "testable_questions"):
        if string(tq.get("proposal_quote")):
            all_quotes.append(string(tq.get("proposal_quote")))
    for n in nov:
        for k in ("proposal_quote",):
            if string(n.get(k)):
                all_quotes.append(string(n.get(k)))
        for pair in docs(n, "closest_prior_works"):
            for k in ("prior_similarity_quote", "proposal_quote", "prior_delta_quote", "proposal_delta_quote"):
                if string(pair.get(k)):
                    all_quotes.append(string(pair.get(k)))
    for r in rows:
        for ev in docs(r, "evidence"):
            if string(ev.get("quote")):
                all_quotes.append(string(ev.get("quote")))
    for g in docs(x, "gaps"):
        if string(g.get("quote")):
            all_quotes.append(string(g.get("quote")))
    non_ref_rows = [l for l in c.rows if not l.get("in_references")]
    extra_verified = extract_verified_numbers(non_ref_rows, all_quotes)
    for r in claims:
        cid = string(r.get("claim_id"))
        refs = docs(r, "citations")
        c.need(
            r.get("kind") != "unknown" or r.get("strength") == "low",
            cid + " unknown strength",
            code="UNKNOWN_CLAIM_STRENGTH",
            path=f"$.claims[{cid}].strength",
            fix_hint="kind=unknown 的 claim 仅允许 strength=low。",
        )
        citations[cid] = {(string(l.get("anchor")), string(l.get("end_anchor"))) for l in refs}
        cited.update(audit_multi_citation_claim(r, c, counts, extra_verified=all_quotes))
    c.need(set(prior) <= cited, "uncited " + str(sorted(set(prior) - cited)), path="$.claims", fix_hint=f"claims[].citations 须集体覆盖全部比较记录，当前漏引: {sorted(set(prior) - cited)}。")
    conflicts = docs(x, "conflicts")
    c.ids(conflicts, "conflict_id")
    if not conflicts:
        c.need(string(x.get("no_conflict_reason")), "conflict rationale")
    for f in conflicts:
        left, right = string(f.get("left")), string(f.get("right"))
        c.need({left, right} <= claim_ids and citations.get(left) != citations.get(right), "conflict pair", path="$.conflicts", fix_hint="conflicts[].left 与 right 须为不同 claim_id 且 citations 集合不能相同。")
        rid = string(f.get("counter_record_id"))
        c.need(
            any(rid == l["record_id"] for l in m["contradictory_evidence"])
            and any(
                c.rows[c.index[a]]["record_id"] == rid
                for k in (left, right)
                for a, _ in citations.get(k, [])
                if a in c.index
            ),
            "counter link",
            path="$.conflicts",
            fix_hint=f"counter_record_id ({rid}) 须在 contradictory_evidence 中，且 left ({left}) 或 right ({right}) 的 citations 须引用该记录 anchor。",
        )
    gaps = docs(x, "gaps")
    c.ids(gaps, "gap_id")
    if not gaps:
        c.need(string(x.get("no_gap_reason")), "gap rationale")
    excluded = {s["record_id"] for s in m["screening"] if s["r2"] != "include"}
    for g in gaps:
        rid = c.cite(g)
        lim = obj(obj(prior.get(rid)).get(DIMS[-1]))
        c.need(
            rid in excluded
            or (
                rid in prior
                and g.get("anchor") == lim.get("anchor")
                and quote_in_text(g.get("quote"), lim.get("quote"))
            ),
            "gap evidence",
            path="$.gaps",
            fix_hint=f"gap ({g.get('gap_id')}) 的 anchor/quote 须来自非纳入记录，或与纳入记录 {rid} 的 limitations_and_non_comparability.anchor ({lim.get('anchor')}) 与 quote 一致。",
        )
        c.need(
            any(all(q[k] == g.get(k) for k in ("subquestion", "query")) for q in p["local_results"]),
            "gap query",
            path="$.gaps",
            fix_hint=f"gap ({g.get('gap_id')}) 的 subquestion 与 query 须完全匹配 protocol.json.local_results 某项。",
        )
    prose_sections = dict(
        novelty_claims=nov,
        feasibility_preconditions=rows,
        failure_risks=risks,
        conflicts=conflicts,
        gaps=gaps,
        uncertainty=x.get("uncertainty"),
        no_conflict_reason=x.get("no_conflict_reason"),
        no_gap_reason=x.get("no_gap_reason"),
    )
    for err in verify_prose_tree(prose_sections, counts, quotes=all_quotes, verified=extra_verified):
        c.need(
            False,
            f"assessment prose number {err}",
            code="PROSE_NUMBER_UNVERIFIED",
            path="$",
            fix_hint="评估散文中的数字须来自原文引句或与已核验计数一致。",
        )
    return dict(
        x,
        verified_anchors=unique(c.verified),
        verified_numbers=sorted(extra_verified),
        prior_work_audit_sha256=signature(m),
        criteria_version=p["criteria_version"],
        criteria_sha256=p["criteria_sha256"],
        blocking_issues=c.errors,
        error_details=c.acc.errors,
        fix_hints=c.acc.fix_hints(),
    )


def claim_line(r):
    return (
        claim_text(r)
        + " ["
        + r["claim_id"]
        + "] "
        + compact_anchors(unique([l["anchor"] for l in r["citations"]]))
    )


def main(a):
    x = load(a.payload)
    out = audit(a.work, x)
    if not out["blocking_issues"]:
        write(a.work / "verified_claims_snippet.md", "\n".join(map(claim_line, out["claims"])))
    return stage(
        a.work,
        "novelty_and_feasibility_auditor",
        x,
        out,
        "assessment_audit",
        a.payload,
        summary=a.summary,
        max_chars=a.max_chars,
        offset=a.offset,
        limit=a.limit,
    )


if __name__ == "__main__":
    p = cli(main, "payload")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--max-chars", type=int, default=3200)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
