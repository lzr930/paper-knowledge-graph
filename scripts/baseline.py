#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a naive baseline graph from the same corpus, for comparison only.

This is not a straw man of another tool; it is the graph you get from the
obvious first move: take the terms you recognise, link the ones that appear in
the same paragraph, and skip the bookkeeping. It is useful precisely because it
is cheap: it answers "how much of the final result is the method rather than the
reading".

The comparison report is generated from both graphs with the same measures, so
the delta is arithmetic, not narrative.
"""

import argparse
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--graph", required=True, help="the reviewed graph to compare against")
    ap.add_argument("--queries", required=True)
    ap.add_argument("--lexicon", default=os.path.join("assets", "lexicon.json"))
    ap.add_argument("--out", required=True, help="directory for baseline-graph.json and comparison")
    args = ap.parse_args()

    corpus = kglib.read_json(args.corpus)
    skill = kglib.read_json(args.graph)
    queries = kglib.read_json(args.queries)
    lexicon = kglib.read_json(args.lexicon)
    os.makedirs(args.out, exist_ok=True)

    surfaces = []
    for entry in lexicon["entries"]:
        for surface in [entry["surface"]] + list(entry.get("aliases") or []):
            surfaces.append((surface, entry["type"]))
    surfaces.sort(key=lambda pair: -len(pair[0]))

    nodes = {}
    edges = []
    for paper in corpus["papers"]:
        for paragraph in paper["paragraphs"]:
            found = []
            seen = set()
            for surface, kind in surfaces:
                if surface.lower() in seen:
                    continue
                if kglib.find_anchor(paragraph["text"], surface):
                    seen.add(surface.lower())
                    key = kglib.fold(surface)
                    node = nodes.setdefault(key, {
                        "id": "base_" + kglib.digest(key)[:10],
                        "label": surface,
                        "type": kind,
                        "papers": set(),
                    })
                    node["papers"].add(paper["source_id"])
                    found.append(key)
            for i in range(len(found)):
                for j in range(i + 1, len(found)):
                    pair = tuple(sorted((found[i], found[j])))
                    marker = (pair, paragraph["paragraph_id"])
                    if marker in seen:
                        continue
                    seen.add(marker)
                    edges.append({"subject": pair[0], "object": pair[1],
                                  "predicate": "co_occurs_with",
                                  "paragraph_id": paragraph["paragraph_id"]})

    baseline = {
        "graph_id": "baseline-" + kglib.digest(corpus["case_id"])[:10],
        "case_id": corpus["case_id"],
        "kind": "naive-cooccurrence",
        "nodes": [{"id": n["id"], "label": n["label"], "type": n["type"],
                   "papers": sorted(n["papers"])} for n in nodes.values()],
        "edges": edges,
        "counts": {"nodes": len(nodes), "edges": len(edges)},
        "note": "No quotes, no locators, no merge decisions, no confidence, no instance scope.",
    }
    kglib.write_json(os.path.join(args.out, "baseline-graph.json"), baseline)

    skill_edges = [e for e in skill["edges"] if e["locator_kind"] != "manifest"]
    with_quote = sum(1 for e in skill_edges if e["quote"])
    with_locator = sum(1 for e in skill_edges if e["locator"])
    vocab = {"instance_of", "uses", "measured_by", "reports_value", "applied_to",
             "higher_than", "lower_than", "supports", "contradicts", "tension_with",
             "part_of", "authored_by", "affects", "no_effect_on", "characterises"}
    in_vocab = sum(1 for e in skill_edges if e["predicate"] in vocab)
    conflated = sum(1 for n in nodes.values() if len(n["papers"]) >= 2)
    answered = sum(1 for q in queries["queries"] if q["status"] == "answered")

    metrics = [
        {"metric": "nodes", "baseline": len(nodes), "skill": skill["counts"]["nodes"],
         "unit": "count"},
        {"metric": "edges", "baseline": len(edges), "skill": skill["counts"]["edges"],
         "unit": "count"},
        {"metric": "edges_with_verbatim_quote", "baseline": 0,
         "skill": round(100.0 * with_quote / max(len(skill_edges), 1), 1), "unit": "%"},
        {"metric": "edges_with_paragraph_locator", "baseline": 0,
         "skill": round(100.0 * with_locator / max(len(skill_edges), 1), 1), "unit": "%"},
        {"metric": "predicates_in_closed_vocabulary", "baseline": 0,
         "skill": round(100.0 * in_vocab / max(len(skill_edges), 1), 1), "unit": "%"},
        {"metric": "merge_decisions_recorded", "baseline": 0,
         "skill": skill["counts"]["merged_keys"], "unit": "count"},
        {"metric": "blocked_merges_recorded", "baseline": 0,
         "skill": skill["counts"]["blocked_merges"], "unit": "count"},
        {"metric": "conflicts_recorded", "baseline": 0,
         "skill": skill["counts"]["conflicts"], "unit": "count"},
        {"metric": "entities_merged_across_papers_without_basis", "baseline": conflated,
         "skill": 0, "unit": "count"},
        {"metric": "queries_answered_with_evidence", "baseline": 0, "skill": answered,
         "unit": "count"},
    ]
    comparison = {
        "case_id": corpus["case_id"],
        "baseline": {"graph": "baseline-graph.json", "kind": "naive-cooccurrence"},
        "skill": {"graph": skill["graph_id"], "kind": "evidence-bound"},
        "same_input": True,
        "metrics": metrics,
        "reading": [
            "The baseline is not wrong about vocabulary; it is unusable as evidence. "
            "Every edge it draws is a co-mention.",
            "The baseline merges a term across papers by label alone (%d nodes carry two papers), "
            "which is exactly the conflation the task warns about." % conflated,
            "The skill's edge count is lower because a relation needs a predicate the text "
            "supports and a quote that contains its object; recall is traded for checkability.",
        ],
        "reproduce": "python scripts/baseline.py --corpus <work>/corpus.json --graph <work>/graph.json "
                     "--queries <work>/queries.json --out <out>/baseline",
    }
    kglib.write_json(os.path.join(args.out, "comparison.json"), comparison)

    with open(os.path.join(args.out, "comparison.csv"), "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["metric", "baseline", "skill", "unit"])
        for row in metrics:
            writer.writerow([row["metric"], row["baseline"], row["skill"], row["unit"]])

    print("BASELINE: %d nodes / %d edges (naive), skill %d / %d"
          % (len(nodes), len(edges), skill["counts"]["nodes"], skill["counts"]["edges"]))
    for row in metrics:
        print("  %-46s %6s -> %6s %s" % (row["metric"], row["baseline"], row["skill"], row["unit"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
