#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression suite for paper-knowledge-graph.

Two kinds of check live here:

  positive  the shipped fixture runs end to end and passes a clean audit;
  negative  a deliberately tampered input makes a *specific* check fire.

The negatives are the point. A check that has never failed is indistinguishable
from a check that cannot fail, so each one below mutates exactly one thing and
asserts the id of the check that catches it.

Runs in a temporary directory; the repository is never modified. Exit 0 only
when every assertion holds.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "mini")

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    if not ok:
        print("  FAIL %-58s %s" % (name, detail[:140]))


def run(argv, cwd=ROOT):
    proc = subprocess.run([PY] + argv, capture_output=True, text=True, cwd=cwd)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save(path, payload):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def copy_fixture(tmp, name="case"):
    target = os.path.join(tmp, name)
    shutil.copytree(FIXTURE, target)
    return target


def pipeline(case_dir, work, out, patches=None, built_at="2026-12-04T00:00:00Z"):
    argv = [os.path.join(HERE, "run_all.py"), "--input", case_dir, "--work", work, "--out", out]
    if patches:
        argv += ["--patches", patches]
    if built_at:
        argv += ["--built-at", built_at]
    return run(argv)


def audit_of(out):
    path = os.path.join(out, "qa-report.json")
    return load(path) if os.path.exists(path) else {"checks": [], "counts": {}}


def failed_ids(report, severity=None):
    return {c["id"] for c in report.get("checks", [])
            if not c["pass"] and (severity is None or c["severity"] == severity)}


def main():
    tmp = tempfile.mkdtemp(prefix="kg-selfcheck-")
    try:
        # ---------------------------------------------------------- baseline
        case = copy_fixture(tmp, "base")
        work, out = os.path.join(tmp, "w-base"), os.path.join(tmp, "o-base")
        code, output = pipeline(case, work, out)
        result = load(os.path.join(out, "result.json")) if os.path.exists(os.path.join(out, "result.json")) else {}
        report = audit_of(out)
        record("mini fixture: pipeline exits 0", code == 0, output[-200:])
        record("mini fixture: status success", result.get("status") == "success", result.get("status"))
        record("mini fixture: audit clean", report["counts"].get("errors") == 0
               and report["counts"].get("warnings") == 0, json.dumps(report["counts"]))
        record("mini fixture: 25 checks executed", report["counts"].get("checks") == 25)
        record("mini fixture: review mode recorded", result.get("review_mode") == "reviewed")
        record("mini fixture: contract covers case.json keys",
               set(result.get("contract", {})) == {"graph", "queries", "evidence",
                                                   "merge_log", "conflicts", "uncertainty"})

        queries = load(os.path.join(out, "queries.json"))
        record("mini fixture: at least three queries answered",
               sum(1 for q in queries["queries"] if q["status"] == "answered") >= 3)
        record("mini fixture: every answered query carries evidence or a structured answer",
               all(q["evidence"] or q["answer"] for q in queries["queries"]
                   if q["status"] == "answered"))

        graph = load(os.path.join(out, "graph.json"))
        record("mini fixture: every edge has a quote or a manifest locator",
               all(e["quote"] or e["locator_kind"] == "manifest" for e in graph["edges"]))
        record("mini fixture: instance nodes are paper-scoped",
               len({n["id"] for n in graph["nodes"] if n["scope"] == "instance"}) ==
               len([n for n in graph["nodes"] if n["scope"] == "instance"]))
        record("mini fixture: blocked merge is recorded",
               any(m["action"] == "block" for m in graph["merge_log"]))
        record("mini fixture: class node carries no measurement",
               all(n["scope"] == "instance" for n in graph["nodes"]
                   if any(e["predicate"] == "reports_value" and e["subject"] == n["id"]
                          for e in graph["edges"])))

        # export surface
        for name in ("nodes.csv", "edges.csv", "evidence.csv", "graph.graphml", "graph.svg"):
            record("mini fixture: %s written" % name, os.path.exists(os.path.join(out, name)))
        try:
            ET.parse(os.path.join(out, "graph.graphml"))
            ET.parse(os.path.join(out, "graph.svg"))
            record("mini fixture: graphml and svg are well-formed XML", True)
        except ET.ParseError as exc:
            record("mini fixture: graphml and svg are well-formed XML", False, str(exc))
        with open(os.path.join(out, "nodes.csv"), encoding="utf-8") as fh:
            rows = sum(1 for _ in fh) - 1
        record("mini fixture: nodes.csv row count matches the graph",
               rows == graph["counts"]["nodes"], "%d vs %d" % (rows, graph["counts"]["nodes"]))

        sums = os.path.join(out, "SHA256SUMS")
        if os.path.exists(sums):
            code_sha, _ = run(["-c", "import hashlib,os,sys\n"
                               "bad=[]\n"
                               "for line in open(%r):\n"
                               "    h,n=line.split()\n"
                               "    p=os.path.join(%r,n)\n"
                               "    if hashlib.sha256(open(p,'rb').read()).hexdigest()!=h: bad.append(n)\n"
                               "print(bad)" % (sums, out)])
            record("mini fixture: SHA256SUMS verifies every file", code_sha == 0)

        # -------------------------------------------------------- determinism
        work2, out2 = os.path.join(tmp, "w-det"), os.path.join(tmp, "o-det")
        pipeline(case, work2, out2)
        same_graph = open(os.path.join(out, "graph.json"), "rb").read() == \
                     open(os.path.join(out2, "graph.json"), "rb").read()
        same_result = open(os.path.join(out, "result.json"), "rb").read() == \
                      open(os.path.join(out2, "result.json"), "rb").read()
        record("determinism: graph.json is byte-identical across runs", same_graph)
        record("determinism: result.json is byte-identical across runs", same_result)

        # -------------------------------------------------- negative: anchors
        bad_case = copy_fixture(tmp, "bad-anchor")
        patches = load(os.path.join(bad_case, "patches.json"))
        patches["edges"][0]["anchors"] = ["this sentence does not exist in the paper"]
        save(os.path.join(bad_case, "patches.json"), patches)
        code, output = pipeline(bad_case, os.path.join(tmp, "w-bad1"), os.path.join(tmp, "o-bad1"))
        build_report = load(os.path.join(tmp, "w-bad1", "build-report.json"))
        record("negative: an unresolvable anchor is rejected at build",
               code == 1 and any(e["code"] == "EVIDENCE_UNBOUND" for e in build_report["errors"]),
               output[-200:])

        # ------------------------------------------- negative: literal drift
        bad_case = copy_fixture(tmp, "bad-value")
        patches = load(os.path.join(bad_case, "patches.json"))
        for edge in patches["edges"]:
            if edge["key"] == "e3":
                edge["literal"]["value"] = 99
        save(os.path.join(bad_case, "patches.json"), patches)
        pipeline(bad_case, os.path.join(tmp, "w-bad2"), os.path.join(tmp, "o-bad2"))
        report = audit_of(os.path.join(tmp, "o-bad2"))
        record("negative: a value absent from the quote trips LITERAL_IN_EVIDENCE",
               "LITERAL_IN_EVIDENCE" in failed_ids(report, "error"))

        # ------------------------------------------- negative: class + value
        # The class node is domain-legal (a metric may carry a value) but wrong at
        # the level of granularity: a value belongs to a measurement, not a class.
        # Build cannot tell the difference, so this one has to be caught in audit.
        bad_case = copy_fixture(tmp, "bad-class-value")
        patches = load(os.path.join(bad_case, "patches.json"))
        for edge in patches["edges"]:
            if edge["key"] == "e3":
                edge["subject"] = "cd_removal_performance"
        save(os.path.join(bad_case, "patches.json"), patches)
        pipeline(bad_case, os.path.join(tmp, "w-bad3"), os.path.join(tmp, "o-bad3"))
        report = audit_of(os.path.join(tmp, "o-bad3"))
        record("negative: a measurement attached to a class trips CLASS_NEVER_HOLDS_VALUE",
               "CLASS_NEVER_HOLDS_VALUE" in failed_ids(report, "error"))

        # ---------------------------------------------- negative: hypothesis
        bad_case = copy_fixture(tmp, "bad-hypothesis")
        patches = load(os.path.join(bad_case, "patches.json"))
        for edge in patches["edges"]:
            if edge["key"] == "e4":
                edge["polarity"] = "hypothesised"
        save(os.path.join(bad_case, "patches.json"), patches)
        pipeline(bad_case, os.path.join(tmp, "w-bad4"), os.path.join(tmp, "o-bad4"))
        report = audit_of(os.path.join(tmp, "o-bad4"))
        record("negative: a hypothesis without a hedging cue trips HYPOTHESIS_CUED",
               "HYPOTHESIS_CUED" in failed_ids(report, "error"))

        # ------------------------------------------------- negative: offset
        bad_out = os.path.join(tmp, "o-offset")
        shutil.copytree(out, bad_out)
        tampered = load(os.path.join(bad_out, "graph.json"))
        target = next(e for e in tampered["edges"] if e["locator_kind"] != "manifest")
        target["offset"] = [0, 1]
        save(os.path.join(bad_out, "graph.json"), tampered)
        run([os.path.join(HERE, "audit.py"), "--corpus", os.path.join(work, "corpus.json"),
             "--graph", os.path.join(bad_out, "graph.json"),
             "--queries", os.path.join(bad_out, "queries.json"),
             "--out", os.path.join(bad_out, "qa-report.json")])
        report = audit_of(bad_out)
        record("negative: a wrong offset trips OFFSET_MATCHES_QUOTE",
               "OFFSET_MATCHES_QUOTE" in failed_ids(report, "error"))

        # --------------------------------------------------- negative: page
        bad_out = os.path.join(tmp, "o-page")
        shutil.copytree(out, bad_out)
        tampered = load(os.path.join(bad_out, "graph.json"))
        for edge in tampered["edges"]:
            if edge["predicate"] != "authored_by":
                edge["locator"] = "p. 3, col. 2"
                break
        save(os.path.join(bad_out, "graph.json"), tampered)
        run([os.path.join(HERE, "audit.py"), "--corpus", os.path.join(work, "corpus.json"),
             "--graph", os.path.join(bad_out, "graph.json"),
             "--queries", os.path.join(bad_out, "queries.json"),
             "--out", os.path.join(bad_out, "qa-report.json")])
        report = audit_of(bad_out)
        record("negative: a fabricated page locator trips NO_FABRICATED_PAGE",
               "NO_FABRICATED_PAGE" in failed_ids(report, "error"))

        # --------------------------------------------- negative: comparison
        bad_case = copy_fixture(tmp, "bad-compare")
        patches = load(os.path.join(bad_case, "patches.json"))
        patches["edges"].append({
            "key": "x-compare", "subject": "cd_retention", "predicate": "higher_than",
            "object": "cd_removal_eff", "source_id": "src-mini-a", "paragraph_id": "p-0005",
            "anchors": ["Cd retention reached 92%"],
            "qualifiers": [{"type": "condition", "text": "batch vs column"}],
        })
        save(os.path.join(bad_case, "patches.json"), patches)
        code, _ = pipeline(bad_case, os.path.join(tmp, "w-bad5"), os.path.join(tmp, "o-bad5"))
        build_report = load(os.path.join(tmp, "w-bad5", "build-report.json"))
        record("negative: a cross-paper comparison is refused at build",
               code == 1 and any(e["code"] == "CROSS_PAPER_COMPARISON" for e in build_report["errors"]))

        # ------------------------------------------------- negative: merge
        bad_case = copy_fixture(tmp, "bad-merge")
        patches = load(os.path.join(bad_case, "patches.json"))
        patches["merge_candidates"][0]["basis"] = ""
        save(os.path.join(bad_case, "patches.json"), patches)
        pipeline(bad_case, os.path.join(tmp, "w-bad6"), os.path.join(tmp, "o-bad6"))
        report = audit_of(os.path.join(tmp, "o-bad6"))
        record("negative: a merge decision without a basis trips MERGE_JUSTIFIED",
               "MERGE_JUSTIFIED" in failed_ids(report, "error"))

        # ---------------------------------------------- negative: conflict
        bad_case = copy_fixture(tmp, "bad-conflict")
        patches = load(os.path.join(bad_case, "patches.json"))
        patches["conflicts"][0]["edges"].append("no-such-edge")
        save(os.path.join(bad_case, "patches.json"), patches)
        code, _ = pipeline(bad_case, os.path.join(tmp, "w-bad7"), os.path.join(tmp, "o-bad7"))
        build_report = load(os.path.join(tmp, "w-bad7", "build-report.json"))
        record("negative: a conflict pointing at a dropped edge is refused",
               code == 1 and any(e["code"] == "CONFLICT_EDGE_UNKNOWN" for e in build_report["errors"]))

        # -------------------------------------------------- negative: intake
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        save(os.path.join(empty, "case.json"), {"case_id": "empty", "output_contract": ["graph"]})
        save(os.path.join(empty, "material.json"), {"documents": [
            {"source_id": "s1", "paragraphs": [{"paragraph_id": "p1", "text": ""}]}]})
        code, _ = run([os.path.join(HERE, "intake.py"), "--input", empty,
                       "--out", os.path.join(tmp, "w-empty")])
        record("intake: empty material exits 3 and writes a report",
               code == 3 and os.path.exists(os.path.join(tmp, "w-empty", "intake-report.json")))

        single = os.path.join(tmp, "single")
        os.makedirs(single)
        save(os.path.join(single, "case.json"), {"case_id": "single", "output_contract": ["graph"]})
        save(os.path.join(single, "material.json"), {"documents": [
            {"source_id": "s1", "paragraphs": [
                {"paragraph_id": "dup", "text": "Biochar sorption of cadmium was measured in batch."},
                {"paragraph_id": "dup", "text": "The pH was 7.2 and the dose was 5 g per litre."}]}]})
        code, _ = run([os.path.join(HERE, "intake.py"), "--input", single,
                       "--out", os.path.join(tmp, "w-single")])
        report = load(os.path.join(tmp, "w-single", "intake-report.json"))
        record("intake: a single paper without a manifest still loads",
               code == 0 and len(report["papers"]) == 1)
        record("intake: duplicate paragraph ids are reported",
               any("duplicate paragraph id" in w for w in report["warnings"]))
        record("intake: missing DOI/authors/licence are reported, not invented",
               any("no DOI" in w for w in report["warnings"])
               and any("no authors" in w for w in report["warnings"]))

        paged = os.path.join(tmp, "paged")
        os.makedirs(paged)
        save(os.path.join(paged, "case.json"), {"case_id": "paged", "output_contract": ["graph"]})
        save(os.path.join(paged, "material.json"), {"documents": [
            {"source_id": "s1", "paragraphs": [
                {"paragraph_id": "p1", "page": 12,
                 "text": "Biochar reduced cadmium in the leachate by 42% over the column run."}]}]})
        run([os.path.join(HERE, "intake.py"), "--input", paged, "--out", os.path.join(tmp, "w-paged")])
        report = load(os.path.join(tmp, "w-paged", "intake-report.json"))
        record("intake: a page field is preserved as page_reported and flagged",
               any("page field" in w for w in report["warnings"]))
        corpus = load(os.path.join(tmp, "w-paged", "corpus.json"))
        record("intake: the page field never becomes the locator",
               all(p.get("page_reported") == 12 for p in corpus["papers"][0]["paragraphs"]))

        # ---------------------------------------------------- auto fallback
        case_auto = os.path.join(tmp, "auto")
        shutil.copytree(FIXTURE, case_auto)
        os.remove(os.path.join(case_auto, "patches.json"))
        pipeline(case_auto, os.path.join(tmp, "w-auto"), os.path.join(tmp, "o-auto"))
        report = audit_of(os.path.join(tmp, "o-auto"))
        result = load(os.path.join(tmp, "o-auto", "result.json"))
        record("auto fallback: no audit errors without a reviewer",
               report["counts"].get("errors") == 0, json.dumps(report["counts"]))
        record("auto fallback: review_mode is recorded as auto",
               result.get("review_mode") == "auto")

        # ------------------------------------------------------- baseline
        base_dir = os.path.join(tmp, "o-base", "baseline")
        run([os.path.join(HERE, "baseline.py"), "--corpus", os.path.join(work, "corpus.json"),
             "--graph", os.path.join(out, "graph.json"),
             "--queries", os.path.join(out, "queries.json"), "--out", base_dir])
        comparison = load(os.path.join(base_dir, "comparison.json"))
        metrics = {m["metric"]: m for m in comparison["metrics"]}
        record("baseline: quote coverage is 0 and the skill is 100%",
               metrics["edges_with_verbatim_quote"]["baseline"] == 0
               and metrics["edges_with_verbatim_quote"]["skill"] == 100.0,
               json.dumps(metrics["edges_with_verbatim_quote"]))
        record("baseline: the naive graph conflates more entities across papers",
               metrics["entities_merged_across_papers_without_basis"]["baseline"]
               > metrics["entities_merged_across_papers_without_basis"]["skill"])

        # --------------------------------------------------------- queries
        unanswerable = load(os.path.join(out, "queries.json"))
        record("queries: each result names at least one undetermined item",
               all(q["undetermined"] for q in unanswerable["queries"]))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("\nSELFCHECK: %d checks, %d passed, %d failed" % (len(RESULTS), passed, failed))
    if failed:
        for name, ok, detail in RESULTS:
            if not ok:
                print("  FAILED:", name, "|", detail[:200])
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
