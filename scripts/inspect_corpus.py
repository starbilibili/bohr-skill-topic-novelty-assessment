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
    for k in ("regex", "conflicts", "fixtures", "references", "proposals", "summary", "records", "evidence", "sources"):
        if getattr(a, k):
            parts.append("--" + k)
    if a.limit >= 0 and a.limit != 20:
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


def emit_compact_text(items, offset, char_offset, limit, max_chars, cmd_args, group_headers=False):
    window = items[offset : offset + limit] if limit > 0 else items[offset:]
    cap = min(max_chars, HARD_MAX_CHARS) if max_chars > 0 else HARD_MAX_CHARS
    if char_offset == 0 and offset + len(window) >= len(items):
        trial = []
        last_g = None
        for item in window:
            h = item.get("_group_header") if group_headers else None
            if h and h != last_g:
                trial.append(h)
                last_g = h
            p = item.get("_prefix", "")
            trial.append((p + " " if p else "") + (item.get("text") if isinstance(item.get("text"), str) else ""))
        full_txt = "".join(l + "\n" for l in trial)
        if len(full_txt) <= cap:
            sys.stdout.write(full_txt)
            return trial
    budget = cap - 165 - len(cmd_args)
    remaining = budget
    out_lines = []
    next_idx, next_char = offset, char_offset
    stopped_early = False
    last_group = None
    for pos, item in enumerate(window):
        idx = offset + pos
        header = item.get("_group_header") if group_headers else None
        prefix = item.get("_prefix", "")
        text = item.get("text") if isinstance(item.get("text"), str) else ""
        start = next_char if idx == next_idx else 0
        if start > 0 and start >= len(text):
            next_idx, next_char = idx + 1, 0
            continue
        hdr_cost = (len(header) + 1) if (header and header != last_group) else 0
        full_line = (prefix + " " if prefix else "") + text
        if start == 0 and len(full_line) + 1 + hdr_cost <= remaining:
            if hdr_cost:
                out_lines.append(header)
                last_group = header
                remaining -= hdr_cost
            out_lines.append(full_line)
            remaining -= len(full_line) + 1
            next_idx, next_char = idx + 1, 0
            continue
        avail_for_line = remaining - hdr_cost - 48
        if avail_for_line <= 16:
            if out_lines:
                stopped_early = True
                break
            avail_for_line = max(16, remaining - 48)
        take = min(len(text) - start, max(1, avail_for_line - len(prefix) - 1))
        if take <= 0:
            if out_lines:
                stopped_early = True
                break
            take = 1
        if hdr_cost and (len(header) + 1 < remaining):
            out_lines.append(header)
            last_group = header
            remaining -= hdr_cost
        seg = text[start : start + take]
        tag = f"[slice {start}:{start + take}/{len(text)}] " if (start > 0 or start + take < len(text)) else ""
        line = (prefix + " " if prefix else "") + tag + seg
        out_lines.append(line)
        remaining -= len(line) + 1
        if start + take < len(text):
            next_idx, next_char = idx, start + take
            stopped_early = True
            break
        next_idx, next_char = idx + 1, 0
    if stopped_early or next_idx < len(items):
        cmd = (
            'python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" '
            + (cmd_args + " " if cmd_args else "")
            + f"--offset {next_idx} --char-offset {next_char} --max-chars {cap}"
        )
        out_lines.append(f"# _pagination: has_more=true next_offset={next_idx} next_char_offset={next_char} next_cmd={cmd}")
    sys.stdout.write("".join(l + "\n" for l in out_lines))
    return out_lines


def collect_records_view(d):
    recs = d.get("records") or []
    elig = [r for r in recs if r.get("source_role") in ("prior_literature", "bibliography", "constraint_or_resource_doc")]
    props = [r.get("record_id") for r in recs if r.get("source_role") == "research_proposal"]
    fixtures = d.get("input_fixtures") or []
    items = [
        dict(
            text=f"case_id={d.get('case_id')} records={len(recs)} eligible={len(elig)} proposals={props} fixtures={len(fixtures)}"
        )
    ]
    for r in recs:
        cfl = r.get("conflicts") or []
        cfl_s = ",".join(str(x) for x in cfl) if cfl else "-"
        items.append(
            dict(
                record_id=r.get("record_id"),
                text=(
                    f"{r.get('record_id')} | {r.get('source_id')} | {r.get('source_role')} | "
                    f"{r.get('availability')} | cluster={r.get('study_cluster_id')} | dup={r.get('duplicate_of')} | "
                    f"{r.get('first_anchor')}..{r.get('last_anchor')} | conflicts={cfl_s} | {r.get('path')}"
                ),
            )
        )
    for fx in fixtures:
        items.append(
            dict(
                fixture_id=fx.get("fixture_id"),
                text=f"FIXTURE {fx.get('fixture_id')} ({fx.get('source_id')}): {json.dumps(fx.get('opinion'), ensure_ascii=False)}",
            )
        )
    return items


def inspect(a):
    d = load(a.work / "topic_digest.json")
    records = {r["record_id"]: r for r in d["records"]}
    args = filter_args(a)
    if a.records or getattr(a, 'sources', False):
        items = collect_records_view(d)
        lim = 0 if a.limit < 0 else a.limit
        emit_compact_text(items, a.offset, a.char_offset, lim, a.max_chars, args, group_headers=False)
        TraceLogger(a.work).log("inspect_corpus", items[a.offset : (a.offset + lim if lim > 0 else len(items))], signature(d), vars(a))
        return
    _, items = collect(a)
    if a.evidence:
        ev_items = []
        for l in items:
            rid = l.get("record_id") or ""
            r = records.get(rid) or {}
            _role_tag = {"research_proposal": "proposal", "prior_literature": "prior", "constraint_or_resource_doc": "constraint", "bibliography": "bib"}.get(r.get("source_role"), r.get("source_role"))
            dup = r.get("duplicate_of")
            hdr = f"## {rid}/{l.get('source_id')} [{_role_tag},{r.get('availability')},{r.get('study_cluster_id')}]" + (f" dup={dup}" if dup else "")
            ev_items.append(dict(l, _group_header=hdr, _prefix=str(l.get("anchor") or "")))
        lim = 0 if a.limit < 0 else a.limit
        emit_compact_text(ev_items, a.offset, a.char_offset, lim, a.max_chars, args, group_headers=True)
        TraceLogger(a.work).log("inspect_corpus", items[a.offset : (a.offset + lim if lim > 0 else len(items))], signature(d), vars(a))
        return
    lim = 20 if a.limit < 0 else a.limit
    emit_bounded_slice(items, a.offset, a.char_offset, lim, a.max_chars, args)
    TraceLogger(a.work).log("inspect_corpus", items[a.offset : a.offset + lim], signature(d), vars(a))


if __name__ == "__main__":
    p = cli(inspect, "")
    for k in "source record cluster search".split():
        p.add_argument("--" + k)
    for k in "regex conflicts fixtures references proposals summary records evidence sources".split():
        p.add_argument("--" + k, action="store_true")
    p.add_argument("--limit", type=int, default=-1)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--char-offset", type=int, default=0)
    p.add_argument("--max-chars", type=int, default=3200)
    sys.exit(run(inspect, p))
