"""Defect 3: identity resolves against an entity master (ISIN, symbol, aliases); look-alikes of listed parents are excluded."""
from pathlib import Path

import pytest

from sakshya.entities import EntityMaster
from sakshya.identity import assess_identity
from sakshya.loader import parse_document

MASTER = EntityMaster.from_csv(Path(__file__).parent / "fixtures" / "entity_master.csv")


def check(ticker, legal, body, master=MASTER, url="https://x.example/a"):
    d = parse_document("D1", "a.md", f"---\nsource: s\nurl: {url}\npublished: 2026-01-01\n---\n{body}")
    assess_identity(d, ticker, legal, master)
    return d


LOOKALIKES = [
    ("TATAMOTORS", "Tata Motors Ltd", "Tata Motors Finance Services Limited reported a profit for the quarter."),
    ("INFY", "Infosys Ltd", "Infosys BPM Services Limited won a new contract in Pune."),
    ("RELIANCE", "Reliance Industries Ltd", "Reliance Industries Services Ltd opened an office."),
]


@pytest.mark.parametrize("ticker,legal,body", LOOKALIKES)
def test_lookalike_of_a_listed_parent_is_excluded_with_the_master(ticker, legal, body):
    d = check(ticker, legal, body)
    assert d.relevant is False, d.relevance_reason
    assert "different entity" in d.relevance_reason


@pytest.mark.parametrize("ticker,legal,body", LOOKALIKES)
def test_lookalike_is_excluded_by_the_generic_fallback_without_a_master(ticker, legal, body):
    assert check(ticker, legal, body, master=None).relevant is False


@pytest.mark.parametrize("ticker,legal,body", [
    ("TATAMOTORS", "Tata Motors Ltd", "Tata Motors Ltd said sales rose."),
    ("INFY", "Infosys Ltd", "INFY guided for a stronger year."),
    ("RELIANCE", "Reliance Industries Ltd", "Reliance Industries Ltd announced results; Reliance Industries Services Ltd is a subsidiary."),
])
def test_the_real_company_is_still_relevant(ticker, legal, body):
    assert check(ticker, legal, body).relevant is True


def test_isin_match_beats_a_missing_name():
    d = check("INFY", "Infosys Ltd", "Security INE0TEST0003 saw heavy volume today.")
    assert d.relevant and "ISIN" in d.relevance_reason


def test_alias_from_the_master_is_relevant():
    d = check("SRVCABLE", "Sarvottam Cables Ltd", "SCL Cables won an order.")
    assert d.relevant and "alias" in d.relevance_reason


def test_parent_stem_alone_is_weaker_but_not_confused_with_the_subsidiary():
    d = check("TATAMOTORS", "Tata Motors Ltd", "Tata Motors cut prices. Tata Motors Finance Services lent more.")
    assert d.relevant is True


def test_other_entity_isin_marks_the_document_as_a_different_entity():
    d = check("TATAMOTORS", "Tata Motors Ltd", "Bond INE0TEST0003 yields rose and nothing else is said.")
    assert d.relevant is False


def test_master_lookups_and_csv_ignore_blank_symbols():
    assert MASTER.by_symbol("infy").isin == "INE0TEST0003"
    assert MASTER.by_isin("INE0TEST0004").legal_name == "Reliance Industries Ltd"
    assert MASTER.by_symbol("") is None


def test_cli_needs_a_company_unless_the_master_knows_the_ticker(tmp_path, monkeypatch, pack, capsys):
    from sakshya.cli import main
    monkeypatch.delenv("SAKSHYA_ENTITY_MASTER", raising=False)
    assert main(["NOPE", pack, "--out", str(tmp_path / "o.md")]) == 2
    assert "--company is required" in capsys.readouterr().err
