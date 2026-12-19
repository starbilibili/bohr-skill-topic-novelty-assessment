from contract_compiler import *
import topic_digest as inventory
import topic_protocol as protocol
import prior_work_auditor as matrix
import novelty_and_feasibility_auditor as evaluation


def result_overclaim(result, topic, input_notes):
    # Exclude only the top-level source fields. Keep authored findings inside summaries.
    raw = {"records", "sources", "original_topic", "eligibility_criteria", "prospective_protocol"}
    authored = {k: v for k, v in result.items() if k not in raw}
    if isinstance(authored.get("uncertainty"), list):
        authored["uncertainty"] = [s for s in authored["uncertainty"] if s not in input_notes]

    def summary(value):
        # Contract projection may wrap the generated summary or encode it as JSON.
        if isinstance(value, list):
            return [summary(x) for x in value]
        if isinstance(value, str) and value.lstrip().startswith("{"):
            try:
                value = json.loads(value)
            except ValueError:
                return value
        if isinstance(value, dict) and value.get("topic") == topic:
            return {k: v for k, v in value.items() if k != "topic"}
        return value

    if "summary" in authored:
        authored["summary"] = summary(authored["summary"])
    return overclaim(authored)


def gates(a, c, schema):
    w, o = a.work, a.output
    data = stages(w)
    d, p, m, n = data
    failures = {f"G{i}": [] for i in range(1, 9)}

    def gate(i, ok, msg):
        if not ok:
            failures["G" + str(i)].append(msg)

    case = load(a.case)
    curr = load(o / "result.json")
    paths = [Path(d["case"]), Path(d["task"])]
    files, issues, _ = inventory.inventory(Path(d["root"]), paths, set(d["exclude"]))
    gate(
        1,
        files == d["inventory"] and set(issues) <= set(d["blocking_issues"]),
        "source inventory or mode changed",
    )
    gate(
        1,
        hashfile(a.case) == d["case_sha256"] == c["case_sha256"]
        and paths[1].is_file()
        and hashfile(paths[1]) == d["task_sha256"] == c["task_sha256"]
        and case.get("case_id") == d["case_id"],
        "control changed",
    )
    gate(
        1,
        c["fingerprints"] == dict(zip(FILES, map(signature, data)))
        and chunks_path(w).is_file()
        and d["chunks_sha256"] == digest(lines(readlines(chunks_path(w))).encode()),
        "stage fingerprints",
    )
    e = p["eligibility_criteria"]
    for x in [p, m, n, c["result"], curr]:
        for k, v in [
            ("criteria_sha256", signature(e)),
            ("criteria_version", e["criteria_version"]),
            ("eligibility_criteria", e),
            ("prospective_protocol", p["prospective_protocol"]),
            ("local_corpus_only", True),
        ]:
            required_lock = k in ("criteria_sha256", "criteria_version") and (
                x is m or x is n or not closed(schema) or k in properties(schema)
            )
            exported_protocol = (
                k in ("eligibility_criteria", "prospective_protocol", "local_corpus_only")
                and (x is curr or x is c["result"])
                and (not closed(schema) or k in properties(schema))
            )
            if k in x or x is p or required_lock or exported_protocol:
                gate(2, x.get(k) == v, k)
        if "prospective_protocol" in x:
            gate(2, protocol.isolated(docs(x, "prospective_protocol")), "prospective isolation")
    input_notes = []
    discover_output_contract(case, input_notes)
    gate(
        2,
        not overclaim(n)
        and not overclaim(c["draft"])
        and not any(result_overclaim(x, p["original_topic"], input_notes) for x in (curr, c["result"])),
        "global assertion",
    )
    if not closed(schema) or "case_id" in properties(schema):
        gate(
            3,
            c["result"].get("case_id") == case.get("case_id") == curr.get("case_id")
            and not validate_against_contract(c["result"], schema, []),
            "case or schema",
        )
    else:
        gate(
            3,
            "case_id" not in c["result"]
            and "case_id" not in curr
            and d["case_id"] == case.get("case_id")
            and not validate_against_contract(c["result"], schema, []),
            "case or schema",
        )
    try:
        for name, mod, expected in zip(FILES[1:], [protocol, matrix, evaluation], data[1:]):
            raw = load(w / (name + ".input.json"))
            origin = load(w / (name + ".origin.json"))
            gate(
                4,
                signature(load(origin["path"])) == signature(raw) == origin["sha256"],
                name + " edited input",
            )
            actual = mod.audit(w, raw)
            gate(4, not actual["blocking_issues"] and actual == expected, name + " recomputation")
        gate(
            4, compile_data(case, data, c["draft"], c["append"], c["projection"]) == c, "candidate changed"
        )
    except Exception as exc:
        gate(4, False, str(exc))
    for k, v in zip(ARTIFACTS[2:4], csvs(*data)):
        gate(5, (o / k).is_file() and (o / k).read_bytes() == v.encode(), k)
    text = (o / "report.md").read_text("utf8") if (o / "report.md").exists() else ""
    gate(
        6,
        text == c["report"] and all(len(ANCHOR.findall(l)) <= 12 for l in text.splitlines()),
        "report mismatch",
    )
    for r in n["claims"]:
        gate(6, any(linked(l, r) for l in text.splitlines()), r["claim_id"])
    try:
        logged = readlines(trace_path(w))
        exported = load(o / "tool_trace.json")
        gate(
            7,
            logged[: len(exported)] == exported
            and all(
                l["tool"] in ("inspect_corpus", "tool_runner", "consistency_auditor")
                for l in logged[len(exported) :]
            ),
            "trace prefix",
        )
        last = {l["tool"]: l for l in exported}
        inputs = (
            [signature([d["inventory"], d["case_sha256"], d["task_sha256"]])]
            + [signature(load(w / (f + ".input.json"))) for f in FILES[1:]]
            + [signature(c["fingerprints"])]
        )
        for name, x, expected_hash in zip(STAGES, data + [c], inputs):
            gate(
                7,
                last[name]["status"] == "ok"
                and last[name]["input_sha256"] == expected_hash
                and last[name]["sha256"] == signature(x),
                name + " trace",
            )
        for l in logged:
            gate(
                7,
                l["replay_cmd"]
                and l["sha256"] == l["output_sha256"]
                and all(re.fullmatch("[a-f0-9]{64}", l[k]) for k in ("sha256", "input_sha256")),
                "trace hashes",
            )
            if l["tool"] == "tool_runner":
                gate(
                    7,
                    all(hashfile(path) == h for path, h in l["files"].values()),
                    "inspection output changed",
                )
        searches = {
            l["sha256"]
            for l in logged
            if l["tool"] == "corpus_search" and l["input_sha256"] == d["chunks_sha256"]
        }
        gate(
            7,
            all(signature(r) in searches for r in p["local_results"] if not r["reused"]),
            "missing query log",
        )
    except Exception as exc:
        gate(7, False, str(exc))
    partial = copy.deepcopy(c["result"])
    set_status_alias(partial, schema, True)
    options = [partial, c["result"]]
    if (w / "gate_report.json").exists():
        old = load(w / "gate_report.json")
        if old.get("blocking_issues"):
            options.append(downgrade(c["result"], old["blocking_issues"], schema))
    gate(8, curr in options, "result drift")
    gate(
        8,
        n["uncertainty"]
        and ("uncertainty" not in curr or curr["uncertainty"])
        and not c["blocking_issues"],
        "uncertainty or blocking findings",
    )
    statuses = [str(curr["status"])] if "status" in curr else ["partial", "complete"]
    actual = (o / "final_reply_brief.md").read_text("utf8") if (o / "final_reply_brief.md").exists() else ""
    if obj(c.get("brief_parts")):
        expected = {final_brief(c, s, g) for s in statuses for g in ("pending", "complete", "blocked")}
        gate(8, 0 < len(actual) <= BRIEF_LIMIT and estimate_tokens(actual) <= BRIEF_MAX_TOKENS and actual in expected, "brief status")
    else:
        gate(8, 0 < len(actual) <= BRIEF_LIMIT and estimate_tokens(actual) <= BRIEF_MAX_TOKENS, "brief status")
    return failures


def main(a):
    w, o = a.work, a.output
    try:
        schema = discover_output_contract(load(a.case))
    except Exception:
        schema = {}
    try:
        c = load(w / "candidate.json")
        if not obj(c.get("result")) or not string(c.get("brief")):
            raise ValueError
    except Exception:
        try:
            out = obj(load(o / "result.json"))
        except Exception:
            out = {}
        c = dict(result=out, brief="状态 {STATUS}", blocking_issues=["damaged candidate"])
    try:
        failures = gates(a, c, schema)
    except Exception as exc:
        failures = {f"G{i}": ["incomplete audit"] for i in range(1, 9)}
        failures["G1"] = ["audit exception " + str(exc)]
    errors = unique(
        arr(c.get("blocking_issues")) + [k + " " + e for k, items in failures.items() for e in items]
    )
    error_details = [
        dict(
            code="GATE_" + e.split(" ")[0],
            path="$.gates." + e.split(" ")[0],
            message=e,
            fix_hint="按门禁阻断原因修复上游后重跑 compile 与 audit。",
            severity="error",
        )
        for e in errors
    ]
    fix_hints = ["按首个阻断项修复上游输入后顺序重跑下游阶段"] if errors else []
    gate_report = dict(
        gates=failures,
        gates_passed=sum(1 for v in failures.values() if not v),
        blocking_issues=errors,
        error_details=error_details,
        fix_hints=fix_hints,
        status="partial" if errors else "complete",
    )
    write(w / "gate_report.json", gate_report)
    out_result = publish(o, c, schema, errors)
    diag_payload = dict(
        case_id=obj(out_result).get("case_id") or (obj(load(a.case)).get("case_id") if a.case.is_file() else None),
        stage="audit" if not errors else "gates",
        status="partial" if errors else "complete",
        pipeline_status="gate_failed" if errors else "complete",
        gates_passed=gate_report["gates_passed"],
        blocking_issues=errors,
        error_details=error_details,
        fix_hints=fix_hints,
        uncomputed_required_fields=[] if not errors else errors,
        bootstrap_only=False,
        bootstrap_placeholder_only=False,
        gates=failures,
        next_action="按首个阻断项修复上游输入后顺序重跑下游阶段" if errors else "按签发状态交付",
    )
    write_partial_diagnostics(w, diag_payload)
    try:
        from harness_core.skill_runner import STEPS, StateManager
        mgr = StateManager(w)
        try:
            d_obj = load(w / "topic_digest.json")
            in_dir = Path(d_obj["root"])
            cid = d_obj.get("case_id")
        except (OSError, ValueError, KeyError):
            in_dir = a.case.parent
            cid = obj(out_result).get("case_id")
        st = mgr.init_or_load(skill_dir=ROOT, input_dir=in_dir, output_dir=o, case_id=cid)
        if not errors:
            st["status"] = "complete"
            st["current_step"] = "audit"
            st["completed_steps"] = list(STEPS)
            st["failed_step"] = None
            st["blocking_issues"] = []
            st["resume_from_hint"] = "audit"
            st["next_cmd"] = ""
        else:
            st["status"] = "partial"
            st["current_step"] = "audit"
            st["failed_step"] = "audit"
            st["blocking_issues"] = errors[:20]
            st["resume_from_hint"] = "compile"
            st["next_cmd"] = 'python3 -B "$S/scripts/skill_runner.py" audit --work "$W"'
        mgr.save(st)
    except Exception:
        pass
    try:
        TraceLogger(w).log("consistency_auditor", gate_report, signature(c), status=gate_report["status"])
        if not failures.get("G7"):
            write(o / "tool_trace.json", readlines(trace_path(w)))
    except (OSError, ValueError):
        return 2
    view = dict(
        status=gate_report["status"],
        gates=failures,
        blocking_count=len(errors),
        blocking_issues=errors[a.offset : a.offset + a.limit],
    )
    print(bounded_json(view, max_chars=a.max_chars, trim_list_keys=("blocking_issues",), full_path_hint=str(w / "gate_report.json")))
    return 2 if errors else 0


if __name__ == "__main__":
    p = cli(main, "case output")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--max-chars", type=int, default=3200)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=20)
    sys.exit(run(main, p))
