"""Tests for CA360 extended AI training corpus, call automation queue, and feedback loop."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.ai.knowledge import load_trained_qa
from app.backend.main import app
from app.database import db
from app.routes import clients_docs
from app.services import reporting


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "ai_trainer_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("AI_SERVICE_URL", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "")
    monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("EXOTEL_SID", raising=False)
    monkeypatch.delenv("EXOTEL_TOKEN", raising=False)
    monkeypatch.setattr(clients_docs, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(reporting, "REPORTS_DIR", tmp_path / "generated_reports")
    db.init_db(force_seed=True)
    load_trained_qa.cache_clear()
    return TestClient(app)


def test_extended_training_corpus_loaded_and_answers_call_automation(client):
    items = load_trained_qa()
    ids = {i.get("id") for i in items}
    assert "TRN-CALL-001" in ids
    assert "TRN-TDS-001" in ids

    resp = client.post(
        "/api/assistant/chat",
        json={"client_id": "c1", "question": "How does CA360 call automation work?"},
    )
    assert resp.status_code == 200
    assert "PENDING_APPROVAL" in resp.json()["answer"] or "READY_FOR_DIALER" in resp.json()["answer"]


def test_call_queue_bilingual_script_and_human_approval(client):
    q = client.post(
        "/api/assistant/calls/queue",
        json={
            "client_id": "c1",
            "contact_name": "Accounts Desk",
            "phone_number": "+91-90000-00000",
            "purpose": "GST_DISCREPANCY_FOLLOWUP",
            "language": "en",
        },
    )
    assert q.status_code == 200
    body = q.json()
    assert body["telephony"]["configured"] is False
    assert body["telephony"]["status"] == "telephony_unconfigured"
    call = body["call"]
    assert call["status"] == "PENDING_APPROVAL"
    assert "Partner CA approval required" in call["script_en"]
    assert "வணக்கம்" in call["script_ta"]

    # Approve moves cleanly to READY_FOR_DIALER (never fakes live dialing)
    dec = client.post(
        f"/api/assistant/calls/{call['id']}/decision",
        json={"decision": "APPROVE", "reviewer": "Partner CA", "reviewer_note": "Script verified"},
    )
    assert dec.status_code == 200
    assert dec.json()["call"]["status"] == "READY_FOR_DIALER"

    listed = client.get("/api/assistant/calls?client_id=c1")
    assert listed.status_code == 200
    assert any(c["id"] == call["id"] and c["status"] == "READY_FOR_DIALER" for c in listed.json()["calls"])


def test_feedback_loop_and_promote_to_memory(client):
    fb = client.post(
        "/api/assistant/feedback",
        json={
            "client_id": "c1",
            "question": "What is our monthly TDS challan cutoff?",
            "answer": "Old generic answer",
            "rating": "down",
            "correction": "Internal firm cutoff is the 4th of every month for Challan 281 review.",
            "promote_to_memory": True,
        },
    )
    assert fb.status_code == 200
    assert fb.json()["feedback"]["rating"] == "down"
    assert fb.json()["promoted_knowledge"] is not None

    # Subsequent chat query on c1 retrieves promoted correction
    chat = client.post(
        "/api/assistant/chat",
        json={"client_id": "c1", "question": "What is our monthly TDS challan cutoff?"},
    )
    assert chat.status_code == 200
    assert "4th of every month" in chat.json()["answer"]
