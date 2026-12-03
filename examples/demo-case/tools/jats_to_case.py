#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert two JATS XML full texts into the fixed-case input layout.

This is *demo-data preparation*, not part of the Skill runtime. The evaluation
platform ships its own cases; this script exists so the shipped example is built
from two real, openly licensed papers instead of invented text, and so a reviewer
can regenerate the input from the XML files recorded in the manifest.

Usage:
    python examples/demo-case/tools/jats_to_case.py \
        --primary .scratch/kgsrc/PMC8649738.xml --primary-id src-primary \
        --secondary .scratch/kgsrc/PMC13265493.xml --secondary-id src-secondary \
        --out examples/demo-case/input --case-id demo-kg-01

The platform-side names are reproduced here (corpus-manifest.json, material.json,
primary-material.json, secondary-material.json). Paragraph ids are assigned in
document order and marked `ids_synthetic: true` when the source XML carries no
paragraph anchor, so nothing downstream can mistake them for JATS ids.
"""

import argparse
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET

TAG = re.compile(r"\{[^}]+\}")


def localname(tag):
    return TAG.sub("", tag)


def text_of(element):
    """Flatten mixed content.

    Superscripts and subscripts keep their characters but lose their raised or
    lowered position, so `H<sub>2</sub>O<sub>2</sub>` becomes `H2O2`. That is the
    documented linearisation the task refers to; the original XML stays on disk
    for anyone who needs the typographic distinction back.
    """
    if element is None:
        return ""
    parts = []
    for node in element.iter():
        if node.text:
            parts.append(node.text)
        if node.tail:
            parts.append(node.tail)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def attr(element, name, default=None):
    for key, value in element.attrib.items():
        if localname(key) == name:
            return value
    return default


def parse(path):
    root = ET.parse(path).getroot()
    front = root.find(".//front")
    if front is None:
        front = root
    meta = {}

    def first(tag, scope=None):
        node = (scope if scope is not None else root).find(".//" + tag)
        return text_of(node) if node is not None else None

    meta["title"] = first("article-title", front)
    meta["journal"] = first("journal-title", front)
    meta["year"] = None
    for node in root.iter():
        if localname(node.tag) == "pub-date":
            year = next((c for c in node if localname(c.tag) == "year"), None)
            if year is not None and year.text:
                meta["year"] = int(year.text)
                break
    for node in root.iter():
        if localname(node.tag) == "article-id" and attr(node, "pub-id-type") == "doi":
            meta["doi"] = (node.text or "").strip()
            break
    else:
        meta["doi"] = None

    authors = []
    for contrib in root.iter():
        if localname(contrib.tag) != "contrib":
            continue
        if attr(contrib, "contrib-type") not in (None, "author"):
            continue
        surname = given = None
        for node in contrib.iter():
            name = localname(node.tag)
            if name == "surname":
                surname = text_of(node)
            elif name == "given-names":
                given = text_of(node)
        if surname:
            authors.append(("%s %s" % (surname, given or "")).strip())
    meta["authors"] = authors

    license_text = None
    license_url = None
    for node in root.iter():
        if localname(node.tag) == "license":
            license_text = text_of(node)
            for child in node.iter():
                href = attr(child, "href")
                if href:
                    license_url = href
                    break
            break
    meta["license"] = license_text
    meta["license_url"] = license_url

    body = root.find(".//body")
    sections = []
    paragraphs = []
    counter = [0]
    has_ids = [False]

    def walk(container, path):
        for node in container:
            name = localname(node.tag)
            if name == "sec":
                title_node = next((c for c in node if localname(c.tag) == "title"), None)
                title = text_of(title_node) if title_node is not None else "Untitled section"
                sections.append({"title": title, "path": path + [title]})
                walk(node, path + [title])
            elif name == "p":
                counter[0] += 1
                anchor = attr(node, "id")
                if anchor:
                    has_ids[0] = True
                paragraphs.append({
                    "paragraph_id": anchor or ("p-%04d" % counter[0]),
                    "source_paragraph_id": anchor,
                    "section": path[-1] if path else "Body",
                    "section_path": path,
                    "order": counter[0],
                    "text": text_of(node),
                })

    walk(body, [])
    meta["paragraphs"] = paragraphs
    meta["sections"] = sections
    # Mixed sources exist: a paper may anchor some paragraphs and not others.
    meta["ids_synthetic"] = any(not p["source_paragraph_id"] for p in paragraphs)
    return meta


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def material(meta, source_id, filename):
    return {
        "source_id": source_id,
        "doi": meta["doi"],
        "title": meta["title"],
        "authors": meta["authors"],
        "year": meta["year"],
        "journal": meta["journal"],
        "license": meta["license"],
        "license_url": meta["license_url"],
        "source_file": filename,
        "ids_synthetic": meta["ids_synthetic"],
        "sections": meta["sections"],
        "paragraphs": meta["paragraphs"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--primary", required=True)
    ap.add_argument("--primary-id", default="src-primary")
    ap.add_argument("--secondary", required=True)
    ap.add_argument("--secondary-id", default="src-secondary")
    ap.add_argument("--out", required=True)
    ap.add_argument("--case-id", default="demo-kg-01")
    args = ap.parse_args()

    primary_meta = parse(args.primary)
    secondary_meta = parse(args.secondary)
    os.makedirs(args.out, exist_ok=True)

    primary = material(primary_meta, args.primary_id, os.path.basename(args.primary))
    secondary = material(secondary_meta, args.secondary_id, os.path.basename(args.secondary))

    manifest = {
        "case_id": args.case_id,
        "papers": [
            {
                "source_id": primary["source_id"],
                "doi": primary["doi"],
                "title": primary["title"],
                "authors": primary["authors"],
                "year": primary["year"],
                "journal": primary["journal"],
                "license": "CC BY 4.0",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "source_file": primary["source_file"],
                "sha256": sha256(args.primary),
                "role": "primary",
            },
            {
                "source_id": secondary["source_id"],
                "doi": secondary["doi"],
                "title": secondary["title"],
                "authors": secondary["authors"],
                "year": secondary["year"],
                "journal": secondary["journal"],
                "license": "CC BY 4.0",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "source_file": secondary["source_file"],
                "sha256": sha256(args.secondary),
                "role": "secondary",
            },
        ],
    }

    documents = []
    for item in (primary, secondary):
        documents.append({
            "source_id": item["source_id"],
            "doi": item["doi"],
            "title": item["title"],
            "paragraph_count": len(item["paragraphs"]),
            "ids_synthetic": item["ids_synthetic"],
            "paragraphs": [
                {
                    "paragraph_id": p["paragraph_id"],
                    "section": p["section"],
                    "text": p["text"],
                    "ids_synthetic": p["source_paragraph_id"] is None,
                }
                for p in item["paragraphs"]
            ],
        })
    index = {
        "case_id": args.case_id,
        "documents": documents,
        "note": "Body paragraphs only; front matter (title/authors/abstract) is in corpus-manifest.json.",
    }

    case = {
        "case_id": args.case_id,
        "task": "Build one evidence-bound literature knowledge graph over the two papers, "
                "run at least three real queries, and record alias merge decisions and "
                "non-mergeable conflicts.",
        "output_contract": ["graph", "queries", "evidence", "merge_log", "conflicts", "uncertainty"],
        "inputs": {
            "corpus_manifest": "corpus-manifest.json",
            "material_index": "material.json",
            "primary_material": "primary-material.json",
            "secondary_material": "secondary-material.json",
        },
    }
    task_md = (
        "# Task\n\n"
        "两篇论文已在同一 `case.json` 中给出。构建**一个**可查询的知识图谱：\n\n"
        "1. 抽取实体（研究者、材料、方法、任务、指标、结论）与关系（使用、测量、"
        "比较、支持、矛盾），每条边都要能回到具体论文、段落和原文短引。\n"
        "2. 在同一图谱中保留两篇材料的节点、关系与来源。\n"
        "3. 给出至少 3 个真实执行的查询及其结果子图与证据。\n"
        "4. 记录跨篇候选同一概念的合并依据，以及不得合并的冲突或不同对象。\n"
        "5. 未报告、无法判断与源内冲突要显式保留，不得补造数值。\n"
    )

    def dump(name, payload):
        with open(os.path.join(args.out, name), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    dump("corpus-manifest.json", manifest)
    dump("material.json", index)
    dump("primary-material.json", primary)
    dump("secondary-material.json", secondary)
    dump("case.json", case)
    with open(os.path.join(args.out, "task.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(task_md)

    print("primary  %-14s %-42s %4d paragraphs" % (primary["source_id"], primary["doi"], len(primary["paragraphs"])))
    print("secondary%-14s %-42s %4d paragraphs" % (" " + secondary["source_id"], secondary["doi"], len(secondary["paragraphs"])))
    print("written to", args.out)


if __name__ == "__main__":
    main()
