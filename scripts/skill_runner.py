"""Single-entry stateless Card A runner for S9 Topic Novelty Assessment."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from common import (
    BRIEF_MAX_TOKENS,
    ErrorAccumulator,
    HARD_MAX_CHARS,
    ROOT,
    arr,
    bounded_json,
    chunks_path,
    discover_output_contract,
    estimate_tokens,
    load,
    obj,
    paginate_items,
    readlines,
    separate,
    string,
    truncate_text_bounded,
    write,
)
from harness_core.bounded_io import decode_cursor
from harness_core.skill_runner import STEPS, StateManager, normalize_step_name

ENTRY = 'python3 -B "$S/scripts/skill_runner.py"'
ROLLBACK_FILES = {
    "bootstrap": ["scan_bootstrap.json"],
    "inventory": ["topic_digest.json", "chunks.json", "chunks.jsonl", "topic_summary.md", "skeleton_hints.json"],
    "plan": ["protocol.json", "protocol.input.json", "protocol.origin.json", "protocol.rejected.json", "protocol_errors.json", "plan_locked.json", "plan_errors.json"],
    "execute": ["prior_work_audit.json", "prior_work_audit.input.json", "prior_work_audit.origin.json", "prior_work_audit.rejected.json", "prior_work_audit_errors.json", "verified_prior_work_snippet.md", "execute_errors.json"],
    "reconcile": ["assessment_audit.json", "assessment_audit.input.json", "assessment_audit.origin.json", "assessment_audit.rejected.json", "assessment_audit_errors.json", "verified_claims_snippet.md", "reconcile_errors.json"],
    "compile": ["candidate.json", "compile_errors.json"],
    "audit": ["gate_report.json", "audit_errors.json"],
}


def entry_cmd(subcmd: str, extra: str = "") -> str:
    return f'{ENTRY} {subcmd} --work "$W"' + (f" {extra}" if extra else "")


def cap_chars(val: int | None) -> int:
    if val is None or val <= 0:
        return HARD_MAX_CHARS
    return max(256, min(int(val), HARD_MAX_CHARS))


def resolve_ctx(args: argparse.Namespace) -> dict:
    w = Path(args.work or os.environ.get("WORK_DIR", "/app/work")).resolve()
    mgr = StateManager(w)
    saved = mgr.load() if mgr.exists() else {}
    paths = obj(saved.get("paths"))
    in_raw = getattr(args, "input", None) or paths.get("input") or os.environ.get("INPUT_DIR")
    out_raw = getattr(args, "output", None) or paths.get("output") or os.environ.get("OUTPUT_DIR")
    if not in_raw or not out_raw:
        raise ValueError("--input and --output are required before state.json exists")
    i = Path(in_raw).resolve()
    o = Path(out_raw).resolve()
    separate(i, w, o)
    c_arg = getattr(args, "case_path", None) if getattr(args, "command", None) == "inspect" else getattr(args, "case", None)
    case_raw = c_arg if isinstance(c_arg, (str, Path)) else paths.get("case")
    case_path = Path(case_raw).resolve() if case_raw else (i / "case.json")
    t_arg = getattr(args, "task_path", None) if getattr(args, "command", None) == "inspect" else getattr(args, "task", None)
    task_raw = t_arg if isinstance(t_arg, (str, Path)) else paths.get("task")
    task_path = Path(task_raw).resolve() if task_raw else (i / "task.md")
    w.mkdir(parents=True, exist_ok=True)
    o.mkdir(parents=True, exist_ok=True)
    return {
        "work": w,
        "input": i,
        "output": o,
        "case": case_path,
        "task": task_path,
        "manager": mgr,
        "saved": saved,
    }


def ensure_state(ctx: dict, case_id: str | None = None) -> dict:
    mgr = ctx["manager"]
    st = mgr.init_or_load(
        skill_dir=ROOT,
        input_dir=ctx["input"],
        output_dir=ctx["output"],
        case_id=case_id,
    )
    st.setdefault("paths", {})
    st["paths"]["case"] = str(ctx["case"])
    st["paths"]["task"] = str(ctx["task"])
    mgr.save(st)
    return st


def safe_load_case(ctx: dict) -> dict:
    try:
        data = load(ctx["case"])
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def call_script(ctx: dict, name: str, extra: list[str], timeout: int = 240) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-B", str(SCRIPTS / f"{name}.py"), "--work", str(ctx["work"]), *extra]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, check=False)


def redacted_replay(ctx: dict) -> str:
    roots = [
        (ctx["work"], "W"),
        (ctx["input"], "I"),
        (ctx["output"], "O"),
        (ROOT.resolve(), "S"),
    ]

    def fmt(val: str) -> str:
        try:
            p = Path(val)
            if p.is_absolute():
                rp = p.resolve()
                for base, key in roots:
                    if rp.is_relative_to(base):
                        tail = str(rp.relative_to(base))
                        return '"$' + key + '"' + ("/" + shlex.quote(tail) if tail != "." else "")
                return '"$W"/external_path'
        except OSError:
            pass
        return shlex.quote(val)

    return "python3 -B " + " ".join(fmt(a) for a in sys.argv)


def log_runner(ctx: dict, subcmd: str, status: str, exit_code: int) -> None:
    path = ctx["work"] / "runner_trace.json"
    rows = load(path) if path.is_file() else []
    if not isinstance(rows, list):
        rows = []
    rows.append(dict(step=subcmd, replay_cmd=redacted_replay(ctx), status=status, exit_code=exit_code))
    write(path, rows)


def emit(payload: dict | str, ctx: dict, subcmd: str, code: int = 0, max_chars: int = HARD_MAX_CHARS) -> int:
    log_runner(ctx, subcmd, "ok" if code == 0 else "blocked", code)
    cap = cap_chars(max_chars)
    if isinstance(payload, str):
        print(truncate_text_bounded(payload, cap))
    else:
        print(bounded_json(payload, max_chars=cap))
    return code


def collect_stage_errors(ctx: dict, acc: ErrorAccumulator, err_names: tuple[str, ...], proc: subprocess.CompletedProcess, default_hint: str) -> None:
    w = ctx["work"]
    for fname in err_names:
        p = w / fname
        if p.is_file():
            try:
                data = load(p)
            except (OSError, ValueError):
                continue
            for item in arr(data.get("error_details")):
                acc.add(
                    string(item.get("code")) or "STAGE_ERROR",
                    string(item.get("message")) or "validation error",
                    path=string(item.get("path")) or "$",
                    fix_hint=string(item.get("fix_hint")) or default_hint,
                )
            if not acc.has_errors:
                for msg in arr(data.get("blocking_issues")):
                    acc.add("STAGE_BLOCKED", str(msg)[:300], path="$", fix_hint=default_hint)
            if acc.has_errors:
                return
    detail = (proc.stderr or proc.stdout).strip()[:400] or f"exit {proc.returncode}"
    acc.add("STAGE_FAILED", detail, path="$", fix_hint=default_hint)


def fail_step(ctx: dict, step: str, acc: ErrorAccumulator, next_cmd: str, max_chars: int = HARD_MAX_CHARS) -> int:
    write(ctx["work"] / f"{step}_errors.json", acc.to_dict())
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    ctx["manager"].record_step_fail(step, acc, next_cmd=next_cmd)
    log_runner(ctx, step, "blocked", 2)
    cap = cap_chars(max_chars)
    print(truncate_text_bounded(acc.to_bounded_text(cap) + f"\nnext_cmd: {next_cmd}", cap))
    return 2


def do_rollback(ctx: dict, step: str) -> dict:
    idx = STEPS.index(step)
    w = ctx["work"]
    for sname in STEPS[idx:]:
        for rel in ROLLBACK_FILES.get(sname, ()):
            (w / rel).unlink(missing_ok=True)
    return ctx["manager"].rollback_to(step)


def cmd_bootstrap(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("bootstrap")
    cid = safe_load_case(ctx).get("case_id")
    ensure_state(ctx, cid)
    extra = [
        "--bootstrap",
        "--input", str(ctx["input"]),
        "--case", str(ctx["case"]),
        "--output", str(ctx["output"]),
        "--max-chars", str(cap_chars(getattr(args, "max_chars", HARD_MAX_CHARS))),
    ]
    if ctx["task"].is_file():
        extra += ["--task", str(ctx["task"])]
    proc = call_script(ctx, "topic_digest", extra)
    if proc.returncode != 0:
        collect_stage_errors(ctx, acc, ("scan_bootstrap.json",), proc, "检查 --input/--case/--task 是否存在且可读。")
        return fail_step(ctx, "bootstrap", acc, entry_cmd("bootstrap"))
    next_cmd = entry_cmd("inventory")
    ctx["manager"].record_step_ok(
        "bootstrap",
        artifacts={"scan": "scan_bootstrap.json", "result": "result.json"},
        next_cmd=next_cmd,
        status="bootstrapped",
        case_id=cid,
    )
    scan = load(ctx["work"] / "scan_bootstrap.json")
    return emit(
        dict(
            step="bootstrap",
            case_id=scan.get("case_id"),
            top_entries=scan.get("top_entries", [])[:20],
            blocking_issues=scan.get("blocking_issues", []),
            advisory_issues=scan.get("advisory_issues", []),
            next_cmd=next_cmd,
        ),
        ctx,
        "bootstrap",
    )


def cmd_inventory(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("inventory")
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    if getattr(args, "bootstrap", False) and not (ctx["output"] / "result.json").is_file():
        rc = cmd_bootstrap(ctx, args)
        if rc != 0:
            return rc
    extra = [
        "--input", str(ctx["input"]),
        "--case", str(ctx["case"]),
        "--output", str(ctx["output"]),
        "--emit-skeleton",
        "--summary",
        "--max-chars", str(cap_chars(getattr(args, "max_chars", HARD_MAX_CHARS))),
    ]
    if ctx["task"].is_file():
        extra += ["--task", str(ctx["task"])]
    if getattr(args, "stdlib_only", False):
        extra += ["--stdlib-only"]
    if getattr(args, "exclude", None):
        extra += ["--exclude", *args.exclude]
    proc = call_script(ctx, "topic_digest", extra)
    if proc.returncode != 0:
        collect_stage_errors(ctx, acc, ("topic_digest.json",), proc, "确认输入目录与至少一条可读文本/文献记录。")
        return fail_step(ctx, "inventory", acc, entry_cmd("inventory"))
    d = load(ctx["work"] / "topic_digest.json")
    next_cmd = entry_cmd("inspect", "--evidence")
    ctx["manager"].record_step_ok(
        "inventory",
        artifacts={"digest": "topic_digest.json", "chunks": "chunks.json", "hints": "skeleton_hints.json"},
        next_cmd=next_cmd,
        case_id=d.get("case_id"),
    )
    return emit(
        dict(
            step="inventory",
            case_id=d.get("case_id"),
            records=len(d.get("records") or ()),
            sources=len(d.get("sources") or ()),
            fixtures=len(d.get("input_fixtures") or ()),
            blocking_issues=d.get("blocking_issues", []),
            advisory_issues=d.get("advisory_issues", []),
            skeleton_hints="skeleton_hints.json",
            next_cmd=next_cmd,
        ),
        ctx,
        "inventory",
    )


def build_guide_text(ctx: dict, stage: str = "all") -> str:
    w = ctx["work"]
    d = load(w / "topic_digest.json") if (w / "topic_digest.json").is_file() else {}
    prot = load(w / "protocol.json") if (w / "protocol.json").is_file() else {}
    recs = arr(d.get("records"))
    props = [f"{r.get('record_id')}({r.get('source_id')})" for r in recs if r.get("source_role") == "research_proposal"]
    elig = [r for r in recs if r.get("source_role") in ("prior_literature", "bibliography", "constraint_or_resource_doc")]
    fixtures = arr(d.get("input_fixtures"))
    fx_txt = ", ".join(f"{f.get('fixture_id')}:{obj(f.get('opinion')).get('novelty_id','')}" for f in fixtures) or "none"
    crit_lock = f"{prot.get('criteria_version')}:{string(prot.get('criteria_sha256'))[:12]}" if prot else "pending"
    cid = string(d.get("case_id") or safe_load_case(ctx).get("case_id"))[:48]
    hdr = (
        f"CASE={cid} | proposals={props} | eligible={len(elig)} | fixtures={fx_txt} | lock={crit_lock}\n"
        "RULE: Load $W/*_skeleton.json in py3 (NEVER print full skeletons/schemas). Anchors Sxx:p1:lN & exact quotes from --evidence (non-ref only). Source_id is Sxx (NOT Rxx). No bare digits in prose.\n"
    )
    elig_head = ", ".join(f"{r.get('record_id')}({r.get('source_id')},{r.get('availability')},{r.get('study_cluster_id')})" for r in elig[:6])
    if len(elig) > 6:
        elig_head += f" ...(+{len(elig)-6})"
    hdr_detail = hdr + f"ELIGIBLE: {elig_head}\n"
    sec_proto = (
        "[STEP 2: plan -> $W/topic_protocol.json]\n"
        "Keys: original_topic, local_corpus_only:true, testable_questions[], prospective_protocol[], eligibility_criteria{}, local_search_subquestions[].\n"
        "- testable_questions[]: {question_id:'TQ01', framework:'PICO|PCC|HYPOTHESIS_FALSIFICATION|CUSTOM', research_subject, key_variables_or_intervention, comparator_baseline, observable_metrics:[nonempty], expected_direction, falsification_criteria, proposal_anchor, proposal_quote}. Omit proposal_source_id (or use Sxx e.g. 'S01', NEVER 'R01'). No proposal doc => proposal_anchor=proposal_source_id='derived_from_task_prompt'.\n"
        "- prospective_protocol[] (>=2 distinct DBs, executed:false, hits:null): {strategy_id:'DB01', database, fields:[nonempty], query_string(valid AND/OR/NOT+balanced parens), boolean_blocks:[{concept, controlled_terms:[], synonyms:[nonempty], field_tag, intent}], time_window, languages:[nonempty], executed:false, hits:null, execution_note, recall_risk_note}.\n"
        "- eligibility_criteria: {criteria_version:'v1.0', inclusion_clauses:[{clause_id:'I1', rule}], exclusion_clauses:[{clause_id:'E1', priority:1, rule}, ...] (define E1-E3 upfront covering unrelated/missing-metrics/abstract-only; distinct int priority), precedence_and_conflict_rules, criteria_changelog:[] ([] for v1.0; if bumped use [{version, reason}] dicts)}.\n"
        "- local_search_subquestions[]: {subquestion:'Q01' (strict ^Q\\d+$, ID only!), depends_on:[], queries:[short exact 1-2 word case-insensitive substrings from --evidence e.g. 'PEG-PDMS','fouled','drop','失效' incl. negative terms]}. NOTE: Exact complete schema keys above—skip $S/schemas/ & --skeleton-hints.\n"
    )
    sec_mat = (
        "[STEP 3: execute -> $W/prior_work_matrix.json (copy criteria_version & criteria_sha256 from $W/protocol.json or skeleton)]\n"
        "- screening[] (ALL eligible Rxx): {record_id, r1:'include|exclude', r2:'include|exclude|not_applicable', clause_ids:[ONLY frozen I*/E* from protocol, ordered by priority], perspective_a:'include|exclude', perspective_b:'include|exclude', reason, arbitration, boundary_comparison:bool}. r1=='exclude' <=> r2=='not_applicable'. Boundary cases: r2:'exclude' + boundary_comparison:true AND clause_ids MUST include a frozen E* clause. arbitration required if perspective_a!=perspective_b or perspective_a!=('include' if r2=='include' else 'exclude'). NEVER use r2='exclude' when r1=='exclude'.\n"
        "- prior_work_comparisons[] (ALL r2=='include' or boundary_comparison:true): {record_id, evidence_polarity:'supporting|contradictory|mixed|neutral_contextual', polarity_rationale:{reason,anchor,quote}, 6 dims: problem_definition, data_and_conditions, core_method, metrics_and_baselines, findings_and_direction, limitations_and_non_comparability}. Reported: {value, reported_status:'reported', anchor, quote}. Missing: {value:'not_reported_in_source', reported_status:'not_reported_in_source', not_reported_impact}. limitations adds {is_directly_comparable:bool, non_comparability_reasons:[nonempty if false]}.\n"
        "- contradictory_evidence[] (ALL contradictory/mixed, negative_probe_records & required_contradictory_records): {record_id, target_question_or_assumption, counter_claim, anchor, quote, handling_and_tradeoff}. If fixtures exist: attach fixture_ids:['F01'], target_question_or_assumption=opinion.novelty_id, arbitration. If empty: no_contradictory_evidence_reason, counter_queries:['Qxx'], scope note in uncertainty[]. uncertainty:[nonempty string list]. Exact complete schema keys above—skip $S/schemas/.\n"
    )
    sec_nov = (
        "[STEP 4: reconcile/run-auto -> $W/novelty_feasibility.json]\n"
        "- novelty_claims[]: {novelty_id:'NOV01', statement, proposal_source_id(MUST be Sxx like 'S01' NEVER 'Rxx', or 'derived_from_task_prompt'), proposal_anchor, proposal_quote, coverage_boundary(cite local/provided corpus), claimed_novelty_type, audited_novelty_type, novelty_verdict, [reclassification_rationale if audited!=claimed], closest_prior_works:[{prior_record_id:'Rxx', overlap_or_similarity, prior_similarity_anchor, prior_similarity_quote, proposal_anchor, proposal_quote, claimed_delta, unresolved_limitations, pair_coverage_verdict:'not_covered_true_delta|partially_covered|fully_covered|domain_transfer_only|terminology_repackaging_only|indeterminate_missing_prior_detail'}]}.\n"
        "  Type->Verdict: theoretical_or_methodological_breakthrough->supported_method_breakthrough; incremental_method_refinement|data_or_benchmark_contribution|empirical_finding_or_revision->supported_incremental_delta; application_domain_transfer->domain_transfer_only; terminology_repackaging_only|already_covered_by_prior_work->repackaged_or_covered (or unverified_beyond_local_corpus).\n"
        "- feasibility_preconditions[] (P01..P04 dims: data_availability, compute_and_equipment, key_method_assumptions, timeline_ethics_engineering; criticality: critical|important|supporting): status='grounded_in_evidence' (+evidence:[{source_id:'Sxx',anchor,quote}]), 'explicit_assumption' (+assumption_rationale, verification_plan, failure_if_violated), or 'blocked_or_contradicted' (+evidence or asset_issue).\n"
        "- feasibility_assessment: {feasibility_verdict:'infeasible_or_blocked|indeterminate|conditionally_feasible_pending_assumptions|feasible_with_verified_preconditions', pending_verification_gates:[exact non-grounded Pxx], blocking_precondition_ids:[exact critical blocked Pxx]}. failure_risks[]: {risk_id:'R01'(strict ^R\\d+$ NOT 'FR01'!), precondition_ids:[cover ALL pending Pxx], trigger_condition, consequence, mitigation_or_stop_rule}.\n"
        "- claims[] (>=6 across all 6 dims: problem_definition|search_coverage|prior_work_comparison|novelty_boundary|feasibility_precondition|synthesis_and_gap; strength:'high|moderate|low'; kind:'fact|inference|unknown', unknown=>strength='low'; cite ALL compared_records & include cross-record synthesis; any digit in claims[].text MUST appear in that claim's citations[].quote). conflicts[] ({conflict_id:'CF01',left:'Cxx',right:'Cxx',counter_record_id:'Rxx'(cited in left|right),cause,quality_tradeoff,residual_uncertainty} or no_conflict_reason), gaps[] ({gap_id:'G01',subquestion:'Qxx',query(in local_results),anchor,quote(non-included or limitations),missing,boundary,next_test} or no_gap_reason), uncertainty:[nonempty].\n"
        "[STEP 5: bespoke $W/draft.md -> run-auto --resume-from compile] Run `reconcile` first; read $W/verified_claims_snippet.md & $S/resources/feasibility_and_report_template.md; write bespoke $W/draft.md (verdict, lowest-cost first test, stop rule, cross-record [Cxx] synthesis), then run `run-auto --resume-from compile`.\n"
    )
    if stage == "protocol":
        return hdr_detail + sec_proto
    if stage == "matrix":
        return hdr_detail + sec_mat
    if stage == "novelty":
        return hdr_detail + sec_nov
    return (
        f"CASE={cid}|props={props}|elig={len(elig)}|fix={fx_txt}|lock={crit_lock}\n"
        "RULE:Load $W/*_skeleton.json in py3(no print).Use --guide --stage protocol|matrix|novelty for exact fields.Source_id=Sxx(NOT Rxx).No bare digits in prose.\n"
        "[S2->$W/topic_protocol.json] tq:framework(PICO|PCC|HYPOTHESIS_FALSIFICATION|CUSTOM),6 slots,observable_metrics[+],proposal_anchor/quote(none=>derived_from_task_prompt);"
        "prospective(>=2 DBs,executed:false,hits:null):strategy_id,database,fields,query_string(AND/OR/NOT),boolean_blocks[{concept,controlled_terms[],synonyms[+],field_tag,intent}],time_window,languages,execution_note,recall_risk_note;"
        "criteria:criteria_version,I1/E1,distinct int priority,criteria_changelog[]([] for v1.0);subq:subquestion(^Q\\d+$ only!),depends_on[],queries[+neg].\n"
        "[S3->$W/prior_work_matrix.json] keep sha256;screening(all elig):r1(include|exclude),r2(include|exclude|not_applicable),boundary_comparison:bool,clause_ids,perspective_a/b(ONLY include|exclude),reason,arbitration;"
        "comparisons(r2=include|boundary_comparison):evidence_polarity(supporting|contradictory|mixed|neutral_contextual),polarity_rationale,6 dims:{value,reported_status:'reported|not_reported_in_source',anchor,quote|not_reported_impact}(lim:+is_directly_comparable,non_comparability_reasons[]);"
        "contradictory_evidence(ALL neg/mixed+required_contradictory_records):{record_id,target_question_or_assumption,counter_claim,anchor,quote,handling_and_tradeoff}(fix=>fixture_ids,target=novelty_id,arbitration);uncertainty[+].\n"
        "[S4->$W/novelty_feasibility.json] novelty_claims:proposal_source_id(Sxx!),proposal_anchor/quote,coverage_boundary(local),claimed/audited_novelty_type->novelty_verdict;"
        "closest_prior_works[{prior_record_id,overlap_or_similarity,prior_similarity_anchor/quote,proposal_anchor/quote,claimed_delta,unresolved_limitations,pair_coverage_verdict}];"
        "preconditions(P01..P04;grounded_in_evidence|explicit_assumption|blocked_or_contradicted);assessment:{feasibility_verdict,pending_verification_gates,blocking_precondition_ids};failure_risks;claims(>=6,6 dims,unknown=>low,cite ALL comparisons);conflicts|no_conflict_reason;gaps|no_gap_reason;uncertainty[+]."
    )

def cmd_inspect(ctx: dict, args: argparse.Namespace) -> int:
    cap = cap_chars(args.max_chars)
    offset = decode_cursor(args.cursor)
    offset = args.offset if offset is None else offset
    w = ctx["work"]
    if args.state:
        st = ctx["manager"].load() if ctx["manager"].exists() else {"status": "uninitialized"}
        return emit(st, ctx, "inspect", max_chars=cap)
    if args.contract:
        notes: list[str] = []
        schema = discover_output_contract(safe_load_case(ctx), notes)
        return emit({"output_contract": schema, "notes": notes}, ctx, "inspect", max_chars=cap)
    if args.task or args.case:
        both = args.task and args.case
        parts = []
        sub_cap = cap // 2 if both else cap
        for flag, path in (("--task", ctx["task"]), ("--case", ctx["case"])):
            if not getattr(args, flag.lstrip("-")):
                continue
            if not path.is_file():
                parts.append(bounded_json({"missing": str(path.name)}, max_chars=sub_cap))
                continue
            page = paginate_items(
                path.read_text("utf-8-sig", errors="replace").splitlines(),
                offset=offset,
                limit=args.limit or 20,
                max_chars=sub_cap,
                cmd_prefix=entry_cmd("inspect", flag),
            )
            parts.append(page["rendered"])
        return emit("\n".join(parts), ctx, "inspect", max_chars=cap)
    if getattr(args, "guide", None):
        if not (w / "topic_digest.json").is_file():
            acc = ErrorAccumulator("inspect")
            acc.add("INVENTORY_MISSING", "topic_digest.json missing", path="$", fix_hint="先运行 inventory。")
            return fail_step(ctx, "inspect", acc, entry_cmd("inventory"), cap)
        guide_stage = getattr(args, "stage", None) or args.guide
        guide_txt = build_guide_text(ctx, guide_stage)
        if len(guide_txt) > cap and args.guide == "all":
            guide_txt = truncate_text_bounded(guide_txt, cap - 120) + "\n# run --guide protocol | matrix | novelty for full per-stage specs"
        return emit(guide_txt, ctx, "inspect", max_chars=cap)
    if args.skeleton_hints:
        hp = w / "skeleton_hints.json"
        if not hp.is_file():
            acc = ErrorAccumulator("inspect")
            acc.add("HINTS_MISSING", "skeleton_hints.json missing", path="$", fix_hint="先运行 inventory 或 plan --emit-skeleton。")
            return fail_step(ctx, "inspect", acc, entry_cmd("inventory"), cap)
        hints = load(hp)
        items = [
            f"case={hints.get('case_id')}|proposals={hints.get('proposal_records')}|has_prop={hints.get('has_proposal_material')}|fixtures={json.dumps(hints.get('input_fixtures', []), ensure_ascii=False, separators=(',', ':'))}"
        ]
        elig = hints.get("eligible_records") or []
        if isinstance(elig, list):
            for idx in range(0, len(elig), 4):
                items.append("eligible: " + "; ".join(
                    f"{el.get('record_id')}({el.get('source_id')},{el.get('availability')},{el.get('study_cluster_id')},dup={el.get('duplicate_of')})"
                    for el in elig[idx : idx + 4] if isinstance(el, dict)
                ))
        enums = hints.get("allowed_enums") or {}
        if isinstance(enums, dict):
            for ek in ("frameworks", "screening_decisions", "reported_status", "comparison_dims", "polarity", "claim_kind", "claim_dimensions", "strength", "criticality", "pair_coverage_verdicts", "feasibility_dimensions", "feasibility_states", "feasibility_verdicts"):
                if ek in enums:
                    items.append(f"enum.{ek}=" + json.dumps(enums[ek], ensure_ascii=False, separators=(",", ":")))
            if "allowed_verdicts" in enums:
                for nk, nv in enums["allowed_verdicts"].items():
                    items.append(f"verdict[{nk}]={nv}")
        tmpls = hints.get("item_templates") or {}
        if isinstance(tmpls, dict):
            for sk, sv in tmpls.items():
                items.append(f"tmpl.{sk}=" + json.dumps(sv, ensure_ascii=False, separators=(",", ":")))
        items.append("id_rules=subquestion:^Q\\d+$(Q01 only)|risk_id:^R\\d+$(R01 NOT FR01)|*_source_id:Sxx(S01 NOT R01)|r2:include|exclude|not_applicable(boundary=>r2=exclude+boundary_comparison:true)")
        items.append("flow=plan -> execute -> run-auto --resume-from reconcile (conflicts.counter_record_id MUST also be cited in left or right claim; no bare prose digits)")
        page = paginate_items(items, offset=offset, limit=max(args.limit or 20, 40), max_chars=cap, cmd_prefix=entry_cmd("inspect", "--skeleton-hints"))
        return emit(page["rendered"], ctx, "inspect", max_chars=cap)
    if not (w / "topic_digest.json").is_file():
        acc = ErrorAccumulator("inspect")
        acc.add("INVENTORY_MISSING", "topic_digest.json missing", path="$", fix_hint="先运行 inventory。")
        return fail_step(ctx, "inspect", acc, entry_cmd("inventory"), cap)
    extra = [
        "--max-chars", str(cap),
        "--offset", str(offset),
        "--char-offset", str(args.char_offset),
    ]
    if args.limit is not None:
        extra += ["--limit", str(args.limit)]
    for flag in ("regex", "conflicts", "fixtures", "references", "proposals", "summary", "records", "evidence", "sources"):
        if getattr(args, flag, False):
            extra.append("--" + flag)
    if args.search == "":
        d_idx = load(w / "topic_digest.json") if (w / "topic_digest.json").is_file() else {}
        return emit(
            {
                "hint": "pass --search <keyword> (e.g. --search PDMS) or use inspect --records / --evidence",
                "records": len(arr(d_idx.get("records"))),
                "next_cmd": entry_cmd("inspect", "--evidence"),
            },
            ctx,
            "inspect",
            max_chars=cap,
        )
    for flag in ("source", "record", "cluster", "search"):
        val = getattr(args, flag, None)
        if val:
            extra += ["--" + flag, val]
    proc = call_script(ctx, "inspect_corpus", extra)
    if proc.returncode != 0:
        acc = ErrorAccumulator("inspect")
        acc.add("INSPECT_FAILED", (proc.stderr or proc.stdout).strip()[:400], path="$", fix_hint="确认已运行 inventory 且查询参数正确。")
        return fail_step(ctx, "inspect", acc, entry_cmd("inventory"), cap)
    return emit(proc.stdout.rstrip("\n"), ctx, "inspect", max_chars=cap)


def _prefill_matrix_lock(ctx: dict) -> None:
    w = ctx["work"]
    if not (w / "protocol.json").is_file():
        return
    p = load(w / "protocol.json")
    ver = string(p.get("criteria_version"))
    sha = string(p.get("criteria_sha256"))
    sk = w / "prior_work_matrix_skeleton.json"
    if sk.is_file():
        m = load(sk)
        m["criteria_version"] = ver
        m["criteria_sha256"] = sha
        write(sk, m)


def _prefill_novelty_hints(ctx: dict) -> None:
    w = ctx["work"]
    if not (w / "protocol.json").is_file() or not (w / "prior_work_audit.json").is_file():
        return
    p = load(w / "protocol.json")
    m = load(w / "prior_work_audit.json")
    hp = w / "skeleton_hints.json"
    if hp.is_file():
        hints = load(hp)
        hints["criteria_version"] = p.get("criteria_version")
        hints["criteria_sha256"] = p.get("criteria_sha256")
        hints["included_records"] = [s["record_id"] for s in m.get("screening", []) if s.get("r2") == "include"]
        hints["excluded_records"] = [s["record_id"] for s in m.get("screening", []) if s.get("r2") != "include"]
        hints["local_search_queries"] = [
            dict(subquestion=r.get("subquestion"), query=r.get("query"), anchors=r.get("anchors", []))
            for r in p.get("local_results", [])
        ]
        write(hp, hints)


def cmd_plan(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("plan")
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    w = ctx["work"]
    cap = cap_chars(args.max_chars)
    if args.emit_skeleton:
        if not (w / "topic_digest.json").is_file():
            rc = cmd_inventory(ctx, args)
            if rc != 0:
                return rc
        else:
            from topic_digest import build_skeletons
            d = load(w / "topic_digest.json")
            build_skeletons(w, d)
        next_cmd = entry_cmd("plan", '--plan "$W/topic_protocol.json"')
        return emit(
            dict(
                step="plan",
                skeleton_written=True,
                skeletons=[
                    "topic_protocol_skeleton.json",
                    "prior_work_matrix_skeleton.json",
                    "novelty_feasibility_skeleton.json",
                ],
                skeleton_hints="skeleton_hints.json",
                next_cmd=next_cmd,
            ),
            ctx,
            "plan",
            max_chars=cap,
        )
    if not (w / "topic_digest.json").is_file():
        acc.add("INVENTORY_MISSING", "topic_digest.json missing", path="$", fix_hint="先运行 inventory。")
        return fail_step(ctx, "plan", acc, entry_cmd("inventory"), cap)
    proto_path = Path(args.plan or args.reuse_plan or (w / "topic_protocol.json"))
    if not proto_path.is_file():
        acc.add(
            "PROTOCOL_MISSING",
            f"protocol file missing: {proto_path}",
            path="$.protocol",
            fix_hint="复制 $W/topic_protocol_skeleton.json 为 $W/topic_protocol.json 并填实全部空槽后重试。",
        )
        return fail_step(ctx, "plan", acc, entry_cmd("plan", '--plan "$W/topic_protocol.json"'), cap)
    proc = call_script(ctx, "topic_protocol", ["--protocol", str(proto_path), "--summary", "--max-chars", str(cap)])
    if proc.returncode != 0:
        collect_stage_errors(
            ctx,
            acc,
            ("protocol_errors.json", "protocol.rejected.json"),
            proc,
            "查看 $W/protocol_errors.json 修复全部阻塞项（注意：勿让被拒绝的 $W/topic_protocol.json 与已锁 $W/protocol.input.json 失步，须重跑 plan 至 rc=0 或还原）。",
        )
        return fail_step(ctx, "plan", acc, entry_cmd("plan", '--plan "$W/topic_protocol.json"'), cap)
    p = load(w / "protocol.json")
    write(w / "plan_locked.json", p)
    _prefill_matrix_lock(ctx)
    next_cmd = entry_cmd("execute", '--matrix "$W/prior_work_matrix.json"')
    ctx["manager"].record_step_ok(
        "plan",
        artifacts={"protocol": "protocol.json", "locked": "plan_locked.json"},
        next_cmd=next_cmd,
    )
    return emit(
        dict(
            step="plan",
            plan_valid=True,
            criteria_version=p.get("criteria_version"),
            criteria_sha256=p.get("criteria_sha256"),
            local_results=len(p.get("local_results") or ()),
            local_queries=[
                dict(subquestion=r.get("subquestion"), query=r.get("query"), negative_probe=bool(r.get("negative_probe")), hits=len(r.get("anchors") or ()))
                for r in arr(p.get("local_results"))[:20]
            ],
            negative_probe_records=sorted({
                row.get("record_id")
                for row in (load(w / "chunks.json") if (w / "chunks.json").is_file() else ())
                if row.get("anchor") in {
                    a for r in arr(p.get("local_results")) if r.get("negative_probe") for a in arr(r.get("anchors"))
                } and row.get("record_id")
            }),
            required_contradictory_records=sorted({
                row.get("record_id")
                for row in (load(w / "chunks.json") if (w / "chunks.json").is_file() else ())
                if row.get("record_id") and not row.get("in_references") and row.get("source_role") in ("prior_literature", "bibliography", "constraint_or_resource_doc") and (
                    row.get("anchor") in {a for r in arr(p.get("local_results")) if r.get("negative_probe") for a in arr(r.get("anchors"))}
                    or re.search(r"\b(?:failed|negative results?|no improvement|not significant|worse)\b|失效|未改善|负结果|不显著", string(row.get("text")), re.I)
                )
            }),
            fixtures=[
                {"fixture_id": f.get("fixture_id"), "novelty_id": obj(f.get("opinion")).get("novelty_id")}
                for f in arr(load(w / "topic_digest.json").get("input_fixtures"))
            ] if (w / "topic_digest.json").is_file() else [],
            next_stage_checklist=(
                "matrix: r2 ONLY include|exclude|not_applicable (boundary=>r2=exclude+boundary_comparison:true); "
                "perspective_a/b ONLY include|exclude; limitations needs is_directly_comparable+non_comparability_reasons; "
                "contradictory_evidence covers required_contradictory_records and puts fixture_ids+target_question_or_assumption+arbitration INSIDE the matching item."
            ),
            next_cmd=next_cmd,
        ),
        ctx,
        "plan",
        max_chars=cap,
    )


def cmd_execute(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("execute")
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    w = ctx["work"]
    cap = cap_chars(args.max_chars)
    if args.rollback_to:
        target = normalize_step_name(args.rollback_to)
        do_rollback(ctx, target)
        if STEPS.index(target) < STEPS.index("execute") and not args.resume_from:
            return emit(dict(step="rollback", rolled_back_to=target, next_cmd=entry_cmd(target)), ctx, "execute", max_chars=cap)
    if args.resume_from:
        return cmd_run_auto(ctx, args)
    if not (w / "protocol.json").is_file():
        acc.add("PLAN_MISSING", "protocol.json missing", path="$.protocol", fix_hint="先运行 plan --plan $W/topic_protocol.json。")
        return fail_step(ctx, "execute", acc, entry_cmd("plan", '--plan "$W/topic_protocol.json"'), cap)
    matrix_path = Path(args.matrix or (w / "prior_work_matrix.json"))
    if not matrix_path.is_file():
        acc.add(
            "MATRIX_MISSING",
            f"matrix file missing: {matrix_path}",
            path="$.matrix",
            fix_hint="复制 $W/prior_work_matrix_skeleton.json 为 $W/prior_work_matrix.json（含已预填的 criteria_sha256）并填实后重试。",
        )
        return fail_step(ctx, "execute", acc, entry_cmd("execute", '--matrix "$W/prior_work_matrix.json"'), cap)
    proc = call_script(ctx, "prior_work_auditor", ["--matrix", str(matrix_path), "--summary", "--max-chars", str(cap)])
    if proc.returncode != 0:
        collect_stage_errors(
            ctx,
            acc,
            ("prior_work_audit_errors.json", "prior_work_audit.rejected.json"),
            proc,
            "查看 $W/prior_work_audit_errors.json 或 $W/prior_work_audit.rejected.json 修复全部阻塞项。",
        )
        return fail_step(ctx, "execute", acc, entry_cmd("execute", '--matrix "$W/prior_work_matrix.json"'), cap)
    m = load(w / "prior_work_audit.json")
    _prefill_novelty_hints(ctx)
    next_cmd = entry_cmd("reconcile", '--payload "$W/novelty_feasibility.json"')
    ctx["manager"].record_step_ok(
        "execute",
        artifacts={"prior_work_audit": "prior_work_audit.json", "snippet": "verified_prior_work_snippet.md"},
        next_cmd=next_cmd,
    )
    return emit(
        dict(
            step="execute",
            accepted="prior_work_audit",
            funnel=m.get("funnel"),
            kappa=m.get("kappa"),
            compared_records=[r.get("record_id") for r in arr(m.get("prior_work_comparisons"))],
            contradictory_records=[r.get("record_id") for r in arr(m.get("contradictory_evidence"))],
            excluded_records=[r.get("record_id") for r in arr(m.get("screening")) if r.get("r2") != "include"],
            next_stage_checklist=(
                "novelty: proposal_source_id='Sxx'(NOT Rxx); coverage_boundary MUST include '本地' or 'local'; "
                "risk_id='R01'(NOT FR01) covering ALL pending Pxx; claims>=6 (6 dims) cite ALL compared_records & include cross-record synthesis; "
                "conflicts.counter_record_id MUST also be cited in left|right claim; gaps.query/subquestion MUST match protocol.local_results & anchor non-included or included limitations. "
                "Run reconcile first, then write bespoke $W/draft.md, then run-auto --resume-from compile."
            ),
            next_cmd=next_cmd,
        ),
        ctx,
        "execute",
        max_chars=cap,
    )


def cmd_reconcile(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("reconcile")
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    w = ctx["work"]
    cap = cap_chars(args.max_chars)
    if args.scaffold_draft:
        draft_path = w / "draft.md"
        if (w / "assessment_audit.json").is_file() and (w / "topic_digest.json").is_file() and (w / "protocol.json").is_file() and (w / "prior_work_audit.json").is_file():
            from contract_compiler import scaffold_draft
            scaffold_text = scaffold_draft(
                load(w / "topic_digest.json"),
                load(w / "protocol.json"),
                load(w / "prior_work_audit.json"),
                load(w / "assessment_audit.json"),
            )
        else:
            scaffold_text = (
                "# 科研选题评估草稿\n"
                "建议：在全部关键前提证实前仅开展低成本可停止小试，不外推至外部总体。\n"
                "停止条件：关键前提被反证、授权未批或指标未达阈值即停试并复盘。\n"
            )
        write(w / "draft_scaffold.md", scaffold_text)
        initialized = not draft_path.is_file() or not draft_path.read_text("utf-8").strip()
        if initialized:
            write(draft_path, scaffold_text)
        return emit(dict(step="reconcile", scaffold_written=True, draft_initialized=initialized, next_cmd=entry_cmd("reconcile")), ctx, "reconcile", max_chars=cap)
    if not (w / "prior_work_audit.json").is_file():
        acc.add("PRIOR_AUDIT_MISSING", "prior_work_audit.json missing", path="$", fix_hint="先运行 execute --matrix $W/prior_work_matrix.json。")
        return fail_step(ctx, "reconcile", acc, entry_cmd("execute", '--matrix "$W/prior_work_matrix.json"'), cap)
    payload_path = Path(args.payload or (w / "novelty_feasibility.json"))
    if not payload_path.is_file():
        acc.add(
            "PAYLOAD_MISSING",
            f"payload file missing: {payload_path}",
            path="$.payload",
            fix_hint="复制 $W/novelty_feasibility_skeleton.json 为 $W/novelty_feasibility.json 并填实后重试。",
        )
        return fail_step(ctx, "reconcile", acc, entry_cmd("reconcile", '--payload "$W/novelty_feasibility.json"'), cap)
    proc = call_script(ctx, "novelty_and_feasibility_auditor", ["--payload", str(payload_path), "--summary", "--max-chars", str(cap)])
    if proc.returncode != 0:
        collect_stage_errors(
            ctx,
            acc,
            ("assessment_audit_errors.json", "assessment_audit.rejected.json"),
            proc,
            "查看 $W/assessment_audit_errors.json 或 $W/assessment_audit.rejected.json 修复全部阻塞项。",
        )
        return fail_step(ctx, "reconcile", acc, entry_cmd("reconcile", '--payload "$W/novelty_feasibility.json"'), cap)
    n = load(w / "assessment_audit.json")
    next_cmd = entry_cmd("run-auto", "--resume-from compile")
    ctx["manager"].record_step_ok(
        "reconcile",
        artifacts={"assessment_audit": "assessment_audit.json", "snippet": "verified_claims_snippet.md"},
        next_cmd=next_cmd,
    )
    return emit(
        dict(
            step="reconcile",
            accepted="assessment_audit",
            feasibility=obj(n.get("feasibility_assessment")).get("feasibility_verdict"),
            novelty=[r.get("novelty_verdict") for r in arr(n.get("novelty_claims"))],
            draft_guidance="Read $W/verified_claims_snippet.md & $S/resources/feasibility_and_report_template.md; write bespoke $W/draft.md (opening verdict, lowest-cost first test, stop rule, cross-record [Cxx] synthesis) BEFORE running compile.",
            next_cmd=next_cmd,
        ),
        ctx,
        "reconcile",
        max_chars=cap,
    )


def cmd_compile(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("compile")
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    w = ctx["work"]
    cap = cap_chars(args.max_chars)
    draft = Path(args.draft_report) if args.draft_report else (w / "draft.md")
    extra = [
        "--case", str(ctx["case"]),
        "--output", str(ctx["output"]),
        "--draft-report", str(draft),
        "--scaffold-draft",
        "--append-missing-claims",
        "--summary",
        "--max-chars", str(cap),
    ]
    if args.projection:
        extra += ["--projection", str(args.projection)]
    proc = call_script(ctx, "contract_compiler", extra)
    if proc.returncode != 0:
        collect_stage_errors(
            ctx,
            acc,
            ("candidate.json", "partial_diagnostics.json"),
            proc,
            "核对 $W/draft.md 锚点与数字、并确认 Step 2-4 审核均已通过。",
        )
        return fail_step(ctx, "compile", acc, entry_cmd("compile"), cap)
    next_cmd = entry_cmd("audit")
    ctx["manager"].record_step_ok("compile", artifacts={"candidate": "candidate.json"}, next_cmd=next_cmd)
    return emit(
        dict(
            step="compile",
            status="ok",
            artifacts=["result.json", "report.md", "prior_work_matrix.csv", "novelty_feasibility_matrix.csv", "tool_trace.json", "final_reply_brief.md"],
            next_cmd=next_cmd,
        ),
        ctx,
        "compile",
        max_chars=cap,
    )


def cmd_audit(ctx: dict, args: argparse.Namespace) -> int:
    acc = ErrorAccumulator("audit")
    ensure_state(ctx, safe_load_case(ctx).get("case_id"))
    w = ctx["work"]
    o = ctx["output"]
    cap = cap_chars(args.max_chars)
    proc = call_script(ctx, "consistency_auditor", ["--case", str(ctx["case"]), "--output", str(o), "--summary", "--max-chars", str(cap)])
    gate = load(w / "gate_report.json") if (w / "gate_report.json").is_file() else {}
    if proc.returncode != 0:
        collect_stage_errors(
            ctx,
            acc,
            ("gate_report.json",),
            proc,
            "查看 $W/gate_report.json 定位失败门禁；内容变动须重新 compile 再 audit。",
        )
        return fail_step(ctx, "audit", acc, entry_cmd("audit"), cap)
    brief_text = (o / "final_reply_brief.md").read_text("utf-8") if (o / "final_reply_brief.md").is_file() else ""
    res_json = load(o / "result.json") if (o / "result.json").is_file() else {}
    ctx["manager"].record_step_ok("audit", artifacts={"gate_report": "gate_report.json"}, next_cmd="", status="complete")
    return emit(
        dict(
            step="audit",
            gate_status=gate.get("status", "complete"),
            result_status=res_json.get("status"),
            gates_passed=gate.get("gates_passed", 8),
            gates=gate.get("gates", {}),
            blocking_issues=[],
            brief_tokens=estimate_tokens(brief_text),
            brief_chars=len(brief_text),
            brief_preview=brief_text,
        ),
        ctx,
        "audit",
        max_chars=cap,
    )


def cmd_status(ctx: dict, args: argparse.Namespace) -> int:
    st = ctx["manager"].load() if ctx["manager"].exists() else {"status": "uninitialized"}
    diag = load(ctx["work"] / "partial_diagnostics.json") if (ctx["work"] / "partial_diagnostics.json").is_file() else {}
    gate = load(ctx["work"] / "gate_report.json") if (ctx["work"] / "gate_report.json").is_file() else {}
    view = dict(
        case_id=st.get("case_id"),
        status=st.get("status"),
        current_step=st.get("current_step"),
        completed_steps=st.get("completed_steps"),
        failed_step=st.get("failed_step"),
        blocking_issues=st.get("blocking_issues", [])[:10],
        resume_from_hint=st.get("resume_from_hint"),
        next_cmd=st.get("next_cmd"),
        gate_status=gate.get("status"),
        gates_passed=gate.get("gates_passed"),
        diagnostics_status=diag.get("status"),
        uncomputed_required_fields=diag.get("uncomputed_required_fields", []),
    )
    return emit(view, ctx, "status", max_chars=cap_chars(args.max_chars))


def cmd_probe(ctx: dict, args: argparse.Namespace) -> int:
    cap = cap_chars(args.max_chars)
    cmd = list(args.cmd or ())
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if not cmd:
        acc = ErrorAccumulator("probe")
        acc.add("PROBE_EMPTY", "probe requires a read-only command after --", path="$.cmd", fix_hint='示例: probe --work "$W" -- wc -l "$W/chunks.json"')
        return fail_step(ctx, "probe", acc, entry_cmd("status"), cap)
    proc = call_script(ctx, "tool_runner", ["--max-chars", str(cap), "--", *cmd])
    out = proc.stdout or proc.stderr
    return emit(out, ctx, "probe", code=proc.returncode, max_chars=cap)


def cmd_run_auto(ctx: dict, args: argparse.Namespace) -> int:
    w = ctx["work"]
    if getattr(args, "rollback_to", None):
        target = normalize_step_name(args.rollback_to)
        do_rollback(ctx, target)
        start = target
    elif getattr(args, "resume_from", None):
        start = normalize_step_name(args.resume_from)
    else:
        st = ctx["manager"].load() if ctx["manager"].exists() else {}
        done = set(st.get("completed_steps") or ())
        start = next((s for s in STEPS if s not in done), "audit")
    start_idx = STEPS.index(start)
    plan_p = str(getattr(args, "plan", None) or (w / "topic_protocol.json"))
    matrix_p = str(getattr(args, "matrix", None) or (w / "prior_work_matrix.json"))
    payload_p = str(getattr(args, "payload", None) or (w / "novelty_feasibility.json"))
    seq = [
        ("bootstrap", ["bootstrap"]),
        ("inventory", ["inventory", *(["--stdlib-only"] if getattr(args, "stdlib_only", False) else [])]),
        ("plan", ["plan", "--plan", plan_p]),
        ("execute", ["execute", "--matrix", matrix_p]),
        ("reconcile", ["reconcile", "--payload", payload_p]),
        ("compile", ["compile", *(["--draft-report", str(args.draft_report)] if getattr(args, "draft_report", None) else []), *(["--projection", str(args.projection)] if getattr(args, "projection", None) else [])]),
        ("audit", ["audit"]),
    ]
    for sname, sub_argv in seq:
        if STEPS.index(sname) < start_idx:
            continue
        if sname == "bootstrap" and (w / "scan_bootstrap.json").is_file() and (ctx["output"] / "result.json").is_file():
            continue
        if sname == "inventory" and (w / "topic_digest.json").is_file() and (w / "skeleton_hints.json").is_file():
            if not load(w / "topic_digest.json").get("blocking_issues"):
                continue
        rc = dispatch([*sub_argv, "--work", str(w), "--input", str(ctx["input"]), "--output", str(ctx["output"]), "--case", str(ctx["case"])])
        if rc != 0:
            return rc
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="S9 Topic Novelty Assessment single-entry Card A runner")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--work")
        sp.add_argument("--input")
        sp.add_argument("--output")
        sp.add_argument("--case")
        sp.add_argument("--task")
        sp.add_argument("--max-chars", dest="max_chars", type=int, default=HARD_MAX_CHARS)

    common(sub.add_parser("bootstrap"))

    sp_inv = sub.add_parser("inventory")
    common(sp_inv)
    sp_inv.add_argument("--bootstrap", action="store_true")
    sp_inv.add_argument("--stdlib-only", dest="stdlib_only", action="store_true")
    sp_inv.add_argument("--exclude", nargs="*", default=[])

    sp_ins = sub.add_parser("inspect")
    sp_ins.add_argument("--work")
    sp_ins.add_argument("--input")
    sp_ins.add_argument("--output")
    sp_ins.add_argument("--case-path", dest="case_path")
    sp_ins.add_argument("--task-path", dest="task_path")
    sp_ins.add_argument("--max-chars", dest="max_chars", type=int, default=HARD_MAX_CHARS)
    for flag in ("summary", "task", "case", "state", "contract", "skeleton-hints", "proposals", "fixtures", "conflicts", "references", "regex", "records", "evidence", "sources"):
        sp_ins.add_argument("--" + flag, action="store_true")
    sp_ins.add_argument("--guide", nargs="?", const="all", choices=("all", "protocol", "matrix", "novelty"))
    sp_ins.add_argument("--stage", choices=("all", "protocol", "matrix", "novelty"))
    for flag in ("source", "record", "cluster", "cursor"):
        sp_ins.add_argument("--" + flag)
    sp_ins.add_argument("--search", nargs="?", const="")
    sp_ins.add_argument("--offset", type=int, default=0)
    sp_ins.add_argument("--char-offset", dest="char_offset", type=int, default=0)
    sp_ins.add_argument("--limit", type=int, default=None)

    sp_plan = sub.add_parser("plan")
    common(sp_plan)
    sp_plan.add_argument("--emit-skeleton", dest="emit_skeleton", action="store_true")
    sp_plan.add_argument("--stdlib-only", dest="stdlib_only", action="store_true")
    sp_plan.add_argument("--plan")
    sp_plan.add_argument("--reuse-plan", dest="reuse_plan")

    sp_exec = sub.add_parser("execute")
    common(sp_exec)
    sp_exec.add_argument("--matrix")
    sp_exec.add_argument("--payload")
    sp_exec.add_argument("--plan")
    sp_exec.add_argument("--draft-report", dest="draft_report")
    sp_exec.add_argument("--projection")
    sp_exec.add_argument("--resume-from", dest="resume_from")
    sp_exec.add_argument("--rollback-to", dest="rollback_to")
    sp_exec.add_argument("--stdlib-only", dest="stdlib_only", action="store_true")

    sp_rec = sub.add_parser("reconcile")
    common(sp_rec)
    sp_rec.add_argument("--payload")
    sp_rec.add_argument("--scaffold-draft", dest="scaffold_draft", action="store_true")

    sp_cmp = sub.add_parser("compile")
    common(sp_cmp)
    sp_cmp.add_argument("--draft-report", dest="draft_report")
    sp_cmp.add_argument("--projection")
    sp_cmp.add_argument("--append-missing-claims", dest="append_missing_claims", action="store_true")
    sp_cmp.add_argument("--scaffold-draft", dest="scaffold_draft", action="store_true")

    common(sub.add_parser("audit"))
    common(sub.add_parser("status"))

    sp_auto = sub.add_parser("run-auto")
    common(sp_auto)
    sp_auto.add_argument("--resume-from", dest="resume_from")
    sp_auto.add_argument("--rollback-to", dest="rollback_to")
    sp_auto.add_argument("--stdlib-only", dest="stdlib_only", action="store_true")
    sp_auto.add_argument("--plan")
    sp_auto.add_argument("--matrix")
    sp_auto.add_argument("--payload")
    sp_auto.add_argument("--draft-report", dest="draft_report")
    sp_auto.add_argument("--projection")

    sp_prb = sub.add_parser("probe")
    common(sp_prb)
    sp_prb.add_argument("cmd", nargs=argparse.REMAINDER)

    return p


HANDLERS = {
    "bootstrap": cmd_bootstrap,
    "inventory": cmd_inventory,
    "inspect": cmd_inspect,
    "plan": cmd_plan,
    "execute": cmd_execute,
    "reconcile": cmd_reconcile,
    "compile": cmd_compile,
    "audit": cmd_audit,
    "status": cmd_status,
    "run-auto": cmd_run_auto,
    "probe": cmd_probe,
}


def dispatch(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        ctx = resolve_ctx(args)
    except (OSError, ValueError) as exc:
        acc = ErrorAccumulator("init")
        acc.add("INIT_ERROR", str(exc), path="$", fix_hint="提供 --work --input --output，或先运行 bootstrap。")
        print(acc.to_bounded_text(HARD_MAX_CHARS))
        return 2
    try:
        return HANDLERS[args.command](ctx, args)
    except Exception as exc:
        acc = ErrorAccumulator(args.command)
        acc.add("RUNTIME_ERROR", f"{type(exc).__name__}: {str(exc)[:300]}", path="$", fix_hint="查看 $W/state.json 或运行 status。")
        return fail_step(ctx, args.command, acc, entry_cmd("status"))


if __name__ == "__main__":
    raise SystemExit(dispatch())
