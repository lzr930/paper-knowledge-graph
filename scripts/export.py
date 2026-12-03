#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 5 - export: write the graph in formats other tools can open.

  graph.graphml   Gephi / NetworkX / Cytoscape
  nodes.csv       one row per node, aliases joined with |
  edges.csv       one row per edge, with locator and quote
  evidence.csv    one row per evidence binding (edges and node attestations)
  graph.svg       a two-paper map with a shared-class column, drawn from the data
  graph.md        human-readable summary of counts, merges, conflicts and provenance

Everything is written with LF endings and no timestamps, so re-running on the
same case produces byte-identical files.
"""

import argparse
import csv
import os
import sys
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

TYPE_COLOR = {
    "material": "#c2703f",
    "method": "#3f6fc2",
    "task": "#7a4fc2",
    "metric": "#2f8f6b",
    "conclusion": "#b03a5b",
    "organism": "#8a7b2f",
    "author": "#8a8a8a",
    "paper": "#333333",
}
PREDICATE_STYLE = {
    "instance_of": ("#9a9a9a", "4 3", 1.0),
    "authored_by": ("#d0d0d0", "2 4", 0.8),
    "tension_with": ("#b03a5b", "6 4", 2.0),
    "no_effect_on": ("#8a7b2f", "4 4", 1.4),
    "affects": ("#2f6fb0", "", 1.4),
    "reports_value": ("#2f8f6b", "", 1.2),
    "supports": ("#4a7a4a", "", 1.2),
    "uses": ("#6a6a9a", "", 1.1),
    "measured_by": ("#6a6a9a", "", 1.1),
    "applied_to": ("#6a6a9a", "", 1.1),
    "characterises": ("#6a6a9a", "", 1.1),
}


def write_csv(path, headers, rows):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(headers)
        for row in rows:
            writer.writerow(row)


def graphml(graph):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
             '  <key id="label" for="node" attr.name="label" attr.type="string"/>',
             '  <key id="type" for="node" attr.name="type" attr.type="string"/>',
             '  <key id="scope" for="node" attr.name="scope" attr.type="string"/>',
             '  <key id="sources" for="node" attr.name="source_ids" attr.type="string"/>',
             '  <key id="predicate" for="edge" attr.name="predicate" attr.type="string"/>',
             '  <key id="source" for="edge" attr.name="source_id" attr.type="string"/>',
             '  <key id="locator" for="edge" attr.name="locator" attr.type="string"/>',
             '  <key id="quote" for="edge" attr.name="quote" attr.type="string"/>',
             '  <graph id="%s" edgedefault="directed">' % escape(graph["graph_id"])]
    for node in graph["nodes"]:
        lines.append('    <node id="%s">' % escape(node["id"]))
        for key, value in (("label", node["label"]), ("type", node["type"]),
                           ("scope", node["scope"]),
                           ("sources", ",".join(node["source_ids"]))):
            lines.append('      <data key="%s">%s</data>' % (key, escape(str(value))))
        lines.append('    </node>')
    for edge in graph["edges"]:
        target = edge["object"] or ("literal:" + str((edge["literal"] or {}).get("raw")))
        lines.append('    <edge id="%s" source="%s" target="%s">'
                     % (escape(edge["id"]), escape(edge["subject"]), escape(target)))
        for key, value in (("predicate", edge["predicate"]), ("source", edge["source_id"]),
                           ("locator", edge["locator"]), ("quote", edge["quote"] or "")):
            lines.append('      <data key="%s">%s</data>' % (key, escape(str(value))))
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    return "\n".join(lines) + "\n"


def svg(graph):
    papers = [s["source_id"] for s in graph["sources"]]
    columns = {papers[0]: [], "shared": [], papers[1] if len(papers) > 1 else "shared_2": []}
    for node in graph["nodes"]:
        if node["type"] in ("author", "paper"):
            continue
        if len(node["source_ids"]) >= 2:
            columns["shared"].append(node)
        elif node["source_ids"]:
            columns.setdefault(node["source_ids"][0], []).append(node)
    for key in columns:
        columns[key].sort(key=lambda n: (n["type"], kglib.label_key(n["label"])))

    col_x = {papers[0]: 30}
    if len(papers) > 1:
        col_x[papers[1]] = 1120
    col_x["shared"] = 575
    width = 1320
    rows = max(len(v) for v in columns.values()) if columns else 0
    height = max(420, rows * 30 + 90)
    pos = {}
    for key, items in columns.items():
        x = col_x.get(key, 575)
        for i, node in enumerate(items):
            pos[node["id"]] = (x, 60 + i * 30)

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
             'font-family="Helvetica, Arial, sans-serif">' % (width, height, width, height),
             '<rect width="100%" height="100%" fill="#fbfaf7"/>',
             '<text x="30" y="30" font-size="15" font-weight="bold" fill="#222">%s</text>'
             % escape("%s — %d nodes / %d edges" % (graph["case_id"], len(graph["nodes"]), len(graph["edges"])))]
    for key, x in ((papers[0], 30), ("shared", 575)):
        parts.append('<text x="%d" y="48" font-size="11" fill="#666">%s</text>'
                     % (x, escape("paper 1" if key == papers[0] else "shared classes")))
    if len(papers) > 1:
        parts.append('<text x="1120" y="48" font-size="11" fill="#666">paper 2</text>')

    for edge in graph["edges"]:
        if edge["predicate"] == "authored_by":
            continue
        a, b = pos.get(edge["subject"]), pos.get(edge["object"])
        if not a or not b:
            continue
        colour, dash, weight = PREDICATE_STYLE.get(edge["predicate"], ("#999999", "", 1.0))
        dash_attr = ' stroke-dasharray="%s"' % dash if dash else ""
        parts.append('<path d="M %d %d C %d %d, %d %d, %d %d" fill="none" stroke="%s" '
                     'stroke-width="%.1f"%s opacity="0.55"/>'
                     % (a[0] + 200, a[1] + 9, a[0] + 300, a[1] + 9,
                        b[0] - 100, b[1] + 9, b[0], b[1] + 9, colour, weight, dash_attr))

    for node in graph["nodes"]:
        if node["id"] not in pos:
            continue
        x, y = pos[node["id"]]
        colour = TYPE_COLOR.get(node["type"], "#888888")
        label = node["label"]
        if len(label) > 38:
            label = label[:36] + "…"
        parts.append('<rect x="%d" y="%d" width="200" height="18" rx="4" fill="#ffffff" '
                     'stroke="%s" stroke-width="1.1"/>' % (x, y, colour))
        parts.append('<text x="%d" y="%d" font-size="9.5" fill="#222">%s</text>'
                     % (x + 5, y + 12.5, escape(label)))
        parts.append('<text x="%d" y="%d" font-size="7.5" fill="%s">%s</text>'
                     % (x + 170, y + 12.5, colour, escape(node["type"][:4])))
    parts.append('</svg>')
    return "\n".join(parts) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--out", required=True, help="output directory")
    args = ap.parse_args()

    graph = kglib.read_json(args.graph)
    queries = kglib.read_json(args.queries)
    nodes = {n["id"]: n for n in graph["nodes"]}
    labels = {n["id"]: n["label"] for n in graph["nodes"]}
    os.makedirs(args.out, exist_ok=True)

    write_csv(os.path.join(args.out, "nodes.csv"),
              ["id", "label", "type", "scope", "source_ids", "instance_of", "aliases", "evidence_count"],
              [[n["id"], n["label"], n["type"], n["scope"], "|".join(n["source_ids"]),
                labels.get(n.get("instance_of"), ""), "|".join(n["aliases"]), len(n["evidence"])]
               for n in graph["nodes"]])

    write_csv(os.path.join(args.out, "edges.csv"),
              ["id", "subject", "predicate", "object", "value", "unit", "source_id",
               "paragraph_id", "locator", "locator_kind", "evidence_strength", "polarity",
               "conflict_group", "quote"],
              [[e["id"], labels.get(e["subject"], ""), e["predicate"],
                labels.get(e["object"], ""),
                (e["literal"] or {}).get("value", ""), (e["literal"] or {}).get("unit", ""),
                e["source_id"], e["paragraph_id"], e["locator"], e["locator_kind"],
                e["evidence_strength"], e["polarity"], e["conflict_group"] or "", e["quote"] or ""]
               for e in graph["edges"]])

    evidence_rows = []
    for node in graph["nodes"]:
        for ev in node["evidence"]:
            evidence_rows.append([node["id"], "node", node["label"], "", "",
                                  ev["source_id"], ev["paragraph_id"], ev["locator"],
                                  ev["locator_kind"], ev["quote"]])
    for edge in graph["edges"]:
        if not edge["quote"]:
            continue
        evidence_rows.append([edge["id"], "edge",
                              labels.get(edge["subject"], ""), edge["predicate"],
                              labels.get(edge["object"], "") or (edge["literal"] or {}).get("raw", ""),
                              edge["source_id"], edge["paragraph_id"], edge["locator"],
                              edge["locator_kind"], edge["quote"]])
    write_csv(os.path.join(args.out, "evidence.csv"),
              ["subject_id", "kind", "subject", "predicate", "object", "source_id",
               "paragraph_id", "locator", "locator_kind", "quote"], evidence_rows)

    kglib.write_text(os.path.join(args.out, "graph.graphml"), graphml(graph))
    kglib.write_text(os.path.join(args.out, "graph.svg"), svg(graph))

    lines = ["# %s — graph map" % graph["case_id"], ""]
    lines.append("```")
    lines.append("sources   " + ", ".join("%s (%s)" % (s["source_id"], s["doi"]) for s in graph["sources"]))
    lines.append("counts    %d nodes / %d edges / %d merges / %d blocked / %d conflicts"
                 % (graph["counts"]["nodes"], graph["counts"]["edges"],
                    graph["counts"]["merged_keys"], graph["counts"]["blocked_merges"],
                    graph["counts"]["conflicts"]))
    lines.append("```")
    lines.append("")
    lines.append("## Shared classes")
    lines.append("")
    for node in graph["nodes"]:
        if node["scope"] == "class" and len(node["source_ids"]) >= 2 and node["type"] not in ("paper", "author"):
            instances = [c["label"] for c in graph["nodes"] if c.get("instance_of") == node["id"]]
            lines.append("- **%s** (%s) — %s%s"
                         % (node["label"], node["type"], ", ".join(node["source_ids"]),
                            "; instances: " + ", ".join(sorted(instances)) if instances else "; no instance nodes"))
    lines.append("")
    lines.append("## Merge decisions")
    lines.append("")
    lines.append(kglib.table(["action", "rule", "a", "b", "basis"],
                             [[m["action"], m["rule"],
                               m.get("kept") or m.get("candidate_a") or "",
                               m.get("absorbed") or m.get("candidate_b") or "",
                               (m.get("basis") or "")[:90]] for m in graph["merge_log"]]))
    lines.append("")
    lines.append("## Conflicts")
    lines.append("")
    lines.append(kglib.table(["id", "type", "handling", "edges", "reason"],
                             [[c["id"], c["type"], c["handling"], str(len(c["edges"])),
                               (c["reason"] or "")[:110]] for c in graph["conflicts"]]))
    lines.append("")
    lines.append("## Queries")
    lines.append("")
    lines.append(kglib.table(["id", "status", "evidence rows"],
                             [[q["id"], q["status"], str(len(q["evidence"]))]
                              for q in queries["queries"]]))
    lines.append("")
    kglib.write_text(os.path.join(args.out, "graph.md"), "\n".join(lines))
    kglib.write_json(os.path.join(args.out, "queries.json"), queries)
    kglib.write_json(os.path.join(args.out, "graph.json"), graph)

    print("EXPORT: nodes.csv, edges.csv, evidence.csv, graph.graphml, graph.svg, graph.md -> %s"
          % args.out)
    print("        %d evidence rows" % len(evidence_rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
