"""Portable integrity check. All generated files live in a disposable local tree."""

import py_compile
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
    assert len(files) == 35 + gh.exists(), len(files)
    total = 0
    for i, p in enumerate(files):
        assert p.suffix in (".py", ".txt", ".md", ".bib", ".json", ".yaml") or p.name == "LICENSE"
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
    front = yaml((root / "SKILL.md").read_text("utf8").split("---", 2)[1])
    assert front["name"] == "research-topic-novelty-assessment" and string(front["description"])
    assert all(
        "## " + s in (root / "SUBMISSION.md").read_text("utf8").splitlines()
        for s in ("好任务", "好作品", "好效果")
    )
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
        results = []
        for flags in ([], ["--stdlib-only"]):
            output = subprocess.check_output(
                [sys.executable, "-B", str(ROOT / "examples/run_minimal_demo.py"), *flags], text=True
            )
            results.append(json.loads(output[output.index("{\n") :]))
        assert results[0] == results[1] and results[0]["status"] == "complete"
        print(dump(dict(files=count, bytes=total, matched_modes=2, fingerprint=signature(results[0]))))
