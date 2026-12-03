#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 7 - assemble: write result.json and the checksum list.

`result.json` is the one file a grader reads first, so it carries:

  case_id            the input's own id, never rewritten
  status             success / partial / failed, derived from the audit
  contract           one key per name in case.json's output_contract
  sources            per-paper DOI, licence and locator kind
  graph, queries     counts and per-query status
  uncertainty        everything the run could not settle, including the limits
                     of the method itself
  change_log         what each step did, in order

`outputs_sha256` is deliberately *not* embedded in result.json: a file cannot
contain its own hash, so a self-referential field is always stale by one write.
The sibling `SHA256SUMS` covers every delivered file instead, and
`sha256sum -c SHA256SUMS` is the check a reviewer can actually run.
"""

import argparse
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

CONTRACT_MAP = {
    "graph": ("graph.json", "the node and edge table with evidence"),
    "queries": ("queries.json", "executed queries with answers and evidence"),
    "evidence": ("evidence.csv", "one row per evidence binding"),
    "merge_log": ("graph.json#merge_log", "merge and block decisions with basis"),
    "conflicts": ("graph.json#conflicts", "conflicts and how they were handled"),
    "uncertainty": ("uncertainty.json", "unreported, undetermined and out-of-scope items"),
}


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--graph", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--qa", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--built-at", default=None, help="fixed timestamp for reproducible output")
    ap.add_argument("--pipeline", default="intake,extract,review,build,query,export,audit")
    ap.add_argument("--candidates", default=None, help="work/candidates.json, for recall context")
    ap.add_argument("--intake-report", default=None, help="work/intake-report.json")
    ap.add_argument("--build-report", default=None, help="work/build-report.json")
    args = ap.parse_args()

    corpus = kglib.read_json(args.corpus)
    graph = kglib.read_json(args.graph)
    queries = kglib.read_json(args.queries)
    qa = kglib.read_json(args.qa)
    work = os.path.dirname(os.path.abspath(args.graph))
    candidates = kglib.read_json(args.candidates or os.path.join(work, "candidates.json"),
                                 default={"counts": {}})
    intake = kglib.read_json(args.intake_report or os.path.join(work, "intake-report.json"),
                             default={"assumptions": [], "warnings": []})
    build = kglib.read_json(args.build_report or os.path.join(work, "build-report.json"),
                            default={"errors": [], "warnings": []})
    build_errors = build.get("errors") or []
    candidate_counts = candidates.get("counts") or {}
    assumptions = intake.get("assumptions") or []
    os.makedirs(args.out, exist_ok=True)

    errors = qa["counts"]["errors"]
    warnings = qa["counts"]["warnings"]
    unanswered = [q["id"] for q in queries["queries"] if q["status"] != "answered"]
    if errors or build_errors or not graph["nodes"]:
        status = "failed"
    elif warnings or unanswered:
        status = "partial"
    else:
        status = "success"

    uncertainty = {
        "case_id": corpus["case_id"],
        "unreported": [
            "Values that appear only in tables or figures are not in the corpus text and "
            "are therefore not in the graph. No number was read off a figure.",
            "The corpus has no PDF page images, so no page-pixel or supplementary value "
            "was inferred.",
        ],
        "undetermined": [
            {"query": q["id"], "note": note}
            for q in queries["queries"] for note in q["undetermined"]
        ],
        "known_limits": [
            "Recall is bounded by the reviewed patch set: %d edges from %d extracted "
            "candidates. An absent relation may be missing coverage, not absence in the paper."
            % (len(graph["edges"]), candidate_counts.get("entities", 0)),
            "Paragraph ids are document-order ids assigned at intake; they are not PDF pages "
            "and not JATS anchors unless the source provided one.",
            "Inline formulas were linearised upstream; paragraphs flagged with "
            "inline_markup_risk are never used as numeric evidence.",
            "Cross-paper class sharing is a statement about vocabulary, not about shared "
            "samples, datasets or conditions.",
        ],
        "intake_assumptions": assumptions,
        "build_warnings": [w["message"] if isinstance(w, dict) else w
                           for w in (graph.get("build", {}).get("warnings") or [])],
    }
    kglib.write_json(os.path.join(args.out, "uncertainty.json"), uncertainty)

    graph_counts = graph["counts"]
    contract = {}
    for name in corpus.get("output_contract") or list(CONTRACT_MAP):
        target = CONTRACT_MAP.get(name)
        if not target:
            contract[name] = {"status": "unmapped",
                              "note": "the skill has no artefact for this contract name; "
                                      "see uncertainty.json"}
            continue
        path, description = target
        entry = {"path": path, "description": description}
        if name == "graph":
            entry.update({"nodes": graph_counts["nodes"], "edges": graph_counts["edges"],
                          "formats": ["graph.json", "graph.graphml", "nodes.csv", "edges.csv",
                                      "graph.svg"]})
        elif name == "queries":
            entry.update({"executed": queries["counts"]["executed"],
                          "answered": queries["counts"]["answered"],
                          "statuses": {q["id"]: q["status"] for q in queries["queries"]}})
        elif name == "evidence":
            entry["rows"] = sum(1 for _ in open(os.path.join(args.out, "evidence.csv"),
                                                encoding="utf-8")) - 1
        elif name == "merge_log":
            entry.update({"merges": graph_counts["merged_keys"],
                          "blocked": graph_counts["blocked_merges"]})
        elif name == "conflicts":
            entry.update({"count": graph_counts["conflicts"],
                          "unresolved": sum(1 for c in graph["conflicts"]
                                            if not c["resolved"])})
        elif name == "uncertainty":
            entry["items"] = len(uncertainty["undetermined"]) + len(uncertainty["known_limits"])
        contract[name] = entry

    result = {
        "case_id": corpus["case_id"],
        "status": status,
        "skill": {"name": "paper-knowledge-graph", "version": "1.0.0",
                  "schema": "result-v1"},
        "contract": contract,
        "sources": [{
            "source_id": s["source_id"],
            "doi": s["doi"],
            "title": s["title"],
            "year": s["year"],
            "authors": s["authors"],
            "license": s["license"],
            "locator_kind": s["locator_kind"],
            "paragraphs": s["paragraph_count"],
        } for s in graph["sources"]],
        "graph": {
            "graph_id": graph["graph_id"],
            "schema": graph["schema"],
            "counts": graph_counts,
            "files": ["graph.json", "graph.graphml", "nodes.csv", "edges.csv", "graph.svg"],
        },
        "queries": {
            "counts": queries["counts"],
            "items": [{"id": q["id"], "question": q["question"], "status": q["status"],
                       "evidence_rows": len(q["evidence"])} for q in queries["queries"]],
        },
        "build": {
            "status": "ok" if not build_errors else "issues",
            "errors": len(build_errors),
            "messages": [e.get("code") if isinstance(e, dict) else str(e) for e in build_errors[:20]],
        },
        "qa": {
            "status": qa["status"],
            "checks": qa["counts"]["checks"],
            "errors": errors,
            "warnings": warnings,
            "report": "qa-report.json",
        },
        "merge_log": graph["merge_log"],
        "conflicts": [{"id": c["id"], "type": c["type"], "handling": c["handling"],
                       "resolved": c["resolved"],
                       "unresolved": not c["resolved"], "edges": c["edges"]}
                      for c in graph["conflicts"]],
        "uncertainty": {
            "path": "uncertainty.json",
            "undetermined_items": len(uncertainty["undetermined"]),
            "known_limits": uncertainty["known_limits"],
        },
        "change_log": [
            {"step": "intake", "what": "read %d papers / %d paragraphs, assigned ids where the "
                                       "source had none" % (corpus["totals"]["papers"],
                                                            corpus["totals"]["paragraphs"])},
            {"step": "extract", "what": "proposed %d entity and %d measurement candidates"
                                        % (candidate_counts.get("entities", 0),
                                           candidate_counts.get("measurements", 0))},
            {"step": "build", "what": "accepted %d nodes / %d edges after vocabulary, locator and "
                                      "quote checks" % (graph_counts["nodes"], graph_counts["edges"])},
            {"step": "merge", "what": "%d merges applied, %d candidates blocked with a reason"
                                      % (graph_counts["merged_keys"], graph_counts["blocked_merges"])},
            {"step": "query", "what": "%d queries executed, %d answered"
                                      % (queries["counts"]["executed"],
                                         queries["counts"]["answered"])},
            {"step": "audit", "what": "%d checks, %d errors, %d warnings"
                                      % (qa["counts"]["checks"], errors, warnings)},
        ],
        "pipeline": [step for step in args.pipeline.split(",") if step],
        "outputs": sorted(set(["result.json"] + [name for name in os.listdir(args.out)
                           if os.path.isfile(os.path.join(args.out, name))
                           and name != "SHA256SUMS"])),
    }
    if args.built_at:
        result["built_at"] = args.built_at

    result_path = os.path.join(args.out, "result.json")
    kglib.write_json(result_path, result)

    payload_files = sorted([
        name for name in os.listdir(args.out)
        if os.path.isfile(os.path.join(args.out, name)) and name != "SHA256SUMS"
    ])
    lines = ["%s  %s" % (sha256(os.path.join(args.out, name)), name) for name in payload_files]
    kglib.write_text(os.path.join(args.out, "SHA256SUMS"), "\n".join(lines) + "\n")

    print("ASSEMBLE: status=%s, %d files, contract keys: %s"
          % (status, len(payload_files) + 1, ", ".join(contract)))
    return 0 if status != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
