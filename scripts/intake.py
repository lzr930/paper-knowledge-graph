#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Step 1 - intake: turn the case input into one normalised corpus.

The platform hands the case over as `/input/case.json` plus several material
files whose exact key names are not fixed. This step therefore reads by shape,
not by hard-coded path: it looks for paragraph lists, renames the common key
variants, and records every assumption it had to make.

Nothing is invented here. Missing DOIs, missing authors, missing licences,
duplicate paragraph ids and paragraphs whose inline formulas were linearised
into unreadable runs are all recorded as warnings, and the report says which of
them can degrade a downstream claim.

Exit codes: 0 ok (possibly with warnings), 3 material unusable.
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kglib

PARAGRAPH_KEYS = ("paragraphs", "paras", "body_paragraphs", "passages")
TEXT_KEYS = ("text", "content", "plain_text", "paragraph_text", "body")
ID_KEYS = ("paragraph_id", "paragraphId", "pid", "p_id", "para_id", "id", "anchor")
SECTION_KEYS = ("section", "section_title", "section_name", "sec", "heading")
PAPER_KEYS = ("papers", "documents", "sources", "corpus", "items")

FORMULA_RISK = re.compile(r"(?:[A-Za-z]\d){3,}|[a-z]{1,3}[A-Z][a-z]{0,2}[A-Z]{2,}")


def pick(mapping, keys, default=None):
    if not isinstance(mapping, dict):
        return default
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def find_case_file(path):
    if os.path.isdir(path):
        candidate = os.path.join(path, "case.json")
        if os.path.exists(candidate):
            return candidate
        for name in sorted(os.listdir(path)):
            if name.endswith(".json") and "case" in name:
                return os.path.join(path, name)
        raise SystemExit("no case.json under %s" % path)
    return path


def resolve(base_dir, name, fallback):
    if not name:
        return fallback
    candidate = name if os.path.isabs(name) else os.path.join(base_dir, name)
    return candidate if os.path.exists(candidate) else fallback


def normalise_paragraph(raw, order, paper):
    text = pick(raw, TEXT_KEYS, "") if isinstance(raw, dict) else str(raw)
    text = kglib.squash(text or "")
    pid = pick(raw, ID_KEYS) if isinstance(raw, dict) else None
    synthetic = False
    if not pid:
        pid = "p-%04d" % order
        synthetic = True
    section = pick(raw, SECTION_KEYS, "Body") if isinstance(raw, dict) else "Body"
    if isinstance(section, list):
        section = " / ".join(str(s) for s in section)
    page = pick(raw, ("page", "page_number", "pdf_page")) if isinstance(raw, dict) else None
    record = {
        "paragraph_id": str(pid),
        "section": str(section),
        "order": order,
        "text": text,
        "ids_synthetic": synthetic,
        "page_reported": page,
        "inline_markup_risk": bool(FORMULA_RISK.search(text)),
        "chars": len(text),
    }
    if page is not None:
        paper["warnings"].append(
            "%s/%s carries a page field (%s); it is kept as page_reported and is "
            "never used as a locator" % (paper["source_id"], pid, page))
    if synthetic:
        paper["synthetic_ids"] += 1
    return record


def collect_documents(payload):
    """Return a list of document-shaped dicts from any of the accepted shapes."""
    if isinstance(payload, list):
        return [d for d in payload if isinstance(d, dict)]
    if not isinstance(payload, dict):
        return []
    for key in PAPER_KEYS:
        value = payload.get(key)
        if isinstance(value, list) and value:
            return [d for d in value if isinstance(d, dict)]
    if any(k in payload for k in PARAGRAPH_KEYS):
        return [payload]
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="input directory or case.json")
    ap.add_argument("--out", required=True, help="work directory")
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--max-paragraphs", type=int, default=400)
    args = ap.parse_args()

    case_path = find_case_file(args.input)
    base_dir = os.path.dirname(os.path.abspath(case_path))
    case = kglib.read_json(case_path, default={})
    case_id = args.case_id or case.get("case_id") or os.path.basename(base_dir)
    declared = case.get("inputs") if isinstance(case.get("inputs"), dict) else {}

    manifest_path = resolve(base_dir, declared.get("corpus_manifest") or case.get("corpus_manifest"),
                            os.path.join(base_dir, "corpus-manifest.json"))
    index_path = resolve(base_dir, declared.get("material_index") or case.get("material_index"),
                         os.path.join(base_dir, "material.json"))
    primary_path = resolve(base_dir, declared.get("primary_material") or case.get("primary_material"),
                           os.path.join(base_dir, "primary-material.json"))
    secondary_path = resolve(base_dir, declared.get("secondary_material") or case.get("secondary_material"),
                             os.path.join(base_dir, "secondary-material.json"))

    report = {
        "case_id": case_id,
        "input_dir": os.path.abspath(base_dir),
        "files": {},
        "papers": [],
        "warnings": [],
        "errors": [],
        "assumptions": [],
        "output_contract": case.get("output_contract") or [],
        "task": case.get("task") or "",
        "status": "ok",
    }

    def note_file(label, path):
        exists = os.path.exists(path)
        report["files"][label] = {
            "path": os.path.basename(path),
            "present": exists,
            "sha256": kglib.file_sha256(path) if exists else None,
        }
        return exists

    has_manifest = note_file("corpus_manifest", manifest_path)
    has_index = note_file("material_index", index_path)
    has_primary = note_file("primary_material", primary_path)
    has_secondary = note_file("secondary_material", secondary_path)

    manifest = kglib.read_json(manifest_path, default={}) if has_manifest else {}
    papers_meta = {}
    for entry in (manifest.get("papers") or manifest.get("documents") or []) if isinstance(manifest, dict) else []:
        sid = pick(entry, ("source_id", "id", "paper_id", "document_id"))
        if sid:
            papers_meta[str(sid)] = entry
    if not papers_meta and has_manifest:
        report["warnings"].append("corpus-manifest.json present but no paper entries were recognised")

    documents = {}
    order = []
    if has_index:
        payload = kglib.read_json(index_path, default={})
        for doc in collect_documents(payload):
            sid = pick(doc, ("source_id", "id", "paper_id", "document_id"))
            if not sid:
                report["warnings"].append("material.json: a document without source_id was skipped")
                continue
            sid = str(sid)
            if sid not in documents:
                documents[sid] = {"source_id": sid, "raw": doc, "paragraphs": []}
                order.append(sid)
            documents[sid]["raw"] = doc
    for label, path, present in (("primary_material", primary_path, has_primary),
                                 ("secondary_material", secondary_path, has_secondary)):
        if not present:
            continue
        payload = kglib.read_json(path, default={})
        docs = collect_documents(payload)
        if not docs:
            report["warnings"].append("%s: no document shape recognised" % label)
        for doc in docs:
            sid = pick(doc, ("source_id", "id", "paper_id", "document_id"))
            if not sid:
                sid = label.replace("_material", "")
                report["assumptions"].append("%s had no source_id; used %r" % (label, sid))
            sid = str(sid)
            if sid not in documents:
                documents[sid] = {"source_id": sid, "raw": doc, "paragraphs": []}
                order.append(sid)
            elif not documents[sid]["raw"].get("paragraphs") and doc.get("paragraphs"):
                documents[sid]["raw"] = doc

    if not documents:
        report["errors"].append("no papers with paragraphs found in the case input")
        report["status"] = "unusable"
        kglib.write_json(os.path.join(args.out, "intake-report.json"), report)
        print("INTAKE: unusable - no documents")
        return 3

    corpus_papers = []
    for sid in order:
        raw = documents[sid]["raw"]
        meta = papers_meta.get(sid, {})
        warnings = []
        paper = {"source_id": sid, "warnings": warnings, "synthetic_ids": 0}

        authors = pick(raw, ("authors", "author", "creators")) or pick(meta, ("authors", "author", "creators")) or []
        if isinstance(authors, str):
            authors = [a.strip() for a in re.split(r";|,|\band\b", authors) if a.strip()]
        authors = [str(a).strip() for a in authors if str(a).strip()]

        title = pick(raw, ("title", "article_title", "paper_title")) or pick(meta, ("title", "article_title"))
        doi = pick(raw, ("doi", "DOI")) or pick(meta, ("doi", "DOI"))
        year = pick(raw, ("year", "pub_year", "publication_year")) or pick(meta, ("year", "pub_year"))
        license_text = pick(raw, ("license", "licence")) or pick(meta, ("license", "licence"))
        role = pick(meta, ("role",)) or ("primary" if sid == order[0] else "secondary")

        if not doi:
            warnings.append("no DOI reported for this paper")
        if not authors:
            warnings.append("no authors reported for this paper")
        if not title:
            warnings.append("no title reported for this paper")
        if not license_text:
            warnings.append("no licence reported for this paper")

        paragraphs_raw = None
        for key in PARAGRAPH_KEYS:
            if isinstance(raw.get(key), list):
                paragraphs_raw = raw[key]
                break
        if paragraphs_raw is None:
            report["errors"].append("%s has no paragraph list" % sid)
            continue
        if len(paragraphs_raw) > args.max_paragraphs:
            report["warnings"].append(
                "%s: %d paragraphs, truncated to %d by --max-paragraphs"
                % (sid, len(paragraphs_raw), args.max_paragraphs))
            paragraphs_raw = paragraphs_raw[:args.max_paragraphs]

        has_flags = any(isinstance(p, dict) and "ids_synthetic" in p for p in paragraphs_raw)
        doc_synthetic = bool(raw.get("ids_synthetic")) and not has_flags
        paragraphs = []
        seen = set()
        for i, item in enumerate(paragraphs_raw, 1):
            record = normalise_paragraph(item, i, paper)
            if doc_synthetic or (isinstance(item, dict) and item.get("ids_synthetic")):
                if not record["ids_synthetic"]:
                    record["ids_synthetic"] = True
                    paper["synthetic_ids"] += 1
            if record["paragraph_id"] in seen:
                report["warnings"].append("%s: duplicate paragraph id %s" % (sid, record["paragraph_id"]))
            seen.add(record["paragraph_id"])
            if not record["text"]:
                report["warnings"].append("%s/%s is empty and was dropped" % (sid, record["paragraph_id"]))
                continue
            if record["inline_markup_risk"]:
                warnings.append("%s: inline formula linearisation makes numeric reading unsafe"
                                % record["paragraph_id"])
            paragraphs.append(record)

        if not paragraphs:
            report["errors"].append("%s has no non-empty paragraphs" % sid)
            continue

        if paper["synthetic_ids"]:
            report["assumptions"].append(
                "%s: %d of %d paragraphs carried no anchor, so document-order ids p-000N were "
                "assigned for those; their locators are synthetic paragraph ids, not source "
                "JATS anchors" % (sid, paper["synthetic_ids"], len(paragraphs)))

        corpus_papers.append({
            "source_id": sid,
            "role": role,
            "doi": doi,
            "title": title,
            "authors": authors,
            "year": year,
            "license": license_text,
            "manifest_sha256": pick(meta, ("sha256", "checksum", "source_hash")),
            "paragraph_count": len(paragraphs),
            "paragraphs": paragraphs,
            "locator_kind": "synthetic_paragraph_id" if paper["synthetic_ids"] == len(paragraphs)
                            else ("mixed" if paper["synthetic_ids"] else "source_paragraph_id"),
        })
        for warning in warnings:
            if warning not in report["warnings"]:
                report["warnings"].append(warning)
        report["papers"].append({
            "source_id": sid,
            "title": title,
            "doi": doi,
            "year": year,
            "authors": len(authors),
            "paragraphs": len(paragraphs),
            "warnings": warnings,
        })

    if not corpus_papers:
        report["status"] = "unusable"
        kglib.write_json(os.path.join(args.out, "intake-report.json"), report)
        print("INTAKE: unusable - every paper lacked usable paragraphs")
        return 3

    by_id = {p["source_id"]: p for p in corpus_papers}
    if len(corpus_papers) >= 2:
        first = corpus_papers[0]
        for other in corpus_papers[1:]:
            if first["doi"] and other["doi"] and first["doi"] == other["doi"]:
                report["warnings"].append(
                    "%s and %s share a DOI; the case note forbids treating one paper's "
                    "metadata as the other's" % (first["source_id"], other["source_id"]))

    corpus = {
        "case_id": case_id,
        "case_path": os.path.abspath(case_path),
        "papers": corpus_papers,
        "paper_index": by_id,
        "output_contract": report["output_contract"],
        "task": report["task"],
        "totals": {
            "papers": len(corpus_papers),
            "paragraphs": sum(p["paragraph_count"] for p in corpus_papers),
            "chars": sum(pr["chars"] for p in corpus_papers for pr in p["paragraphs"]),
        },
    }
    report["status"] = "ok"
    report["totals"] = corpus["totals"]
    os.makedirs(args.out, exist_ok=True)
    kglib.write_json(os.path.join(args.out, "corpus.json"), corpus)
    kglib.write_json(os.path.join(args.out, "intake-report.json"), report)

    print("INTAKE: %d papers, %d paragraphs, %d chars"
          % (corpus["totals"]["papers"], corpus["totals"]["paragraphs"], corpus["totals"]["chars"]))
    for paper in corpus_papers:
        print("  %-18s %-40s %3d paragraphs  locator=%s"
              % (paper["source_id"], (paper["doi"] or "no DOI")[:40],
                 paper["paragraph_count"], paper["locator_kind"]))
    for warning in report["warnings"][:8]:
        print("  warn:", warning)
    return 0


if __name__ == "__main__":
    sys.exit(main())
