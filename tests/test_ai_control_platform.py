"""End-to-end tests for CA360 AI Control Center, Client Intelligence, Email, Consent, and Workflows A–E."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.backend.main import app
from app.database import db
from app.routes import clients_docs
from app.services import reporting


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "ai_control_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("AI_SERVICE_URL", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)
    monkeypatch.setattr(clients_docs, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(reporting, "REPORTS_DIR", tmp_path / "generated_reports")
    db.init_db(force_seed=True)
    return TestClient(app)


def test_control_center_and_client_intelligence(client):
    cc = client.get("/api/ai/control-center?client_id=c1")
    assert cc.status_code == 200
    body = cc.json()
    assert body["status"]["database"] == "connected_sqlite"
    assert body["status"]["email"]["configured"] is False
    assert body["status"]["telephony"]["configured"] is False
    assert len(body["workflows"]) == 5

    intel = client.get("/api/ai/clients/c1/intelligence")
    assert intel.status_code == 200
    idata = intel.json()
    assert idata["client"]["id"] == "c1"
    assert "comm_prefs" in idata
    assert "calls" in idata and "emails" in idata


def test_email_draft_approve_and_inbound_ingest(client):
    draft = client.post("/api/ai/emails/draft", json={"client_id": "c1", "purpose": "DOC_REMINDER"})
    assert draft.status_code == 200
    eml = draft.json()["email"]
    assert eml["status"] == "PENDING_APPROVAL"

    dec = client.post(
        f"/api/ai/emails/{eml['id']}/decision",
        json={"decision": "APPROVE", "reviewer": "Partner CA"},
    )
    assert dec.status_code == 200
    assert dec.json()["sent_live"] is False
    assert dec.json()["email"]["status"] == "APPROVED_READY"

    inbound = client.post(
        "/api/ai/emails/ingest",
        json={
            "client_id": "c1",
            "from_email": "accounts@srimurugantextiles.demo",
            "subject": "Re: Missing INV-003 copy",
            "body": "We have requested the supplier invoice and will upload by tomorrow.",
        },
    )
    assert inbound.status_code == 200
    assert inbound.json()["email"]["status"] == "RECEIVED"
    assert "Missing INV-003 copy" in inbound.json()["email"]["summary"]


def test_workflows_respect_consent_and_disabled_toggle(client):
    # Turn off email consent for c1 -> Workflow B skips sending/drafting
    pref = client.patch("/api/ai/clients/c1/comm-prefs", json={"email_consent": False})
    assert pref.status_code == 200
    run_b = client.post("/api/ai/workflows/wf-doc-followup/run", json={"client_id": "c1"})
    assert run_b.status_code == 200
    assert run_b.json()["run"]["status"] == "SKIPPED_NO_CONSENT"

    # Re-enable consent -> Workflow C queues email + call drafts
    client.patch("/api/ai/clients/c1/comm-prefs", json={"email_consent": True, "call_consent": True})
    run_a = client.post("/api/ai/workflows/wf-new-client/run", json={"client_id": "c1"})
    assert run_a.status_code == 200
    assert run_a.json()["run"]["status"] == "COMPLETED"
    assert len(run_a.json()["run"]["actions_taken"]) == 2

    # Workflow E creates an idempotent review task
    run_e1 = client.post("/api/ai/workflows/wf-accounting-review/run", json={"client_id": "c1"})
    assert run_e1.status_code == 200 and run_e1.json()["run"]["status"] == "COMPLETED"

    # Disabling a workflow prevents execution
    t = client.patch("/api/ai/workflows/wf-new-client", json={"enabled": False})
    assert t.status_code == 200 and t.json()["workflow"]["enabled"] is False
    run_disabled = client.post("/api/ai/workflows/wf-new-client/run", json={"client_id": "c1"})
    assert run_disabled.status_code == 200 and run_disabled.json()["run"]["status"] == "FAILED"
