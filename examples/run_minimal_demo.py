"""Replay synthetic input only. Output stays in an isolated temporary tree."""

from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import *


def execute(name, *args, expected=0):
    cmd = [sys.executable, "-B", str(ROOT / "scripts" / (name + ".py")), *map(str, args)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != expected:
        raise RuntimeError(f"{name} exit {r.returncode}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def demo(base, stdlib=False, source=None, finish=True, projection=None, append=True):
    w, o = base / "work", base / "output"
    source = source or ROOT / "examples/minimal_case"
    case = source / "case.json"
    replay = load(ROOT / "examples/minimal_case_replay.json")
    common = ["--work", w, "--case", case, "--output", o]
    execute("topic_digest", "--input", source, *common, *(["--stdlib-only"] if stdlib else []))
    assert load(o / "result.json").get("status") not in ("complete", "completed", "ok", "success")
    for name, key, opt in zip(
        STAGES[1:4],
        ("topic_protocol", "prior_work_matrix", "novelty_feasibility"),
        ("protocol", "matrix", "payload"),
    ):
        path = w / (key + ".json")
        write(path, replay[key])
        execute(name, "--work", w, "--" + opt, path)
    write(w / "draft.md", replay["draft_report"])
    execute(
        "contract_compiler",
        *common,
        "--draft-report",
        w / "draft.md",
        *(["--append-missing-claims"] if append else []),
        *(["--projection", projection] if projection else []),
    )
    if finish:
        execute("consistency_auditor", *common)
    return w, o, common


def fingerprint(o):
    r = load(o / "result.json")
    return dict(
        status=r["status"],
        funnel=r["funnel"],
        matrix=hashfile(o / "prior_work_matrix.csv"),
        novelty=r["summary"]["novelty"],
        feasibility=r["feasibility_assessment"],
        quotes=signature([x["citations"] for x in r["claims"]]),
        assessment=hashfile(o / "novelty_feasibility_matrix.csv"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--stdlib-only", action="store_true")
    p.add_argument("--keep-out", type=Path)
    a = p.parse_args()
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        w, o, _ = demo(Path(tmp), a.stdlib_only)
        print((o / "final_reply_brief.md").read_text())
        if a.keep_out:
            for name in ("work", "output"):
                dst = a.keep_out / name
                shutil.copytree(Path(tmp) / name, dst, dirs_exist_ok=True)
                for f in dst.rglob("*"):
                    if f.is_file():
                        os.chmod(f, 0o644)
            print(
                "kept 6 artifacts (0o644) under "
                + str(a.keep_out / "output")
                + " and work files under "
                + str(a.keep_out / "work")
            )
        print(dump(fingerprint(o)))
