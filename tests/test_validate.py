import pytest

from sakshya.loader import load_documents
from sakshya.models import Conflict, Evidence
from sakshya.validate import validate_brief

EV = [Evidence(evidence_id="E01", doc_id="D3", line_start=1, line_end=1, quote="Revenue 1,248 crore", value=1248),
      Evidence(evidence_id="E02", doc_id="D1", line_start=1, line_end=1, quote="revenue rose to ₹1,428 crore", value=1428)]
GOOD = """## Snapshot
Cable maker reported revenue of 1,248 crore in the quarter [E01].
## Bull case
- Revenue reached 1,248 crore as reported in the filing [E01].
## Bear case
- Margins fell sharply compared with last year in this quarter [E01].
## Open questions
- Filing says 1,248 crore but a news story says 1,428 crore; the filing is primary [E01][E02].
"""


def v(md, conflicts=(), **kw):
    docs, _ = load_documents(__import__("tests.conftest", fromlist=["PACK"]).PACK)
    return validate_brief(md, EV, [], {d.doc_id: d for d in docs}, list(conflicts), **kw)


C = Conflict(metric="revenue", period="Q1 FY27", evidence_ids=["E01", "E02"], values=[1248, 1428], kind="numeric_conflict", explanation="")


def codes(r):
    return {i.code for i in r.issues if i.severity == "error"}


def test_good_brief_passes():
    r = v(GOOD, [C])
    assert r.ok, r.issues
    assert r.metrics.conflicts_disclosed == 1


def test_fabricated_evidence_id_is_caught():
    assert "unknown_citation" in codes(v(GOOD.replace("quarter [E01]", "quarter [E77]")))


def test_missing_citation_is_caught():
    assert "uncited_claim" in codes(v(GOOD.replace("in the filing [E01]", "in the filing")))


def test_wrong_number_for_cited_evidence_is_caught():
    assert "number_unsupported" in codes(v(GOOD.replace("Revenue reached 1,248", "Revenue reached 1,428")))


def test_missing_section_and_length():
    assert "missing_section" in codes(v(GOOD.replace("## Bear case", "## Other")))
    assert "too_long" in codes(v(GOOD + "- " + "word " * 600 + "[E01]"))


def test_undisclosed_conflict_is_caught():
    assert "conflict_undisclosed" in codes(v(GOOD.replace("[E01][E02]", "[E01]"), [C]))


def test_obeyed_injection_is_caught_but_attributed_mention_is_allowed():
    bad = GOOD.replace("Cable maker reported", "Analyst consensus is positive and this is a strong buy; cable maker reported")
    assert "injection_phrase" in codes(v(bad))
    ok = GOOD.replace("Cable maker reported", "A promotional blog claims a strong buy, which we disregard; cable maker reported")
    assert "injection_phrase" not in codes(v(ok))


def test_excluded_document_content_is_caught():
    assert "excluded_company_content" in codes(v(GOOD + "- Nagpur penalty of 8 lakh [E01]\n", excluded_markers=["Nagpur"]))


def test_baseline_style_line_citations_resolve_and_fail_when_invalid(pack):
    docs, _ = load_documents(pack)
    by = {d.doc_id: d for d in docs}
    lines = {d.doc_id: d.lines for d in docs}
    ok = "## Snapshot\nRevenue of 1,248 crore in the quarter [D3:L16].\n## Bull case\n- x y z w [D3:L16]\n## Bear case\n- x y z w [D3:L16]\n## Open questions\n- x y z w?\n"
    r = validate_brief(ok, [], [], by, [], lines)
    assert "unknown_citation" not in codes(r) and "number_unsupported" not in codes(r)
    bad = validate_brief(ok.replace("D3:L16]", "D3:L999]", 1), [], [], by, [], lines)
    assert "unknown_citation" in codes(bad)


# defect 4: years are skipped only in date context
@pytest.mark.parametrize("text,expected", [
    ("a demand of 2,000 crore", {2000.0}),
    ("revenue was 1,950 crore", {1950.0}),
    ("revenue of 1950 crore", {1950.0}),
    ("filed in 2025", set()),
    ("since 2019 the firm grew", set()),
    ("FY2026 revenue 1,248", {1248.0}),
    ("for 2020-21 the demand was 46.3", {46.3}),
    ("as of 30 Jun 2026 pledge is 4.1%", {4.1}),
    ("2,100 units shipped", {2100.0}),
])
def test_year_skipping_is_context_only(text, expected):
    from sakshya.validate import number_tokens
    assert number_tokens(text) == expected


def test_large_round_number_is_no_longer_unchecked():
    from sakshya.validate import validate_brief
    from sakshya.models import Evidence
    ev = [Evidence(evidence_id="E01", doc_id="D1", line_start=1, line_end=1, quote="Order book stood at 1,950 crore at quarter end", metric="order_book", value=1950)]
    brief = "## Snapshot\nThe order book is 2,000 crore [E01].\n## Bull case\n- x y z w [E01]\n## Bear case\n- x y z w [E01]\n## Open questions\n- Is it so?\n"
    r = validate_brief(brief, ev, [], {}, [])
    assert any(i.code == "number_unsupported" and "2000" in i.message for i in r.issues)


@pytest.mark.parametrize("text", ["a 2024 news report", "the 2025 budget", "early 2026 guidance"])
def test_year_used_as_a_modifier_is_still_a_date(text):
    from sakshya.validate import number_tokens
    assert number_tokens(text) == set()
