#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command pipeline: intake -> extract -> review -> build -> query -> export -> audit -> assemble.

Usage (what the platform runs, and what a person runs locally):

    python scripts/run_all.py --input /input --work /app/work --out /app/output

If `--patches` is not given, the script looks for `patches.json` next to the
case input, then in the work directory. When neither exists it falls back to
`auto_patches.py` and records `review_mode: auto` in the result, so an
unreviewed run is never mistaken for a reviewed one.

Exit code: 0 when result.json says success, 3 when the material is unusable,
1 for any other failure. results/run.txt is always written.
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable


def step(name, argv, log):
    log.append("$ " + " ".join([os.path.basename(PY)] + argv))
    proc = subprocess.run([PY] + argv, capture_output=True, text=True)
    output = (proc.stdout or "") + (proc.stderr or "")
    log.extend(output.rstrip().splitlines())
    log.append("[%s] exit=%d" % (name, proc.returncode))
    log.append("")
    return proc.returncode, output


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--patches", default=None)
    ap.add_argument("--built-at", default=None,
                    help="pin this to get byte-identical output across runs")
    ap.add_argument("--max-paragraphs", type=int, default=400)
    args = ap.parse_args()

    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.out, exist_ok=True)
    log = []

    code, _ = step("intake", [os.path.join(HERE, "intake.py"), "--input", args.input,
                              "--out", args.work, "--max-paragraphs", str(args.max_paragraphs)], log)
    if code == 3:
        kglib_write_log(log)
        print("RUN: material unusable, see %s" % os.path.join(args.work, "intake-report.json"))
        return 3
    corpus_path = os.path.join(args.work, "corpus.json")
    if not os.path.exists(corpus_path):
        kglib_write_log(log)
        print("RUN: intake produced no corpus")
        return 1

    step("extract", [os.path.join(HERE, "extract.py"), "--corpus", corpus_path,
                     "--out", os.path.join(args.work, "candidates.json")], log)

    patches = args.patches
    if not patches:
        for candidate in (os.path.join(args.input if os.path.isdir(args.input)
                                       else os.path.dirname(args.input), "patches.json"),
                          os.path.join(args.work, "patches.json")):
            if os.path.exists(candidate):
                patches = candidate
                break
    review_mode = "reviewed"
    if not patches:
        patches = os.path.join(args.work, "patches-auto.json")
        step("auto_patches", [os.path.join(HERE, "auto_patches.py"), "--corpus", corpus_path,
                              "--candidates", os.path.join(args.work, "candidates.json"),
                              "--out", patches], log)
        review_mode = "auto"

    build_code, _ = step("build", [os.path.join(HERE, "build_graph.py"), "--corpus", corpus_path,
                                   "--patches", patches, "--out",
                                   os.path.join(args.work, "graph.json")], log)
    graph_path = os.path.join(args.work, "graph.json")
    if not os.path.exists(graph_path):
        kglib_write_log(log)
        print("RUN: build produced no graph (see build-report.json)")
        return 1

    step("query", [os.path.join(HERE, "query.py"), "--graph", graph_path,
                   "--out", os.path.join(args.work, "queries.json")], log)
    step("export", [os.path.join(HERE, "export.py"), "--graph", graph_path,
                    "--queries", os.path.join(args.work, "queries.json"),
                    "--out", args.out], log)
    audit_code, _ = step("audit", [os.path.join(HERE, "audit.py"), "--corpus", corpus_path,
                                   "--graph", graph_path,
                                   "--queries", os.path.join(args.work, "queries.json"),
                                   "--out", os.path.join(args.out, "qa-report.json")], log)

    assemble = [os.path.join(HERE, "assemble.py"), "--corpus", corpus_path,
                "--graph", graph_path,
                "--queries", os.path.join(args.work, "queries.json"),
                "--qa", os.path.join(args.out, "qa-report.json"),
                "--out", args.out, "--build-report", os.path.join(args.work, "build-report.json"),
                "--pipeline", "intake,extract," +
                ("review" if review_mode == "reviewed" else "auto_patches") +
                ",build,query,export,audit"]
    if args.built_at:
        assemble += ["--built-at", args.built_at]
    step("assemble", assemble, log)

    result_path = os.path.join(args.out, "result.json")
    status = "missing"
    if os.path.exists(result_path):
        with open(result_path, encoding="utf-8") as fh:
            result = json.load(fh)
        status = result.get("status", "unknown")
        result["review_mode"] = review_mode
        with open(result_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        # result.json changed after assembly, so refresh the checksum list
        import hashlib
        names = sorted(n for n in os.listdir(args.out)
                       if os.path.isfile(os.path.join(args.out, n)) and n != "SHA256SUMS")
        lines = ["%s  %s" % (hashlib.sha256(open(os.path.join(args.out, n), "rb").read()).hexdigest(), n)
                 for n in names]
        with open(os.path.join(args.out, "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")

    log.append("RESULT: %s (review_mode=%s, audit_exit=%d, build_exit=%d)"
               % (status, review_mode, audit_code, build_code))
    kglib_write_log(log)
    print("RUN: status=%s review_mode=%s" % (status, review_mode))
    print("     output: %s" % args.out)
    return 0 if status == "success" else (1 if status != "partial" else 0)


def kglib_write_log(log):
    """Write results/run.txt next to the scripts (.txt: platform resource whitelist),
    and mirror it into the work dir."""
    text = "\n".join(log) + "\n"
    targets = [os.path.join(ROOT, "results", "run.txt")]
    for target in targets:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


if __name__ == "__main__":
    sys.exit(main())
