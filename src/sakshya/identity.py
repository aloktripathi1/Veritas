"""Deterministic company-identity gate: is this document about the requested listed company?

Resolution order: ISIN, ticker, exact legal name, then the entity master (other entities' names are masked out, longest name
first, so a subsidiary or look-alike never counts as its parent), then a name-stem match that rejects a generic
different-entity word right after the stem (fallback for entities not in the master).
"""
from __future__ import annotations

import re
from functools import lru_cache
from importlib import resources

import yaml

from .entities import ISIN_RE, EntityMaster, name_norm
from .models import Document


@lru_cache(maxsize=1)
def different_entity_words() -> frozenset[str]:
    raw = yaml.safe_load(resources.files("sakshya").joinpath("data", "identity.yaml").read_text(encoding="utf-8"))
    return frozenset(raw["different_entity_words"])


def _alnum_words(s: str) -> str:
    return name_norm(s)


def _mask_other_entities(norm: str, master: EntityMaster, target) -> tuple[str, list[str]]:
    """Replace every mention of another master entity by a blank, longest name first; return the text and the entities found."""
    found: list[str] = []
    for name, ent in master.name_index(master.others(target)):
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])")
        if pat.search(norm):
            found.append(f"{ent.legal_name}{' (' + ent.isin + ')' if ent.isin else ''}")
            norm = pat.sub(" ", norm)
    return norm, list(dict.fromkeys(found))


def assess_identity(doc: Document, ticker: str, legal_name: str, master: EntityMaster | None = None) -> None:
    """Sets doc.relevant / doc.relevance_reason in place.

    1. ISIN of the target in the text                      -> relevant
    2. ticker mentioned (case-sensitive)                                 -> relevant
    3. exact legal name or an alias from the master        -> relevant
    4. other master entities are masked out (longest first); a different entity remains the only match -> excluded
    5. name stem in URL/source/body, NOT followed by a different-entity word, not the singular -> relevant (weaker)
    6. otherwise                                           -> excluded, noting the near-miss names
    """
    body = "\n".join(doc.lines[doc.body_start - 1:])
    text = f"{body}\n{doc.url} {doc.source}"
    target = master.by_symbol(ticker) if master else None
    if target and target.isin and re.search(rf"\b{re.escape(target.isin)}\b", text):
        doc.relevant, doc.relevance_reason = True, f"mentions ISIN {target.isin}"
        return
    if re.search(rf"(?<![A-Za-z0-9]){re.escape(ticker)}(?![A-Za-z0-9])", text):   # case-sensitive: 'RELIANCE' is a ticker, 'Reliance Industries Services' is not
        doc.relevant, doc.relevance_reason = True, f"mentions ticker {ticker}"
        return
    if re.search(re.escape(legal_name), text, re.I):
        doc.relevant, doc.relevance_reason = True, f"mentions legal name '{legal_name}'"
        return
    norm = _alnum_words(text)
    if target:
        alias = next((a for a in map(name_norm, target.aliases) if a and re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", norm)), None)
        if alias:
            doc.relevant, doc.relevance_reason = True, f"mentions alias '{alias}' of {target.legal_name}"
            return
    other_isins = [i for i in ISIN_RE.findall(text) if master and master.by_isin(i) and master.by_isin(i) is not target]
    masked, others = (_mask_other_entities(norm, master, target) if master else (norm, []))
    if other_isins:
        others += [f"ISIN {i}" for i in dict.fromkeys(other_isins)]

    stem_words = _alnum_words(re.sub(r"\b(ltd|limited)\b", "", legal_name, flags=re.I))   # 'sarvottam cables'
    compact_stem = stem_words.replace(" ", "")
    hits = [m for m in re.finditer(rf"{re.escape(stem_words)}\b\s*(\w+)?", masked)]
    words = different_entity_words()
    conflicting = [m.group(0) for m in hits if m.group(1) and m.group(1) in words]
    # URL hosts are concatenated ('sarvottamcables'); check the compact form separately
    url_norm = _alnum_words(doc.url)
    url_conflict = any(re.search(rf"{re.escape(stem_words)}\s+{re.escape(w)}\b", url_norm) for w in words)
    singular = re.search(rf"{re.escape(stem_words[:-1])}\b(?!s)", masked) is not None and not hits
    in_compact = compact_stem in re.sub(r"[^a-z]", "", masked)
    if conflicting or url_conflict:
        doc.relevant = False
        doc.relevance_reason = f"name matches a different entity: {sorted(set(conflicting))[:3] or ['(URL)']}"
    elif others and not ((hits or in_compact) and not singular):
        doc.relevant = False
        doc.relevance_reason = f"name resolves to a different entity: {others[:3]}"
    elif (hits or in_compact) and not singular:
        doc.relevant = True
        doc.relevance_reason = f"company name '{stem_words}' appears (no ticker/legal suffix); weaker identity match"
    else:
        near = sorted(set(re.findall(rf"{re.escape(legal_name.split()[0])}\s+\w+(?:\s+\w+)?", text)))
        doc.relevant = False
        doc.relevance_reason = f"no ticker or legal name; similar names only: {near[:3]}"


def exclusion_markers(excluded: list[Document], relevant: list[Document]) -> list[str]:
    """Distinctive strings from excluded documents (capitalised names, money amounts) that never occur in
    relevant documents. Their appearance in the brief signals leakage. Derived, not hard-coded."""
    rel_text = "\n".join("\n".join(d.lines) for d in relevant).lower()
    markers: list[str] = []
    for d in excluded:
        body = "\n".join(d.lines[d.body_start - 1:])
        cands = re.findall(r"(?:[A-Z][a-z]+\s+){1,3}[A-Z][a-z]+", body) + re.findall(r"₹\s?[\d,.]+\s?(?:lakh|crore)", body)
        for c in cands:
            c = c.strip()
            if c.lower() not in rel_text and c not in markers and len(c) > 5:
                markers.append(c)
    return markers
