#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 2 - extract: propose entity and measurement candidates, nothing more.

This step is deliberately recall-oriented and deliberately dumb about
relations. It proposes:

  * lexicon hits (assets/lexicon.json) with the sentence that mentions them;
  * numeric measurements of the shape "<metric-ish phrase> ... <number> <unit>";
  * method mentions behind an explicit cue ("determined by", "using", "fitted");

It never emits a relation between two entities, because co-mention in a
sentence is not a relation, and it never emits a value without the sentence it
came from. Everything it proposes is `accepted: false`; a reviewer (the agent
following SKILL.md) turns a subset into work/patches.json, and build_graph.py
validates that subset against the vocabulary and the source text.

The point of the split is measurable: candidates are cheap and noisy, patches
are expensive and checkable, and the audit only ever sees patches.
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

NUMBER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*([A-Za-z%µμ°][A-Za-z0-9µμ°%/\-·.\^]{0,10})?")
MEASURE_WORDS = (
    "ph", "cec", "ec", "efficiency", "capacity", "retention", "removal", "reduction",
    "increase", "decrease", "surface area", "content", "concentration", "temperature",
    "yield", "ratio", "moisture", "conductivity", "volume", "density", "r2", "qmax",
)
METHOD_CUE = re.compile(
    r"(?:determined|measured|analysed|analyzed|quantified|characteri[sz]ed|"
    r"identified|obtained|performed|fitted|estimated|conducted)\s+"
    r"(?:by|with|using|via|through|according to)\s+([^.;]{3,70})", re.IGNORECASE)
METHOD_WORDS = (
    "spectroscop", "isotherm", "anova", "pyrolysis", "adsorption", "digestion",
    "titration", "chromatograph", "microscop", "diffraction", "analysis", "model",
    "oven", "analyzer", "analyser", "method", "protocol", "equation", "extraction",
    "incubation", "shaker", "centrifuge", "spectrometer", "colorimetr",
)


def units_ok(unit):
    if not unit:
        return False
    unit = unit.strip().strip(".")
    if len(unit) > 12:
        return False
    return bool(re.search(r"[A-Za-z%µμ°]", unit))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True, help="work/corpus.json")
    ap.add_argument("--lexicon", default=os.path.join("assets", "lexicon.json"))
    ap.add_argument("--out", required=True, help="work/candidates.json")
    ap.add_argument("--max-sentences", type=int, default=2)
    ap.add_argument("--max-quote-chars", type=int, default=420)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    corpus = kglib.read_json(args.corpus)
    lexicon = kglib.read_json(args.lexicon)
    entries = lexicon.get("entries", [])
    surface_index = []
    for entry in entries:
        for surface in [entry["surface"]] + list(entry.get("aliases") or []):
            surface_index.append((surface, entry))
    surface_index.sort(key=lambda pair: -len(pair[0]))

    entity_candidates = []
    measurement_candidates = []
    method_candidates = []
    skipped_formula = []

    for paper in corpus["papers"]:
        for paragraph in paper["paragraphs"]:
            text = paragraph["text"]
            if paragraph.get("inline_markup_risk"):
                skipped_formula.append({
                    "source_id": paper["source_id"],
                    "paragraph_id": paragraph["paragraph_id"],
                    "reason": "inline formula linearisation makes numeric reading unsafe",
                })
            seen_surfaces = set()
            for surface, entry in surface_index:
                if surface.lower() in seen_surfaces:
                    continue
                hits = kglib.find_anchor(text, surface)
                if not hits:
                    continue
                seen_surfaces.add(surface.lower())
                start, end = hits[0]
                sentence = kglib.evidence_span(text, [surface], args.max_sentences,
                                               args.max_quote_chars)
                if sentence["status"] != "ok":
                    continue
                entity_candidates.append({
                    "candidate_id": "cand_" + kglib.digest(paper["source_id"],
                                                           paragraph["paragraph_id"],
                                                           entry["surface"], start)[:10],
                    "label": surface,
                    "canonical_hint": entry["surface"],
                    "type": entry["type"],
                    "scope": entry["scope"],
                    "kind": entry.get("kind"),
                    "source_id": paper["source_id"],
                    "paragraph_id": paragraph["paragraph_id"],
                    "section": paragraph["section"],
                    "offset": [start, end],
                    "quote": sentence["quote"],
                    "mentions": len(hits),
                    "accepted": False,
                })
            for match in NUMBER.finditer(text):
                value = match.group(1)
                unit = (match.group(2) or "").strip(" .")
                if not units_ok(unit) and unit not in ("%",):
                    continue
                window = text[max(0, match.start() - 90):match.start()]
                lowered = window.lower()
                keyword = next((w for w in MEASURE_WORDS if w in lowered), None)
                if not keyword:
                    continue
                # The metric noun must sit close to the number, otherwise a unit
                # mentioned 80 characters earlier gets attached to the wrong thing.
                if not re.search(
                        r"(efficiency|capacity|retention|content|concentration|"
                        r"temperature|ratio|volume|density|removal|reduction|increase|"
                        r"decrease|pH|CEC|EC|surface area|moisture)\b",
                        window[-48:], re.IGNORECASE):
                    continue
                if re.search(r"(=|\()\s*$", window):
                    continue
                cut = max(lowered.rfind(". "), lowered.rfind("; "), lowered.rfind(", "))
                metric = window[cut + 2:] if cut >= 0 else window
                metric = re.sub(r"\s+", " ", metric).strip(" ,;:")
                metric = re.sub(r"^(?:the|a|an|and|of|in|with|at|to|by)\s+", "", metric, flags=re.I)
                if len(metric.split()) > 8 or len(metric) < 4:
                    continue
                span = kglib.evidence_span(text, [value], args.max_sentences,
                                           args.max_quote_chars)
                if span["status"] != "ok":
                    continue
                measurement_candidates.append({
                    "candidate_id": "cand_" + kglib.digest(paper["source_id"],
                                                           paragraph["paragraph_id"],
                                                           metric, value)[:10],
                    "metric_surface": metric,
                    "value": value,
                    "unit": unit,
                    "source_id": paper["source_id"],
                    "paragraph_id": paragraph["paragraph_id"],
                    "section": paragraph["section"],
                    "quote": span["quote"],
                    "accepted": False,
                })
            for match in METHOD_CUE.finditer(text):
                method = match.group(1).strip(" ,;")
                if len(method) < 5 or len(method) > 70:
                    continue
                if not (method[0].isupper() or any(w in method.lower() for w in METHOD_WORDS)):
                    continue
                span = kglib.evidence_span(text, [method], args.max_sentences,
                                           args.max_quote_chars)
                if span["status"] != "ok":
                    continue
                method_candidates.append({
                    "candidate_id": "cand_" + kglib.digest(paper["source_id"],
                                                           paragraph["paragraph_id"],
                                                           method)[:10],
                    "method_surface": method,
                    "source_id": paper["source_id"],
                    "paragraph_id": paragraph["paragraph_id"],
                    "section": paragraph["section"],
                    "quote": span["quote"],
                    "accepted": False,
                })

    def dedupe(rows, key):
        seen = set()
        out = []
        for row in rows:
            marker = (row["source_id"], row["paragraph_id"], row[key].lower())
            if marker in seen:
                continue
            seen.add(marker)
            out.append(row)
        return out

    merged_entities = {}
    for row in entity_candidates:
        marker = (row["source_id"], row["label"].lower())
        if marker in merged_entities:
            merged_entities[marker]["paragraphs"].append(row["paragraph_id"])
            merged_entities[marker]["mentions"] += row["mentions"]
            continue
        row["paragraphs"] = [row["paragraph_id"]]
        merged_entities[marker] = row
    entity_candidates = list(merged_entities.values())
    measurement_candidates = dedupe(measurement_candidates, "metric_surface")
    method_candidates = dedupe(method_candidates, "method_surface")

    if args.limit:
        entity_candidates = entity_candidates[:args.limit]

    payload = {
        "case_id": corpus["case_id"],
        "counts": {
            "entities": len(entity_candidates),
            "measurements": len(measurement_candidates),
            "methods": len(method_candidates),
            "skipped_formula_paragraphs": len({(s["source_id"], s["paragraph_id"]) for s in skipped_formula}),
        },
        "by_source": {},
        "entity_candidates": entity_candidates,
        "measurement_candidates": measurement_candidates,
        "method_candidates": method_candidates,
        "skipped": skipped_formula,
        "note": "Nothing here is in the graph yet. Candidates become edges only through "
                "work/patches.json, where each one needs an explicit predicate and a "
                "verbatim quote that build_graph.py re-checks.",
    }
    for row in entity_candidates + measurement_candidates + method_candidates:
        bucket = payload["by_source"].setdefault(row["source_id"], {"entities": 0, "measurements": 0, "methods": 0})
        kind = "entities" if "label" in row else ("measurements" if "value" in row else "methods")
        bucket[kind] += 1

    kglib.write_json(args.out, payload)
    print("EXTRACT: %d entity candidates, %d measurement candidates, %d method candidates"
          % (payload["counts"]["entities"], payload["counts"]["measurements"],
             payload["counts"]["methods"]))
    print("         %d paragraphs skipped for formula linearisation"
          % payload["counts"]["skipped_formula_paragraphs"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
