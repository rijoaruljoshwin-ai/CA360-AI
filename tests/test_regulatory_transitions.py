"""Known transitions only. All dates and cases are synthetic."""
from datetime import date, timedelta
from random import Random

import pytest

from app.ai import regulatory_transitions as rules
from app.ai.regulatory_retrieval import research


def ims(period):
    return rules.check_transition(dict(transition="ims_credit_note", gstr2b_period=period))


def tds(credit, payment):
    return rules.check_transition(dict(transition="contractor_tds", credit_date=credit, payment_date=payment))


def test_cross_year_dates_are_order_independent():
    rng = Random(6026)
    for _ in range(500):
        offsets = [rng.randint(-365, 270) for _ in range(2)]
        a, b = [(date(2026, 4, 1) + timedelta(days=d)).isoformat() for d in offsets]
        result = tds(a, b)
        assert result == tds(b, a)
        assert result["event"] == min(a, b)
        legacy = any(offset < 0 for offset in offsets)
        assert result["period"] == ("2025-26" if legacy else "2026-27")
        assert ("1961" if legacy else "2025") in result["answer"]
        assert [e["selected"] for e in result["evidence"]] == [True, False]
        assert result["evidence"][0]["source"]["url"].startswith("https://www.incometax.gov.in/")


def test_transition_edges_and_superseded_evidence():
    assert "1961" in tds("2026-03-31", "2026-04-01")["answer"]
    assert "2025" in tds("2026-04-01", "2026-04-01")["answer"]
    before, after = ims("2025-09"), ims("2025-10")
    assert before["period"] == after["period"] == "2025-26"
    assert "excluded" in before["answer"] and "became an option" in after["answer"]
    assert "17_10_2024" in before["evidence"][0]["source"]["url"]
    assert "15_oct_25" in after["evidence"][0]["source"]["url"]
    assert before["evidence"][0]["passage"] == after["evidence"][1]["passage"]
    for res in (ims("2024-10"), ims("2026-12"), tds("2027-01-01","2027-01-01")):
        assert res["mode"] == "unanswered" and res["answer"] is None and res["evidence"] == []


def test_gap_or_ambiguous_rule_never_selects(monkeypatch):
    windows = rules._WINDOWS["ims_credit_note"]
    for invalid in (windows[:1], windows + windows[1:]):
        monkeypatch.setitem(rules._WINDOWS, "ims_credit_note", invalid)
        assert ims("2025-10")["answer"] is None


@pytest.mark.parametrize("value", [42, True, None, [], {}, "2025-02-29", "20260331", "2026-3-1", "2026-13", "２０２６-０１"])
def test_invalid_dates(value):
    with pytest.raises(ValueError):
        tds(value, "2026-04-01")
    with pytest.raises(ValueError):
        ims(value)


def test_free_text_cannot_select_a_rule():
    for q in ("Which TDS rate for contractor 2026?", "Can I keep IMS credit notes pending in October?"):
        result = research(q)
        assert result["mode"] == "research_only" and result["answer"] is None
        assert len(result["evidence"]) == 2
        assert research(q, category="Auditing")["evidence"] == []
        assert research(q + " ABCDE1234F")["mode"] == "private_input"
