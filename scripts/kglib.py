#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared primitives for the paper-knowledge-graph pipeline.

Everything here is deliberately dependency-free and deterministic: the same
corpus bytes must produce the same node ids, edge ids and evidence offsets on
every run, on any machine. No timestamps are generated in this module, so a
caller that pins `built_at` gets byte-identical output.

The four primitives that the rest of the pipeline trusts:

  split_sentences  -> sentence spans with character offsets
  find_anchor      -> every occurrence of a surface form, case-insensitive
  evidence_span    -> the shortest run of whole sentences covering all anchors
  verify_quote     -> exact / whitespace-normalised / not-found
"""

import hashlib
import json
import os
import re
import unicodedata

# Abbreviations that must not end a sentence. Matched on the token before the
# full stop, lower-cased and stripped of punctuation.
ABBREVIATIONS = {
    "al", "e.g", "i.e", "eg", "ie", "fig", "figs", "table", "eq", "eqs", "vs",
    "cf", "approx", "no", "nos", "resp", "dr", "prof", "var",
    "ca", "max", "min", "ref", "refs", "suppl", "vol", "pp", "sec", "supp",
}
# "sp." / "spp." can end a sentence ("... Chlorella sp.") or sit inside a list
# ("Pseudomonas sp., and ..."), so they are decided by the following character.
TAXON_ABBREVIATIONS = {"sp", "spp", "subsp"}

DASHES = {"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
          "\u2014": "-", "\u2212": "-", "\u00ad": "-"}
QUOTES = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'}


def read_json(path, default=None):
    if not os.path.exists(path):
        if default is not None:
            return default
        raise SystemExit("missing input: %s" % path)
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(path, payload):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")


def write_text(path, text):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def read_text(path):
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, encoding=encoding) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
    raise SystemExit("cannot decode %s" % path)


def squash(text):
    """Whitespace-collapsing normaliser that never changes character order."""
    text = text.replace("\u00a0", " ")
    for src, dst in DASHES.items():
        text = text.replace(src, dst)
    for src, dst in QUOTES.items():
        text = text.replace(src, dst)
    return re.sub(r"\s+", " ", text).strip()


def fold(text):
    """Comparison key: NFKC, case-folded, punctuation-light, plural-insensitive."""
    text = unicodedata.normalize("NFKC", squash(text)).lower()
    text = re.sub(r"[\(\)\[\]\{\},;:\.\!\?'\"`]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 3 and text.endswith("s") and not text.endswith("ss"):
        text = text[:-1]
    return text


def label_key(text):
    """Identity key for label comparison: drop parenthetical units, then fold.

    'Cd removal efficiency (%)' and 'Cd removal efficiency' must land on the same
    key, while 'CEC content' and 'CEC of the biofilter system' must not.
    """
    stripped = re.sub(r"\([^)]*\)", " ", squash(text))
    key = fold(stripped)
    return key or fold(text)


def digest(*parts):
    payload = "\u241f".join(str(p) for p in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def node_id(entity_type, canonical_label, scope, source_id=None):
    """Content-addressed node id.

    Class nodes are global: the same generic kind in two papers is one node.
    Instance nodes are paper-scoped, so two papers' "CEC" measurements never
    collide just because the label happens to match.
    """
    parts = ["node", entity_type, label_key(canonical_label), scope]
    if scope == "instance" and source_id:
        parts.append(source_id)
    return "ent_" + digest(*parts)[:12]


def edge_id(subject, predicate, obj, source_id, paragraph_id, quote):
    return "edge_" + digest("edge", subject, predicate, obj, source_id, paragraph_id,
                            fold(quote))[:12]


def file_sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


# --------------------------------------------------------------------------
# sentence segmentation
# --------------------------------------------------------------------------

def split_sentences(text):
    """Return [(start, end, sentence)] covering `text` in order.

    Splits on . ! ? followed by whitespace or end of text, except after a known
    abbreviation, a single initial, or inside a decimal number. Chinese 。！？
    always split. The returned spans tile the text, so character offsets in a
    quote can be checked against the original paragraph.
    """
    spans = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        boundary = False
        if ch in "\u3002\uff01\uff1f":
            boundary = True
        elif ch in ".!?":
            nxt = text[i + 1] if i + 1 < n else ""
            prev = text[i - 1] if i else ""
            if prev.isdigit() and nxt.isdigit():
                boundary = False
            elif nxt and not nxt.isspace():
                boundary = False
            else:
                token = re.search(r"([A-Za-z\.]+)$", text[start:i])
                word = token.group(1).lower().rstrip(".") if token else ""
                following = text[i + 1:i + 3].lstrip() if i + 1 < n else ""
                if word in ABBREVIATIONS:
                    boundary = False
                elif word in TAXON_ABBREVIATIONS:
                    boundary = bool(following) and following[0].isupper()
                elif word in ("e", "g", "i") and text[max(0, i - 1):i] == ".":
                    boundary = False
                elif len(word) == 1 and word.isalpha():
                    boundary = False
                else:
                    boundary = True
        if boundary:
            end = i + 1
            while end < n and text[end] in "\"')]\u201d\u2019":
                end += 1
            spans.append((start, end, text[start:end]))
            start = end
            while start < n and text[start].isspace():
                start += 1
            i = start
            continue
        i += 1
    if start < n:
        spans.append((start, n, text[start:n]))
    return [s for s in spans if s[2].strip()]


def sentence_index_for(text, offset):
    for idx, (start, end, _) in enumerate(split_sentences(text)):
        if start <= offset < end:
            return idx
    return None


def find_anchor(text, anchor):
    """All case-insensitive occurrences of `anchor`, tolerating whitespace runs.

    Word edges are enforced when the anchor starts or ends with a letter or
    digit: without that, the alias "EC" matches inside "electrolyte" and "pH"
    inside "graph", which is how a lexicon starts inventing entities that the
    paper never mentions. CJK anchors keep substring matching, because Chinese
    does not put spaces around terms.
    """
    if not anchor:
        return []
    pattern = r"\s+".join(re.escape(part) for part in anchor.split())
    if re.match(r"[A-Za-z0-9]", anchor[0]):
        pattern = r"(?<![A-Za-z0-9])" + pattern
    if re.match(r"[A-Za-z0-9]", anchor[-1]):
        pattern = pattern + r"(?![A-Za-z0-9])"
    hits = []
    for match in re.finditer(pattern, text, flags=re.IGNORECASE):
        hits.append((match.start(), match.end()))
    return hits


def evidence_span(text, anchors, max_sentences=2, max_chars=420):
    """Shortest whole-sentence span covering every anchor.

    Returns a dict with `quote`, `start`, `end`, `sentences`, `status`:
      ok        - one contiguous span covers all anchors
      missing   - at least one anchor does not occur in the paragraph
      too_long  - the minimal span exceeds max_chars
      too_many  - the minimal span exceeds max_sentences
    Callers must treat anything other than `ok` as a failure to bind.
    """
    positions = []
    missing = []
    for anchor in anchors:
        hits = find_anchor(text, anchor)
        if not hits:
            missing.append(anchor)
        else:
            positions.append((hits[0][0], hits[0][1]))
    if missing:
        return {"status": "missing", "missing": missing, "quote": None,
                "start": None, "end": None, "sentences": 0}
    sentences = split_sentences(text)
    first_idx = sentence_index_for(text, min(p[0] for p in positions))
    last_idx = sentence_index_for(text, max(p[1] - 1 for p in positions))
    if first_idx is None or last_idx is None:
        return {"status": "missing", "missing": anchors, "quote": None,
                "start": None, "end": None, "sentences": 0}
    start = sentences[first_idx][0]
    end = sentences[last_idx][1]
    count = last_idx - first_idx + 1
    quote = text[start:end].strip()
    status = "ok"
    if count > max_sentences:
        status = "too_many"
    elif len(quote) > max_chars:
        status = "too_long"
    return {"status": status, "quote": quote, "start": start, "end": end,
            "sentences": count, "missing": []}


def verify_quote(text, quote):
    """exact -> substring; normalised -> whitespace/dash-insensitive match."""
    if quote and quote in text:
        start = text.index(quote)
        return {"status": "exact", "start": start, "end": start + len(quote)}
    target = fold(quote)
    folded = fold(text)
    if target and target in folded:
        return {"status": "normalised", "start": None, "end": None}
    return {"status": "not_found", "start": None, "end": None}


def locator(paragraph_id, section, start, end):
    """Human-readable, machine-checkable evidence locator.

    Paragraph ids come from the corpus; offsets are character positions inside
    that paragraph. No page numbers are ever synthesised: the corpus has none.
    """
    return "%s \u00a7%s @%d-%d" % (paragraph_id, section or "Body", start, end)


def table(headers, rows):
    widths = [len(h) for h in headers]
    cells = []
    for row in rows:
        rendered = ["" if c is None else str(c) for c in row]
        cells.append(rendered)
        for i, cell in enumerate(rendered):
            widths[i] = max(widths[i], len(cell))
    lines = ["| " + " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)) + " |",
             "|" + "|".join("-" * (w + 2) for w in widths) + "|"]
    for row in cells:
        lines.append("| " + " | ".join(c.ljust(widths[i]) for i, c in enumerate(row)) + " |")
    return "\n".join(lines)


def relpath(path, root):
    return os.path.relpath(path, root).replace(os.sep, "/")
