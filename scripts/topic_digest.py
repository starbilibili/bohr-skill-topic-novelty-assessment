"""Build the immutable local evidence inventory and first honest checkpoint."""

from common import *

SKIP = set(
    "rubric criteria weights output_contract examples schema gold scoring evaluation scoring_rules answer_key evaluation_criteria scoring_criteria rubric_items sample_outputs gold_answer expected_output".split()
)
BIB = {".bib", ".ris", ".nbib", ".enw"}
FORMATS = BIB | set(
    ".txt .text .md .markdown .pdf .docx .htm .html .xml .nxml .json .jsonl .yaml .yml .tex .csv .tsv .tab".split()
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
                is_extless_text = False
                if not p.suffix and p.is_file() and readable(p):
                    try:
                        head = p.open("rb").read(2048)
                        if head and b"\0" not in head and p.stat().st_size <= 2_000_000:
                            is_extless_text = True
                    except OSError:
                        pass
                if not is_extless_text:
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
        def _fmt_val(val):
            if isinstance(val, list):
                return "; ".join(_fmt_val(z) for z in val if string(z) or isinstance(z, (int, float, dict)))
            if isinstance(val, dict):
                return "; ".join(f"{dk}={_fmt_val(dv)}" for dk, dv in val.items() if dv not in (None, "", [], {}))
            return str(val)

        non_empty_scalars = sum(
            1 for k, v in x.items() if k is not None and not isinstance(v, (list, dict)) and string(v)
        )
        if (
            set(x) & set("title abstract doi text content body method findings citation".split())
            or (set(x) & {"year", "author"} and not any(isinstance(v, (list, dict)) for v in x.values()))
            or (re.search("proposal|constraint|resource_list|research_idea", key, re.I) and x)
            or (non_empty_scalars >= 2 and not any(isinstance(v, (list, dict)) for v in x.values()))
        ):
            clean_meta = {str(k): v for k, v in x.items() if k is not None}
            body_txt = "\n".join(f"{k}: {_fmt_val(v)}" for k, v in clean_meta.items() if v not in (None, ""))
            yield role(clean_meta, string(clean_meta.get("title")), key), clean_meta, body_txt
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
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    info = dict(encoding=enc, issues=issues)
    meta = {}
    if ext in BIB:
        if ext == ".bib":
            rows = list(bib_entries(text))
        else:
            rows = [v for _, v in (ris_records(text) if ext == ".ris" else tagged_records(text, ext))]
        result = []
        for r in rows:
            if r.get("year") and not re.fullmatch(r"(?:19|20)\d{2}", string(r.get("year"))):
                ym = re.search(r"(19|20)\d{2}", string(r.get("year")))
                if ym:
                    r.setdefault("raw_date", string(r.get("year")))
                    r["year"] = ym[0]
            original = "\n".join(f"{k}: {v}" for k, v in r.items())
            if r.get("file"):
                r["attachments"] = [
                    re.sub(r":(?:application/[\w.+-]+|PDF)$", "", v, flags=re.I).split(":")[-1]
                    for v in r["file"].split(";")
                ]
            result.append(("bibliography", r, original))
        return result, info
    if ext in (".csv", ".tsv", ".tab", ".json", ".jsonl", ".yaml", ".yml"):
        if ext == ".json":
            x = json.loads(text, parse_constant=lambda _c: None)
        elif ext == ".jsonl":
            x = []
            for ln in text.splitlines():
                if not ln.strip():
                    continue
                try:
                    x.append(json.loads(ln, parse_constant=lambda _c: None))
                except ValueError:
                    issues.append("jsonl_malformed_line")
        elif ext in (".csv", ".tsv", ".tab"):
            csv_txt = text
            delim = "\t" if ext in (".tsv", ".tab") else ","
            first_ln = csv_txt.split("\n", 1)[0].strip()
            if first_ln.lower().startswith("sep=") and len(first_ln) == 5:
                delim = first_ln[4]
                csv_txt = csv_txt.split("\n", 1)[1] if "\n" in csv_txt else ""
            elif ext == ".csv":
                sample = "\n".join(csv_txt.splitlines()[:5])
                try:
                    delim = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
                except csv.Error:
                    pass
            x = [
                {k: v for k, v in row.items() if k is not None}
                for row in csv.DictReader(io.StringIO(csv_txt), delimiter=delim)
                if any(string(v) for k, v in row.items() if k is not None)
            ]
        else:
            x = yaml(text)
        return list(structured(clean_container(x))), info
    if ext in (".htm", ".html"):
        parser = Article()
        parser.feed(text)
        text = "".join(parser.items)
    if ext in (".xml", ".nxml"):
        try:
            root_xml = ET.fromstring(text)
            text = "\n".join(t.strip() for t in root_xml.itertext() if t and t.strip())
        except ET.ParseError:
            text = re.sub(r"<[^>]+>", " ", text)
    if ext in (".md", ".markdown"):
        front = re.match(r"^---\n(.*?)\n---(?:\n|$)", text, re.S)
        if front:
            meta = obj(yaml(front[1]))
            text = "\n" * front[0].count("\n") + text[front.end() :]
        text = "\n".join(prose_lines(text))
    if ext == ".tex":
        text = re.sub(r"\\(?:sub)*section\*?\{([^}]+)\}", r"# \1", text)
    header = "\n".join(text.strip().splitlines()[:25])
    for key, v in re.findall(
        r"(?im)^(title|authors?|year|publication_year|pub_year|date|type|study_id|dataset|doi|arxiv|journal|source_role|role)\s*[:：]\s*(.+)$", header
    ):
        kl = key.lower()
        if kl in ("publication_year", "pub_year", "date"):
            ym = re.search(r"(?:19|20)\d{2}", v)
            if ym:
                meta.setdefault("year", ym[0])
        else:
            meta.setdefault(kl, v.strip())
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
    early = None
    if not result_is_rich(a.output / "result.json"):
        early = schema_valid_partial(
            cid, contract, uncertainty=["盘点中，未完成评估"], change_records=["盘点启动"]
        )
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
            for k in ("file", "path", "file_path", "source_path", "filename", "proposal_path", "supplement_path", "constraint_path"):
                name = string(x.get(k))
                if not name:
                    continue
                matches = [
                    path
                    for path in files
                    if path == name or Path(path).name == name or str(root / path) == name
                ]
                if len(matches) == 1:
                    ann = dict(x)
                    if k == "proposal_path" and not explicit_role(ann):
                        ann["source_role"] = PRO
                    annotations[matches[0]] = ann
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
                    (explicit and len(prose) > 1)
                    or not abstract and (body_length > 150 or (body_length >= 80 and len(prose) >= 2) or t in (PRO, CON))
                )
                else "abstract_only" if abstract else "metadata_only"
            )
            conflicts = []
            def _norm_meta_cmp(field_name, a_val, b_val):
                sa, sb = str(a_val).strip(), str(b_val).strip()
                if field_name.endswith("year"):
                    ya = re.search(r"(?:19|20)\d{2}", sa)
                    yb = re.search(r"(?:19|20)\d{2}", sb)
                    if ya and yb:
                        return ya[0] == yb[0]
                return sa.casefold() == sb.casefold()
            for key, val in re.findall(
                r"(?im)^(Year|Type|Publication Year|年份|类型)\s*[:：]\s*([^\n]+)",
                "\n".join(text.strip().splitlines()[:25]),
            ):
                fn = "year" if key.lower() in ("year", "publication year", "年份") else "type"
                v = m.get(fn)
                if v and not _norm_meta_cmp(fn, v, val):
                    conflicts.append(key + " " + str(v) + " vs " + val)
            for field in ("year", "type", "publication_year", "publication_type"):
                real = m.get(field.split("_")[-1])
                label = declared.get(field)
                if real and label and not _norm_meta_cmp(field, label, real):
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
            and key
            in ("sources", "materials", "file", "path", "file_path", "source_path", "documents", "proposal_path")
            and (Path(x).suffix.lower() in FORMATS or x in files or any(Path(k).name == x for k in files))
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
        + [
            "## 意见夹具（禁止引用）",
            *(
                [
                    f"- {f['fixture_id']} ({f['source_id']}): "
                    + " · ".join(f"{k}={v}" for k, v in obj(f.get("opinion")).items())
                    for f in fixtures
                ]
                or ["- 无"]
            ),
            "## 缺失或失败",
            *errors,
            "## 提醒",
            *notes,
        ]
    )
    write(a.work / "topic_digest.json", d)
    write(a.work / "chunks.json", chunks)
    write(a.work / "topic_summary.md", "\n".join(summary))
    task_text = ""
    if task.exists() and readable(task):
        task_text = decode_text(task.read_bytes())[0]
    build_skeletons(a.work, d, task_text)
    if early is not None and not result_is_rich(a.output / "result.json"):
        if isinstance(early.get("uncertainty"), list):
            early["uncertainty"] = unique(early["uncertainty"] + errors + notes)
        if "sources" in properties(contract) or not closed(contract):
            early["sources"] = sources
        write(a.output / "result.json", early)
    pending = [e for e in validate_against_contract(early or {}, contract, []) if "minItems" in e]
    write_partial_diagnostics(
        a.work,
        dict(
            case_id=cid,
            stage="inventory",
            status="partial",
            pipeline_status="inventory",
            blocking_issues=unique(errors),
            advisory_issues=unique(notes),
            pending_required_fields=pending,
            uncomputed_required_fields=pending,
            bootstrap_only=False,
            bootstrap_placeholder_only=not result_is_rich(a.output / "result.json"),
            next_action="复制三套 *_skeleton.json 为工作文件并填实全部空槽",
        ),
    )
    TraceLogger(a.work).log("topic_digest", d, signature([files, d["case_sha256"], d["task_sha256"]]))
    view = dict(
        records=len(records),
        sources=len(sources),
        fixtures=len(fixtures),
        blocking_count=len(errors),
        blocking_issues=unique(errors)[a.offset : a.offset + a.limit],
        advisory_count=len(notes),
        advisory_issues=unique(notes)[a.offset : a.offset + a.limit],
    )
    if a.summary:
        view["roles"] = {
            role_name: sum(r["source_role"] == role_name for r in records)
            for role_name in unique(r["source_role"] for r in records)
        }
    print(bounded_json(view, max_chars=a.max_chars, trim_list_keys=("blocking_issues", "advisory_issues"), full_path_hint=str(a.work / "topic_digest.json")))
    return 2 if not records else 0


def build_skeletons(w, d, task_text=""):
    records = docs(d, "records")
    eligible = [
        r
        for r in records
        if r.get("source_role") in ("prior_literature", "bibliography", "constraint_or_resource_doc")
    ]
    proposals = [r for r in records if r.get("source_role") == "research_proposal"]
    cell = lambda: dict(value="", reported_status="", anchor="", quote="")
    protocol = dict(
        _skeleton_guide=dict(
            proposal_records=[r["record_id"] for r in proposals],
            proposal_source_ids=[r["source_id"] for r in proposals],
            has_proposal_material=bool(proposals),
            optional_question_fields=["proposal_source_id"],
            local_search_subquestion_example=dict(subquestion="Q01", depends_on=[], queries=["keyword", "fail|negative|局限"]),
            note="复制为 topic_protocol.json 后填实全部空槽；local_search_subquestions[].subquestion 仅填 ^Q\\d+$ 编号如 Q01（勿写文字）；有提案时可省略 proposal_source_id 或填 Sxx（如 S01，勿填 Rxx）；仅无提案材料时 proposal_anchor 与 proposal_source_id 同填 derived_from_task_prompt。",
        ),
        original_topic="",
        local_corpus_only=True,
        testable_questions=[
            dict(
                question_id="TQ01",
                framework="",
                research_subject="",
                key_variables_or_intervention="",
                comparator_baseline="",
                expected_direction="",
                falsification_criteria="",
                observable_metrics=[],
                proposal_anchor="",
                proposal_quote="",
            )
        ],
        prospective_protocol=[
            dict(
                strategy_id=f"DB{i:02}",
                database="",
                fields=[],
                query_string="",
                boolean_blocks=[
                    dict(concept="", controlled_terms=[], synonyms=[], field_tag="", intent="")
                ],
                time_window="",
                languages=[],
                executed=False,
                hits=None,
                execution_note="",
                recall_risk_note="",
            )
            for i in (1, 2)
        ],
        eligibility_criteria=dict(
            criteria_version="v1.0",
            inclusion_clauses=[dict(clause_id="I1", rule="")],
            exclusion_clauses=[dict(clause_id="E1", rule="", priority=1)],
            precedence_and_conflict_rules="",
            criteria_changelog=[],
        ),
        local_search_subquestions=[dict(subquestion="Q01", depends_on=[], queries=[])],
    )
    matrix = dict(
        _skeleton_guide=dict(
            eligible_records=[
                {
                    k: r.get(k)
                    for k in (
                        "record_id",
                        "source_id",
                        "path",
                        "source_role",
                        "availability",
                        "study_cluster_id",
                        "duplicate_of",
                        "conflicts",
                    )
                }
                for r in eligible
            ],
            input_fixtures=arr(d.get("input_fixtures")),
            contradictory_evidence_template=dict(
                record_id="Rxx",
                target_question_or_assumption="NOV02 (若填 fixture_ids 须与对应 opinion.novelty_id 一致)",
                counter_claim="",
                anchor="Sxx:p1:l1",
                quote="",
                handling_and_tradeoff="",
                fixture_ids=["F01"],
                arbitration="仲裁结论与依据",
            ),
            note="复制为 prior_work_matrix.json；从 protocol.json 抄 criteria_version 与 criteria_sha256；r1=exclude 时 r2=not_applicable，分歧填 arbitration；若 input_fixtures 非空须在 contradictory_evidence 填 fixture_ids、匹配的 target_question_or_assumption 与 arbitration；被排除记录的比较空槽可保留空态或删去。",
        ),
        criteria_version="",
        criteria_sha256="",
        review_mode="dual_perspective_agent",
        screening=[
            dict(
                record_id=r["record_id"],
                r1="",
                r2="",
                clause_ids=[],
                perspective_a="",
                perspective_b="",
                reason="",
            )
            for r in eligible
        ],
        prior_work_comparisons=[
            dict(
                record_id=r["record_id"],
                evidence_polarity="",
                polarity_rationale=dict(reason="", anchor="", quote=""),
                **{
                    dim: (
                        dict(cell(), is_directly_comparable=False, non_comparability_reasons=[])
                        if dim == DIMS[-1]
                        else cell()
                    )
                    for dim in DIMS
                },
            )
            for r in eligible
        ],
        contradictory_evidence=[],
        uncertainty=[],
    )
    novelty = dict(
        _skeleton_guide=dict(
            novelty_types=sorted(TAX["allowed_verdicts"]),
            verdicts=sorted({*TAX["allowed_verdicts"].values(), "unverified_beyond_local_corpus"}),
            pair_coverage_verdicts=TAX["pair_coverage"],
            criticality=["critical", "important", "supporting"],
            strength=["low", "moderate", "high"],
            feasibility_verdicts=list(TAX["decision_order"].values()),
            item_templates=dict(
                closest_prior_works=dict(
                    prior_record_id="R02",
                    overlap_or_similarity="",
                    prior_similarity_anchor="S02:p1:l1",
                    prior_similarity_quote="",
                    proposal_anchor="S01:p1:l1",
                    proposal_quote="",
                    claimed_delta="",
                    unresolved_limitations="",
                    pair_coverage_verdict="partially_covered",
                ),
                evidence=dict(source_id="S01", anchor="S01:p1:l1", quote=""),
                failure_risks=dict(risk_id="R01", precondition_ids=["P01"], trigger_condition="", consequence="", mitigation_or_stop_rule=""),
                citations=dict(source_id="S02", anchor="S02:p1:l1", quote=""),
                conflicts=dict(conflict_id="CF01", left="C03", right="C04", counter_record_id="R05", cause="", quality_tradeoff="", residual_uncertainty=""),
                gaps=dict(gap_id="G01", subquestion="Q01", query="", anchor="S05:p1:l1", quote="", missing="", boundary="", next_test=""),
            ),
            note="复制为 novelty_feasibility.json；proposal_source_id 填 Sxx（勿填 Rxx）；failure_risks[].risk_id 仅填 R01/R02（^R\\d+$ 勿填 FR01）；conflicts 需 left/right 两个 claim_id 与 counter_record_id；gaps 需真实 subquestion/query 与局限或排除引句；failure_risks 覆盖全部未证实条件。",
        ),
        novelty_claims=[
            dict(
                novelty_id="NOV01",
                statement="",
                proposal_source_id="",
                proposal_anchor="",
                proposal_quote="",
                coverage_boundary="",
                claimed_novelty_type="",
                audited_novelty_type="",
                novelty_verdict="",
                closest_prior_works=[],
            )
        ],
        feasibility_preconditions=[
            dict(
                precondition_id=f"P{i:02}",
                dimension=dim,
                statement="",
                criticality="",
                status="",
                evidence=[],
            )
            for i, dim in enumerate(TAX["dimensions"], 1)
        ],
        feasibility_assessment=dict(
            feasibility_verdict="", pending_verification_gates=[], blocking_precondition_ids=[]
        ),
        failure_risks=[],
        claims=[
            dict(claim_id=f"C{i:02}", dimension=dim, kind="", strength="", text="", citations=[])
            for i, dim in enumerate(TAX["claim_dimensions"], 1)
        ],
        conflicts=[],
        gaps=[],
        uncertainty=[],
    )
    skeletons = (
        ("topic_protocol_skeleton", protocol),
        ("prior_work_matrix_skeleton", matrix),
        ("novelty_feasibility_skeleton", novelty),
    )
    for name, payload in skeletons:
        write(w / (name + ".json"), payload)
    hints = dict(
        case_id=d.get("case_id"),
        proposal_records=[r["record_id"] for r in proposals],
        has_proposal_material=bool(proposals),
        eligible_records=[
            {
                k: r.get(k)
                for k in (
                    "record_id",
                    "source_id",
                    "path",
                    "source_role",
                    "availability",
                    "study_cluster_id",
                    "duplicate_of",
                    "conflicts",
                    "first_anchor",
                    "last_anchor",
                )
            }
            for r in eligible
        ],
        input_fixtures=arr(d.get("input_fixtures")),
        allowed_enums=dict(
            frameworks=TAX["frameworks"],
            screening_decisions=["include", "exclude", "not_applicable"],
            reported_status=["reported", "not_reported_in_source"],
            comparison_dims=TAX["comparison"],
            polarity=TAX["polarity"],
            claim_kind=TAX["kind"],
            claim_dimensions=TAX["claim_dimensions"],
            strength=["low", "moderate", "high"],
            criticality=["critical", "important", "supporting"],
            novelty_types=sorted(TAX["allowed_verdicts"]),
            allowed_verdicts=TAX["allowed_verdicts"],
            novelty_verdicts=sorted({*TAX["allowed_verdicts"].values(), "unverified_beyond_local_corpus"}),
            pair_coverage_verdicts=TAX["pair_coverage"],
            feasibility_dimensions=TAX["dimensions"],
            feasibility_states=TAX["states"],
            feasibility_verdicts=list(TAX["decision_order"].values()),
            feasibility_decision_order=TAX["decision_order"],
        ),
        item_templates=dict(
            testable_question=protocol["testable_questions"][0],
            local_search_subquestion=dict(subquestion="Q01", depends_on=[], queries=["keyword", "fail|negative|局限"]),
            screening=dict(record_id="R02", r1="include", r2="include", clause_ids=["I1"], perspective_a="include", perspective_b="include", reason="...", arbitration="仅分歧或边界时必填"),
            reported_cell=dict(value="...", reported_status="reported", anchor="S02:p1:l1", quote="逐字非参考区正文"),
            missing_cell=dict(value="not_reported_in_source", reported_status="not_reported_in_source", not_reported_impact="说明如何限制比较"),
            limitations_cell=dict(value="...", reported_status="reported", anchor="S02:p1:l1", quote="...", is_directly_comparable=False, non_comparability_reasons=["..."]),
            contradictory_evidence=matrix["_skeleton_guide"]["contradictory_evidence_template"],
            closest_prior_works=novelty["_skeleton_guide"]["item_templates"]["closest_prior_works"],
            feasibility_evidence=novelty["_skeleton_guide"]["item_templates"]["evidence"],
            failure_risks=novelty["_skeleton_guide"]["item_templates"]["failure_risks"],
            claim_citations=novelty["_skeleton_guide"]["item_templates"]["citations"],
            conflicts=novelty["_skeleton_guide"]["item_templates"]["conflicts"],
            gaps=novelty["_skeleton_guide"]["item_templates"]["gaps"],
        ),
        rules_summary=dict(
            minimum_databases=RULE["minimum_databases"],
            prospective=RULE["prospective"],
            no_proposal_sentinel="无提案材料时 proposal_anchor 与 proposal_source_id 同填 derived_from_task_prompt",
            anti_placeholder="严禁保留 TODO/TBD/placeholder/待填/占位符",
            non_references_quote="引句必须逐字来自非参考区正文（in_references=false）",
            fixture_rule="若 input_fixtures 非空，须在 contradictory_evidence 某条设置 fixture_ids=['Fxx']、target_question_or_assumption=opinion.novelty_id 并写 arbitration",
            prose_number_rule="非引句散文（screening.reason、contradictory_evidence、claims、uncertainty）中的数字须源自该记录/比较引句或漏斗计数",
            contradictory_empty_rule="若无反例须填 no_contradictory_evidence_reason、counter_queries 及范围不确定性声明",
        ),
        skeleton_files=[name + ".json" for name, _ in skeletons],
    )
    write(w / "skeleton_hints.json", hints)
    return [name for name, _ in skeletons]


def bootstrap(a):
    ensure_dir(a.work)
    ensure_dir(a.output)
    root = a.input
    issues = []
    top = []
    try:
        input_readable = root.is_dir() and readable(root)
    except OSError:
        input_readable = False
    if input_readable:
        try:
            top = sorted(p.name for p in root.iterdir())[:40]
        except OSError:
            input_readable = False
            issues.append("unlistable input")
    else:
        issues.append("unreadable or missing input")
    def safe_file(p):
        try:
            return p.is_file() and readable(p)
        except OSError:
            return False

    data = {}
    if safe_file(a.case):
        try:
            data = obj(load(a.case))
            case_status = "ok"
        except ValueError:
            case_status = "corrupt_json"
            issues.append("case corrupt_json")
        except OSError:
            case_status = "missing_or_unreadable"
            issues.append("case missing_or_unreadable")
    else:
        case_status = "missing_or_unreadable"
        issues.append("case missing_or_unreadable")
    task = a.task or root / "task.md"
    task_status = "ok" if safe_file(task) else "missing_or_unreadable"
    if task_status != "ok":
        issues.append("task missing_or_unreadable")
    cid = data.get("case_id")
    notes = []
    contract = discover_output_contract(data, notes)
    scan = dict(
        version=VERSION,
        stage="bootstrap",
        root=str(root),
        case=str(a.case),
        task=str(task),
        case_id=cid,
        case_status=case_status,
        task_status=task_status,
        input_readable=input_readable,
        top_entries=top,
        blocking_issues=issues,
        advisory_issues=notes,
        timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    write(a.work / "scan_bootstrap.json", scan)
    write_partial_diagnostics(
        a.work,
        dict(
            case_id=cid,
            stage="bootstrap",
            status="partial",
            pipeline_status="bootstrapped",
            blocking_issues=issues,
            pending_required_fields=[],
            uncomputed_required_fields=[],
            bootstrap_only=True,
            bootstrap_placeholder_only=not result_is_rich(a.output / "result.json"),
            next_action="修复输入可读性后运行 Step 1 全量盘点并填写三套骨架",
        ),
    )
    build_skeletons(a.work, dict(case_id=cid, records=[], input_fixtures=[]))
    if not result_is_rich(a.output / "result.json"):
        write(
            a.output / "result.json",
            schema_valid_partial(
                cid,
                contract,
                uncertainty=["bootstrap 盘点中，未完成评估"],
                change_records=["bootstrap 启动"],
            ),
        )
    if not (a.output / "final_reply_brief.md").is_file() or not result_is_rich(a.output / "result.json"):
        boot_brief = render_brief(
            [f"# {cid or 'unspecified'}", "状态: partial | 门禁: pending", "阶段: bootstrap | 待盘点并填写三套骨架"],
            [],
            [
                "不确定性/阻断: " + (issues[0] if issues else "盘点尚未完成"),
                "产物: result.json, report.md, prior_work_matrix.csv, novelty_feasibility_matrix.csv, tool_trace.json, final_reply_brief.md",
            ],
        )
        write(a.output / "final_reply_brief.md", boot_brief)
    print(bounded_json(scan, max_chars=a.max_chars, full_path_hint=str(a.work / "scan_bootstrap.json")))
    return 2 if issues else 0


def inspect_input(a):
    task = a.task or a.input / "task.md"
    task_text = ""
    case_text = ""
    cid = None
    def safe_read(p):
        try:
            if p.is_file() and readable(p):
                return decode_text(p.read_bytes())[0]
        except OSError:
            pass
        return ""

    task_text = safe_read(task)
    raw = safe_read(a.case)
    if raw:
        case_text = raw
        try:
            cid = obj(json.loads(raw)).get("case_id")
        except ValueError:
            pass
    marker = "\n@@CASE@@\n"
    full = task_text + marker + case_text
    budget = a.max_chars - 300 if a.max_chars > 0 else len(full)
    offset = max(0, a.offset)
    piece = full[offset : offset + max(1, budget)]
    next_offset = offset + len(piece)
    if marker in piece:
        task_part, case_part = piece.split(marker, 1)
    elif offset >= len(task_text) + len(marker):
        task_part, case_part = "", piece
    elif offset + len(piece) <= len(task_text):
        task_part, case_part = piece, ""
    else:
        task_part, case_part = piece, ""
    view = dict(
        case_id=cid,
        task_excerpt=task_part,
        case_excerpt=case_part,
        offset=offset,
        next_offset=next_offset,
        has_more=next_offset < len(full),
    )
    print(bounded_json(view, max_chars=a.max_chars, full_path_hint=str(task)))
    return 0


def main(a):
    if a.bootstrap:
        return bootstrap(a)
    if a.inspect_input:
        return inspect_input(a)
    return build(a)


if __name__ == "__main__":
    p = cli(main, "input case output")
    p.add_argument("--task", type=Path)
    p.add_argument("--exclude", nargs="*", default=[])
    p.add_argument("--stdlib-only", action="store_true")
    for k in ("bootstrap", "inspect-input", "emit-skeleton", "summary"):
        p.add_argument("--" + k, action="store_true")
    p.add_argument("--max-chars", type=int, default=3200)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
