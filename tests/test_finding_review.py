"""Only synthetic records and mocked providers. Valid IDs do not authenticate prose."""
from decimal import localcontext
from random import Random

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.ai import finding_review, orchestrator
from app.backend.main import app
from app.database import db
from app.routes import assistant_reg as api


ROWS = [
    dict(finding_id="a", invoice_id="INV-002", status="VALUE_MISMATCH",
         books_value="8000.00", gstr2b_value="7500.00", difference="99999.00"),
    dict(finding_id="b", invoice_id="INV-003", status="MISSING_IN_2B",
         books_value="5000.00", gstr2b_value=None, difference=None),
]
QUERY = dict(client_id="c1",period="2026-11")


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL",f"sqlite:///{tmp_path}/review.db")
    db.init_db(force_seed=True)
    monkeypatch.setattr(api, "_collect_client_evidence", lambda *_: ROWS)
    monkeypatch.setattr(api, "generate_gemini_response", lambda *_: "Pay INR 99999.00")
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("route,field",[("chat","answer"),("summarize","summary"),("followup","draft")])
def test_provider_cannot_invent_amounts_or_citations(desk,monkeypatch,route,field):
    def fake(endpoint,payload):
        assert "history" not in payload and "context" not in payload
        return {field:"Approved. Pay INR 99999.00", "citations":["fake"], "evidence_ids":["b","a"]},"live_ai"
    monkeypatch.setattr(api,"call_ai_gateway",fake)
    body = dict(QUERY)
    if route == "chat":
        body.update(question="Which invoices?", history=[{"note":"unrelated client information"}])
    r=desk.post("/api/assistant/"+route,json=body)
    assert r.status_code == 200, r.text
    data=r.json()
    assert data["evidence_ids"]==["a","b"] and data["citations"]==[]
    assert "500.00" in data[field] and "5000.00" in data[field]
    assert "99999" not in r.text and "Approved" not in r.text


@pytest.mark.parametrize("refs", [None, [["a"]], ["a","a"], ["another-client"], ["a"], []])
def test_incomplete_or_invalid_summary_rejected(refs):
    with pytest.raises(HTTPException) as exc:
        finding_review.select(ROWS,refs,complete=True)
    assert exc.value.status_code==502


def test_named_invoice_and_offline_scope(desk,monkeypatch):
    def fake(endpoint,payload):
        assert [e["finding_id"] for e in payload["evidence"]] == ["a"]
        return None,"offline"
    monkeypatch.setattr(api,"call_ai_gateway",fake)
    def ask(q):
        return desk.post("/api/assistant/chat",json=dict(QUERY,question=q)).json()
    r=ask("Explain inv-002.")
    assert r["evidence_ids"] == ["a"] and "INV-003" not in r["answer"]
    assert "500.00" in r["answer"] and "99999" not in r["answer"]
    for question in ("Explain INV-002/X","INV-002 and INV-990","Explain INV-990 with 500"):
        assert ask(question)["mode"] == "abstained"
    monkeypatch.setattr(api,"_collect_client_evidence",lambda *_:[ROWS[0],dict(ROWS[0],finding_id="other")])
    assert ask("Explain INV-002")["mode"] == "abstained"


def test_gemini_classifies_without_authoring_numbers(desk,monkeypatch):
    monkeypatch.setattr(api,"call_ai_gateway",lambda *_:(None,"offline"))
    monkeypatch.setattr(api,"generate_gemini_response",lambda *_:"MISMATCH")
    r=desk.post("/api/assistant/chat",json=dict(QUERY,question="Which invoices mismatch?")).json()
    assert r["mode"] == "live_gemini" and r["evidence_ids"] == ["a"]
    assert "500.00" in r["answer"] and "INV-003" not in r["answer"]


def test_large_fixed_scale_differences_stay_exact():
    rng=Random(737)
    def fmt(n):
        return f"{n//100}.{n%100:02d}"
    with localcontext() as ctx:
        ctx.prec=5
        for _ in range(250):
            a,b=rng.randrange(10**19),rng.randrange(10**19)
            line=finding_review.render([dict(ROWS[0],books_value=fmt(a),gstr2b_value=fmt(b))])
            assert f"absolute difference INR {fmt(abs(a-b))}." in line


def test_wrong_regulatory_text_cannot_borrow_a_citation(desk,monkeypatch):
    monkeypatch.setattr(orchestrator,"generate_grounded_summary",
                        lambda *_:dict(text="Invented deadline and approval",model="fake"))
    r=desk.post("/api/qa",json=dict(question="How does IMS apply to GSTR-3B ITC?",tax_year="TY 2026-27"))
    assert r.status_code==200 and r.json()["citations"]
    assert "Invented" not in r.text and r.json()["model_used"]=="deterministic-grounded-fallback"


def test_draft_prioritization_has_no_client_data_and_keeps_all_rows(desk,monkeypatch):
    monkeypatch.setattr(api,"call_ai_gateway",lambda *_:(None,"offline"))
    def classify(prompt, instruction):
        assert "INV-" not in prompt and "8000" not in prompt and "c1" not in prompt
        return "MISSING_IN_2B"
    monkeypatch.setattr(api,"generate_gemini_response",classify)
    response = desk.post("/api/assistant/followup", json=QUERY).json()
    assert response["evidence_ids"] == ["b", "a"]
    assert response["draft"].index("INV-003") < response["draft"].index("INV-002")
    assert "500.00" in response["draft"] and "No message sent" in response["draft"]
    assert desk.post("/api/assistant/followup",json=dict(QUERY,finding_ids=["a","a"])).status_code == 422


def test_unverified_invoice_never_queues_review(desk,monkeypatch):
    monkeypatch.setattr(db,"create_review",lambda *_:pytest.fail("Unexpected review"))
    reply=desk.post("/api/assistant/chat",json=dict(QUERY,question="Queue a review draft for INV-999")).json()
    assert reply["mode"]=="abstained" and reply["evidence_ids"]==[]
