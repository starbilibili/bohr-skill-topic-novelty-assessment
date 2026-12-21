from common import *


def boolean(query):
    s = re.sub(r'"[^"]+"', "TERM", query)
    if '"' in s or not s.strip():
        return False
    depth = 0
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if depth < 0:
            return False
    op = r"\b(?:AND|OR|NOT)\b"
    return (
        not depth
        and bool(re.search(op, s))
        and not re.search(r"(?:^|\()\s*" + op + r"|\(\s*\)", s)
        and not re.search(op + r"\s*(?:$|\)|\b(?:AND|OR)\b)|\bNOT\s+NOT\b", s)
    )


def isolated(rows):
    return len({string(r.get("database")).casefold() for r in rows}) >= RULE["minimum_databases"] and all(
        "hits" in r and r["hits"] is None and r.get("executed") is False for r in rows
    )


def audit(w, x, old=None, log=False):
    x = normalize_skeleton_input(x, "topic_protocol")
    c = Check(w, "topic_protocol", x)
    x = obj(x)
    hit = has_placeholder(x)
    if hit:
        c.need(False, f"placeholder text in {hit[0]}: {hit[1]}")
    c.need(
        not overclaim({k: v for k, v in x.items() if k != "original_topic"}),
        "global novelty assertion",
    )
    tq = docs(x, "testable_questions")
    c.ids(tq, "question_id")
    for q in tq:
        if q.get("proposal_anchor") != "derived_from_task_prompt":
            c.cite(q, prefix="proposal_", role="research_proposal")
        else:
            c.need(
                not any(r["source_role"] == "research_proposal" for r in c.records.values()),
                "proposal material available",
            )
        for k in TAX["slots"]:
            c.need(any(strings(q, k)) if k == "observable_metrics" else string(q.get(k)), "untestable " + k)
    db = docs(x, "prospective_protocol")
    c.ids(db, "strategy_id")
    c.need(isolated(db) and x.get("local_corpus_only") is True, "prospective isolation")
    for r in db:
        c.need(boolean(string(r.get("query_string"))), "Boolean " + string(r.get("strategy_id")))
        for block in docs(r, "boolean_blocks"):
            c.need(
                any(strings(block, "synonyms")) and string(block.get("intent")),
                "missing synonyms or intent",
            )
    e = obj(x.get("eligibility_criteria"))
    version = string(e.get("criteria_version"))
    incl = docs(e, "inclusion_clauses")
    excl = docs(e, "exclusion_clauses")
    c.ids(incl + excl, "clause_id")
    c.need(len({str(r.get("priority")) for r in excl}) == len(excl), "duplicate priority")
    h = signature(e)
    if old:
        c.need(
            old.get("criteria_sha256") == signature(old.get("eligibility_criteria")),
            "damaged previous criteria lock",
        )
    if old and h != old.get("criteria_sha256"):

        def ver(s):
            return tuple(map(int, re.findall(r"\d+", string(s))))

        c.need(
            ver(version) > ver(old.get("criteria_version"))
            and any(
                l.get("version") == version and string(l.get("reason"))
                for l in docs(e, "criteria_changelog")
            ),
            "criteria drift",
            fix_hint="修改 eligibility_criteria 时必须升级 criteria_version（如 v1.0->v1.1）并在 criteria_changelog[] 填 {version, reason} 对象。",
        )
    qs = docs(x, "local_search_subquestions")
    c.ids(qs, "subquestion")
    pending = {string(q.get("subquestion")): q for q in qs}
    done = []
    cache = {}
    results = []
    wave = 0
    while pending:
        ready = [k for k, q in pending.items() if set(strings(q, "depends_on")) <= set(done)]
        if not ready:
            c.errors.append("cycle or unknown dependency")
            break
        wave += 1
        for key in ready:
            q = pending.pop(key)
            done.append(key)
            for term in unique(strings(q, "queries")):
                name = term.casefold()
                if not name or name in RULE["stopwords"]:
                    c.errors.append("empty or stopword query")
                    continue
                reused = name in cache
                if not reused:
                    cache[name] = [
                        l["anchor"]
                        for l in c.rows
                        if not l["in_references"] and name in l["text"].casefold()
                    ]
                row = dict(
                    subquestion=key,
                    query=term,
                    wave=wave,
                    reused=reused,
                    anchors=cache[name],
                    negative_probe=any(t in name for t in RULE["negative"]),
                )
                results.append(row)
                if log and not reused:
                    TraceLogger(w).log(
                        "corpus_search", row, c.d["chunks_sha256"], dict(query=term, subquestion=key)
                    )
    return dict(
        x,
        criteria_version=version,
        criteria_sha256=h,
        local_results=results,
        scope_note="本地未命中不等于尚无人研究",
        digest_sha256=signature(c.d),
        verified_anchors=unique(c.verified),
        blocking_issues=c.errors,
        error_details=c.acc.errors,
        fix_hints=c.acc.fix_hints(),
    )


def main(a):
    x = load(a.protocol)
    path = a.work / "protocol.json"
    return stage(
        a.work,
        "topic_protocol",
        x,
        audit(a.work, x, load(path) if path.exists() else None, True),
        "protocol",
        a.protocol,
        summary=a.summary,
        max_chars=a.max_chars,
        offset=a.offset,
        limit=a.limit,
    )


if __name__ == "__main__":
    p = cli(main, "protocol")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--max-chars", type=int, default=3200)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
