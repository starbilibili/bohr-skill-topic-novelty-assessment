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
            c.need(string(n.get("reclassification_rationale")), nid + " reclassification")
        c.need(
            re.search("本地|输入语料|local|provided corpus", string(n.get("coverage_boundary")), re.I),
            nid + " local scope",
        )
        c.need(
            v in (TAX["allowed_verdicts"].get(t), "unverified_beyond_local_corpus"), nid + " type inflation"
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
    c.need(verdict == assessment.get("feasibility_verdict"), "expected " + verdict)
    c.need(set(strings(assessment, "pending_verification_gates")) == pending, "verification gates")
    c.need(set(strings(assessment, "blocking_precondition_ids")) == blocks, "critical blocks")
    risks = docs(x, "failure_risks")
    c.ids(risks, "risk_id")
    covered = {i for r in risks for i in strings(r, "precondition_ids")}
    c.need(pending <= covered <= ids, "failure risks")
    claims = docs(x, "claims")
    claim_ids = c.ids(claims, "claim_id")
    c.need(set(TAX["claim_dimensions"]) == {string(r.get("dimension")) for r in claims}, "claim dimensions")
    citations = {}
    cited = set()
    for r in claims:
        cid = string(r.get("claim_id"))
        refs = docs(r, "citations")
        c.need(r.get("kind") != "unknown" or r.get("strength") == "low", cid + " unknown strength")
        citations[cid] = {(string(l.get("anchor")), string(l.get("end_anchor"))) for l in refs}
        cited.update(c.cite(l) for l in refs)
    c.need(set(prior) <= cited, "uncited " + str(sorted(set(prior) - cited)))
    conflicts = docs(x, "conflicts")
    c.ids(conflicts, "conflict_id")
    if not conflicts:
        c.need(string(x.get("no_conflict_reason")), "conflict rationale")
    for f in conflicts:
        left, right = string(f.get("left")), string(f.get("right"))
        c.need({left, right} <= claim_ids and citations.get(left) != citations.get(right), "conflict pair")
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
        )
        c.need(
            any(all(q[k] == g.get(k) for k in ("subquestion", "query")) for q in p["local_results"]),
            "gap query",
        )
    return dict(
        x,
        verified_anchors=unique(c.verified),
        prior_work_audit_sha256=signature(m),
        criteria_version=p["criteria_version"],
        criteria_sha256=p["criteria_sha256"],
        blocking_issues=c.errors,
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
    p.add_argument("--max-chars", type=int, default=3500)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
