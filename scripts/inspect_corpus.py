from common import *


def inspect(a):
    d = load(a.work / "topic_digest.json")
    records = {r["record_id"]: r for r in d["records"]}
    rows = []
    for l in d["input_fixtures"] if a.fixtures else readlines(a.work / "chunks.jsonl"):
        r = records.get(l.get("record_id")) or {}
        if a.source and a.source != l["source_id"]:
            continue
        if a.record and a.record != r.get("record_id"):
            continue
        if a.cluster and a.cluster != r.get("study_cluster_id"):
            continue
        if a.conflicts and not r.get("conflicts"):
            continue
        if a.proposals and r.get("source_role") != "research_proposal":
            continue
        if l.get("in_references") and not a.references:
            continue
        if a.search and not re.search(
            a.search if a.regex else re.escape(a.search), l.get("text") or dump(l), re.I
        ):
            continue
        rows.append(dict(l, conflicts=r.get("conflicts")))
    result = rows[a.offset : a.offset + a.limit]
    print(lines(result))
    TraceLogger(a.work).log("inspect_corpus", result, signature(d), vars(a))


if __name__ == "__main__":
    p = cli(inspect, "")
    for k in "source record cluster search".split():
        p.add_argument("--" + k)
    for k in "regex conflicts fixtures references proposals".split():
        p.add_argument("--" + k, action="store_true")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--offset", type=int, default=0)
    sys.exit(run(inspect, p))
