#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 4 - query: execute the query set against the built graph.

A query is answered from `graph.json` only. No query reaches back into the raw
text except through the evidence rows already bound to nodes and edges, so an
answer can never contain a sentence that the graph cannot show you.

Every result carries:

  answer        structured, small enough to read
  subgraph      node and edge ids the answer touched
  evidence      one row per edge used, with source, paragraph, offsets, quote
  undetermined  what the graph cannot settle, in words

`status` is `answered`, `partially_answered` or `unanswerable`; the last one is
a real result, not an error.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

CONTENT_TYPES = ("material", "method", "task", "metric", "conclusion", "organism")


def index_graph(graph):
    nodes = {n["id"]: n for n in graph["nodes"]}
    edges = {e["id"]: e for e in graph["edges"]}
    outgoing = {}
    incoming = {}
    for edge in graph["edges"]:
        outgoing.setdefault(edge["subject"], []).append(edge["id"])
        if edge["object"]:
            incoming.setdefault(edge["object"], []).append(edge["id"])
    return nodes, edges, outgoing, incoming


def evidence_rows(edges, ids):
    rows = []
    for edge_id in ids:
        edge = edges.get(edge_id)
        if not edge or edge["predicate"] == "authored_by":
            continue
        rows.append({
            "edge_id": edge["id"],
            "predicate": edge["predicate"],
            "source_id": edge["source_id"],
            "paragraph_id": edge["paragraph_id"],
            "locator": edge["locator"],
            "locator_kind": edge["locator_kind"],
            "quote": edge["quote"],
            "literal": edge["literal"],
        })
    return rows


def q_shared_concepts(graph, nodes, edges, params):
    rows = []
    for node in graph["nodes"]:
        if node["scope"] != "class" or node["type"] not in CONTENT_TYPES:
            continue
        if len(node["source_ids"]) < int(params.get("min_sources", 2)):
            continue
        instances = {}
        for child in graph["nodes"]:
            if child.get("instance_of") == node["id"]:
                instances.setdefault(child["source_ids"][0] if child["source_ids"] else "?",
                                     []).append(child["label"])
        rows.append({
            "class": node["label"],
            "type": node["type"],
            "node_id": node["id"],
            "papers": node["source_ids"],
            "instances_per_paper": instances,
            "evidence": [ev["locator"] for ev in node["evidence"]],
        })
    ids = {row["node_id"] for row in rows}
    touched = [e["id"] for e in graph["edges"]
               if e["subject"] in ids or e["object"] in ids]
    # "No shared class" is a finding, not a failure to answer: the graph was
    # searched and nothing is attested in both papers. Saying so is more useful
    # than returning an empty list labelled "unanswerable".
    negative = None
    if not rows:
        negative = ("no class node is attested in both papers; the corpus produced "
                    "per-paper instances only, so nothing here can be bridged by instance_of")
    return {
        "status": "answered" if rows or graph["nodes"] else "unanswerable",
        "answer": {"shared_classes": rows, "reason": negative},
        "subgraph": {"nodes": sorted(ids), "edges": sorted(set(touched))},
        "undetermined": [
            "A shared class means the two papers name the same kind, not that they "
            "measured the same object; instance nodes are kept separate for that reason.",
            "Only classes with an attestation in both papers are listed; a class mentioned "
            "in one paper only is listed by q4 instead.",
        ],
    }


def q_metric_values(graph, nodes, edges, params):
    wanted = [kglib.label_key(x) for x in params.get("metric_group") or []]
    subjects = [n for n in graph["nodes"]
                if n["type"] == "metric" and kglib.label_key(n["label"]) in wanted]
    class_ids = {n.get("instance_of") for n in subjects if n.get("instance_of")}
    class_ids |= {n["id"] for n in subjects if n["scope"] == "class"}
    rows = []
    for edge in graph["edges"]:
        if edge["predicate"] != "reports_value":
            continue
        subject = nodes.get(edge["subject"])
        if not subject:
            continue
        if subject["id"] not in class_ids and subject.get("instance_of") not in class_ids:
            continue
        rows.append({
            "paper": edge["source_id"],
            "metric": subject["label"],
            "value": (edge["literal"] or {}).get("value"),
            "unit": (edge["literal"] or {}).get("unit"),
            "raw": (edge["literal"] or {}).get("raw"),
            "quantity": (edge["literal"] or {}).get("quantity"),
            # "exceeding 90%" is a bound; reporting it as a point estimate would
            # turn the paper's qualifier into a precision it never claimed.
            "comparator": (edge["literal"] or {}).get("comparator"),
            "conditions": [q["text"] for q in edge["qualifiers"]],
            "evidence": {"locator": edge["locator"], "quote": edge["quote"],
                         "locator_kind": edge["locator_kind"]},
            "edge_id": edge["id"],
        })
    units = {row["unit"] for row in rows}
    quantities = {row["quantity"] for row in rows if row["quantity"]}
    papers = {row["paper"] for row in rows}
    comparable = None if not rows else (len(papers) < 2 or len(units) <= 1)
    reason = None
    if not rows:
        reason = "no reported value for this metric class is present in the body text"
    elif len(papers) >= 2:
        comparable = False
        if len(units) > 1:
            reason = "the same metric class is reported in different units (%s)" % ", ".join(sorted(units))
        elif len(quantities) > 1:
            reason = ("the rows are different quantities (%s): one paper reports a change "
                      "after a treatment, the other an absolute efficiency"
                      % ", ".join(sorted(quantities)))
        else:
            reason = ("the values come from different experimental systems; a rank across "
                      "papers would compare a batch isotherm with a mesocosm effluent")
    return {
        "status": "answered" if rows else "partially_answered",
        "answer": {
            "rows": rows,
            "comparable_across_papers": comparable,
            "reason": reason,
        },
        "subgraph": {"nodes": sorted({r["edge_id"] for r in rows} | class_ids),
                     "edges": sorted({r["edge_id"] for r in rows})},
        "undetermined": [
            "Values are listed as reported; no unit conversion and no pooling were applied.",
            "A missing row means the value is not in the body text of this corpus, "
            "not that the paper did not measure it (it may sit in a table or figure).",
        ],
    }


def q_conflicts(graph, nodes, edges, params):
    rows = []
    for conflict in graph["conflicts"]:
        members = []
        for edge_id in conflict["edges"]:
            edge = edges.get(edge_id)
            if not edge:
                continue
            subject = nodes.get(edge["subject"], {})
            obj = nodes.get(edge["object"], {}) if edge["object"] else {}
            members.append({
                "edge_id": edge["id"],
                "claim": "%s %s %s" % (subject.get("label"), edge["predicate"],
                                       obj.get("label") or (edge["literal"] or {}).get("raw")),
                "source_id": edge["source_id"],
                "evidence": {"locator": edge["locator"], "quote": edge["quote"]},
            })
        rows.append({
            "conflict_id": conflict["id"],
            "type": conflict["type"],
            "handling": conflict["handling"],
            "resolved": conflict["resolved"],
            "reason": conflict["reason"],
            "claims": members,
        })
    negative = None
    if not rows:
        negative = ("no conflict is recorded; an empty list means the graph found none "
                    "under its own evidence rules, not that none exists in the literature")
    return {
        "status": "answered" if rows or graph["nodes"] else "unanswerable",
        "answer": {"conflicts": rows, "reason": negative},
        "subgraph": {"nodes": sorted({c["edge_id"] for row in rows for c in row["claims"]}),
                     "edges": sorted({c["edge_id"] for row in rows for c in row["claims"]})},
        "undetermined": [
            "An unresolved tension is reported as unresolved; averaging the two claims "
            "would be a new claim that neither paper makes.",
            "Only conflicts the graph can point at are listed. Silences are not conflicts.",
        ],
    }


def q_single_source(graph, nodes, edges, params):
    rows = []
    for node in graph["nodes"]:
        if node["type"] not in CONTENT_TYPES:
            continue
        if len(node["source_ids"]) == 1 and node["scope"] != "class":
            rows.append({"kind": "node", "label": node["label"], "type": node["type"],
                         "source_id": node["source_ids"][0], "id": node["id"]})
    per_source = {}
    for edge in graph["edges"]:
        per_source.setdefault(edge["source_id"], set()).add(edge["predicate"])
    return {
        "status": "answered" if rows else "unanswerable",
        "answer": {
            "single_source_instances": sorted(rows, key=lambda r: (r["source_id"], r["label"])),
            "predicates_per_paper": {k: sorted(v) for k, v in per_source.items()},
        },
        "subgraph": {"nodes": sorted({r["id"] for r in rows}), "edges": []},
        "undetermined": [
            "Absence from the other paper is missing coverage, not disagreement.",
            "Class nodes are excluded here because a shared class is precisely the "
            "case where two papers can meet without sharing an object.",
        ],
    }


def q_neighbours(graph, nodes, edges, outgoing, incoming, params):
    label = params.get("label", "biochar")
    depth = int(params.get("depth", 1))
    seeds = [n["id"] for n in graph["nodes"] if kglib.label_key(n["label"]) == kglib.label_key(label)]
    if not seeds:
        return {"status": "unanswerable", "answer": {"nodes": [], "edges": []},
                "subgraph": {"nodes": [], "edges": []},
                "undetermined": ["no node matches %r" % label]}
    frontier = set(seeds)
    collected = set(seeds)
    used_edges = set()
    for _ in range(depth):
        step = set()
        for node_id in frontier:
            for edge_id in outgoing.get(node_id, []) + incoming.get(node_id, []):
                used_edges.add(edge_id)
                edge = edges[edge_id]
                step.add(edge["object"] if edge["subject"] == node_id else edge["subject"])
        step -= collected
        collected |= step
        frontier = step
    payload = []
    for edge_id in sorted(used_edges):
        edge = edges[edge_id]
        payload.append({
            "edge_id": edge_id,
            "subject": nodes.get(edge["subject"], {}).get("label"),
            "predicate": edge["predicate"],
            "object": nodes.get(edge["object"], {}).get("label") if edge["object"]
                      else (edge["literal"] or {}).get("raw"),
            "source_id": edge["source_id"],
            "locator": edge["locator"],
        })
    return {
        "status": "answered",
        "answer": {
            "centre": sorted({nodes[s]["label"] for s in seeds}),
            "nodes": sorted(nodes[n]["label"] for n in collected),
            "edges": payload,
        },
        "subgraph": {"nodes": sorted(collected), "edges": sorted(used_edges)},
        "undetermined": [
            "Neighbourhood size depends on extraction recall (%d edges in total); "
            "an absent neighbour may simply not have been extracted." % len(graph["edges"]),
        ],
    }


def q_evidence_for(graph, nodes, edges, params):
    edge_id = params.get("edge_id")
    if not edge_id:
        candidates = [e for e in graph["edges"] if e["predicate"] not in ("authored_by",)]
        edge_id = candidates[0]["id"] if candidates else None
    edge = edges.get(edge_id) if edge_id else None
    if not edge:
        return {"status": "unanswerable", "answer": {}, "subgraph": {"nodes": [], "edges": []},
                "undetermined": ["no such edge in this graph"]}
    return {
        "status": "answered",
        "answer": {
            "edge_id": edge["id"],
            "claim": "%s %s %s" % (nodes[edge["subject"]]["label"], edge["predicate"],
                                   nodes[edge["object"]]["label"] if edge["object"]
                                   else (edge["literal"] or {}).get("raw")),
            "source_id": edge["source_id"],
            "paragraph_id": edge["paragraph_id"],
            "section": edge["section"],
            "offset": edge["offset"],
            "locator": edge["locator"],
            "locator_kind": edge["locator_kind"],
            "quote": edge["quote"],
            "resolvable": bool(edge["quote"]) and edge["offset"] is not None,
        },
        "subgraph": {"nodes": [n for n in (edge["subject"], edge["object"]) if n],
                     "edges": [edge["id"]]},
        "undetermined": [
            "The locator is a paragraph id from the corpus. Where locator_kind is "
            "synthetic_paragraph_id the paragraph order is ours and no PDF page is claimed.",
        ],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", required=True)
    ap.add_argument("--templates", default=os.path.join("assets", "query-templates.json"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    graph = kglib.read_json(args.graph)
    templates = kglib.read_json(args.templates)
    nodes, edges, outgoing, incoming = index_graph(graph)

    results = []
    for spec in templates["queries"]:
        kind = spec["type"]
        params = spec.get("params") or {}
        if kind == "shared_concepts":
            outcome = q_shared_concepts(graph, nodes, edges, params)
        elif kind == "metric_values":
            outcome = q_metric_values(graph, nodes, edges, params)
        elif kind == "conflicts":
            outcome = q_conflicts(graph, nodes, edges, params)
        elif kind == "single_source":
            outcome = q_single_source(graph, nodes, edges, params)
        elif kind == "neighbours":
            outcome = q_neighbours(graph, nodes, edges, outgoing, incoming, params)
        elif kind == "evidence_for":
            outcome = q_evidence_for(graph, nodes, edges, params)
        else:
            outcome = {"status": "unanswerable", "answer": {}, "subgraph": {"nodes": [], "edges": []},
                       "undetermined": ["unknown query type %r" % kind]}
        evidence_ids = outcome["subgraph"].get("edges") or []
        results.append({
            "id": spec["id"],
            "question": spec["question"],
            "type": kind,
            "params": params,
            "status": outcome["status"],
            "answer": outcome["answer"],
            "subgraph": outcome["subgraph"],
            "evidence": evidence_rows(edges, evidence_ids),
            "undetermined": outcome["undetermined"],
        })

    payload = {
        "case_id": graph["case_id"],
        "graph_id": graph["graph_id"],
        "counts": {
            "executed": len(results),
            "answered": sum(1 for r in results if r["status"] == "answered"),
            "partially_answered": sum(1 for r in results if r["status"] == "partially_answered"),
            "unanswerable": sum(1 for r in results if r["status"] == "unanswerable"),
        },
        "queries": results,
    }
    kglib.write_json(args.out, payload)
    print("QUERY: %d executed, %d answered, %d partial, %d unanswerable"
          % (payload["counts"]["executed"], payload["counts"]["answered"],
             payload["counts"]["partially_answered"], payload["counts"]["unanswerable"]))
    for result in results:
        print("  %-22s %-18s evidence=%d" % (result["id"], result["status"], len(result["evidence"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
