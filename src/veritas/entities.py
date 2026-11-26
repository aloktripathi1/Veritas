"""Entity master: symbol and ISIN resolution plus an alias table. The identity gate resolves names against it so that
"Tata Motors Finance Services" is never mistaken for "Tata Motors". Records come from an official source (see P1) or a CSV."""
from __future__ import annotations

import csv
import os
import re
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path

ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b")


def name_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


LEGAL_SUFFIX = re.compile(r"\b(ltd|limited|pvt|private)\b", re.I)


@dataclass(frozen=True)
class Entity:
    legal_name: str
    symbol: str = ""            # blank for unlisted entities that are in the master only to be told apart from listed ones
    isin: str = ""
    aliases: tuple[str, ...] = ()

    def names(self) -> list[str]:
        """Normalised names this entity answers to: legal name, the name without its legal suffix, and aliases."""
        out = [name_norm(self.legal_name), name_norm(LEGAL_SUFFIX.sub("", self.legal_name)), *(name_norm(a) for a in self.aliases)]
        return [n for n in dict.fromkeys(out) if n]


@dataclass
class EntityMaster:
    entities: list[Entity] = field(default_factory=list)

    @classmethod
    def from_csv(cls, path: str | Path) -> "EntityMaster":
        """Columns: symbol, isin, legal_name, aliases (semicolon separated). Extra columns are ignored."""
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        return cls([Entity(legal_name=r["legal_name"].strip(), symbol=(r.get("symbol") or "").strip().upper(), isin=(r.get("isin") or "").strip().upper(),
                           aliases=tuple(a.strip() for a in (r.get("aliases") or "").split(";") if a.strip())) for r in rows])

    def by_symbol(self, symbol: str) -> Entity | None:
        return next((e for e in self.entities if e.symbol and e.symbol == symbol.upper()), None)

    def by_isin(self, isin: str) -> Entity | None:
        return next((e for e in self.entities if e.isin and e.isin == isin.upper()), None)

    def others(self, target: Entity | None) -> list[Entity]:
        return [e for e in self.entities if e is not target]

    def name_index(self, entities: list[Entity]) -> list[tuple[str, Entity]]:
        """(normalised name, entity) pairs, longest name first so the most specific entity wins at a position."""
        pairs = [(n, e) for e in entities for n in e.names()]
        return sorted(pairs, key=lambda p: -len(p[0]))


@lru_cache(maxsize=2)
def _load(path: str) -> EntityMaster:
    return EntityMaster.from_csv(path)


def default_master() -> EntityMaster | None:
    """The master named by VERITAS_ENTITY_MASTER (a CSV path), or None when unset (the generic fallback rules then apply)."""
    path = os.environ.get("VERITAS_ENTITY_MASTER")
    return _load(path) if path else None
