"""Defect 2: metric ontology in YAML, calculations and conflicts scoped per entity and period, no corpus text in code."""
from pathlib import Path

import pytest

from sakshya.evidence import data_gaps, detect_conflicts, run_calculations
from sakshya.models import Document, Evidence
from sakshya.ontology import entity_norm, load_ontology
from sakshya.pipeline import extract_user_message
from sakshya.validate import metric_family

SRC = Path(__file__).resolve().parents[1] / "src" / "sakshya"


def mk(i, m, v, p, entity="", doc="D1", unit=""):
    return Evidence(evidence_id=i, doc_id=doc, line_start=1, line_end=1, quote="q", metric=m, value=v, period=p, entity=entity, unit=unit)


def doc(i, published="2026-01-01", typ="filing"):
    return Document(doc_id=i, filename=f"{i}.md", published=published, doc_type=typ, lines=[""])


def test_no_corpus_text_or_fixed_metric_tables_in_code():
    code = (SRC / "evidence.py").read_text(encoding="utf-8")
    for needle in ("tip sheet", "demand covers", "GAP_CHECKS", "POINT_IN_TIME", '"capex_total"', '"tax_demand"', '"price_target"'):
        assert needle not in code, needle


def test_metric_keys_in_the_extraction_prompt_come_from_the_ontology():
    msg = extract_user_message("T", "T Ltd")
    assert all(k in msg for k in load_ontology().metrics) and "{metric_keys}" not in msg


def test_a_metric_added_to_a_custom_ontology_reaches_family_lookup(tmp_path):
    p = tmp_path / "m.yaml"
    p.write_text(Path(SRC / "data" / "metrics.yaml").read_text(encoding="utf-8").replace("  revenue:  ", "  gross_margin: {label: Gross margin, unit: '%', family: ebitda}\n  revenue:  ", 1), encoding="utf-8")
    ont = load_ontology(str(p))
    assert "gross_margin" in ont.metrics and ont.metric_family("gross_margin") == "ebitda"
    assert metric_family("ebitda_margin") == "ebitda"


def test_calculations_never_mix_entities_in_one_document():
    ev = [mk("E01", "capex_total", 620, "total", "Alpha Ltd"), mk("E02", "capex_pct_spent", 70, "to date", "Beta Ltd"),
          mk("E03", "capex_total", 100, "total", "Beta Ltd"), mk("E04", "tax_demand", 10, "FY22", "Alpha Ltd"),
          mk("E05", "pat", 50, "Q1 FY27", "Beta Ltd")]
    calcs = run_calculations(ev)
    texts = [c.text for c in calcs]
    assert any("70% of 100" in t for t in texts)                      # Beta's own total
    assert not any("620" in t and "70%" in t for t in texts)          # never Alpha's total with Beta's percent
    assert not any(c.text.startswith("Tax demand") for c in calcs)    # Alpha has no profit figure; Beta's profit must not be used


def test_each_entity_gets_its_own_calculation_instead_of_the_first_match():
    ev = [mk("E01", "capex_total", 620, "total", "Alpha"), mk("E02", "capex_pct_spent", 70, "to date", "Alpha"),
          mk("E03", "capex_total", 100, "total", "Beta"), mk("E04", "capex_pct_spent", 20, "to date", "Beta")]
    texts = [c.text for c in run_calculations(ev)]
    assert sum("spent" in t for t in texts) == 2 and any("434 crore" in t for t in texts) and any("80 crore" in t for t in texts)


def test_subject_aliases_and_generic_words_share_one_scope():
    ev = [mk("E01", "capex_total", 620, "total", "the company"), mk("E02", "capex_pct_spent", 70, "to date", "Sarvottam Cables Ltd")]
    assert any("434 crore" in c.text for c in run_calculations(ev, ("Sarvottam Cables Ltd", "SRVCABLE")))
    assert entity_norm("Sarvottam Cables Ltd.") == "sarvottam cables"


def test_conflicts_are_scoped_by_entity_and_period():
    docs = {"D1": doc("D1"), "D2": doc("D2")}
    other_entity = [mk("E01", "revenue", 100, "Q1 FY27", "Alpha", "D1"), mk("E02", "revenue", 900, "Q1 FY27", "Beta", "D2")]
    assert detect_conflicts(other_entity, [], docs) == []
    same_entity = [mk("E01", "revenue", 100, "Q1 FY27", "Alpha", "D1"), mk("E02", "revenue", 900, "Q1 FY27", "Alpha ltd", "D2")]
    assert len(detect_conflicts(same_entity, [], docs)) == 1


def test_stale_vs_new_is_per_entity():
    docs = {"D1": doc("D1", "2024-03-18"), "D2": doc("D2", "2026-07-15")}
    ev = [mk("E01", "promoter_pledge_pct_of_promoter_holding", 35, "Mar 2024", "Alpha", "D1"), mk("E02", "promoter_pledge_pct_of_promoter_holding", 4, "Jun 2026", "Beta", "D2")]
    assert detect_conflicts(ev, [], docs) == []
    ev[1] = mk("E02", "promoter_pledge_pct_of_promoter_holding", 4, "Jun 2026", "Alpha", "D2")
    assert [c.kind for c in detect_conflicts(ev, [], docs)] == ["stale_vs_new"]


def test_reported_growth_is_compared_per_period():
    docs = {"D1": doc("D1"), "D2": doc("D2")}
    ev = [mk("E01", "revenue", 1248, "Q1 FY27", "", "D1"), mk("E02", "revenue", 1058, "Q1 FY26", "", "D1"),
          mk("E03", "revenue_growth_yoy_pct", 35, "FY26", "", "D2")]            # a different period: not comparable
    assert detect_conflicts(ev, run_calculations(ev), docs) == []


def test_gap_checks_come_from_the_ontology():
    assert "a dividend or buyback" in data_gaps(["revenue grew"]).text
    assert data_gaps(["dividend declared, buyback, p/e, cash flow, total debt, full year results, audited"]) is None


@pytest.mark.parametrize("metric,fam", [("copper_price_change_pct", "copper"), ("share_price", "price"), ("promoter_pledge_pct_of_promoter_holding", "promoter"), ("unknown_metric", None)])
def test_metric_families(metric, fam):
    assert metric_family(metric) == fam
