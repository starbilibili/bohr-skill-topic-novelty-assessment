"""Portable integrity check. All generated files live in a disposable local tree."""

import py_compile
import shutil
from common import *
from topic_digest import readable


def pdf(stream=b"", extra=b"", trailer=b""):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R /Annots [6 0 R] >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Annot /Subtype /Text /Rect [20 40 10 5] >>",
    ]
    data = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    data += extra
    xref = len(data)
    data += b"xref\n0 7\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % i for i in offsets)
    return (
        data
        + b"trailer\n<< /Size 7 /Root 1 0 R "
        + trailer
        + b" >>\nstartxref\n"
        + str(xref).encode()
        + b"\n%%EOF\n"
    )


def probes(tmp, stdlib):
    p = tmp / "sample.pdf"
    stream = b"BT /F1 10 Tf 30 700 Td (Clean temperature measurements in specimen) Tj ET"
    write(p, pdf(stream))
    assert p.stat().st_mode & 0o777 == 0o644 and extract_pdf(p, stdlib)["status"] == "ok"
    try:
        p.chmod(0)
        assert not readable(p)
    finally:
        p.chmod(0o644)
    for lost in ("�", "(cid:12)"):
        write(
            p,
            pdf(
                stream.replace(
                    b"Clean", b"Clean " + lost.encode().replace(b"(", b"\\(").replace(b")", b"\\)")
                )
            ),
        )
        info = extract_pdf(p, True)
        assert "partial_glyph_loss" in info["issues"] and info["pages"]
    write(p, pdf(extra=b"7 0 obj << /Subtype /Image >> endobj\n"))
    assert extract_pdf(p, True)["status"] == "unextractable_scan_layer"
    write(p, pdf(trailer=b"/Encrypt 8 0 R"))
    assert extract_pdf(p, True)["status"] == "corrupt_or_encrypted"
    text = (
        "Abstract\nMethods:\n"
        + ("very long text " * 200)
        + "\nResults: We tested cases\n"
        + ("more " * 350)
    )
    assert not body_structure(list(segments("S", text)))[1]
    text += "\n2. Methods: Cohort and Measurements\nDetails\n3.1 Results — Ablation\nFindings\nReferences\nMethods in storage (2020)\nAppendix A\nData"
    seg = list(segments("S", text))
    assert body_structure(seg)[1] and seg[-3]["in_references"] and not seg[-1]["in_references"]


def package(root, tmp, strict=False):
    items = list(root.rglob("*"))
    gh = root / "GITHUB_URL.txt"
    assert not any(
        p.is_symlink() or p.name in (".git", "__py" + "cache__", "." + "DS_Store") for p in items
    )
    files = [p for p in items if p.is_file()]
    assert len(files) == 44 + gh.exists() and len(files) <= 50, len(files)
    total = 0
    for i, p in enumerate(files):
        assert p.suffix in (".md", ".py", ".json", ".yaml", ".yml", ".csv", ".bib", ".txt", ".tex") or p.name == "LICENSE", p
        b = p.read_bytes()
        total += len(b)
        s = b.decode("utf8")
        assert len(b) <= 500000 and b"\0" not in b
        assert not any(
            x in s
            for x in (
                "/Us" + "ers/",
                "/ho" + "me/",
                "C" + ":\\",
                "__py" + "cache__",
                "." + "pyc",
                "." + "DS_Store",
            )
        ), p
        assert not re.search(
            r'(?i)(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{16}|-----BEGIN [\w ]*PRIVATE KEY|(?:api[_-]?key|token|password)\s*[:=]\s*["\x27]?[\w-]{8,}|[\w.-]+@[\w.-]+\.[a-z]{2,})',
            s,
        ), p
        if p.suffix == ".py":
            py_compile.compile(str(p), cfile=str(tmp / f"compiled{i}"), doraise=True)
        if p.suffix in (".json", ".yaml"):
            load(p)
    assert total <= 2000000
    skill = (root / "SKILL.md").read_text("utf8")
    skill_lines = skill.splitlines()
    assert len(skill.encode("utf8")) <= 6800, len(skill.encode("utf8"))
    assert 50 <= len(skill_lines) <= 200, len(skill_lines)
    assert "skill_runner.py" in skill and "chunks.jsonl" not in skill
    front = yaml(skill.split("---", 2)[1])
    assert set(front) == {"name", "description"}
    assert front["name"] == "research-topic-novelty-assessment" and string(front["description"])
    assert ": " not in front["description"]
    assert "Use when" in front["description"] and "Do not use" in front["description"]
    assert "16384" not in skill and "16,384" not in skill
    blocks = re.findall(r"```sh\n(.*?)```", skill, re.S)
    assert blocks
    for block in blocks:
        assert "PYTHONDONTWRITEBYTECODE=1" in block
        assert 'S="${SKILL_DIR:-/skills/weekly-skill}"; [ -d "$S/scripts" ] || exit 2' in block
        assert 'I="${INPUT_DIR:-/input}"; W="${WORK_DIR:-/app/work}"; O="${OUTPUT_DIR:-/app/output}"' in block
        assert 'mkdir -p "$W" "$O"' in block
        assert not re.search(r"(?m)^\s*cd\s|\bset -e\b|(?:^|[;&|]\s*)cat\s|\|\|\s*S=|SKILL_DIR:-[^}]*\|\|", block)
    for m in re.finditer(r"(?:schemas|resources)/", skill):
        assert skill[max(0, m.start() - 3) : m.start()] == "$S/", skill[m.start() - 20 : m.start() + 30]
    sub = (root / "SUBMISSION.md").read_text("utf8")
    sub_lines = sub.splitlines()
    assert 55 <= len(sub_lines) <= 68, len(sub_lines)
    assert [l for l in sub_lines if l.startswith("## ")] == ["## 好任务", "## 好作品", "## 好效果"]
    assert "local" + "_tests" not in sub
    effect = sub_lines.index("## 好效果")
    first = next(l for l in sub_lines[effect + 1 :] if l.strip())
    assert first.startswith("**") and "本地合成验证" in first and "不代表官方测试集得分" in first
    for name in ("expected_result_example.json", "expected_report_excerpt.md", "expected_brief_excerpt.md"):
        sample = root / "examples/sample_outputs" / name
        assert sample.is_file() and "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY" in sample.read_text("utf8")
    for p in files:
        if "examples" in p.parts:
            assert not has_placeholder(p.read_text("utf8")), p
    assert (
        load(root / "examples/sample_outputs/expected_result_example.json")["_example_notice"]
        == "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY"
    )
    if strict or gh.exists():
        rows = gh.read_text("utf8").splitlines()
        assert 1 <= len(rows) <= 2 and re.fullmatch(
            r"https://github\.com/[a-zA-Z0-9_-]+/[\w.-]+(?:/[^ \n]*)?", rows[0]
        )
        if len(rows) > 1:
            rel = Path(rows[1])
            assert not rel.is_absolute() and ".." not in rel.parts and (root / rel).is_file()
    return len(files), total


def run_script(name, *args, expected=0):
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / (name + ".py")), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == expected, (name, proc.returncode, proc.stdout[-400:], proc.stderr[-400:])
    return proc.stdout


def pagination_probe(w):
    long_text = "x" * 5000 + " tail 尾段"
    row = dict(
        anchor="S01:p1:l1",
        text=long_text,
        in_references=False,
        source_id="S01",
        source_role="prior_literature",
        record_id="R01",
    )
    write(w / "chunks.json", [row])
    write(
        w / "topic_digest.json",
        dict(
            records=[
                dict(
                    record_id="R01",
                    source_id="S01",
                    source_role="prior_literature",
                    study_cluster_id="C01",
                    conflicts=[],
                )
            ],
            input_fixtures=[],
        ),
    )
    write(w / "topic_summary.md", "# long\n" + long_text)
    for mode in (["--source", "S01"], ["--search", "x"], ["--summary"]):
        offset, char = 0, 0
        pieces = {}
        for _ in range(60):
            out = run_script(
                "inspect_corpus", "--work", w, *mode,
                "--offset", offset, "--char-offset", char, "--max-chars", 3200,
            )
            assert len(out) <= 3200, len(out)
            pag = None
            for line in out.splitlines():
                item = json.loads(line)
                if "_pagination" in item:
                    pag = item["_pagination"]
                    continue
                sl = item.get("char_slice") or [0, len(item["text"])]
                pieces[sl[0]] = item["text"]
            if not pag:
                break
            assert (pag["next_offset"], pag["next_char_offset"]) > (offset, char)
            offset, char = pag["next_offset"], pag["next_char_offset"]
        else:
            raise AssertionError("pagination did not terminate")
        assert "".join(v for _, v in sorted(pieces.items())) == long_text


def v2_probes(tmp):
    sys.path.insert(0, str(ROOT / "examples"))
    from run_minimal_demo import demo

    boot = tmp / "boot"
    ensure_dir(boot)
    case = boot / "case.json"
    skeletons = (
        "topic_protocol_skeleton.json",
        "prior_work_matrix_skeleton.json",
        "novelty_feasibility_skeleton.json",
    )
    fallback = load(ROOT / "schemas/result_fallback.schema.json")
    for scenario in ("missing_input", "corrupt_case", "unreadable_input"):
        inp = boot / scenario
        w, o = boot / (scenario + "_w"), boot / (scenario + "_o")
        write(case, dict(case_id="probe"))
        if scenario == "missing_input":
            inp = boot / "absent"
        else:
            ensure_dir(inp)
            write(inp / "task.md", "probe task")
            if scenario == "corrupt_case":
                write(case, "{corrupt")
            else:
                inp.chmod(0)
        try:
            run_script(
                "topic_digest", "--bootstrap", "--input", inp, "--case", case,
                "--work", w, "--output", o, expected=2,
            )
        finally:
            if inp.exists():
                inp.chmod(0o755)
        assert (w / "scan_bootstrap.json").is_file() and (w / "partial_diagnostics.json").is_file()
        assert all((w / name).is_file() for name in skeletons)
        errs = validate_against_contract(load(o / "result.json"), fallback, [])
        assert all("minItems" in e for e in errs), errs
    chain = tmp / "chain"
    w, o, _ = demo(chain)
    rich = (o / "result.json").read_bytes()
    run_script(
        "topic_digest", "--bootstrap", "--input", ROOT / "examples/minimal_case",
        "--case", ROOT / "examples/minimal_case/case.json", "--work", w, "--output", o,
    )
    assert (o / "result.json").read_bytes() == rich
    empty_w = tmp / "empty_w"
    ensure_dir(empty_w)
    run_script(
        "contract_compiler", "--case", ROOT / "examples/minimal_case/case.json",
        "--work", empty_w, "--output", o, expected=2,
    )
    assert (o / "result.json").read_bytes() == rich
    assert (empty_w / "partial_diagnostics.json").is_file()
    assert all((w / name).is_file() for name in skeletons)
    import prior_work_auditor

    x = copy.deepcopy(load(ROOT / "examples/minimal_case_replay.json")["prior_work_matrix"])
    x["_skeleton_guide"] = dict(note="guide")
    excluded = [
        s["record_id"]
        for s in x["screening"]
        if s["r2"] != "include" and not s.get("boundary_comparison")
    ]
    for rid in excluded:
        x["prior_work_comparisons"].append(
            dict(
                record_id=rid,
                evidence_polarity="",
                polarity_rationale=dict(reason="", anchor="", quote=""),
                **{dim: dict(value="", reported_status="", anchor="", quote="") for dim in DIMS},
            )
        )
    x["no_contradictory_evidence_reason"] = ""
    assert not prior_work_auditor.audit(w, x)["blocking_issues"]
    for token in ("TODO", "TBD", "placeholder", "待填", "占位符"):
        assert has_placeholder(dict(reason=token)), token
    for token in ("todo el protocolo", "todo", "占位性病变"):
        assert not has_placeholder(dict(reason=token)), token
    bad = copy.deepcopy(x)
    bad["screening"][0]["reason"] = "TODO 待填"
    write(tmp / "bad_matrix.json", bad)
    run_script("prior_work_auditor", "--work", w, "--matrix", tmp / "bad_matrix.json", expected=2)
    pagination_probe(tmp / "pagew")
    merged = unwrap_contract(
        {
            "result_json_schema": {
                "$defs": {"b": {"type": "integer"}},
                "required": ["y"],
                "properties": {"y": {"type": "integer"}},
            },
            "$defs": {"a": {"type": "string"}},
            "required": ["x"],
        }
    )
    assert set(merged["$defs"]) == {"a", "b"} and merged["required"] == ["x", "y"]
    deep = {
        "$ref": "#/$defs/a",
        "$defs": {
            "a": {"$ref": "#/$defs/b"},
            "b": {"type": "object", "required": ["k"], "properties": {"k": {"type": "string"}}},
        },
    }
    assert "k" in properties(deep) and not closed(deep)
    contract = {
        "type": "object",
        "additionalProperties": False,
        "$defs": {
            "meta": {
                "type": "object",
                "required": ["tag"],
                "properties": {"tag": {"type": ["string", "null"]}},
            }
        },
        "allOf": [{"required": ["summary"]}],
        "properties": {
            "summary": {"type": "object"},
            "meta": {"allOf": [{"$ref": "#/$defs/meta"}], "nullable": True},
            "note": {"type": "string", "minLength": None},
            "claims": {"type": "array", "items": True},
            "never": False,
            "extra": True,
        },
        "required": ["summary", "meta"],
    }
    src = tmp / "closed_src"
    shutil.copytree(ROOT / "examples/minimal_case", src)
    write(src / "case.json", dict(case_id="closed-probe", output_contract=contract))
    cw, co, _ = demo(tmp / "closed_chain", source=src)
    assert all(not v for v in load(cw / "gate_report.json")["gates"].values())
    result = load(co / "result.json")
    assert "case_id" not in result and "status" not in result and result["meta"] is None
    brief_txt = (co / "final_reply_brief.md").read_text("utf8")
    assert 0 < len(brief_txt) <= 1100 and estimate_tokens(brief_txt) <= 400
    assert load(cw / "partial_diagnostics.json")["status"] == "complete"
    assert load(cw / "state.json")["status"] == "complete"
    assert not list(cw.rglob("*.jsonl")) and not list(co.rglob("*.jsonl"))
    import inspect, contract_compiler
    rep_src = inspect.getsource(contract_compiler.report)
    assert "dump(" not in rep_src and "json.dumps(" not in rep_src


def verify_github_online(root):
    rows = (root / "GITHUB_URL.txt").read_text("utf8").splitlines()
    assert len(rows) == 1, rows
    m = re.fullmatch(r"https://github\.com/([\w-]+)/([\w.-]+)", rows[0])
    assert m, rows[0]
    import urllib.request

    targets = (
        rows[0],
        f"https://raw.githubusercontent.com/{m[1]}/{m[2]}/main/SKILL.md",
    )
    for target in targets:
        with urllib.request.urlopen(target, timeout=30) as resp:
            assert resp.status == 200, target
            body = resp.read().decode("utf8", "replace")
        if "raw.githubusercontent" in target:
            assert "name: research-topic-novelty-assessment" in body
    return True


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--stdlib-only", action="store_true")
    p.add_argument("--strict-github", action="store_true")
    a = p.parse_args()
    if not __debug__:
        raise SystemExit("enable assertions")
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        tmp = Path(tmp)
        count, total = package(ROOT, tmp, a.strict_github)
        probes(tmp, a.stdlib_only)
        v2_probes(tmp / "v2")
        results = []
        for flags, extra in (([], []), (["--stdlib-only"], ["-S"])):
            output = subprocess.check_output(
                [sys.executable, "-B", *extra, str(ROOT / "examples/run_minimal_demo.py"), *flags],
                text=True,
            )
            results.append(json.loads(output[output.index("{\n") :]))
        assert results[0] == results[1] and results[0]["status"] == "complete"
        if a.strict_github:
            verify_github_online(ROOT)
        core = signature(results[0])
        print(
            dump(
                dict(
                    files=count,
                    bytes=total,
                    matched_modes=2,
                    fingerprint=core,
                    core_sha256=core,
                )
            )
        )
