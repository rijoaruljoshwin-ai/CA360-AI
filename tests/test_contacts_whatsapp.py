"""Unit & integration tests for real contact access, permissions, and Meta WhatsApp Business Calling API."""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app.ai import whatsapp_calling
from app.ai.contacts_service import extract_call_intent_and_target, validate_and_normalize_phone
from app.backend.main import app
from app.database import db
from app.routes import clients_docs
from app.services import reporting


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "contacts_wa_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("AI_SERVICE_URL", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "")
    for var in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_CONTACTS_ACCESS_TOKEN",
        "WHATSAPP_ACCESS_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_BUSINESS_ACCOUNT_ID",
        "WHATSAPP_APP_SECRET",
        "WHATSAPP_WEBHOOK_VERIFY_TOKEN",
        "WHATSAPP_MEDIA_BRIDGE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(clients_docs, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(reporting, "REPORTS_DIR", tmp_path / "generated_reports")
    db.init_db(force_seed=True)
    return TestClient(app)


def test_zero_fake_contacts_and_honest_android_source(client):
    src_resp = client.get("/api/contacts/sources")
    assert src_resp.status_code == 200
    sources = {s["source"]: s for s in src_resp.json()["sources"]}
    assert sources["android_native"]["available"] is False
    assert sources["google_contacts"]["configured"] is False
    assert all(s["contact_count"] == 0 for s in sources.values())

    # Cannot fake granting Android native access on desktop web app
    denied = client.patch("/api/contacts/permissions/android_native", json={"granted": True})
    assert denied.status_code == 501

    # No fake contacts exist in DB
    assert client.get("/api/contacts").json()["contacts"] == []
    search = client.get("/api/contacts/search?q=Anybody")
    assert search.status_code == 200
    assert search.json()["status"] == "NO_AUTHORIZED_SOURCES"


def test_phone_validation_and_nl_extraction():
    assert validate_and_normalize_phone("+91 98765-43210")["e164"] == "+919876543210"
    assert validate_and_normalize_phone("9876543210")["e164"] == "+919876543210"
    assert validate_and_normalize_phone("invalid-num")["valid"] is False

    cmd = extract_call_intent_and_target("CA360, call Rijo Arul Joswin and tell him our project is completed.")
    assert cmd is not None
    assert cmd["query"] == "Rijo Arul Joswin"
    assert "project is completed" in cmd["purpose"].lower()

    cmd2 = extract_call_intent_and_target("Find Alex's contact.")
    assert cmd2 is not None and cmd2["action"] == "find" and cmd2["query"] == "Alex"

    # Policy question must NOT be hijacked as a personal contact call
    assert extract_call_intent_and_target("How does CA360 call automation work?") is None


def test_vcf_import_requires_permission_and_handles_disambiguation(client):
    vcf = (
        "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Test Person Alpha\r\nTEL:+919000000001\r\nEND:VCARD\r\n"
        "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Test Person Beta\r\nTEL:+919000000002\r\nEND:VCARD\r\n"
    ).encode("utf-8")

    # Blocked without explicit permission
    no_perm = client.post(
        "/api/contacts/import",
        files={"file": ("contacts.vcf", vcf, "text/vcard")},
        data={"permission_confirmed": "false"},
    )
    assert no_perm.status_code == 403

    ok = client.post(
        "/api/contacts/import",
        files={"file": ("contacts.vcf", vcf, "text/vcard")},
        data={"permission_confirmed": "true"},
    )
    assert ok.status_code == 200
    assert ok.json()["imported_count"] == 2

    # Multiple matches -> never guesses
    multi = client.get("/api/contacts/search?q=Test Person")
    assert multi.status_code == 200
    assert multi.json()["status"] == "MULTIPLE_MATCHES"
    assert multi.json()["selected"] is None
    assert len(multi.json()["matches"]) == 2

    # Fuzzy typo variation -> finds unique contact
    typo = client.get("/api/contacts/search?q=Test Persn Alfa")
    assert typo.status_code == 200
    assert typo.json()["status"] == "UNIQUE_MATCH"
    assert typo.json()["selected"]["display_name"] == "Test Person Alpha"


def test_assistant_chat_prepares_whatsapp_card_without_recon_and_blocks_fake_calls(client):
    csv_bytes = b"name,phone,organization\nDemo Contact One,+919000000011,HackNorth\n"
    imp = client.post(
        "/api/contacts/import",
        files={"file": ("export.csv", csv_bytes, "text/csv")},
        data={"permission_confirmed": "true"},
    )
    assert imp.status_code == 200

    # Works even on a period with NO reconciliation run (never raises 409)
    chat = client.post(
        "/api/assistant/chat",
        json={
            "client_id": "c1",
            "period": "2027-01",
            "question": "CA360, call Demo Contact One and tell him our project is completed.",
        },
    )
    assert chat.status_code == 200, chat.text
    body = chat.json()
    assert body["mode"] == "whatsapp_call_prepare"
    assert "Contact: Demo Contact One" in body["answer"]
    assert "Phone: +919000000011" in body["answer"]
    assert "Calling platform: WhatsApp" in body["answer"]
    assert "Status: Awaiting authorization" in body["answer"]

    sid = body["whatsapp_call"]["session"]["id"]
    # Authorizing when Meta credentials are absent MUST NOT claim connected/ringing
    auth = client.post(f"/api/whatsapp/calls/{sid}/authorize", json={"authorize": True})
    assert auth.status_code == 200
    assert auth.json()["initiated"] is False
    assert auth.json()["session"]["status"] == "INITIATION_BLOCKED_UNCONFIGURED"
    assert auth.json()["session"]["provider_call_id"] is None


def test_whatsapp_permission_sdp_guards_webhook_hmac_and_live_call_flow(client, monkeypatch):
    monkeypatch.setenv("CA360_ENABLE_COMMUNICATIONS", "1")
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test_token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "123456789")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "top_secret_hmac")
    monkeypatch.setenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "verify_xyz")

    # Import one test contact
    csv_bytes = b"name,phone\nCall Recipient,+919000000022\n"
    client.post(
        "/api/contacts/import",
        files={"file": ("c.csv", csv_bytes, "text/csv")},
        data={"permission_confirmed": "true"},
    )
    prep = client.post(
        "/api/whatsapp/calls/prepare",
        json={"query": "Call Recipient", "purpose": "our project has been completed"},
    ).json()
    sid = prep["session"]["id"]

    # Guard 1: Without recipient call permission -> Error 138006
    g1 = client.post(f"/api/whatsapp/calls/{sid}/authorize", json={"authorize": True, "sdp_offer": "v=0\r\n"})
    assert g1.json()["initiated"] is False
    assert g1.json()["session"]["status"] == "PERMISSION_REQUIRED"
    assert g1.json()["session"]["error_code"] == "138006"

    # Webhook GET challenge verification
    bad_ch = client.get("/api/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=123")
    assert bad_ch.status_code == 403
    ok_ch = client.get("/api/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=verify_xyz&hub.challenge=98765")
    assert ok_ch.status_code == 200 and ok_ch.text == "98765"

    # Webhook POST rejects invalid signature
    perm_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": "919000000022",
                                    "interactive": {
                                        "type": "call_permission_reply",
                                        "call_permission_reply": {"response": "accept", "is_permanent": False},
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    raw_perm = json.dumps(perm_payload).encode("utf-8")
    assert client.post("/api/whatsapp/webhook", content=raw_perm, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 403

    good_sig = "sha256=" + hmac.new(b"top_secret_hmac", raw_perm, hashlib.sha256).hexdigest()
    ok_wh = client.post("/api/whatsapp/webhook", content=raw_perm, headers={"X-Hub-Signature-256": good_sig})
    assert ok_wh.status_code == 200 and ok_wh.json()["updated_permissions"] == 1

    # Guard 2: Permission granted, but missing real WebRTC SDP offer -> blocked honestly
    g2 = client.post(f"/api/whatsapp/calls/{sid}/authorize", json={"authorize": True, "sdp_offer": ""})
    assert g2.json()["initiated"] is False
    assert g2.json()["session"]["status"] == "INITIATION_BLOCKED_NO_SDP"

    # Live SDP normalization + mocked Meta Cloud API response (verifies exact request contract)
    captured = {}

    class _FakeResp:
        status_code = 200
        content = b'{"calls":[{"id":"wacid.TEST123"}]}'

        @staticmethod
        def json():
            return {"calls": [{"id": "wacid.TEST123"}]}

    class _FakeClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["json"] = json
            return _FakeResp()

    monkeypatch.setattr(whatsapp_calling, "_ipv4_client", lambda _t: _FakeClient())
    ok_call = client.post(
        f"/api/whatsapp/calls/{sid}/authorize",
        json={"authorize": True, "sdp_offer": "v=0\na=fingerprint:sha-256 ab:cd:ef\n"},
    )
    assert ok_call.status_code == 200
    assert ok_call.json()["initiated"] is True
    assert ok_call.json()["session"]["provider_call_id"] == "wacid.TEST123"
    assert ok_call.json()["session"]["status"] == "RINGING"
    assert "SHA-256 AB:CD:EF" in captured["json"]["session"]["sdp"]

    # Webhook updates call to CONNECTED
    conn_payload = {"entry": [{"changes": [{"value": {"calls": [{"id": "wacid.TEST123", "event": "accepted"}]}}]}]}
    raw_conn = json.dumps(conn_payload).encode("utf-8")
    sig_conn = "sha256=" + hmac.new(b"top_secret_hmac", raw_conn, hashlib.sha256).hexdigest()
    wh2 = client.post("/api/whatsapp/webhook", content=raw_conn, headers={"X-Hub-Signature-256": sig_conn})
    assert wh2.status_code == 200 and wh2.json()["updated_calls"] == 1
    assert client.get(f"/api/whatsapp/calls/{sid}").json()["session"]["status"] == "CONNECTED"

    # Live conversation turn + post-call summary from actual recorded transcript
    turn = client.post(f"/api/whatsapp/calls/{sid}/turn", json={"recipient_text": "Thanks, no more questions!"})
    assert turn.status_code == 200
    assert "Call Recipient" in turn.json()["reply"]

    done = client.post(f"/api/whatsapp/calls/{sid}/complete", json={"final_status": "COMPLETED"})
    assert done.status_code == 200
    assert done.json()["session"]["status"] == "COMPLETED"
    assert "Recorded turns" in done.json()["session"]["summary"] or "Call Recipient" in done.json()["session"]["summary"]

def test_demo_disables_external_providers_and_unsigned_hooks(client, monkeypatch):
    from app.ai.email_automation import send_via_smtp_if_configured
    from app.ai.contacts_service import fetch_google_people_contacts
    for key in ("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_APP_SECRET",
                "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "GOOGLE_CONTACTS_ACCESS_TOKEN"):
        monkeypatch.setenv(key, "synthetic")
    for demo, enabled in (("true", "1"), ("false", "0")):
        monkeypatch.setenv("DEMO_MODE", demo)
        monkeypatch.setenv("CA360_ENABLE_COMMUNICATIONS", enabled)
        assert not whatsapp_calling.get_whatsapp_calling_status()["configured"]
        assert not send_via_smtp_if_configured("synthetic@example.invalid", "test", "test")[0]
        assert fetch_google_people_contacts("synthetic")[0] == []
        assert client.post("/api/whatsapp/webhook", json={}).status_code == 503
    monkeypatch.setenv("CA360_ENABLE_COMMUNICATIONS", "1")
    monkeypatch.delenv("WHATSAPP_APP_SECRET")
    assert client.post("/api/whatsapp/webhook", json={}).status_code == 503
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "synthetic")
    assert client.post("/api/whatsapp/webhook", content=b"x" * (1024**2 + 1)).status_code == 413
