#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 6 - audit: check the graph against the corpus, not against itself.

Every check answers a question a reviewer would ask:
  is this quote really in that paragraph?
  does the offset point at the quote?
  is the value in the quote, or was it filled in from somewhere else?
  is a class node carrying a measurement that belongs to one experiment?
  does a merge have a stated basis?
  is a page number being claimed that the corpus does not contain?

Severity is part of the contract: `error` blocks delivery, `warning` is
reported and counted but does not. The exit code is 1 when any error fires, so
assemble.py can refuse to write a `success` result.

The checks never mutate the graph. They read `graph.json` plus `corpus.json`
and write `qa-report.json`.
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

HANDLING = {"keep_separate", "resolved_by_scope", "unresolved_keep_both", "not_a_conflict", "merged"}
STOP = {"the", "and", "with", "for", "from", "of", "in", "on", "to", "a", "an", "its",
        "this", "these", "than", "more", "less", "not", "their", "that", "which", "by"}
HYPOTHESIS_CUES = ("hypothes", "we propose", "we suggest", "may ", "might ", "could ",
                   "likely", "presumably", "we expect", "was expected")
CITATION_CUES = ("et al", "(", "cited", "reported by", "according to")


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", kglib.fold(text)) if len(t) > 2 and t not in STOP]


def label_present(labels, quote):
    folded = kglib.fold(quote)
    for label in labels:
        if label and kglib.label_key(label) in folded:
            return True
    wanted = set()
    for label in labels:
        wanted.update(tokens(label))
    return any(token in folded for token in wanted)


def number_present(value, quote):
    if value is None:
        return True
    candidates = {str(value)}
    if isinstance(value, (int, float)):
        candidates.add(("%f" % abs(value)).rstrip("0").rstrip("."))
        candidates.add(str(abs(value)))
        if float(value).is_integer():
            candidates.add(str(int(value)))
    for candidate in candidates:
        if re.search(r"(?<![\d.])%s(?![\d])" % re.escape(candidate), quote):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--graph", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    corpus = kglib.read_json(args.corpus)
    graph = kglib.read_json(args.graph)
    queries = kglib.read_json(args.queries)

    entity_types = {e["id"] for e in kglib.read_json(os.path.join("assets", "entity-types.json"))["types"]}
    relation_specs = {r["id"]: r for r in
                      kglib.read_json(os.path.join("assets", "relation-types.json"))["predicates"]}

    paragraphs = {}
    for paper in corpus["papers"]:
        for paragraph in paper["paragraphs"]:
            paragraphs[(paper["source_id"], paragraph["paragraph_id"])] = paragraph
    nodes = {n["id"]: n for n in graph["nodes"]}
    checks = []

    def check(check_id, severity, description, failures, passed=None):
        failures = [f for f in failures if f]
        passed = (not failures) if passed is None else passed
        checks.append({
            "id": check_id,
            "severity": severity,
            "description": description,
            "pass": bool(passed),
            "failures": failures,
        })

    # ------------------------------------------------------------ structure
    missing = [k for k in ("graph_id", "case_id", "sources", "nodes", "edges",
                           "merge_log", "conflicts", "counts") if k not in graph]
    check("SCHEMA_KEYS", "error", "the graph carries the required top-level keys", missing)

    bad_types = [n["id"] for n in graph["nodes"] if n["type"] not in entity_types]
    check("NODE_VOCAB", "error", "every node type is in the closed vocabulary", bad_types)

    bad_pred = [e["id"] for e in graph["edges"] if e["predicate"] not in relation_specs]
    check("EDGE_VOCAB", "error", "every predicate is in the closed vocabulary", bad_pred)

    domain_fail = []
    for edge in graph["edges"]:
        spec = relation_specs.get(edge["predicate"])
        if not spec:
            continue
        subject = nodes.get(edge["subject"], {})
        if spec["domain"] and subject.get("type") not in spec["domain"]:
            domain_fail.append("%s: %s as subject of %s" % (edge["id"], subject.get("type"), edge["predicate"]))
        if edge["object"]:
            obj = nodes.get(edge["object"], {})
            if spec["range"] and spec["range"] != ["literal"] and obj.get("type") not in spec["range"]:
                domain_fail.append("%s: %s as object of %s" % (edge["id"], obj.get("type"), edge["predicate"]))
        elif "literal" not in spec["range"]:
            domain_fail.append("%s: literal object for %s" % (edge["id"], edge["predicate"]))
    check("DOMAIN_RANGE", "error", "subject and object types fit the predicate's domain and range", domain_fail)

    # ------------------------------------------------------------- evidence
    locator_fail, quote_fail, offset_fail = [], [], []
    object_fail, literal_fail, subject_fail = [], [], []
    qualifier_fail = []
    page_fail = []
    for edge in graph["edges"]:
        if edge["predicate"] in ("authored_by",):
            continue
        key = (edge["source_id"], edge["paragraph_id"])
        if key not in paragraphs:
            locator_fail.append("%s -> %s/%s" % (edge["id"], edge["source_id"], edge["paragraph_id"]))
            continue
        text = paragraphs[key]["text"]
        if not edge["quote"]:
            quote_fail.append("%s has no quote" % edge["id"])
            continue
        if edge["quote"] not in text:
            quote_fail.append("%s quote is not a substring of %s/%s" % (edge["id"], key[0], key[1]))
            continue
        start = text.index(edge["quote"])
        if edge["offset"] != [start, start + len(edge["quote"])]:
            offset_fail.append("%s offset %s should be [%d, %d]"
                               % (edge["id"], edge["offset"], start, start + len(edge["quote"])))
        subject = nodes.get(edge["subject"], {})
        obj = nodes.get(edge["object"], {}) if edge["object"] else {}
        # instance_of and tension_with point at a class or a claim from another
        # paper: the quote attests the instance or the near side, not the far side.
        object_optional = edge["predicate"] in ("instance_of", "tension_with")
        if obj and not object_optional and not label_present(
                [obj.get("label")] + list(obj.get("aliases") or []), edge["quote"]):
            object_fail.append("%s: object %r absent from its own quote" % (edge["id"], obj.get("label")))
        if edge["literal"] and not number_present(edge["literal"].get("value"), edge["quote"]):
            literal_fail.append("%s: value %r does not occur in the quote"
                                % (edge["id"], edge["literal"].get("value")))
        if subject and not label_present([subject.get("label")] + list(subject.get("aliases") or []),
                                         edge["quote"]):
            subject_fail.append("%s: subject %r not in quote (section-level subject)"
                                % (edge["id"], subject.get("label")))
        for qualifier in edge["qualifiers"]:
            if qualifier.get("in_paragraph") or qualifier.get("in_quote") or qualifier.get("basis"):
                continue
            words = tokens(qualifier["text"])
            if words and not any(w in kglib.fold(edge["quote"]) for w in words):
                qualifier_fail.append("%s: qualifier %r has no trace in quote or basis"
                                      % (edge["id"], qualifier["text"]))
        if re.search(r"\bpage\b|\bpp?\.\s*\d", (edge["locator"] or ""), re.IGNORECASE):
            page_fail.append("%s: locator looks like a page reference (%s)" % (edge["id"], edge["locator"]))
        if edge["locator_kind"] not in ("source_paragraph_id", "synthetic_paragraph_id", "manifest"):
            page_fail.append("%s: unknown locator_kind %r" % (edge["id"], edge["locator_kind"]))

    check("EDGE_LOCATOR_RESOLVES", "error", "every edge points at an existing paragraph", locator_fail)
    check("QUOTE_VERBATIM", "error", "every quote is a literal substring of its paragraph", quote_fail)
    check("OFFSET_MATCHES_QUOTE", "error", "the recorded offset locates the quote exactly", offset_fail)
    check("OBJECT_IN_EVIDENCE", "error", "the object of every edge occurs in its quote", object_fail)
    check("LITERAL_IN_EVIDENCE", "error", "every reported number occurs in its quote", literal_fail)
    check("SUBJECT_IN_EVIDENCE", "warning",
          "the subject occurs in the quote (section-level subjects may not)", subject_fail)
    check("QUALIFIER_TRACEABLE", "warning",
          "each qualifier is in the quote or cites a basis paragraph", qualifier_fail)
    check("NO_FABRICATED_PAGE", "error",
          "no page number is claimed; the corpus has paragraph ids only", page_fail)

    # ------------------------------------------------------------ semantics
    instance_fail = []
    for node in graph["nodes"]:
        if node["type"] in ("author", "paper"):
            continue
        if node["scope"] == "instance" and node["type"] in ("material", "method", "metric", "organism") \
                and not node.get("instance_of"):
            instance_fail.append("%s (%s) has no instance_of parent" % (node["label"], node["type"]))
    check("INSTANCE_OF_PRESENT", "warning",
          "instance entities declare the class they belong to", instance_fail)

    value_on_class = []
    for edge in graph["edges"]:
        if edge["predicate"] != "reports_value":
            continue
        subject = nodes.get(edge["subject"], {})
        if subject.get("scope") != "instance":
            value_on_class.append("%s: %r is a %s node carrying a measurement"
                                  % (edge["id"], subject.get("label"), subject.get("scope")))
    check("CLASS_NEVER_HOLDS_VALUE", "error",
          "measurements attach to instance nodes, never to a shared class", value_on_class)

    comparison_fail = []
    for edge in graph["edges"]:
        if edge["predicate"] not in ("higher_than", "lower_than"):
            continue
        if not edge["qualifiers"]:
            comparison_fail.append("%s: comparison without a recorded condition" % edge["id"])
        for node_id in (edge["subject"], edge["object"]):
            node = nodes.get(node_id, {})
            if node and edge["source_id"] not in node.get("source_ids", []):
                comparison_fail.append("%s: %r is not attested in %s"
                                       % (edge["id"], node.get("label"), edge["source_id"]))
    check("COMPARISON_SAME_EXPERIMENT", "error",
          "a comparison is scoped and both sides come from the same paper", comparison_fail)

    merge_fail = []
    for entry in graph["merge_log"]:
        if not entry.get("basis"):
            merge_fail.append("%s %s has no basis" % (entry["action"], entry.get("rule")))
        if entry["action"] == "merge":
            if entry.get("rule") not in ("same_folded_label_same_type", "explicit_patch_merge",
                                         "explicit_abbreviation_definition", "shared_class_bridge"):
                merge_fail.append("merge %s uses unknown rule %r" % (entry.get("kept"), entry.get("rule")))
            kept = next((n for n in graph["nodes"] if kglib.label_key(n["label"]) ==
                         kglib.label_key(entry.get("kept") or "")), None)
            if kept and kept["scope"] != "class":
                merge_fail.append("merge %s absorbed an instance node" % entry.get("kept"))
    check("MERGE_JUSTIFIED", "error",
          "every merge states a rule and a basis, and no instance was merged", merge_fail)

    conflict_fail = []
    edge_ids = {e["id"] for e in graph["edges"]}
    for conflict in graph["conflicts"]:
        for edge_id in conflict["edges"]:
            if edge_id not in edge_ids:
                conflict_fail.append("%s references missing edge %s" % (conflict["id"], edge_id))
        if conflict["handling"] not in HANDLING:
            conflict_fail.append("%s has unknown handling %r" % (conflict["id"], conflict["handling"]))
        expected_resolved = conflict["handling"] != "unresolved_keep_both"
        if bool(conflict["resolved"]) != expected_resolved:
            conflict_fail.append("%s resolved flag disagrees with handling" % conflict["id"])
        if len(conflict["edges"]) < 2:
            conflict_fail.append("%s has fewer than two claims" % conflict["id"])
    check("CONFLICT_REFS", "error",
          "conflicts reference real edges and use a known handling", conflict_fail)

    hypothesis_fail, others_fail = [], []
    for edge in graph["edges"]:
        quote = (edge["quote"] or "").lower()
        if edge["polarity"] == "hypothesised" and not any(c in quote for c in HYPOTHESIS_CUES):
            hypothesis_fail.append("%s: marked hypothesised without a hypothesis cue" % edge["id"])
        if edge["polarity"] == "reported_by_others" and not any(c in quote for c in CITATION_CUES):
            others_fail.append("%s: marked reported_by_others without a citation marker" % edge["id"])
    check("HYPOTHESIS_CUED", "error",
          "a hypothesised relation is quoted from a sentence that hedges", hypothesis_fail)
    check("REPORTED_OTHERS_CUED", "warning",
          "a literature-reported relation carries a citation marker", others_fail)

    formula_fail = []
    for edge in graph["edges"]:
        if edge["predicate"] != "reports_value":
            continue
        paragraph = paragraphs.get((edge["source_id"], edge["paragraph_id"]))
        if paragraph and paragraph.get("inline_markup_risk"):
            formula_fail.append("%s: numeric edge from a formula-linearised paragraph (%s)"
                                % (edge["id"], edge["paragraph_id"]))
    check("FORMULA_LINEARISED_NUMERIC", "warning",
          "no number is read out of a paragraph whose inline formulas were linearised",
          formula_fail)

    # ------------------------------------------------------------ integrity
    id_fail = []
    for node in graph["nodes"]:
        if node["type"] in ("paper", "author"):
            continue
        source = node["source_ids"][0] if node["scope"] == "instance" and node["source_ids"] else None
        expected = kglib.node_id(node["type"], node["label"], node["scope"], source)
        if node["id"] != expected:
            id_fail.append("%s (%s) should be %s" % (node["id"], node["label"], expected))
    check("NODE_ID_STABLE", "error",
          "node ids are the content hash of type, label, scope and source", id_fail)

    dup_fail = []
    seen = {}
    for edge in graph["edges"]:
        marker = (edge["subject"], edge["predicate"], edge["object"],
                  (edge["literal"] or {}).get("value"), edge["source_id"], edge["paragraph_id"])
        if marker in seen:
            dup_fail.append("%s duplicates %s" % (edge["id"], seen[marker]))
        seen[marker] = edge["id"]
    check("DUPLICATE_EDGE", "warning", "no two edges state the same thing twice", dup_fail)

    orphan_fail = [n["label"] for n in graph["nodes"]
                   if n["type"] not in ("author", "paper")
                   and not any(e["subject"] == n["id"] or e["object"] == n["id"] for e in graph["edges"])]
    check("ORPHAN_NODE", "warning", "every content node has at least one edge", orphan_fail)

    # Identity is only contradicted by *shared* metadata. Two papers that both
    # lack a DOI are not the same paper — absence is reported by intake as a
    # warning, and calling it an error here would punish a corpus for the
    # metadata it was never given.
    source_fail = []
    if len(graph["sources"]) >= 2:
        dois = [str(s.get("doi") or "").strip() for s in graph["sources"]]
        known = [d for d in dois if d]
        if len(set(known)) != len(known):
            source_fail.append("two sources share a DOI: %s" % dois)
        first = graph["sources"][0]
        for other in graph["sources"][1:]:
            if first.get("title") and first.get("title") == other.get("title"):
                source_fail.append("two sources share a title: %r" % first.get("title"))
            shared_authors = set(first.get("authors") or []) & set(other.get("authors") or [])
            if shared_authors:
                source_fail.append("authors shared across papers: %s" % sorted(shared_authors))
    check("SOURCE_IDENTITY", "error",
          "no two papers share a DOI, title or author list", source_fail)

    # -------------------------------------------------------------- queries
    answered = [q for q in queries["queries"] if q["status"] == "answered"]
    query_fail = []
    if len(answered) < 3:
        query_fail.append("only %d queries answered; at least 3 are required" % len(answered))
    for q in queries["queries"]:
        if q["status"] == "answered" and not q["evidence"] and not q["undetermined"]:
            query_fail.append("%s answered without evidence or an undetermined note" % q["id"])
    check("QUERY_COVERAGE", "error",
          "at least three queries are answered and every answer is traceable", query_fail)

    errors = sum(len(c["failures"]) for c in checks if c["severity"] == "error" and not c["pass"])
    warnings = sum(len(c["failures"]) for c in checks if c["severity"] == "warning" and not c["pass"])
    report = {
        "case_id": graph["case_id"],
        "graph_id": graph["graph_id"],
        "status": "fail" if errors else ("pass_with_warnings" if warnings else "pass"),
        "counts": {
            "checks": len(checks),
            "error_checks": sum(1 for c in checks if c["severity"] == "error"),
            "warning_checks": sum(1 for c in checks if c["severity"] == "warning"),
            "errors": errors,
            "warnings": warnings,
        },
        "checks": checks,
        "errors": [f for c in checks if c["severity"] == "error" for f in c["failures"]],
        "warnings": [f for c in checks if c["severity"] == "warning" for f in c["failures"]],
    }
    kglib.write_json(args.out, report)

    print("AUDIT: %d checks, %d errors, %d warnings -> %s"
          % (len(checks), errors, warnings, report["status"]))
    for entry in checks:
        if not entry["pass"]:
            print("  %-26s %-7s %d" % (entry["id"], entry["severity"], len(entry["failures"])))
            for failure in entry["failures"][:3]:
                print("     -", failure[:150])
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
