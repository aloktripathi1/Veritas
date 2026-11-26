"""Loader for the YAML metric ontology (data/metrics.yaml). One cached instance per path."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

LEGAL_WORDS = {"ltd", "limited", "pvt", "private", "inc", "corp", "corporation", "plc"}


def entity_norm(name: str) -> str:
    """Lowercase alphanumeric words without legal-form suffixes: 'Sarvottam Cables Ltd.' -> 'sarvottam cables'."""
    words = re.sub(r"[^a-z0-9]+", " ", name.lower()).split()
    return " ".join(w for w in words if w not in LEGAL_WORDS)


@dataclass(frozen=True)
class Ontology:
    metrics: dict[str, dict[str, Any]]
    families: dict[str, str]
    family_rules: tuple[tuple[str, str], ...]
    gap_checks: dict[str, str]
    subject_words: frozenset[str]
    calculations: tuple[dict[str, Any], ...]
    point_in_time: frozenset[str] = field(default_factory=frozenset)
    no_conflict_check: frozenset[str] = field(default_factory=frozenset)

    def label(self, metric: str) -> str:
        return self.metrics.get(metric, {}).get("label", metric)

    def metric_family(self, metric: str) -> str | None:
        m = metric.lower()
        if m in self.metrics and self.metrics[m].get("family"):
            return self.metrics[m]["family"]
        return next((fam for key, fam in self.family_rules if m == key or m.startswith(key) or key in m), None)

    def metric_keys(self) -> str:
        return ", ".join(self.metrics)

    def entity_key(self, entity: str, subject_names: tuple[str, ...] = ()) -> str:
        """Scope key for an evidence item's entity. Generic words and the subject's own names map to 'subject'."""
        n = entity_norm(entity)
        if n in self.subject_words or n in {entity_norm(s) for s in subject_names}:
            return "subject"
        return n


def _build(raw: dict[str, Any]) -> Ontology:
    metrics = {k: dict(v) for k, v in raw["metrics"].items()}
    return Ontology(
        metrics=metrics, families=dict(raw["families"]), family_rules=tuple((a, b) for a, b in raw["family_rules"]),
        gap_checks=dict(raw["gap_checks"]), subject_words=frozenset(entity_norm(str(w)) for w in raw["subject_words"]) | {""},
        calculations=tuple(raw["calculations"]),
        point_in_time=frozenset(k for k, v in metrics.items() if v.get("point_in_time")),
        no_conflict_check=frozenset(k for k, v in metrics.items() if v.get("conflict_check") is False) | {"other"})


@lru_cache(maxsize=4)
def load_ontology(path: str | None = None) -> Ontology:
    text = Path(path).read_text(encoding="utf-8") if path else resources.files("veritas").joinpath("data", "metrics.yaml").read_text(encoding="utf-8")
    return _build(yaml.safe_load(text))
