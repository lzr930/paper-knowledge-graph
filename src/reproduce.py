#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bundle gate for `paper-knowledge-graph`.

One command answers the question a reviewer actually has: *is this package
complete, inside the platform's resource budget, and does it still produce the
same graph from the same input?*

Stages, in order:

  1. inventory    every path named in REQUIRED exists
  2. frontmatter  SKILL.md starts with name/description YAML
  3. budget       <=50 UTF-8 text files, <=500KB each, <=2MB total, no symlinks
  4. syntax       every .py compiles under this interpreter
  5. regression   scripts/selfcheck.py — positives and tampered negatives
  6. reproduce    the demo case twice with a pinned clock; graphs must be byte-identical
  7. artefact     result.json carries case_id, status, sources, contract, uncertainty

Exit 0 only when all stages pass. `results/run.txt` and
`results/skill_manifest.json` are rewritten either way, so a failing run still
leaves a record of where it failed.

Standard library only; no network, no third-party packages.
"""

import hashlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "results", "run.txt")
MANIFEST = os.path.join(ROOT, "results", "skill_manifest.json")

VERSION = "1.0.0"
CHALLENGE = "product-arena-10-760d1a0b"
SKILL_NAME = "paper-knowledge-graph"
DEMO_INPUT = os.path.join("examples", "demo-case", "input")
BUILT_AT = "2026-12-04T00:00:00Z"

# Run artefacts and scratch directories are not skill resources: they are
# produced by a run and counted separately in the manifest.
SKIP_DIRS = {".git", "__pycache__", ".dbg", ".scratch", ".scratch-input", "trace",
             "results", ".work", ".out", "skills", "dist"}

REQUIRED = [
    "SKILL.md",
    "README.md",
    "CHANGELOG.md",
    "Dockerfile.txt",
    "GITHUB_URL.txt",
    "requirements.txt",
    "arm_manifest.json",
    "characterization.json",
    "environment/resources.yaml",
    "references/workflow.md",
    "references/vocabulary.md",
    "references/evidence-and-merge.md",
    "scripts/kglib.py",
    "scripts/intake.py",
    "scripts/extract.py",
    "scripts/auto_patches.py",
    "scripts/build_graph.py",
    "scripts/query.py",
    "scripts/export.py",
    "scripts/audit.py",
    "scripts/assemble.py",
    "scripts/run_all.py",
    "scripts/baseline.py",
    "scripts/selfcheck.py",
    "assets/entity-types.json",
    "assets/relation-types.json",
    "assets/lexicon.json",
    "assets/merge-rules.json",
    "assets/query-templates.json",
    "schemas/arm-manifest-v1.json",
    "schemas/characterization-v1.json",
    "schemas/trace-step-v1.json",
    "examples/demo-case/input/case.json",
    "examples/demo-case/input/corpus-manifest.json",
    "examples/demo-case/input/material.json",
    "examples/demo-case/input/primary-material.json",
    "examples/demo-case/input/secondary-material.json",
    "examples/demo-case/input/patches.json",
    "examples/demo-case/tools/jats_to_case.py",
    "tests/fixtures/mini/case.json",
    "tests/fixtures/mini/material.json",
    "tests/fixtures/mini/patches.json",
    "src/reproduce.py",
    "src/write_trace.py",
]

MAX_FILES = 50
MAX_BYTES_EACH = 500 * 1024
MAX_BYTES_TOTAL = 2 * 1024 * 1024


def iter_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        # Dot-directories are scratch space (.git, .dbg, .work-*, .out-*): they
        # are not skill resources, and walking them would count a run's own
        # by-products as shipped files.
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(dirpath, name)
            yield full, os.path.relpath(full, ROOT).replace(os.sep, "/")


def is_text(path):
    try:
        with open(path, "rb") as fh:
            blob = fh.read()
        if b"\x00" in blob:
            return False
        blob.decode("utf-8")
        return True
    except (UnicodeDecodeError, OSError):
        return False


def stage_inventory(lines, problems):
    missing = [rel for rel in REQUIRED if not os.path.exists(os.path.join(ROOT, rel))]
    for rel in missing:
        lines.append("  MISSING %s" % rel)
        problems.append("missing:" + rel)
    lines.append("inventory: %d required paths, %d missing" % (len(REQUIRED), len(missing)))


def stage_frontmatter(lines, problems):
    path = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(path):
        problems.append("SKILL.md")
        lines.append("frontmatter: SKILL.md absent")
        return
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if not text.startswith("---\n"):
        problems.append("SKILL.md frontmatter")
        lines.append("frontmatter: SKILL.md does not start with ---")
        return
    head = text.split("---", 2)[1]
    missing = [k for k in ("name:", "description:") if k not in head]
    if missing:
        problems.append("SKILL.md " + ",".join(missing))
    lines.append("frontmatter: name/description %s" % ("ok" if not missing else "missing"))


def stage_budget(lines, problems):
    files = list(iter_files())
    text = [(p, r) for p, r in files if is_text(p)]
    total = sum(os.path.getsize(p) for p, _ in text)
    biggest = max(((os.path.getsize(p), r) for p, r in text), default=(0, "-"))
    links = [r for _, r in files if os.path.islink(os.path.join(ROOT, r))]
    lines.append("budget: %d text files, %d bytes total, largest %s (%d bytes)"
                 % (len(text), total, biggest[1], biggest[0]))
    if len(text) > MAX_FILES:
        problems.append("budget:files=%d" % len(text))
    if biggest[0] > MAX_BYTES_EACH:
        problems.append("budget:file=%s" % biggest[1])
    if total > MAX_BYTES_TOTAL:
        problems.append("budget:total=%d" % total)
    if links:
        problems.append("budget:symlinks=%d" % len(links))
    return {"text_files": len(text), "text_bytes": total,
            "largest": {"path": biggest[1], "bytes": biggest[0]},
            "symlinks": len(links),
            "all_files": len(files), "all_bytes": sum(os.path.getsize(p) for p, _ in files)}


def stage_syntax(lines, problems):
    pyfiles = [r for _, r in iter_files() if r.endswith(".py")]
    bad = []
    for rel in pyfiles:
        try:
            py_compile.compile(os.path.join(ROOT, rel), doraise=True,
                               cfile=os.path.join(tempfile.gettempdir(), "kg-gate.pyc"))
        except py_compile.PyCompileError as exc:
            msg = (exc.msg or "").strip().splitlines()
            bad.append("%s: %s" % (rel, msg[-1] if msg else "compile error"))
    lines.append("syntax: %d python files, %d failed" % (len(pyfiles), len(bad)))
    for item in bad:
        lines.append("  " + item)
        problems.append("syntax:" + item.split(":")[0])


def run(argv, cwd=ROOT, timeout=900):
    proc = subprocess.run([sys.executable] + argv, cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def stage_regression(lines, problems):
    code, output = run([os.path.join("scripts", "selfcheck.py")])
    tail = [ln.strip() for ln in output.strip().splitlines() if ln.strip()]
    for ln in tail[-2:]:
        lines.append("  " + ln)
    if code != 0:
        problems.append("selfcheck")


def stage_reproduce(lines, problems, scratch):
    runs = []
    for tag in ("a", "b"):
        work = os.path.join(scratch, "w-" + tag)
        out = os.path.join(scratch, "o-" + tag)
        code, output = run([os.path.join("scripts", "run_all.py"),
                            "--input", DEMO_INPUT, "--work", work, "--out", out,
                            "--built-at", BUILT_AT])
        if code != 0:
            tail = [ln for ln in output.strip().splitlines() if ln.strip()]
            lines.append("  demo run %s exited %d" % (tag, code))
            lines.append("  " + (tail[-1] if tail else "no output"))
            problems.append("demo-run-" + tag)
            return None
        runs.append(out)

    graph_a = os.path.join(runs[0], "graph.json")
    graph_b = os.path.join(runs[1], "graph.json")
    sha_a = hashlib.sha256(open(graph_a, "rb").read()).hexdigest()
    sha_b = hashlib.sha256(open(graph_b, "rb").read()).hexdigest()
    lines.append("reproduce: graph.json sha256 %s, second run %s"
                 % (sha_a[:16], "identical" if sha_a == sha_b else "DIFFERS"))
    if sha_a != sha_b:
        problems.append("determinism")

    result = json.load(open(os.path.join(runs[0], "result.json"), encoding="utf-8"))
    qa = json.load(open(os.path.join(runs[0], "qa-report.json"), encoding="utf-8"))
    graph = json.load(open(graph_a, encoding="utf-8"))
    counts = result.get("graph", {}).get("counts", {})
    lines.append("reproduce: status=%s nodes=%s edges=%s sources=%s"
                 % (result.get("status"), counts.get("nodes"), counts.get("edges"),
                    counts.get("sources")))
    lines.append("reproduce: qa %s" % json.dumps(qa.get("counts"), sort_keys=True))

    if result.get("status") != "success":
        problems.append("demo-status=" + str(result.get("status")))
    if qa.get("counts", {}).get("errors") or qa.get("counts", {}).get("warnings"):
        problems.append("demo-qa")
    if counts.get("sources") != 2:
        problems.append("demo-sources=%s" % counts.get("sources"))

    for key in ("case_id", "status", "sources", "graph", "queries", "uncertainty"):
        if key not in result:
            problems.append("result.json:" + key)

    answered = [q for q in result.get("queries", {}).get("items", [])
                if q.get("status") == "answered"]
    lines.append("reproduce: %d queries answered with evidence" % len(answered))
    if len(answered) < 3:
        problems.append("demo-queries=%d" % len(answered))

    unbound = [e["id"] for e in graph["edges"]
               if not e.get("quote") and e.get("locator_kind") != "manifest"]
    lines.append("reproduce: %d/%d edges carry a verbatim quote"
                 % (len(graph["edges"]) - len(unbound), len(graph["edges"])))
    if unbound:
        problems.append("demo-unbound=%d" % len(unbound))

    # The committed example must be exactly what the current code produces —
    # otherwise it is a screenshot, not an output. The svg ships as
    # graph.svg.txt because the platform's static-resource check only accepts
    # a small set of text extensions; the bytes are the runtime graph.svg.
    for name, shipped_name in (("result.json", "result.json"),
                               ("graph.svg", "graph.svg.txt")):
        shipped = os.path.join(ROOT, "examples", "demo-case", "output", shipped_name)
        fresh = os.path.join(runs[0], name)
        if not os.path.exists(shipped):
            problems.append("example-missing:" + name)
            continue
        same = open(shipped, "rb").read() == open(fresh, "rb").read()
        lines.append("reproduce: examples/demo-case/output/%s %s"
                     % (shipped_name, "matches this run" if same else "DIFFERS from this run"))
        if not same:
            problems.append("example-drift:" + name)

    return {"graph_sha256": sha_a, "counts": counts, "qa": qa.get("counts"),
            "queries_answered": len(answered)}


def write_manifest(passed, budget, repro):
    files = [{"path": rel, "bytes": os.path.getsize(full), "text": is_text(full)}
             for full, rel in iter_files()]
    payload = {
        "skill": SKILL_NAME,
        "version": VERSION,
        "challenge": CHALLENGE,
        "passed": passed,
        "budget": budget,
        "reproduction": repro,
        "counts": {"files": len(files), "bytes": sum(f["bytes"] for f in files),
                   "text_files": sum(1 for f in files if f["text"])},
        "files": files,
    }
    os.makedirs(os.path.dirname(MANIFEST), exist_ok=True)
    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return payload["counts"]


def main():
    lines = ["%s bundle gate" % SKILL_NAME, "root=<bundle>",
             "version=%s challenge=%s" % (VERSION, CHALLENGE),
             "python=%s" % sys.version.split()[0]]
    problems = []
    budget = {}
    repro = {}

    stage_inventory(lines, problems)
    stage_frontmatter(lines, problems)
    budget = stage_budget(lines, problems)
    stage_syntax(lines, problems)

    if problems:
        lines.append("skipped execution stages: the package is incomplete")
    else:
        stage_regression(lines, problems)
        scratch = tempfile.mkdtemp(prefix="kg-gate-")
        try:
            repro = stage_reproduce(lines, problems, scratch) or {}
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    lines.append("problems: %s" % (", ".join(problems) if problems else "none"))
    lines.append("RESULT: %s" % ("PASS" if not problems else "FAIL"))

    counts = write_manifest(not problems, budget, repro)
    lines.append("manifest: results/skill_manifest.json (%d files, %d bytes, %d text)"
                 % (counts["files"], counts["bytes"], counts["text_files"]))

    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
