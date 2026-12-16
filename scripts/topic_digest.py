"""Build the immutable local evidence inventory and first honest checkpoint."""

from common import *

SKIP = set(
    "rubric criteria weights output_contract examples schema gold scoring evaluation scoring_rules answer_key evaluation_criteria scoring_criteria rubric_items sample_outputs gold_answer expected_output".split()
)
BIB = {".bib", ".ris", ".nbib", ".enw"}
FORMATS = BIB | set(
    ".txt .md .markdown .pdf .docx .htm .html .json .jsonl .yaml .yml .tex .csv .tsv".split()
)
PRO = "research_proposal"
CON = "constraint_or_resource_doc"
LIT = "prior_literature"
FIX = "input_fixture"


def readable(p):
    m = p.stat().st_mode
    return bool(m & 0o444) and (not p.is_dir() or bool(m & 0o111))


def inventory(root, controls, exclude):
    files = {}
    problems = []
    notes = []

    def walk(folder):
        rel = folder.relative_to(root).as_posix()
        try:
            if not readable(folder):
                raise PermissionError
            children = sorted(folder.iterdir())
        except OSError:
            problems.append("unlistable " + rel)
            return
        for p in children:
            k = p.relative_to(root).as_posix()
            if p in controls or k in exclude and k != ".":
                continue
            if p.is_symlink():
                problems.append("symlink skipped " + k)
                continue
            if p.is_dir():
                walk(p)
                continue
            if p.suffix.lower() not in FORMATS:
                notes.append("noise " + k)
                continue
            try:
                if not p.is_file() or not readable(p):
                    raise PermissionError
                files[k] = [p.stat().st_mode & 0o777, hashfile(p)]
            except OSError:
                files[k] = [None, None]
                problems.append("unreadable " + k)

    walk(root)
    return dict(sorted(files.items())), problems, notes


def clean_container(x):
    if isinstance(x, list):
        return [clean_container(i) for i in x]
    if isinstance(x, dict):
        return {k: clean_container(v) for k, v in x.items() if k.lower() not in SKIP}
    return x


def fixture(x):
    keys = [k for k in x if re.match(r"^(reviewer|annotator)[_-]", k, re.I)]
    decisions = [
        x[k]
        for k in keys
        if k.lower() not in ("reviewer_id", "reviewer_name", "annotator_id", "annotator_name")
    ]
    if (
        len(decisions) >= 2
        and not set(x) & {"title", "abstract", "doi", "body"}
        and all(isinstance(v, (dict, list)) for v in decisions)
    ):
        return True
    if (
        len(decisions) >= 2
        and not set(x) & {"title", "doi", "abstract", "body"}
        and all(string(v) for v in decisions)
    ):
        return True
    return (
        len(decisions) >= 2
        and bool(set(x) & {"record_id", "novelty_id", "target", "item_id", "question_id"})
    ) or (bool(keys) and bool(set(x) & {"decision", "opinion", "judgment", "vote"}))


def explicit_role(meta):
    for key in ("source_role", "role", "type"):
        value = string(meta.get(key)).casefold().replace(" ", "_")
        if value in (LIT, PRO, CON, "bibliography"):
            return value
        if value in ("proposal", "research_idea", "research_plan"):
            return PRO
        if value in ("constraint", "constraints", "resource_list", "resource_budget"):
            return CON
        if value in ("literature", "prior_work"):
            return LIT


def role(meta, text, hint=""):
    locked = explicit_role(meta)
    if locked:
        return locked
    title = text.lstrip("#* \n").split("\n")[0]
    label = string(meta.get("source_role") or meta.get("role")) + " " + hint
    header = label + " " + title
    if re.search(r"proposal|research[_ ](?:idea|plan)", label, re.I) or re.match(
        r"(?:research proposal\b|proposal\s*[:：]|待评估|研究提案|开题|立项)", title, re.I
    ):
        return PRO
    if re.search(r"\bproposal\b", title, re.I) and (
        re.match(r"A Proposal for\b", title, re.I)
        or any(meta.get(k) for k in ("author", "authors", "doi", "abstract"))
        or re.search(r"(?im)^[#* \t]*(?:authors?\b|doi\b|abstract\b|references\b|引言|摘要|参考文献)", text)
    ):
        return LIT
    if re.search(r"proposal|research[_ ](?:idea|plan)|开题|立项|提案|选题设想|研究设想", header, re.I):
        return PRO
    if re.search(r"constraints?|resource[_ ](?:list|budget)|设备清单|约束|资源声明|数据声明", header, re.I):
        return CON
    return LIT


def structured(x, key=""):
    if isinstance(x, list):
        for item in x:
            if (
                string(item)
                and re.search("proposal|constraint|resource_list|research_idea", key, re.I)
                and Path(item).suffix.lower() not in FORMATS
            ):
                yield role({}, item, key), {}, item
            else:
                yield from structured(item, key)
    elif isinstance(x, dict):
        if fixture(x):
            yield FIX, x, dump(x)
            return
        if any(
            isinstance(v, (dict, list))
            and k
            in (
                "records",
                "documents",
                "papers",
                "sources",
                "materials",
                "articles",
                "studies",
                "references",
                "items",
                "entries",
                "results",
                "reviewers",
                "opinions",
            )
            for k, v in x.items()
        ):
            for k, v in x.items():
                if isinstance(v, (dict, list)):
                    yield from structured(v, k)
            return
        if (
            set(x) & set("title abstract doi text content body method findings citation".split())
            or (set(x) & {"year", "author"} and not any(isinstance(v, (list, dict)) for v in x.values()))
            or re.search("proposal|constraint|resource_list|research_idea", key, re.I)
            and x
        ):
            yield role(x, string(x.get("title")), key), x, "\n".join(f"{k}: {v}" for k, v in x.items())
            return
        for k, v in x.items():
            if isinstance(v, (dict, list)):
                yield from structured(v, k)
            elif (
                re.search("proposal|constraint|research_idea|resource_list", k, re.I)
                and string(v)
                and not Path(v).suffix.lower() in FORMATS
            ):
                yield role({}, v, k), {}, v


def extract(p, stdlib):
    ext = p.suffix.lower()
    if ext == ".pdf":
        info = extract_pdf(p, stdlib)
        text = "\f".join("\n".join(page) for _, page in info.pop("pages"))
        info.pop("annotations")
        return [(role(info["metadata"], text), info["metadata"], text)], info
    data = p.read_bytes()
    if ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = ET.fromstring(z.read("word/document.xml"))
        text = "\n".join(
            "".join(n.text or "" for n in r.iter() if local(n.tag) == "t")
            for r in xml.iter()
            if local(r.tag) == "p"
        )
        return [(role({}, text), {}, text)], {}
    text, enc, issues = decode_text(data)
    if "nul_bytes" in issues:
        raise ValueError("nul_bytes")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    info = dict(encoding=enc, issues=issues)
    meta = {}
    if ext in BIB:
        if ext == ".bib":
            rows = list(bib_entries(text))
        else:
            rows = [v for _, v in (ris_records(text) if ext == ".ris" else tagged_records(text, ext))]
        result = []
        for r in rows:
            original = "\n".join(f"{k}: {v}" for k, v in r.items())
            if r.get("file"):
                r["attachments"] = [
                    re.sub(r":(?:application/[\w.+-]+|PDF)$", "", v, flags=re.I).split(":")[-1]
                    for v in r["file"].split(";")
                ]
            result.append(("bibliography", r, original))
        return result, info
    if ext in (".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml"):
        if ext == ".json":
            x = json.loads(text)
        elif ext == ".jsonl":
            x = [json.loads(l) for l in text.splitlines() if l.strip()]
        elif ext in (".csv", ".tsv"):
            x = list(csv.DictReader(io.StringIO(text), delimiter="," if ext == ".csv" else "\t"))
        else:
            x = yaml(text)
        return list(structured(clean_container(x))), info
    if ext in (".htm", ".html"):
        parser = Article()
        parser.feed(text)
        text = "".join(parser.items)
    if ext in (".md", ".markdown"):
        front = re.match(r"^---\n(.*?)\n---(?:\n|$)", text, re.S)
        if front:
            meta = obj(yaml(front[1]))
            text = "\n" * front[0].count("\n") + text[front.end() :]
        text = "\n".join(prose_lines(text))
    if ext == ".tex":
        text = re.sub(r"\\(?:sub)*section\*?\{([^}]+)\}", r"# \1", text)
    header = "\n".join(text.strip().splitlines()[:12])
    for key, v in re.findall(
        r"(?im)^(title|authors?|year|type|study_id|dataset|doi|arxiv|source_role|role)\s*[:：]\s*(.+)$", header
    ):
        meta.setdefault(key.lower(), v.strip())
    identifiers(header, meta)
    return [(role(meta, text), meta, text)], info


def cluster(records):
    seen = {}
    titles = {}

    def norm(x):
        return re.sub(r"[\W_]+", "", normalize(str(x)).casefold())

    def union(a, b):
        if a == b:
            return
        for r in records:
            if r.get("study_cluster_id") == a:
                r["study_cluster_id"] = b

    for i, r in enumerate(records, 1):
        m = r["metadata"]
        r.update(study_cluster_id=f"C{i:02}", duplicate_of=None, dedup_level=None)
        if r["source_role"] in (PRO, CON):
            continue
        keys = [(1, r["sha256"])]
        doi = re.sub(r"^https?://(?:dx\.)?doi.org/", "", string(m.get("doi")).lower())
        arxiv = re.sub(r"v\d+$", "", string(m.get("arxiv") or m.get("eprint")).lower())
        if doi:
            keys.append((2, "doi" + doi))
        if arxiv:
            keys.append((2, "arxiv" + arxiv))
        authors = m.get("author") or m.get("authors") or ""
        author = norm(authors[0] if isinstance(authors, list) else re.split(r" and |;", str(authors))[0])
        title = norm(m.get("title") or "")
        year = re.search(r"(?:19|20)\d{2}", str(m.get("year")))
        if title and author and year:
            y = int(year[0])
            for yy in (y, y - 1, y + 1):
                if (title, author, yy) in titles:
                    keys.append((3, titles[title, author, yy]))
            titles[title, author, y] = r["record_id"]
            keys.append((3, r["record_id"]))
        for key in ("study_id", "dataset", "series_id"):
            if m.get(key):
                keys.append((4, key + norm(m[key])))
        for k in keys:
            other = seen.setdefault(k, r)
            if other is r:
                continue
            union(r["study_cluster_id"], other["study_cluster_id"])
            if not r["dedup_level"]:
                r["dedup_level"] = "L" + str(k[0])
                if k[0] < 4:
                    r["duplicate_of"] = other["duplicate_of"] or other["record_id"]
            for field in ("year", "type"):
                a, b = m.get(field), other["metadata"].get(field)
                if k[0] < 4 and a and b and str(a) != str(b):
                    r["conflicts"].append(f"{field} {a} vs {b}")


def build(a):
    root = a.input.resolve()
    case = a.case.resolve()
    task = (a.task or root / "task.md").resolve()
    controls = [case, task]
    errors = []
    notes = []
    try:
        if not readable(case):
            raise PermissionError
        data = obj(load(case))
    except (OSError, ValueError):
        data = {}
        errors.append("case unreadable")
    cid = data.get("case_id")
    if cid is None:
        errors.append("case_id missing")
    contract = discover_output_contract(data, notes)
    early = dict(
        case_id=cid,
        status="partial",
        sources=[],
        uncertainty=["盘点中，未完成评估"],
        change_records=["盘点启动"],
    )
    set_status_alias(early, contract, True)
    write(a.output / "result.json", early)
    files, problems, noise = inventory(root, controls, set(a.exclude))
    errors += problems
    notes += noise
    sources = []
    records = []
    chunks = []
    fixtures = []
    summary = ["# 本地材料与可用边界"]
    annotations = {}
    embedded = clean_container(data)

    def index_metadata(x):
        if isinstance(x, list):
            for item in x:
                index_metadata(item)
        elif isinstance(x, dict):
            for k in ("file", "path", "file_path", "source_path", "filename"):
                name = string(x.get(k))
                if not name:
                    continue
                matches = [
                    path
                    for path in files
                    if path == name or Path(path).name == name or str(root / path) == name
                ]
                if len(matches) == 1:
                    annotations[matches[0]] = x
            for v in x.values():
                index_metadata(v)

    index_metadata(embedded)

    def add(path, items, info, sha):
        sid = f"S{len(sources)+1:02}"
        declared = annotations.get(path) or {}
        declared_role = explicit_role(declared)
        if declared_role and len(items) == 1:
            guessed, metadata, body = items[0]
            if guessed not in (FIX, "bibliography") and not explicit_role(metadata):
                items = [(declared_role, metadata, body)]
        roles = unique(t for t, _, _ in items)
        source = dict(
            source_id=sid,
            path=path,
            source_role=roles[0] if len(roles) == 1 else "container",
            sha256=sha,
            **info,
        )
        sources.append(source)
        if info.get("status") and info["status"] != "ok":
            errors.append(info["status"] + " " + path)
        for issue in info.get("issues") or []:
            notes.append(issue + " " + path)
        base = 0
        for t, m, text in items:
            if t == FIX:
                fixtures.append(dict(fixture_id=f"F{len(fixtures)+1:02}", source_id=sid, opinion=m))
                continue
            if not text.strip():
                errors.append("empty " + path)
                continue
            rid = f"R{len(records)+1:02}"
            seg = list(segments(sid, "\n" * base + text))
            base += text.count("\n") + 1
            for line in seg:
                line.update(source_id=sid, source_role=t, record_id=rid)
            chunks.extend(seg)
            start, full, _ = body_structure(seg)
            abstract = bool(m.get("abstract") or any(ABSTRACT_LABEL.match(l["text"]) for l in seg))
            prose = [
                l
                for l in seg
                if not l["in_references"]
                and not re.match(
                    r"^(?:title|year|author[s]?|doi|type|arxiv|source_role|venue|keywords|journal|id|url)\s*[:：]",
                    l["text"],
                    re.I,
                )
            ]
            body_length = sum(len(l["text"]) for l in prose)
            explicit = any(
                re.fullmatch(r"[#* ]*(?:Full Text|正文)[#* :：]*", l["text"], re.I) for l in prose
            )
            level = (
                "fulltext"
                if full
                or t != "bibliography"
                and (
                    (explicit and len(prose) > 1) or not abstract and (body_length > 150 or t in (PRO, CON))
                )
                else "abstract_only" if abstract else "metadata_only"
            )
            conflicts = []
            for key, val in re.findall(
                r"(?im)^(Year|Type|Publication Year|年份|类型)\s*[:：]\s*([^\n]+)",
                "\n".join(text.strip().splitlines()[:12]),
            ):
                v = m.get("year" if key.lower() in ("year", "publication year", "年份") else "type")
                if v and str(v).lower() != val.strip().lower():
                    conflicts.append(key + " " + str(v) + " vs " + val)
            for field in ("year", "type", "publication_year", "publication_type"):
                real = m.get(field.split("_")[-1])
                label = declared.get(field)
                if real and label and str(real).casefold() != str(label).casefold():
                    conflicts.append(f"{field} {label} vs {real}")
            if full and (declared.get("availability") or m.get("availability")) in [
                "abstract_only",
                "metadata_only",
            ]:
                conflicts.append("body overrides availability")
            records.append(
                dict(
                    record_id=rid,
                    source_id=sid,
                    path=path,
                    source_role=t,
                    metadata=m,
                    availability=level,
                    conflicts=conflicts,
                    sha256=sha if len(items) == 1 and sha else digest(text.encode()),
                    first_anchor=seg[0]["anchor"],
                    last_anchor=seg[-1]["anchor"],
                )
            )
            summary.append(
                f"## {rid} {sid} {path} {t} {level}\n"
                + "\n".join(
                    l["anchor"] + " " + l["text"][:250]
                    for l in seg[: 12 if t == PRO else 5]
                    if not l["in_references"]
                )
            )

    for path, (_, sha) in sorted(
        files.items(), key=lambda item: (Path(item[0]).suffix.lower() in (".json", ".jsonl"), item[0])
    ):
        if sum(Path(k).name == Path(path).name for k in files) > 1:
            notes.append("basename_collision " + path + " " + digest(path.encode())[:8])
        items = []
        info = {}
        if sha:
            try:
                items, info = extract(root / path, a.stdlib_only)
            except Exception as exc:
                errors.append("parse_error " + path + " " + str(exc)[:100])
        if not items and sha:
            (errors if Path(path).suffix.lower() in BIB else notes).append("no evidence rows " + path)
        add(path, items, info, sha)
    embedded = clean_container(data)
    for k, v in embedded.items():
        if k in (
            "sources",
            "records",
            "materials",
            "documents",
            "papers",
            "proposal",
            "research_proposal",
            "research_idea",
            "constraints",
            "reviewer_opinions",
        ):
            items = [item for item in structured({k: v}) if item[1] not in annotations.values()]
            if items:
                add("case.json#" + k, items, {}, None)

    def paths(x, key=""):
        if isinstance(x, dict):
            for k, v in x.items():
                yield from paths(v, k)
        elif isinstance(x, list):
            for v in x:
                yield from paths(v, key)
        elif (
            isinstance(x, str)
            and key in ("sources", "materials", "file", "path", "file_path", "source_path", "documents")
            and Path(x).suffix.lower() in FORMATS
            and len(x) < 512
            and "://" not in x
        ):
            yield x

    for name in paths(embedded):
        if name not in files and not any(Path(k).name == name or str(root / k) == name for k in files):
            errors.append("missing " + name)
    if not records:
        errors.append("no usable records")
    cluster(records)
    for r in records:
        if r["conflicts"]:
            notes.append("metadata_conflict " + r["record_id"] + " " + str(r["conflicts"]))
    if not task.exists() or not readable(task):
        errors.append("missing or unreadable task")
    d = dict(
        case_id=cid,
        root=str(root),
        case=str(case),
        task=str(task),
        case_sha256=hashfile(case) if case.exists() and readable(case) else None,
        task_sha256=hashfile(task) if task.exists() and readable(task) else None,
        inventory=files,
        exclude=a.exclude,
        sources=sources,
        records=records,
        input_fixtures=fixtures,
        blocking_issues=unique(errors),
        advisory_issues=unique(notes),
        chunks_sha256=digest(lines(chunks).encode()),
        control=[dict(path=str(x), source_role="control") for x in controls],
    )
    summary += (
        ["## 去重与研究簇"]
        + [
            f"{r['record_id']} {r['study_cluster_id']} {r['dedup_level']} → {r['duplicate_of']}"
            for r in records
        ]
        + ["## 意见夹具（禁止引用）", dump(fixtures), "## 缺失或失败", *errors, "## 提醒", *notes]
    )
    write(a.work / "topic_digest.json", d)
    write(a.work / "chunks.jsonl", lines(chunks))
    write(a.work / "topic_summary.md", "\n".join(summary))
    early.update(sources=sources, uncertainty=early["uncertainty"] + errors + notes)
    write(a.output / "result.json", early)
    TraceLogger(a.work).log("topic_digest", d, signature([files, d["case_sha256"], d["task_sha256"]]))
    print(len(records), "records", errors, notes)
    return 2 if not records else 0


if __name__ == "__main__":
    p = cli(build, "input case output")
    p.add_argument("--task", type=Path)
    p.add_argument("--exclude", nargs="*", default=[])
    p.add_argument("--stdlib-only", action="store_true")
    sys.exit(run(build, p))
