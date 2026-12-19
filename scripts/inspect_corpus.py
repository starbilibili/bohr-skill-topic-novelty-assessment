"""Bounded, monotonic character-level pagination over every corpus view."""

from common import *


def collect(a):
    d = load(a.work / "topic_digest.json")
    records = {r["record_id"]: r for r in d["records"]}
    if a.summary:
        text = (a.work / "topic_summary.md").read_text("utf8")
        return d, [dict(line=i + 1, text=line) for i, line in enumerate(text.splitlines())]
    rows = []
    for l in d["input_fixtures"] if a.fixtures else readlines(chunks_path(a.work)):
        r = records.get(l.get("record_id")) or {}
        if a.source and a.source != l.get("source_id"):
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
        item = dict(l, conflicts=r.get("conflicts"))
        if a.fixtures:
            item["text"] = json.dumps(l.get("opinion"), ensure_ascii=False)
            item.pop("opinion", None)
        rows.append(item)
    return d, rows


def filter_args(a):
    parts = []
    for k in ("source", "record", "cluster", "search"):
        v = getattr(a, k)
        if v:
            parts.append(f"--{k} {shlex.quote(v)}")
    for k in ("regex", "conflicts", "fixtures", "references", "proposals", "summary"):
        if getattr(a, k):
            parts.append("--" + k)
    if a.limit != 20:
        parts.append(f"--limit {a.limit}")
    return " ".join(parts)


def emit_bounded_slice(items, offset, char_offset, limit, max_chars, cmd_args):
    window = items[offset : offset + limit] if limit > 0 else items[offset:]
    cap = min(max_chars, HARD_MAX_CHARS) if max_chars > 0 else HARD_MAX_CHARS
    budget = cap - 240 - len(cmd_args)
    remaining = budget
    out_lines = []
    next_idx, next_char = offset, char_offset
    stopped_early = False
    for pos, item in enumerate(window):
        idx = offset + pos
        text = item.get("text") if isinstance(item.get("text"), str) else ""
        start = next_char if idx == next_idx else 0
        if start > 0 and start >= len(text):
            next_idx, next_char = idx + 1, 0
            continue
        line = json.dumps(item, ensure_ascii=False, default=str)
        if start == 0 and (remaining is None or len(line) + 1 <= remaining):
            out_lines.append(line)
            if remaining is not None:
                remaining -= len(line) + 1
            next_idx, next_char = idx + 1, 0
            continue

        def sliced(take):
            return dict(
                item,
                text=text[start : start + take],
                char_slice=[start, start + take],
                total_chars=len(text),
            )

        def cost(take):
            return len(json.dumps(sliced(take), ensure_ascii=False, default=str)) + 1

        avail = len(text) - start
        if remaining is None:
            take = avail
        else:
            lo, hi, take = 1, avail, 0
            while lo <= hi:
                mid = (lo + hi) // 2
                if cost(mid) <= remaining:
                    take = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            if take == 0:
                if out_lines:
                    stopped_early = True
                    break
                take = 1
        out_lines.append(json.dumps(sliced(take), ensure_ascii=False, default=str))
        if remaining is not None:
            remaining -= cost(take)
        if start + take < len(text):
            next_idx, next_char = idx, start + take
            stopped_early = True
            break
        next_idx, next_char = idx + 1, 0
    if stopped_early or next_idx < len(items):
        cmd = (
            'python3 -B "$S/scripts/inspect_corpus.py" --work "$W" '
            + (cmd_args + " " if cmd_args else "")
            + f"--offset {next_idx} --char-offset {next_char} --max-chars {cap}"
        )
        out_lines.append(
            json.dumps(
                {
                    "_pagination": dict(
                        has_more=True,
                        next_offset=next_idx,
                        next_char_offset=next_char,
                        next_cmd=cmd,
                    )
                },
                ensure_ascii=False,
            )
        )
    sys.stdout.write("".join(l + "\n" for l in out_lines))
    return out_lines


def inspect(a):
    d, items = collect(a)
    args = filter_args(a)
    emit_bounded_slice(items, a.offset, a.char_offset, a.limit, a.max_chars, args)
    TraceLogger(a.work).log("inspect_corpus", items[a.offset : a.offset + a.limit], signature(d), vars(a))


if __name__ == "__main__":
    p = cli(inspect, "")
    for k in "source record cluster search".split():
        p.add_argument("--" + k)
    for k in "regex conflicts fixtures references proposals summary".split():
        p.add_argument("--" + k, action="store_true")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--char-offset", type=int, default=0)
    p.add_argument("--max-chars", type=int, default=3200)
    sys.exit(run(inspect, p))
