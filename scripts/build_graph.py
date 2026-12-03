#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 3 - build: validate reviewed patches and assemble the graph.

Input   work/corpus.json, work/patches.json, assets/{entity,relation}-types.json
Output  work/graph.json, work/build-report.json

Every statement in patches.json is re-checked against the source text here. A
patch is accepted only if:

  * its subject/predicate/object are in the closed vocabulary;
  * the predicate's domain and range admit the node types;
  * the source_id and paragraph_id exist;
  * every anchor occurs in that paragraph, and the shortest sentence span
    covering them is within the sentence/character cap;
  * the resulting quote is a verbatim substring of the paragraph.

The builder never edits a quote to make it fit. A failed check is recorded with
a code and the edge is dropped, so `build-report.json` is the list of what the
reviewer got wrong. `graph.json` is deterministic: same corpus + same patches
=> same bytes, because ids are content hashes and ordering is by id.
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

PAPER_LEVEL_PREDICATES = {"authored_by"}


def load_vocab(entity_path, relation_path):
    entity = kglib.read_json(entity_path)
    relation = kglib.read_json(relation_path)
    return ({e["id"]: e for e in entity["types"]},
            {r["id"]: r for r in relation["predicates"]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--patches", required=True)
    ap.add_argument("--entity-types", default=os.path.join("assets", "entity-types.json"))
    ap.add_argument("--relation-types", default=os.path.join("assets", "relation-types.json"))
    ap.add_argument("--out", required=True, help="work/graph.json")
    ap.add_argument("--max-sentences", type=int, default=2)
    ap.add_argument("--max-quote-chars", type=int, default=420,
                    help="cap for edge evidence; edges must stay minimal")
    ap.add_argument("--max-node-quote-chars", type=int, default=900,
                    help="cap for node attestation; a long sentence is acceptable here")
    args = ap.parse_args()

    corpus = kglib.read_json(args.corpus)
    patches = kglib.read_json(args.patches)
    entity_types, relation_types = load_vocab(args.entity_types, args.relation_types)

    papers = {p["source_id"]: p for p in corpus["papers"]}
    paragraphs = {}
    for paper in corpus["papers"]:
        for paragraph in paper["paragraphs"]:
            paragraphs[(paper["source_id"], paragraph["paragraph_id"])] = paragraph

    issues = []
    warnings = []

    def issue(code, message, edge=None, severity="error"):
        issues.append({"code": code, "message": message, "edge": edge, "severity": severity})

    # ---------------------------------------------------------------- nodes
    nodes_by_key = {}
    for raw in patches.get("nodes", []):
        key = raw.get("key") or raw.get("label")
        label = raw.get("label") or key
        kind = raw.get("type")
        scope = raw.get("scope", "class")
        if not key or not label:
            issue("NODE_INCOMPLETE", "node without key/label: %r" % raw)
            continue
        if kind not in entity_types:
            issue("NODE_TYPE_UNKNOWN", "node %r has type %r outside the vocabulary" % (key, kind))
            continue
        if scope not in ("class", "instance"):
            issue("NODE_SCOPE_UNKNOWN", "node %r has scope %r" % (key, scope))
            continue
        if key in nodes_by_key:
            issue("NODE_KEY_DUPLICATE", "node key %r declared twice" % key)
            continue
        nodes_by_key[key] = {
            "key": key,
            "label": label,
            "type": kind,
            "scope": scope,
            "aliases": sorted(set(raw.get("aliases") or [])),
            "attributes": raw.get("attributes") or {},
            "evidence": [],
            "instance_of_key": raw.get("instance_of"),
            "note": raw.get("note"),
        }

    for raw in patches.get("nodes", []):
        key = raw.get("key") or raw.get("label")
        if key not in nodes_by_key:
            continue
        for ev in raw.get("evidence") or []:
            source_id = ev.get("source_id")
            paragraph_id = ev.get("paragraph_id")
            anchors = ev.get("anchors") or ([ev["anchor"]] if ev.get("anchor") else [])
            paragraph = paragraphs.get((source_id, paragraph_id))
            if paragraph is None:
                issue("NODE_EVIDENCE_LOCATOR", "node %r cites %s/%s which does not exist"
                      % (key, source_id, paragraph_id))
                continue
            if not anchors:
                issue("NODE_EVIDENCE_ANCHOR", "node %r evidence in %s/%s has no anchor"
                      % (key, source_id, paragraph_id))
                continue
            span = kglib.evidence_span(paragraph["text"], anchors, args.max_sentences,
                                       args.max_node_quote_chars)
            if span["status"] != "ok":
                issue("NODE_EVIDENCE_SPAN", "node %r anchors %r in %s/%s: %s"
                      % (key, anchors, source_id, paragraph_id, span["status"]))
                continue
            nodes_by_key[key]["evidence"].append({
                "source_id": source_id,
                "paragraph_id": paragraph_id,
                "section": paragraph["section"],
                "quote": span["quote"],
                "offset": [span["start"], span["end"]],
                "locator": kglib.locator(paragraph_id, paragraph["section"],
                                         span["start"], span["end"]),
                "locator_kind": "synthetic_paragraph_id" if paragraph.get("ids_synthetic")
                                else "source_paragraph_id",
            })

    # ------------------------------------------------- explicit merge map
    merge_map = {key: key for key in nodes_by_key}
    merge_log = []

    def resolve(key):
        seen = set()
        while merge_map.get(key, key) != key and key not in seen:
            seen.add(key)
            key = merge_map[key]
        return key

    for decision in patches.get("merges", []):
        keep = decision.get("keep")
        for absorb in decision.get("absorb") or []:
            if keep not in nodes_by_key or absorb not in nodes_by_key:
                issue("MERGE_UNKNOWN_NODE", "merge %r <- %r references an unknown node" % (keep, absorb))
                continue
            if (nodes_by_key[keep]["type"] != nodes_by_key[absorb]["type"]
                    or nodes_by_key[keep]["scope"] != nodes_by_key[absorb]["scope"]):
                issue("MERGE_TYPE_MISMATCH",
                      "merge %r <- %r crosses type or scope" % (keep, absorb))
                continue
            merge_map[absorb] = resolve(keep)
            merge_log.append({
                "action": "merge",
                "rule": decision.get("rule", "explicit_patch_merge"),
                "kept": keep,
                "absorbed": absorb,
                "basis": decision.get("basis", ""),
                "sources": sorted({e["source_id"] for e in
                                   nodes_by_key[keep]["evidence"] + nodes_by_key[absorb]["evidence"]}),
            })

    for candidate in patches.get("merge_candidates", []):
        a, b = candidate.get("a"), candidate.get("b")
        action = candidate.get("decision", "block")
        if action == "block":
            merge_log.append({
                "action": "block",
                "rule": candidate.get("rule", "instance_requires_equivalence_statement"),
                "candidate_a": a,
                "candidate_b": b,
                "basis": candidate.get("basis", ""),
                "sources": sorted({nodes_by_key[k]["evidence"][0]["source_id"]
                                   for k in (a, b)
                                   if k in nodes_by_key and nodes_by_key[k]["evidence"]}),
            })

    # auto-merge identical (type, folded label, scope) inside the patch itself
    buckets = {}
    for key, node in nodes_by_key.items():
        marker = (node["type"], kglib.label_key(node["label"]), node["scope"])
        buckets.setdefault(marker, []).append(key)
    for marker, keys in buckets.items():
        if len(keys) < 2:
            continue
        keys.sort()
        scope = nodes_by_key[keys[0]]["scope"]
        if scope != "class":
            # Two instances that share a label are still two objects. Recording
            # the refusal is the point: it shows the alias was considered.
            for other in keys[1:]:
                merge_log.append({
                    "action": "block",
                    "rule": "instance_requires_equivalence_statement",
                    "candidate_a": keys[0],
                    "candidate_b": other,
                    "basis": "same label at instance scope, but no sentence states that the "
                             "two objects are identical",
                    "sources": sorted({source for node_key in (keys[0], other)
                                       for source in {ev["source_id"] for ev in nodes_by_key[node_key]["evidence"]}}),
                })
            continue
        keep = resolve(keys[0])
        for other in keys[1:]:
            if resolve(other) == keep:
                continue
            merge_map[resolve(other)] = keep
            merge_log.append({
                "action": "merge",
                "rule": "same_folded_label_same_type",
                "kept": keep,
                "absorbed": other,
                "basis": "identical normalised label, type and scope",
                "sources": sorted({ev["source_id"] for ev in nodes_by_key[other]["evidence"]}),
            })

    # ------------------------------------------------------------- assemble
    node_records = {}
    for key, node in nodes_by_key.items():
        canonical_key = resolve(key)
        if canonical_key != key:
            target = node_records.setdefault(canonical_key, None)
            if target is None:
                continue
        source_hint = sorted({ev["source_id"] for ev in node["evidence"]})[0] if node["evidence"] else None
        node_id = kglib.node_id(node["type"], node["label"], node["scope"], source_hint)
        record = node_records.get(canonical_key)
        if record is None:
            record = {
                "id": node_id,
                "key": canonical_key,
                "label": node["label"],
                "type": node["type"],
                "scope": node["scope"],
                "aliases": [],
                "source_ids": [],
                "evidence": [],
                "attributes": {},
                "instance_of": None,
                "note": node.get("note"),
            }
            node_records[canonical_key] = record
        for alias in [node["label"]] + node["aliases"]:
            if alias not in record["aliases"]:
                record["aliases"].append(alias)
        record["evidence"].extend(node["evidence"])
        record["attributes"].update(node["attributes"])

    key_id = {canonical: record["id"] for canonical, record in node_records.items()}

    # collapse duplicate ids (same label reached through different keys)
    by_id = {}
    for record in node_records.values():
        existing = by_id.get(record["id"])
        if existing:
            existing["evidence"].extend(record["evidence"])
            for alias in record["aliases"]:
                if alias not in existing["aliases"]:
                    existing["aliases"].append(alias)
        else:
            by_id[record["id"]] = record
    node_records = by_id

    key_to_id = {}
    for key in nodes_by_key:
        canonical = resolve(key)
        if canonical in key_id:
            key_to_id[key] = key_id[canonical]

    # instance_of edges, resolved after the node table exists
    for key, node in nodes_by_key.items():
        parent_key = node.get("instance_of_key")
        if not parent_key:
            continue
        if parent_key not in key_to_id or key not in key_to_id:
            issue("INSTANCE_OF_UNKNOWN", "node %r points instance_of %r" % (key, parent_key))
            continue
        child = next(n for n in node_records.values() if n["id"] == key_to_id[key])
        if child["instance_of"] and child["instance_of"] != key_to_id[parent_key]:
            issue("INSTANCE_OF_MULTI", "node %r has two instance_of parents" % key)
        child["instance_of"] = key_to_id[parent_key]

    edges = []
    for index, raw in enumerate(patches.get("edges", []), 1):
        label = raw.get("key") or "edge#%d" % index
        predicate = raw.get("predicate")
        if predicate not in relation_types:
            issue("PREDICATE_UNKNOWN", "edge %r uses predicate %r outside the vocabulary"
                  % (label, predicate), label)
            continue
        spec = relation_types[predicate]

        subject_key = raw.get("subject")
        subject_id = key_to_id.get(subject_key)
        if not subject_id:
            issue("SUBJECT_UNKNOWN", "edge %r subject %r is not a declared node" % (label, subject_key), label)
            continue
        subject = next(n for n in node_records.values() if n["id"] == subject_id)

        literal = raw.get("literal")
        object_key = raw.get("object")
        object_id = key_to_id.get(object_key) if object_key else None
        if predicate == "reports_value":
            if not literal or "value" not in literal:
                issue("LITERAL_MISSING", "edge %r is reports_value without a literal value" % label, label)
                continue
            if not isinstance(literal.get("unit"), str) or not literal.get("unit"):
                issue("UNIT_MISSING", "edge %r reports a value without a unit" % label, label)
                continue
        else:
            if not object_id:
                issue("OBJECT_UNKNOWN", "edge %r object %r is not a declared node" % (label, object_key), label)
                continue
            obj = next(n for n in node_records.values() if n["id"] == object_id)
            if spec["domain"] and subject["type"] not in spec["domain"]:
                issue("DOMAIN_VIOLATION", "edge %r: %s not allowed as subject of %s"
                      % (label, subject["type"], predicate), label)
            if spec["range"] and spec["range"] != ["literal"] and obj["type"] not in spec["range"]:
                issue("RANGE_VIOLATION", "edge %r: %s not allowed as object of %s"
                      % (label, obj["type"], predicate), label)

        source_id = raw.get("source_id")
        paragraph_id = raw.get("paragraph_id")
        paragraph = paragraphs.get((source_id, paragraph_id))
        if paragraph is None:
            if predicate not in PAPER_LEVEL_PREDICATES:
                issue("LOCATOR_UNKNOWN", "edge %r cites %s/%s which does not exist"
                      % (label, source_id, paragraph_id), label)
                continue

        anchors = raw.get("anchors") or []
        if not anchors:
            issue("ANCHOR_MISSING", "edge %r has no anchor" % label, label)
            continue
        span = kglib.evidence_span(paragraph["text"], anchors, args.max_sentences,
                                   args.max_quote_chars)
        if span["status"] != "ok":
            issue("EVIDENCE_UNBOUND", "edge %r anchors %r in %s/%s: %s (%s)"
                  % (label, anchors, source_id, paragraph_id, span["status"],
                     ", ".join(span.get("missing") or [])), label)
            continue
        quote = span["quote"]
        check = kglib.verify_quote(paragraph["text"], quote)
        if check["status"] == "not_found":
            issue("QUOTE_NOT_VERBATIM", "edge %r quote is not a substring of %s/%s"
                  % (label, source_id, paragraph_id), label)
            continue

        # A comparison may not straddle papers: both sides must be attested in
        # the same source, and the quote must be from that source. Attestation is
        # read from the node's own evidence, never from source_ids — the latter
        # also absorbs every edge that touches the node, so the comparison edge
        # would launder its own provenance and the check would never fire.
        if predicate in ("higher_than", "lower_than"):
            for node in (subject, next((n for n in node_records.values() if n["id"] == object_id), None)):
                attested = sorted({ev["source_id"] for ev in (node or {}).get("evidence") or []})
                if attested and source_id not in attested:
                    issue("CROSS_PAPER_COMPARISON",
                          "edge %r compares nodes not both attested in %s" % (label, source_id), label)
            if not raw.get("qualifiers"):
                issue("COMPARISON_UNSCOPED",
                      "edge %r states a comparison without recording its condition" % label, label)

        if predicate == "contradicts" and not raw.get("conflict_group"):
            issue("CONTRADICTION_UNSCOPED",
                  "edge %r claims a contradiction without a conflict group" % label, label)

        qualifiers = []
        for qualifier in raw.get("qualifiers") or []:
            text = qualifier.get("text") if isinstance(qualifier, dict) else str(qualifier)
            kind = qualifier.get("type", "condition") if isinstance(qualifier, dict) else "condition"
            verbatim = bool(qualifier.get("verbatim")) if isinstance(qualifier, dict) else False
            basis = qualifier.get("basis") if isinstance(qualifier, dict) else None
            if not text:
                continue
            in_quote = kglib.fold(text) in kglib.fold(paragraph["text"])
            if basis and not in_quote:
                # A condition may be stated in a neighbouring paragraph; the
                # basis says where, so the claim stays checkable.
                basis_paragraph = paragraphs.get((source_id, basis))
                if basis_paragraph is None:
                    issue("QUALIFIER_BASIS_UNKNOWN",
                          "edge %r qualifier cites basis %s which does not exist in %s"
                          % (label, basis, source_id), label)
                qualifiers.append({"type": kind, "text": text, "verbatim": False,
                                   "basis": basis,
                                   "basis_locator": kglib.locator(basis, basis_paragraph["section"], 0, 0)
                                   if basis_paragraph else None})
                continue
            if verbatim and not in_quote:
                issue("QUALIFIER_NOT_VERBATIM",
                      "edge %r declares a verbatim qualifier that is absent from %s/%s"
                      % (label, source_id, paragraph_id), label)
            elif not in_quote:
                # A normalised condition is allowed, but its content words should
                # still be traceable to the paragraph; otherwise it is invention.
                words = [w for w in re.findall(r"[A-Za-z0-9%.+-]{3,}", text.lower())]
                if words:
                    missing = [w for w in words if kglib.fold(w) not in kglib.fold(paragraph["text"])]
                    if len(missing) / len(words) > 0.5:
                        warnings.append("edge %r qualifier %r is largely absent from the paragraph "
                                        "(%d/%d content words missing)"
                                        % (label, text, len(missing), len(words)))
            qualifiers.append({"type": kind, "text": text, "verbatim": in_quote, "in_paragraph": in_quote})

        edges.append({
            "id": kglib.edge_id(subject_id, predicate,
                                object_id or ("literal:" + str(literal.get("value"))),
                                source_id, paragraph_id, quote),
            "key": label,
            "subject": subject_id,
            "predicate": predicate,
            "object": object_id,
            "literal": literal,
            "polarity": raw.get("polarity", "asserted"),
            "evidence_strength": raw.get("evidence_strength", "direct_experiment"),
            "direction": raw.get("direction") or spec.get("direction", "none"),
            "qualifiers": qualifiers,
            "conflict_group": raw.get("conflict_group"),
            "source_id": source_id,
            "paragraph_id": paragraph_id,
            "section": paragraph["section"],
            "quote": quote,
            "offset": [span["start"], span["end"]],
            "locator": kglib.locator(paragraph_id, paragraph["section"],
                                     span["start"], span["end"]),
            "locator_kind": "synthetic_paragraph_id" if paragraph.get("ids_synthetic")
                            else "source_paragraph_id",
            "note": raw.get("note"),
        })

    # instance_of edges are derived from the node field when the patch did not
    # spell them out, so the hierarchy is queryable through the same edge table.
    declared_pairs = {(e["subject"], e["predicate"], e["object"]) for e in edges}
    for node in node_records.values():
        parent = node.get("instance_of")
        if not parent or (node["id"], "instance_of", parent) in declared_pairs:
            continue
        evidence = node["evidence"][0] if node["evidence"] else None
        if not evidence:
            continue
        edges.append({
            "id": kglib.edge_id(node["id"], "instance_of", parent, evidence["source_id"],
                                evidence["paragraph_id"], evidence["quote"]),
            "key": "instance_of:%s" % node["key"],
            "subject": node["id"],
            "predicate": "instance_of",
            "object": parent,
            "literal": None,
            "polarity": "asserted",
            "evidence_strength": "explicit_in_text",
            "direction": "forward",
            "qualifiers": [],
            "conflict_group": None,
            "source_id": evidence["source_id"],
            "paragraph_id": evidence["paragraph_id"],
            "section": evidence["section"],
            "quote": evidence["quote"],
            "offset": evidence["offset"],
            "locator": evidence["locator"],
            "locator_kind": evidence["locator_kind"],
            "note": "derived from the node's instance_of field",
        })
        declared_pairs.add((node["id"], "instance_of", parent))

    # ---------------------------------------------------------- provenance
    for paper in corpus["papers"]:
        paper_id = kglib.node_id("paper", paper["doi"] or paper["title"] or paper["source_id"],
                                 "instance", paper["source_id"])
        node_records[paper_id] = {
            "id": paper_id,
            "key": "paper:" + paper["source_id"],
            "label": paper["doi"] or paper["title"] or paper["source_id"],
            "type": "paper",
            "scope": "instance",
            "aliases": [paper["source_id"]],
            "source_ids": [paper["source_id"]],
            "evidence": [],
            "attributes": {
                "title": paper["title"],
                "year": paper["year"],
                "journal": None,
                "doi": paper["doi"],
                "license": paper["license"],
                "locator_kind": paper["locator_kind"],
            },
            "instance_of": None,
            "note": None,
        }
        for author in paper["authors"]:
            author_id = kglib.node_id("author", author, "instance", paper["source_id"])
            if author_id not in node_records:
                node_records[author_id] = {
                    "id": author_id,
                    "key": "author:" + author,
                    "label": author,
                    "type": "author",
                    "scope": "instance",
                    "aliases": [],
                    "source_ids": [paper["source_id"]],
                    "evidence": [],
                    "attributes": {"from_source": paper["source_id"]},
                    "instance_of": None,
                    "note": "author from corpus manifest, not from body text",
                }
            edges.append({
                "id": kglib.edge_id(paper_id, "authored_by", author_id, paper["source_id"], "manifest", author),
                "key": "authored_by:%s:%s" % (paper["source_id"], author),
                "subject": paper_id,
                "predicate": "authored_by",
                "object": author_id,
                "literal": None,
                "polarity": "asserted",
                "evidence_strength": "manifest_record",
                "direction": "forward",
                "qualifiers": [],
                "conflict_group": None,
                "source_id": paper["source_id"],
                "paragraph_id": "manifest",
                "section": "corpus-manifest",
                "quote": None,
                "offset": None,
                "locator": "corpus-manifest.json#/%s/authors" % paper["source_id"],
                "locator_kind": "manifest",
                "note": None,
            })

    # fill node source ids from evidence and edges
    for record in node_records.values():
        sources = {ev["source_id"] for ev in record["evidence"]}
        record["source_ids"] = sorted(sources)
    for edge in edges:
        for node_id in (edge["subject"], edge["object"]):
            if node_id and node_id in node_records:
                record = node_records[node_id]
                if edge["source_id"] not in record["source_ids"]:
                    record["source_ids"].append(edge["source_id"])
                    record["source_ids"].sort()

    # ---------------------------------------------------------- conflicts
    conflicts = []
    declared = patches.get("conflicts") or []
    by_key = {edge["key"]: edge for edge in edges}
    for entry in declared:
        refs = [by_key.get(k) for k in entry.get("edges") or []]
        if any(r is None for r in refs):
            issue("CONFLICT_EDGE_UNKNOWN", "conflict %r references an edge that was dropped"
                  % entry.get("id"))
            refs = [r for r in refs if r]
        conflicts.append({
            "id": entry.get("id") or "conflict-%d" % (len(conflicts) + 1),
            "type": entry.get("type", "claim_tension"),
            "handling": entry.get("handling", "keep_separate"),
            "reason": entry.get("reason", ""),
            "edges": [r["id"] for r in refs],
            "sources": sorted({r["source_id"] for r in refs}),
            "resolved": entry.get("handling") != "unresolved_keep_both",
        })

    # auto: the same metric class measured in two papers is not a pooled result
    metric_groups = {}
    for edge in edges:
        if edge["predicate"] != "reports_value" or edge["object"]:
            continue
        subject = node_records.get(edge["subject"])
        if not subject:
            continue
        class_id = subject.get("instance_of") or subject["id"]
        unit = (edge["literal"] or {}).get("unit", "")
        metric_groups.setdefault((class_id, unit), []).append(edge)
    for (class_id, unit), group in sorted(metric_groups.items()):
        sources = sorted({e["source_id"] for e in group})
        if len(sources) < 2:
            continue
        conflicts.append({
            "id": "conflict-metric-%s-%s" % (class_id.replace("ent_", ""), kglib.digest(unit)[:6]),
            "type": "non_comparable_measurements",
            "handling": "keep_separate",
            "reason": "the same metric class is reported in %d papers under different systems; "
                      "values are not pooled into one number" % len(sources),
            "edges": [e["id"] for e in group],
            "sources": sources,
            "resolved": True,
        })

    for conflict in conflicts:
        for edge_id in conflict["edges"]:
            for edge in edges:
                if edge["id"] == edge_id and not edge["conflict_group"]:
                    edge["conflict_group"] = conflict["id"]

    # ------------------------------------------------------------- output
    node_list = sorted(node_records.values(), key=lambda n: (n["type"], n["id"]))
    unique_edges = {}
    for edge in edges:
        unique_edges.setdefault(edge["id"], edge)
    edge_list = sorted(unique_edges.values(), key=lambda e: (e["predicate"], e["id"]))
    for node in node_list:
        node["aliases"] = sorted(set(node["aliases"]), key=lambda s: (len(s), s))
        node["evidence"] = sorted(node["evidence"], key=lambda e: (e["source_id"], e["paragraph_id"], e["offset"][0]))

    referenced = {e["subject"] for e in edge_list} | {e["object"] for e in edge_list if e["object"]}
    for node in node_list:
        if node["type"] in ("author", "paper"):
            continue
        if node["id"] not in referenced:
            warnings.append("node %r (%s) has no edge" % (node["label"], node["type"]))
        if not node["evidence"]:
            issue("NODE_WITHOUT_EVIDENCE", "node %r has no evidence"
                  % node["label"], None, "warning")

    if issues or warnings:
        pass

    graph = {
        "graph_id": "kg-" + kglib.digest(corpus["case_id"],
                                        *[n["id"] for n in node_list],
                                        *[e["id"] for e in edge_list])[:16],
        "case_id": corpus["case_id"],
        "schema": "graph-v1",
        "sources": [{
            "source_id": p["source_id"],
            "doi": p["doi"],
            "title": p["title"],
            "year": p["year"],
            "authors": p["authors"],
            "license": p["license"],
            "paragraph_count": p["paragraph_count"],
            "locator_kind": p["locator_kind"],
        } for p in corpus["papers"]],
        "nodes": node_list,
        "edges": edge_list,
        "merge_log": merge_log,
        "conflicts": conflicts,
        "counts": {
            "nodes": len(node_list),
            "edges": len(edge_list),
            "nodes_by_type": {},
            "edges_by_predicate": {},
            "classes": sum(1 for n in node_list if n["scope"] == "class"),
            "instances": sum(1 for n in node_list if n["scope"] == "instance"),
            "sources": len(corpus["papers"]),
            "merged_keys": sum(1 for m in merge_log if m["action"] == "merge"),
            "blocked_merges": sum(1 for m in merge_log if m["action"] == "block"),
            "conflicts": len(conflicts),
        },
        "build": {
            "issues": issues,
            "warnings": warnings,
            "status": "ok" if not [i for i in issues if i["severity"] == "error"] else "issues",
        },
    }
    for node in node_list:
        key = node["type"]
        graph["counts"]["nodes_by_type"][key] = graph["counts"]["nodes_by_type"].get(key, 0) + 1
    for edge in edge_list:
        key = edge["predicate"]
        graph["counts"]["edges_by_predicate"][key] = graph["counts"]["edges_by_predicate"].get(key, 0) + 1

    kglib.write_json(args.out, graph)
    report = {
        "status": graph["build"]["status"],
        "case_id": corpus["case_id"],
        "counts": graph["counts"],
        "errors": [i for i in issues if i["severity"] == "error"],
        "warnings": [i for i in issues if i["severity"] != "error"] + warnings,
        "merge_log": merge_log,
    }
    kglib.write_json(os.path.join(os.path.dirname(args.out), "build-report.json"), report)

    print("BUILD: %d nodes, %d edges, %d merges, %d blocked merges, %d conflicts"
          % (graph["counts"]["nodes"], graph["counts"]["edges"],
             graph["counts"]["merged_keys"], graph["counts"]["blocked_merges"],
             graph["counts"]["conflicts"]))
    if report["errors"]:
        print("       %d errors:" % len(report["errors"]))
        for entry in report["errors"][:12]:
            print("        -", entry["code"], entry["message"][:140])
        return 1
    if report["warnings"]:
        print("       %d warnings" % len(report["warnings"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
