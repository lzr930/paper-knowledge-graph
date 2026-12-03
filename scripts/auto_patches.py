#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fallback review: turn lexicon-backed candidates into patches without an agent.

The normal path is a reviewer (human or agent) reading `candidates.json` and
writing `work/patches.json` by hand, as described in SKILL.md step 3. This script
exists so the skill still produces a usable, evidence-bound graph when nobody
reviews: the platform runs the skill unattended, so "no reviewer" is the common
case, not the exception.

What it will build, and only this:

  * a node for a candidate the lexicon can type;
  * `instance_of` when the instance label literally ends with a class label
    ("rice husk biochar" -> "biochar");
  * `reports_value` when the metric phrase sits *inside the same sentence* as the
    number — the anchor is the pair, so the subject is guaranteed to be in the
    quote;
  * one relation per explicit cue phrase (`measured by`, `using`, `applied to`,
    `increased`, `no significant effect`, `characterised by`), with both
    endpoints in that same sentence and inside the predicate's domain and range.

What it refuses: a relation inferred from co-mention alone, a comparison
(`higher_than` / `lower_than` needs a condition this script cannot judge), a
contradiction (needs a conflict group), a merge of two instances, a value
without its sentence, and any edge that would violate the closed vocabulary.
Those refusals are why the automatic graph is smaller than a reviewed one, and
`review_mode: "auto"` records that no reviewer saw it.
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

# Explicit cues only. Each pattern is the sentence-level licence to draw the
# edge; without one, two mentions are merely co-mentioned and no edge is made.
CUES = [
    ("measured_by", re.compile(
        r"\b(?:measured|determined|quantified|analy[sz]ed|calculated|estimated|"
        r"obtained|derived|fitted|assessed)\b[^.;]{0,40}?\b(?:by|with|using|via|from|"
        r"according to)\b|(?:测定|测量|检测|定量|拟合)", re.IGNORECASE)),
    ("uses", re.compile(
        r"\b(?:using|used|uses|employing|employed|via|carried out with)\b|"
        r"(?:采用|使用|利用|借助)", re.IGNORECASE)),
    ("applied_to", re.compile(
        r"\b(?:applied to|added to|amended with|mixed with|inoculated with|treated with|"
        r"spiked with|coated with|loaded onto)\b|(?:施加|添加|接种|混合|负载)", re.IGNORECASE)),
    ("affects", re.compile(
        r"\b(?:increased|increases|decreased|decreases|reduced|reduces|enhanced|enhances|"
        r"improved|improves|promoted|promotes|inhibited|inhibits|suppressed|suppresses|"
        r"lowered|lowers|raised|raises|elevated|elevates|declined|declines|diminished)\b|"
        r"(?:提高|提升|降低|增加|减少|抑制|促进|削弱)", re.IGNORECASE)),
    ("no_effect_on", re.compile(
        r"\b(?:no\s+(?:significant\s+)?(?:effect|difference|change|influence)|"
        r"did\s+not\s+(?:significantly\s+)?(?:affect|change|differ|influence|alter)|"
        r"unaffected|no\s+clear\s+(?:correlation|relationship))\b|"
        r"(?:无显著|没有显著|不影响|无相关|未显著)", re.IGNORECASE)),
    ("characterises", re.compile(
        r"\b(?:characteri[sz]ed|characteri[sz]es|characteri[sz]ing|used to "
        r"(?:measure|determine|analy[sz]e|assess|quantify))\b|(?:表征|用于测定)", re.IGNORECASE)),
]

# Which side of the cue phrase carries the object, per predicate family.
OBJECT_ROLE = {
    "measured_by": "method",
    "characterises": ("material", "metric", "task"),
}


def load_surface_index(entries):
    index = []
    for entry in entries:
        for surface in [entry["surface"]] + list(entry.get("aliases") or []):
            index.append((surface, entry))
    index.sort(key=lambda pair: -len(pair[0]))
    return index


def mentions_in(sentence, index):
    """Non-overlapping lexicon hits in one sentence, longest surface first."""
    taken = []
    for surface, entry in index:
        for start, end in kglib.find_anchor(sentence, surface):
            if any(start < t_end and t_start < end for t_start, t_end in taken):
                continue
            taken.append((start, end))
            yield {"surface": surface, "entry": entry, "start": start, "end": end}


def nearest_before(mentions, position, types=None):
    best = None
    for mention in mentions:
        if mention["end"] > position:
            continue
        if types and mention["entry"]["type"] not in types:
            continue
        if best is None or mention["end"] > best["end"]:
            best = mention
    return best


def nearest_after(mentions, position, types=None):
    best = None
    for mention in mentions:
        if mention["start"] < position:
            continue
        if types and mention["entry"]["type"] not in types:
            continue
        if best is None or mention["start"] < best["start"]:
            best = mention
    return best


def domain_ok(relations, predicate, subject_type, object_type):
    spec = relations.get(predicate)
    if not spec:
        return False
    if spec.get("domain") and subject_type not in spec["domain"]:
        return False
    if spec.get("range") and object_type not in spec["range"]:
        return False
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--lexicon", default=os.path.join("assets", "lexicon.json"))
    ap.add_argument("--relations", default=os.path.join("assets", "relation-types.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-relations-per-sentence", type=int, default=2)
    args = ap.parse_args()

    corpus = kglib.read_json(args.corpus)
    candidates = kglib.read_json(args.candidates)
    lexicon = kglib.read_json(args.lexicon)
    relations = {p["id"]: p for p in kglib.read_json(args.relations)["predicates"]}

    entries = lexicon["entries"]
    index = load_surface_index(entries)
    by_surface = {}
    for surface, entry in index:
        by_surface.setdefault(kglib.label_key(surface), entry)
    metric_surfaces = [(s, e) for s, e in index if e["type"] == "metric"]
    paragraphs_by_id = {(paper["source_id"], paragraph["paragraph_id"]): paragraph["text"]
                        for paper in corpus["papers"] for paragraph in paper["paragraphs"]}

    nodes = {}
    edges = []

    def entity_key(entry, source_id):
        if entry["scope"] == "class":
            return "class:%s" % entry["surface"]
        if entry["type"] == "metric":
            return "%s:metric:%s" % (source_id, entry["surface"])
        return "%s:%s" % (source_id, entry["surface"])

    def meta_key(label, source_id):
        return "%s:metric:%s" % (source_id, label)

    def ensure(key, label, etype, scope, source_id, paragraph_id, anchors):
        node = nodes.get(key)
        if node is None:
            node = {"key": key, "label": label, "type": etype, "scope": scope,
                    "aliases": [], "evidence": []}
            nodes[key] = node
        if len(node["evidence"]) < 3 and all(
                not (ev["source_id"] == source_id and ev["paragraph_id"] == paragraph_id)
                for ev in node["evidence"]):
            node["evidence"].append({"source_id": source_id,
                                     "paragraph_id": paragraph_id,
                                     "anchors": anchors})
        return node

    def bindable(text, anchors):
        """Would build_graph.py be able to cut a legal span for these anchors?

        Asking now, with the same helper build uses, means an edge is either
        created with a span that resolves or not created at all. Emitting it and
        letting build drop it would leave a node with no edge behind.
        """
        return kglib.evidence_span(text, anchors, 2, 420)["status"] == "ok"

    # ------------------------------------------------------------- entities
    for candidate in candidates.get("entity_candidates", []):
        entry = by_surface.get(kglib.label_key(candidate["label"]))
        if not entry or entry["type"] != candidate["type"]:
            continue
        key = entity_key(entry, candidate["source_id"])
        node = ensure(key, entry["surface"], entry["type"], entry["scope"],
                      candidate["source_id"], candidate["paragraph_id"], [candidate["label"]])
        for alias in [candidate["label"]] + list(candidate.get("aliases") or []):
            if alias != node["label"] and alias not in node["aliases"]:
                node["aliases"].append(alias)

    # --------------------------------------------------------------- values
    for candidate in candidates.get("measurement_candidates", []):
        quote = kglib.squash(candidate.get("quote") or "")
        paragraph_text = paragraphs_by_id.get((candidate["source_id"], candidate["paragraph_id"]), "")
        if not quote or not paragraph_text:
            continue
        # The metric must be visible in the sentence carrying the number;
        # otherwise the subject of reports_value would be a section heading.
        # The *matched* surface is what goes into the anchor, the canonical label
        # is what the node is called — "EC" quotes, "electrical conductivity" node.
        label, matched, key, canonical, best = None, None, None, None, 0
        for surface, entry in metric_surfaces:
            # Boundary-aware: "EC" must not match inside "electrolyte".
            if kglib.find_anchor(quote, surface) and len(surface) > best:
                label, canonical, matched = entry["surface"], entry, surface
                key, best = "%s:metric:%s" % (candidate["source_id"], entry["surface"]), len(surface)
        if key is None:
            phrase = kglib.squash(candidate["metric_surface"])
            tail = ""
            for word in reversed([w for w in re.split(r"\s+", phrase) if w]):
                trial = (word + " " + tail).strip()
                if kglib.find_anchor(quote, trial) and len(tail.split()) < 5:
                    tail = trial
                else:
                    break
            # Drop list markers and table cross-references that survived the
            # window cut ("D1) sets a maximum ..."), and refuse a label that is
            # not about a measurable quantity at all.
            tail = re.sub(r"^(?:[A-Z]?\d+\)|\(?[a-z]\)|\d+[.)])\s*", "", tail).strip(" ,;:(.")
            # "while the room-temperature retention" -> "room-temperature retention":
            # strip connective/determiner openers until none is left.
            for _ in range(4):
                stripped = re.sub(
                    r"^(?:while|whereas|and|but|although|which|that|the|a|an|of|in|at|for|"
                    r"to|by|with|after|before|during)\b[\s,]*", "", tail,
                    flags=re.IGNORECASE).strip(" ,;:(.")
                if stripped == tail:
                    break
                tail = stripped
            tail = re.sub(r"\s+(?:of|in|at|for|to|by|with|and|the|a|an|was|were|is|are)$", "",
                          tail, flags=re.IGNORECASE).strip(" ,;:(.")
            if len(tail) < 4 or len(tail.split()) > 5:
                continue
            # A numeric or verbal tail is a sentence fragment, not a metric name.
            if re.search(r"\d", tail) or re.search(
                    r"\b(was|were|is|are|reached|reaches|had|has|remained)\b", tail, re.IGNORECASE):
                continue
            if not re.search(r"(efficiency|capacity|content|concentration|retention|removal|"
                             r"reduction|increase|decrease|surface area|temperature|yield|ratio|"
                             r"conductivity|moisture|pH|CEC|EC|sorption|uptake)\b", tail,
                             re.IGNORECASE):
                continue
            label, matched = tail, tail
            key = meta_key(label, candidate["source_id"])
        if not bindable(paragraph_text, [matched, candidate["value"]]):
            continue
        node = ensure(key, label, "metric", "instance", candidate["source_id"],
                      candidate["paragraph_id"], [matched])
        for alias in ([matched] + list(canonical.get("aliases") or []) if canonical else [matched]):
            if alias != node["label"] and alias not in node["aliases"]:
                node["aliases"].append(alias)
        try:
            numeric = float(candidate["value"].replace(",", "."))
        except ValueError:
            continue
        edges.append({
            "key": "auto:%s:%s" % (candidate["source_id"], candidate["candidate_id"]),
            "subject": key,
            "predicate": "reports_value",
            "literal": {"value": numeric, "unit": candidate["unit"] or "dimensionless",
                        "raw": "%s %s" % (candidate["value"], candidate["unit"] or ""),
                        "quantity": "reported_value"},
            "source_id": candidate["source_id"],
            "paragraph_id": candidate["paragraph_id"],
            "anchors": [matched, candidate["value"]],
            "polarity": "asserted",
            "evidence_strength": "reported_statistic",
        })

    # ------------------------------------------------------------ relations
    stats = {}
    for paper in corpus["papers"]:
        for paragraph in paper["paragraphs"]:
            text = paragraph["text"]
            source_id = paper["source_id"]
            paragraph_id = paragraph["paragraph_id"]
            for _, _, sentence in kglib.split_sentences(text):
                mentions = list(mentions_in(sentence, index))
                if len(mentions) < 2:
                    continue
                made = 0
                for predicate, pattern in CUES:
                    if made >= args.max_relations_per_sentence:
                        break
                    added = False
                    for hit in pattern.finditer(sentence):
                        subject = nearest_before(mentions, hit.start())
                        if subject is None:
                            continue
                        if predicate in OBJECT_ROLE:
                            want = OBJECT_ROLE[predicate]
                            obj = nearest_after(mentions, hit.end(),
                                                want if isinstance(want, tuple) else (want,))
                            if predicate == "measured_by":
                                subject = nearest_before(mentions, hit.start(), ("metric", "task"))
                        else:
                            obj = nearest_after(mentions, hit.end())
                        if subject is None or obj is None or subject is obj:
                            continue
                        if not domain_ok(relations, predicate,
                                         subject["entry"]["type"], obj["entry"]["type"]):
                            continue
                        subj_key = entity_key(subject["entry"], source_id)
                        obj_key = entity_key(obj["entry"], source_id)
                        if subj_key == obj_key:
                            continue
                        if not bindable(text, [subject["surface"], obj["surface"]]):
                            continue
                        if any(e["subject"] == subj_key and e["predicate"] == predicate
                               and e.get("object") == obj_key and e["paragraph_id"] == paragraph_id
                               for e in edges):
                            continue
                        ensure(subj_key, subject["entry"]["surface"], subject["entry"]["type"],
                               subject["entry"]["scope"], source_id, paragraph_id,
                               [subject["surface"]])
                        ensure(obj_key, obj["entry"]["surface"], obj["entry"]["type"],
                               obj["entry"]["scope"], source_id, paragraph_id,
                               [obj["surface"]])
                        edges.append({
                            "key": "auto:rel:%s:%s:%s:%d"
                                   % (source_id, paragraph_id, predicate, made),
                            "subject": subj_key,
                            "predicate": predicate,
                            "object": obj_key,
                            "source_id": source_id,
                            "paragraph_id": paragraph_id,
                            "anchors": [subject["surface"], obj["surface"]],
                            "polarity": "asserted",
                            "evidence_strength": "direct_experiment",
                        })
                        made += 1
                        stats[predicate] = stats.get(predicate, 0) + 1
                        added = True
                        break
                    if added:
                        continue

    # ------------------------------------------------- instance_of parents
    class_entries = [e for e in entries if e["scope"] == "class"]
    for key, node in nodes.items():
        if node["scope"] != "instance" or node["type"] == "paper":
            continue
        parent = None
        for candidate in class_entries:
            if candidate["type"] != node["type"]:
                continue
            instance_key = kglib.label_key(node["label"])
            class_key = kglib.label_key(candidate["surface"])
            if instance_key == class_key or instance_key.endswith(" " + class_key):
                if parent is None or len(candidate["surface"]) > len(parent["surface"]):
                    parent = candidate
        if parent:
            node["instance_of"] = "class:%s" % parent["surface"]

    # A parent that no edge touches still has to exist, otherwise the derived
    # instance_of would dangle.
    for key, node in list(nodes.items()):
        parent_key = node.get("instance_of")
        if parent_key and parent_key not in nodes:
            surface = parent_key.split(":", 1)[1]
            entry = next((e for e in class_entries if e["surface"] == surface), None)
            if entry and node["evidence"]:
                ensure(parent_key, entry["surface"], entry["type"], "class",
                       node["evidence"][0]["source_id"], node["evidence"][0]["paragraph_id"],
                       node["evidence"][0]["anchors"])
            else:
                node["instance_of"] = None

    # Keep only nodes something points at: a node with no edge is not a graph,
    # and the audit would (rightly) call it an orphan.
    referenced = set()
    for edge in edges:
        referenced.add(edge["subject"])
        if edge.get("object"):
            referenced.add(edge["object"])
    parents = {n.get("instance_of") for n in nodes.values() if n.get("instance_of")}
    for key in [k for k in nodes
                if k not in referenced and k not in parents and not nodes[k].get("instance_of")]:
        nodes.pop(key)

    payload = {
        "reviewed_by": "auto_patches.py (no agent review)",
        "review_mode": "auto",
        "policy_note": "Explicit cues only: one relation per cue phrase, both endpoints in the same "
                       "sentence and inside the predicate's domain and range. No comparison, no "
                       "contradiction, no instance merge, no value without its sentence.",
        "nodes": sorted(nodes.values(), key=lambda n: n["key"]),
        "edges": edges,
        "merges": [],
        "merge_candidates": [],
        "conflicts": [],
    }
    kglib.write_json(args.out, payload)
    print("AUTO_PATCHES: %d nodes, %d edges" % (len(payload["nodes"]), len(payload["edges"])))
    if stats:
        print("  relations by predicate: %s"
              % ", ".join("%s=%d" % (k, v) for k, v in sorted(stats.items())))
    if not edges:
        print("  note: no edge survived the cue filter; the agent review step is what produces "
              "the full graph")
    return 0


if __name__ == "__main__":
    sys.exit(main())
