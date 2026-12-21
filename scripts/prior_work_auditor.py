"""Conservation, agreement and evidence checks at the record level."""

from common import *


def kappa(pairs):
    n = len(pairs)
    if not n:
        return None
    observed = sum(a == b for a, b in pairs) / n
    expected = (
        sum(sum(a == v for a, b in pairs) * sum(b == v for a, b in pairs) for v in ("include", "exclude"))
        / n**2
    )
    return round((observed - expected) / (1 - expected), 6) if expected < 1 else None


def audit(w, x):
    x = normalize_skeleton_input(x, "prior_work_matrix")
    c = Check(w, "prior_work_matrix", x)
    x = obj(x)
    hit = has_placeholder(x)
    if hit:
        c.need(False, f"placeholder text in {hit[0]}: {hit[1]}")
    p = load(w / "protocol.json")
    crit = p["eligibility_criteria"]
    c.need(
        x.get("criteria_version") == p["criteria_version"] == crit["criteria_version"]
        and x.get("criteria_sha256") == p["criteria_sha256"] == signature(crit),
        "criteria lock",
    )
    clauses = {l["clause_id"] for key in ("inclusion_clauses", "exclusion_clauses") for l in crit[key]}
    eligible = {
        rid
        for rid, r in c.records.items()
        if r["source_role"] in ("prior_literature", "bibliography", "constraint_or_resource_doc")
    }
    decisions = docs(x, "screening")
    c.need(c.ids(decisions, "record_id") == eligible, "screening conservation")
    included = set()
    boundary = set()
    votes = []
    n2 = 0
    for s in decisions:
        rid = string(s.get("record_id"))
        rec = c.records.get(rid) or {}
        ids = strings(s, "clause_ids")
        c.need(
            ids and set(ids) <= clauses,
            rid + " clause",
            fix_hint=f"{rid} clause_ids ({ids}) 须非空且仅引用已冻结条款 {sorted(clauses)}（勿自造未定义编号）。",
        )
        priorities = {k["clause_id"]: k["priority"] for k in crit["exclusion_clauses"]}
        applied = [priorities[k] for k in ids if k in priorities]
        c.need(applied == sorted(applied), rid + " exclusion precedence")
        r1 = s.get("r1")
        r2 = s.get("r2")
        c.need((r1 == "exclude") == (r2 == "not_applicable"), rid + " R1/R2")
        n2 += r1 == "include"
        final = "include" if r2 == "include" else "exclude"
        c.need(
            any(k.startswith("I" if final == "include" else "E") for k in ids),
            rid + " decision clause",
            fix_hint=f"{rid} r2={r2} (final={final}) 时 clause_ids 须至少含一条 {'I*' if final == 'include' else 'E*'} 条款（边界 r2=exclude 亦须含 E*）。",
        )
        if final == "include":
            included.add(rid)
        if s.get("boundary_comparison"):
            boundary.add(rid)
        if rec.get("availability") == "fulltext":
            c.need(
                "fulltext_unavailable" not in dump(s)
                and not re.search("全文不可得|无全文", string(s.get("reason"))),
                rid + " real fulltext",
            )
        a, b = string(s.get("perspective_a")), string(s.get("perspective_b"))
        votes.append((a, b))
        if a != b or a != final:
            c.need(string(s.get("arbitration")), rid + " arbitration")
    rows = docs(x, "prior_work_comparisons")
    c.need(c.ids(rows, "record_id") == included | boundary, "comparison coverage")
    negative = set()
    for r in rows:
        rid = string(r.get("record_id"))
        for dim in DIMS:
            cell = obj(r.get(dim))
            if cell.get("reported_status") == "reported":
                c.cite(cell, rid)
                c.need(cell.get("value") != "not_reported_in_source", rid + " reported value")
            else:
                c.need(
                    cell.get("value") == "not_reported_in_source"
                    and string(cell.get("not_reported_impact")),
                    rid + " missing impact " + dim,
                )
                if cell.get("anchor") or cell.get("quote"):
                    c.cite(cell, rid)
        lim = obj(r.get(DIMS[-1]))
        c.need(
            lim.get("is_directly_comparable") is True or any(strings(lim, "non_comparability_reasons")),
            rid + " comparability",
        )
        c.cite(obj(r.get("polarity_rationale")), rid)
        if r.get("evidence_polarity") in ["contradictory", "mixed"]:
            negative.add(rid)
    probes = [r for r in p["local_results"] if r["negative_probe"]]
    for probe in probes:
        for anchor in probe["anchors"]:
            row = c.rows[c.index[anchor]]
            if row["record_id"] in eligible:
                negative.add(row["record_id"])
    for line in c.rows:
        if (
            line["record_id"] in eligible
            and not line["in_references"]
            and re.search(
                r"\b(?:failed|negative results?|no improvement|not significant|worse)\b|失效|未改善|负结果|不显著",
                line["text"],
                re.I,
            )
        ):
            negative.add(line["record_id"])
    counter = docs(x, "contradictory_evidence")
    covered = set()
    fixtures = {f["fixture_id"]: f["opinion"] for f in c.d["input_fixtures"]}
    disputes = set(fixtures)
    for r in counter:
        rid = string(r.get("record_id"))
        c.need(rid in eligible, "invalid counter " + rid)
        c.cite(r, rid)
        covered.add(rid)
        for f in strings(r, "fixture_ids"):
            target = string(obj(fixtures.get(f)).get("novelty_id"))
            c.need(
                f in disputes and string(r.get("arbitration")),
                "fixture arbitration " + f,
                path="$.contradictory_evidence",
                fix_hint=f"contradictory_evidence[] 含 fixture_ids=['{f}'] 的条目须同时填非空 arbitration，且 target_question_or_assumption={target or 'NOVxx'!r}。",
            )
            if target:
                c.need(
                    target == r.get("target_question_or_assumption"),
                    "fixture target " + f,
                    path="$.contradictory_evidence",
                    fix_hint=f"含 fixture_ids=['{f}'] 的 contradictory_evidence 条目 target_question_or_assumption 须严格等于 {target!r}。",
                )
            disputes.discard(f)
    # No eligible record can anchor a fixture. Require the scoped negative search below.
    if eligible:
        c.need(not disputes, "unresolved fixtures " + str(sorted(disputes)))
    c.need(negative <= covered, "unaddressed counter " + str(sorted(negative - covered)), path="$.contradictory_evidence", fix_hint=f"contradictory_evidence 须覆盖全部负向记录及命中负向检索(negative_probe)的记录: {sorted(negative - covered)}。")
    if not counter:
        c.need(
            string(x.get("no_contradictory_evidence_reason"))
            and any(q["subquestion"] in strings(x, "counter_queries") for q in probes),
            "negative search required",
        )
        c.need(
            "未检索到反例受限于当前输入语料范围，不代表不存在相反证据" in dump(x.get("uncertainty")),
            "negative scope",
        )
    funnel = dict(
        total=len(eligible),
        r1_excluded=len(eligible) - n2,
        r2_screened=n2,
        r2_excluded=n2 - len(included),
        included=len(included),
    )
    counts = dict(
        funnel,
        excluded=funnel["r1_excluded"] + funnel["r2_excluded"],
        comparisons=len(rows),
        contradictory=len(counter),
        unassessable=0,
    )
    elig_rows = [l for l in c.rows if l.get("record_id") in eligible and not l.get("in_references")]
    pw_quotes = []
    for r in rows:
        pr = obj(r.get("polarity_rationale"))
        if string(pr.get("quote")):
            pw_quotes.append(string(pr.get("quote")))
        for dim in DIMS:
            qtxt = string(obj(r.get(dim)).get("quote"))
            if qtxt:
                pw_quotes.append(qtxt)
    for r in counter:
        if string(r.get("quote")):
            pw_quotes.append(string(r.get("quote")))
    verified_nums = extract_verified_numbers(elig_rows, pw_quotes)
    for s in decisions:
        rid = string(s.get("record_id"))
        for k in ("reason", "arbitration"):
            for err in verify_prose_numbers(string(s.get(k)), counts, quotes=pw_quotes, verified=verified_nums):
                c.need(
                    False,
                    f"{rid} {k} prose number {err}",
                    code="PROSE_NUMBER_UNVERIFIED",
                    path=f"$.screening[{rid}].{k}",
                    fix_hint="筛选理由数字须来自原文或与漏斗计数一致。",
                )
    for r in counter:
        rid = string(r.get("record_id"))
        qtxt = string(r.get("quote"))
        r_nums = extract_verified_numbers([l for l in elig_rows if l.get("record_id") == rid], [qtxt])
        for k in ("counter_claim", "handling_and_tradeoff", "arbitration"):
            for err in verify_prose_numbers(string(r.get(k)), counts, quotes=[qtxt] if qtxt else [], verified=r_nums | verified_nums):
                c.need(
                    False,
                    f"{rid} {k} prose number {err}",
                    code="PROSE_NUMBER_UNVERIFIED",
                    path=f"$.contradictory_evidence[{rid}].{k}",
                    fix_hint="反例说明中的数字须源自该记录引句或漏斗计数。",
                )
    for err in verify_prose_tree(
        {"no_contradictory_evidence_reason": x.get("no_contradictory_evidence_reason"), "uncertainty": x.get("uncertainty")},
        counts,
        quotes=pw_quotes,
        verified=verified_nums,
    ):
        c.need(
            False,
            f"prior_work prose number {err}",
            code="PROSE_NUMBER_UNVERIFIED",
            path="$.uncertainty",
            fix_hint="不确定性与未见反例声明中的数字须与漏斗计数或原文一致。",
        )
    return dict(
        x,
        funnel=funnel,
        kappa=kappa(votes),
        protocol_sha256=signature(p),
        verified_anchors=unique(c.verified),
        blocking_issues=c.errors,
        error_details=c.acc.errors,
        fix_hints=c.acc.fix_hints(),
    )


def main(a):
    x = load(a.matrix)
    out = audit(a.work, x)
    if not out["blocking_issues"]:
        write(
            a.work / "verified_prior_work_snippet.md",
            "\n".join(
                f"{r['record_id']} {r['evidence_polarity']} {r['polarity_rationale']['quote']} [{r['polarity_rationale']['anchor']}]"
                for r in out["prior_work_comparisons"]
            ),
        )
    return stage(
        a.work,
        "prior_work_auditor",
        x,
        out,
        "prior_work_audit",
        a.matrix,
        summary=a.summary,
        max_chars=a.max_chars,
        offset=a.offset,
        limit=a.limit,
    )


if __name__ == "__main__":
    p = cli(main, "matrix")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--max-chars", type=int, default=3200)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
