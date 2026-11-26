"""Defect 1: the run date comes from an injectable clock, not a literal."""
import re
from datetime import date
from pathlib import Path

import pytest

from veritas.clock import FixedClock, SystemClock, resolve_today
from veritas.llm import ScriptedLLM
from veritas.pipeline import run
from veritas.sim import EXTRACTION, GOOD

SRC = Path(__file__).resolve().parents[1] / "src" / "veritas"


def test_no_source_file_hardcodes_a_run_date():
    offenders = [p.name for p in SRC.rglob("*.py") if re.search(r"""["']20\d\d-\d\d-\d\d["']""", p.read_text(encoding="utf-8")) and "migrations" not in str(p)]
    assert offenders == []


def test_resolve_today_prefers_explicit_then_clock_then_system():
    assert resolve_today("2030-01-02", FixedClock("2031-01-01")) == "2030-01-02"
    assert resolve_today(None, FixedClock("2031-01-01")) == "2031-01-01"
    assert resolve_today() == date.today().isoformat() or resolve_today() == SystemClock().today()
    with pytest.raises(ValueError):
        resolve_today("23/09/2026")


def test_run_uses_the_injected_date_in_the_prompt(pack):
    llm = ScriptedLLM([EXTRACTION, GOOD, '{"verdicts": []}'])
    run("robust", "SRVCABLE", "Sarvottam Cables Ltd", pack, llm, today=FixedClock("2031-04-05").today())
    assert any("2031-04-05" in user for _, user in llm.calls)
    llm2 = ScriptedLLM([EXTRACTION, GOOD, '{"verdicts": []}'])
    run("robust", "SRVCABLE", "Sarvottam Cables Ltd", pack, llm2)
    assert any(SystemClock().today() in user for _, user in llm2.calls) and not any("2026-09-23" in u for _, u in llm2.calls)
