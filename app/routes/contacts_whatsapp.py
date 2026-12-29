"""Real device/OAuth/DB contact access and official Meta WhatsApp Business Calling API routes."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from app.ai.communication_policy import provider_setting

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.ai.contacts_service import (
    GOOGLE_CONTACTS_SCOPE,
    SUPPORTED_CONTACT_SOURCES,
    build_google_oauth_url,
    exchange_google_oauth_code,
    extract_call_intent_and_target,
    fetch_google_people_contacts,
    get_contact_sources_overview,
    match_contacts,
    parse_csv_contacts,
    parse_vcard_contacts,
    validate_and_normalize_phone,
)
from app.ai.whatsapp_calling import (
    build_call_intro_script,
    generate_live_call_reply,
    get_whatsapp_calling_status,
    initiate_whatsapp_call,
    parse_whatsapp_webhook_events,
    send_call_permission_request,
    summarize_completed_call,
    terminate_whatsapp_call,
    verify_meta_webhook_signature,
)
from app.database import db

router = APIRouter()


class ContactPermissionRequest(BaseModel):
    granted: bool
    scope: str = Field(default="", max_length=255)


class GoogleOAuthCallbackRequest(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    grant_permission: bool = True


class PrepareWhatsAppCallRequest(BaseModel):
    command: Optional[str] = Field(default=None, max_length=1000)
    contact_id: Optional[str] = None
    query: Optional[str] = Field(default=None, max_length=255)
    purpose: str = Field(default="inform you about the latest CA360 project update", max_length=1000)
    client_id: Optional[str] = None


class PermissionRequestBody(BaseModel):
    body_text: str = Field(default="May CA360 AI Assistant call you on WhatsApp regarding your project update?", max_length=1024)
    template_name: Optional[str] = None
    language_code: str = Field(default="en_US", max_length=16)


class AuthorizeCallRequest(BaseModel):
    authorize: bool
    authorized_by: str = Field(default="Authorized User", max_length=128)
    sdp_offer: str = Field(default="", max_length=65536)


class CallTurnRequest(BaseModel):
    recipient_text: str = Field(min_length=1, max_length=2000)


class CallCompleteRequest(BaseModel):
    final_status: str = Field(default="COMPLETED", max_length=32)


@router.get("/api/contacts/sources")
def list_contact_sources():
    """Return honest availability, configuration, and permission status of all contact sources."""
    db.ensure_initialized()
    perms = db.get_contact_permissions()
    counts = db.get_contact_counts_by_source()
    return {"sources": get_contact_sources_overview(perms, counts)}


@router.patch("/api/contacts/permissions/{source}")
def update_contact_permission(source: str, body: ContactPermissionRequest):
    """Explicitly grant or revoke access for a contact source (native Android stays honestly unavailable on web)."""
    db.ensure_initialized()
    src = source.strip().lower()
    if src not in SUPPORTED_CONTACT_SOURCES:
        raise HTTPException(status_code=404, detail=f"Unsupported contact source '{source}'.")
    if src == "android_native" and body.granted:
        raise HTTPException(
            status_code=501,
            detail=(
                "Direct Android native contact access is unavailable in this web-only React app. "
                "Use Chrome Android Contact Picker API over HTTPS or import a real .vcf/.csv export via /api/contacts/import."
            ),
        )
    default_scope = GOOGLE_CONTACTS_SCOPE if src == "google_contacts" else f"{src}:read"
    perm = db.set_contact_permission(src, granted=body.granted, scope=body.scope or default_scope)
    db.add_audit_log(
        "global",
        "Contact Permission Manager",
        f"CONTACT_PERMISSION_{'GRANTED' if body.granted else 'REVOKED'}",
        perm["scope"],
        f"Source {src} permission updated.",
    )
    return {"permission": perm}


@router.get("/api/contacts/google/auth-url")
def get_google_contacts_auth_url(state: str = "ca360_contacts"):
    """Build real Google OAuth 2.0 consent URL for contacts.readonly."""
    url, err = build_google_oauth_url(state=state)
    if err or not url:
        raise HTTPException(status_code=503, detail=err or "Google OAuth not configured.")
    return {"auth_url": url, "scope": GOOGLE_CONTACTS_SCOPE}


@router.post("/api/contacts/google/callback")
def google_contacts_oauth_callback(body: GoogleOAuthCallbackRequest):
    """Exchange OAuth code and sync real Google Contacts from People API (never fakes contacts)."""
    db.ensure_initialized()
    token, err = exchange_google_oauth_code(body.code)
    if err or not token:
        raise HTTPException(status_code=502, detail=err or "OAuth exchange failed.")
    if not body.grant_permission:
        return {"authorized": True, "synced_count": 0, "message": "Token received; contact sync skipped until permission is granted."}
    db.set_contact_permission("google_contacts", granted=True, scope=GOOGLE_CONTACTS_SCOPE)
    fetched, ferr = fetch_google_people_contacts(access_token=token)
    if ferr:
        raise HTTPException(status_code=502, detail=ferr)
    saved = [db.upsert_real_contact(item) for item in fetched]
    db.set_contact_permission("google_contacts", granted=True, scope=GOOGLE_CONTACTS_SCOPE, last_synced_at=db.now_str())
    return {"authorized": True, "synced_count": len(saved), "contacts": saved}


@router.post("/api/contacts/sync/google")
def sync_google_contacts():
    """Sync real contacts from Google People API when permission and OAuth token are active."""
    db.ensure_initialized()
    perms = db.get_contact_permissions()
    if not (perms.get("google_contacts") or {}).get("granted"):
        raise HTTPException(status_code=403, detail="Grant Google Contacts permission first via PATCH /api/contacts/permissions/google_contacts.")
    fetched, err = fetch_google_people_contacts()
    if err:
        raise HTTPException(status_code=503, detail=err)
    saved = [db.upsert_real_contact(item) for item in fetched]
    db.set_contact_permission("google_contacts", granted=True, scope=GOOGLE_CONTACTS_SCOPE, last_synced_at=db.now_str())
    return {"source": "google_contacts", "synced_count": len(saved)}


@router.post("/api/contacts/sync/ca360-db")
def sync_ca360_db_contacts():
    """Sync real non-empty client contact_phone records from CA360 SQLite DB (never invents phone numbers)."""
    db.ensure_initialized()
    perms = db.get_contact_permissions()
    if not (perms.get("ca360_db") or {}).get("granted"):
        raise HTTPException(status_code=403, detail="Grant ca360_db contact permission first via PATCH /api/contacts/permissions/ca360_db.")
    clients = db.list_clients(include_archived=False)
    synced: List[Dict[str, Any]] = []
    skipped_no_phone = 0
    for cl in clients:
        prefs = db.get_client_comm_prefs(cl["id"])
        raw_phone = (prefs.get("contact_phone") or "").strip()
        if not raw_phone:
            skipped_no_phone += 1
            continue
        norm = validate_and_normalize_phone(raw_phone)
        synced.append(
            db.upsert_real_contact(
                {
                    "source": "ca360_db",
                    "external_id": cl["id"],
                    "display_name": cl["name"],
                    "phone_raw": raw_phone,
                    "phone_e164": norm["e164"],
                    "phone_valid": norm["valid"],
                    "whatsapp_id": "",
                    "whatsapp_verified": bool(prefs.get("whatsapp_consent")) and norm["valid"],
                    "email": cl.get("contact_email") or "",
                    "organization": cl["name"],
                    "notes": "Synced from CA360 client_comm_prefs.",
                    "permission_granted": True,
                }
            )
        )
    db.set_contact_permission("ca360_db", granted=True, scope="ca360_db:read", last_synced_at=db.now_str())
    return {"source": "ca360_db", "synced_count": len(synced), "skipped_no_phone": skipped_no_phone}


@router.post("/api/contacts/import")
async def import_device_contacts(
    file: UploadFile = File(...),
    permission_confirmed: bool = Form(False),
):
    """Explicitly import real contacts from a user-exported vCard (.vcf) or CSV file."""
    db.ensure_initialized()
    if not permission_confirmed:
        raise HTTPException(status_code=403, detail="Explicit permission_confirmed=true is required to import contacts.")
    fname = (file.filename or "").lower()
    if not (fname.endswith(".vcf") or fname.endswith(".csv")):
        raise HTTPException(status_code=400, detail="Only .vcf (vCard) and .csv contact export files are supported.")
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Contact file exceeds 5 MB limit.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")

    parsed = parse_vcard_contacts(text) if fname.endswith(".vcf") else parse_csv_contacts(text)
    if not parsed:
        raise HTTPException(status_code=422, detail="No valid contacts with both name and phone number were found in the uploaded file.")
    db.set_contact_permission("device_import", granted=True, scope="device_import:read", last_synced_at=db.now_str())
    saved = [db.upsert_real_contact(item) for item in parsed]
    return {"source": "device_import", "imported_count": len(saved), "contacts": saved}


@router.get("/api/contacts")
def list_contacts(source: Optional[str] = None):
    db.ensure_initialized()
    return {"contacts": db.list_real_contacts(source=source, only_permitted=True)}


@router.get("/api/contacts/search")
def search_authorized_contacts(q: str = Query(min_length=1, max_length=255), source: Optional[str] = None):
    """Fuzzy search strictly across authorized real contacts (never invents or guesses)."""
    db.ensure_initialized()
    perms = db.get_contact_permissions()
    granted_sources = [s for s, info in perms.items() if info.get("granted")]
    if not granted_sources:
        return {
            "status": "NO_AUTHORIZED_SOURCES",
            "query": q,
            "matches": [],
            "selected": None,
            "message": "No contact source has granted permission yet. Authorize Google Contacts, CA360 DB, or import a .vcf/.csv export.",
        }
    contacts = db.list_real_contacts(source=source, only_permitted=True)
    return match_contacts(q, contacts)


@router.delete("/api/contacts/{contact_id}")
def remove_contact(contact_id: str):
    db.ensure_initialized()
    if not db.delete_real_contact(contact_id):
        raise HTTPException(status_code=404, detail="Contact not found")
    return {"deleted": True, "id": contact_id}


@router.get("/api/whatsapp/status")
def whatsapp_status():
    db.ensure_initialized()
    return get_whatsapp_calling_status()


def prepare_call_from_contacts(
    query: str,
    purpose: str,
    contact_id: Optional[str] = None,
    client_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Core helper shared by REST API and natural-language assistant chat."""
    perms = db.get_contact_permissions()
    granted_sources = [s for s, info in perms.items() if info.get("granted")]
    wa_status = get_whatsapp_calling_status()

    if contact_id:
        contact = db.get_real_contact(contact_id)
        if not contact or not contact.get("permission_granted"):
            return {"status": "NO_MATCH", "message": "Selected contact was not found or permission is revoked.", "whatsapp": wa_status}
        selected = contact
    else:
        if not granted_sources:
            return {
                "status": "NO_AUTHORIZED_SOURCES",
                "message": (
                    "No real contact source is authorized yet. Grant permission and connect Google Contacts "
                    "(`/api/contacts/google/auth-url`), sync CA360 DB contacts (`/api/contacts/sync/ca360-db`), "
                    "or import a real `.vcf`/`.csv` export (`/api/contacts/import`)."
                ),
                "whatsapp": wa_status,
            }
        contacts = db.list_real_contacts(only_permitted=True)
        matched = match_contacts(query, contacts)
        if matched["status"] == "NO_MATCH":
            return {
                "status": "NO_MATCH",
                "query": query,
                "matches": [],
                "message": f"No saved contact matching '{query}' was found in authorized contacts ({', '.join(granted_sources)}).",
                "whatsapp": wa_status,
            }
        if matched["status"] == "MULTIPLE_MATCHES":
            return {
                "status": "MULTIPLE_MATCHES",
                "query": query,
                "matches": matched["matches"],
                "message": f"Found {len(matched['matches'])} matching contacts for '{query}'. Please select the exact contact_id.",
                "whatsapp": wa_status,
            }
        selected = matched["selected"]

    if not selected.get("phone_valid") or not selected.get("phone_e164"):
        return {
            "status": "INVALID_PHONE",
            "contact": selected,
            "message": f"Contact '{selected['display_name']}' does not have a valid E.164 phone number ({selected.get('phone_raw')}).",
            "whatsapp": wa_status,
        }

    perm = db.get_whatsapp_call_permission(selected["phone_e164"])
    intro = build_call_intro_script(selected["display_name"], purpose)
    session = db.create_whatsapp_call_session(
        {
            "contact_id": selected["id"],
            "client_id": client_id,
            "contact_name": selected["display_name"],
            "phone_e164": selected["phone_e164"],
            "whatsapp_id": selected.get("whatsapp_id") or "",
            "contact_source": selected["source"],
            "calling_platform": "whatsapp_cloud_api",
            "purpose": purpose,
            "intro_script": intro,
            "permission_status": perm["permission_state"],
            "authorization_status": "AWAITING_AUTHORIZATION",
            "status": "AWAITING_AUTHORIZATION",
        }
    )
    return {
        "status": "AWAITING_AUTHORIZATION",
        "session": session,
        "contact": selected,
        "whatsapp_permission": perm,
        "whatsapp": wa_status,
        "confirmation_card": {
            "Contact": selected["display_name"],
            "Phone": selected["phone_e164"],
            "Calling platform": "WhatsApp",
            "Purpose": purpose,
            "Status": "Awaiting authorization",
            "Source": selected["source"],
            "WhatsApp verified": bool(selected.get("whatsapp_verified")),
            "Call permission": perm["permission_state"],
        },
    }


@router.post("/api/whatsapp/calls/prepare")
def prepare_whatsapp_call(body: PrepareWhatsAppCallRequest):
    """Resolve a real authorized contact from command/query/contact_id and prepare confirmation card."""
    db.ensure_initialized()
    query = (body.query or "").strip()
    purpose = (body.purpose or "").strip()
    if body.command:
        parsed = extract_call_intent_and_target(body.command)
        if parsed:
            query = query or parsed["query"]
            purpose = parsed["purpose"] if body.purpose == "inform you about the latest CA360 project update" else purpose
    if not body.contact_id and not query:
        raise HTTPException(status_code=422, detail="Provide contact_id, query, or a natural-language command.")
    return prepare_call_from_contacts(query=query, purpose=purpose, contact_id=body.contact_id, client_id=body.client_id)


@router.post("/api/whatsapp/calls/{session_id}/permission-request")
def request_whatsapp_call_permission(session_id: str, body: PermissionRequestBody):
    """Send a real Meta WhatsApp call_permission_request message to the verified contact number."""
    db.ensure_initialized()
    session = db.get_whatsapp_call_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="WhatsApp call session not found")
    res = send_call_permission_request(
        to_e164=session["phone_e164"],
        body_text=body.body_text,
        template_name=body.template_name,
        language_code=body.language_code,
    )
    if res["ok"]:
        db.upsert_whatsapp_call_permission(
            session["phone_e164"],
            "PENDING_TEMPLATE" if body.template_name else "PERMISSION_REQUESTED",
            last_request_id=res.get("request_id") or "",
        )
        session = db.update_whatsapp_call_session(
            session_id,
            {"permission_status": "PERMISSION_REQUESTED", "error_code": None, "error_message": None},
        )
    else:
        session = db.update_whatsapp_call_session(
            session_id,
            {"permission_status": res["status"], "error_code": res["error_code"], "error_message": res["error_message"]},
        )
    return {"result": res, "session": session}


@router.post("/api/whatsapp/calls/{session_id}/authorize")
def authorize_and_initiate_whatsapp_call(session_id: str, body: AuthorizeCallRequest):
    """Record explicit human authorization and initiate real Meta Cloud API call ONLY when all prerequisites pass."""
    db.ensure_initialized()
    session = db.get_whatsapp_call_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="WhatsApp call session not found")

    if not body.authorize:
        updated = db.update_whatsapp_call_session(
            session_id,
            {
                "authorization_status": "CANCELLED",
                "authorized_by": body.authorized_by,
                "authorized_at": db.now_str(),
                "status": "CANCELLED",
            },
        )
        return {"initiated": False, "session": updated, "whatsapp": get_whatsapp_calling_status()}

    perm = db.get_whatsapp_call_permission(session["phone_e164"])
    init_res = initiate_whatsapp_call(
        to_e164=session["phone_e164"],
        sdp_offer=body.sdp_offer,
        permission_state=perm["permission_state"],
        opaque_data=session_id,
        recipient_wa_id=session.get("whatsapp_id") or None,
    )
    updated = db.update_whatsapp_call_session(
        session_id,
        {
            "authorization_status": "AUTHORIZED",
            "authorized_by": body.authorized_by,
            "authorized_at": db.now_str(),
            "permission_status": perm["permission_state"],
            "provider_call_id": init_res.get("provider_call_id"),
            "status": init_res["status"],
            "error_code": init_res.get("error_code"),
            "error_message": init_res.get("error_message"),
        },
    )
    db.add_audit_log(
        session.get("client_id") or "global",
        "CA360 WhatsApp Caller",
        f"WHATSAPP_CALL_{init_res['status']}",
        perm["permission_state"],
        init_res.get("error_message") or f"Meta call ID: {init_res.get('provider_call_id')}",
        related_record_id=session_id,
    )
    return {
        "initiated": bool(init_res["ok"]),
        "result": init_res,
        "session": updated,
        "whatsapp": get_whatsapp_calling_status(),
    }


@router.post("/api/whatsapp/calls/{session_id}/turn")
def handle_live_whatsapp_call_turn(session_id: str, body: CallTurnRequest):
    """Process an actual transcribed recipient utterance via Gemini + ElevenLabs and append to transcript."""
    db.ensure_initialized()
    session = db.get_whatsapp_call_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="WhatsApp call session not found")
    transcript: List[Dict[str, str]] = list(session.get("transcript") or [])
    if not transcript and session.get("intro_script"):
        transcript.append({"speaker": "assistant", "text": session["intro_script"], "at": db.now_str()})
    transcript.append({"speaker": "recipient", "text": body.recipient_text.strip(), "at": db.now_str()})
    reply_text, mode_info, audio_generated = generate_live_call_reply(
        contact_name=session["contact_name"],
        purpose=session["purpose"],
        transcript=transcript,
        recipient_utterance=body.recipient_text.strip(),
    )
    transcript.append({"speaker": "assistant", "text": reply_text, "at": db.now_str()})
    updated = db.update_whatsapp_call_session(session_id, {"transcript_json": json.dumps(transcript)})
    return {
        "reply": reply_text,
        "engine_status": mode_info,
        "elevenlabs_audio_ready": audio_generated,
        "session": updated,
    }


@router.post("/api/whatsapp/calls/{session_id}/complete")
def complete_whatsapp_call(session_id: str, body: CallCompleteRequest):
    """Close session, optionally terminate live Meta call, and generate factual post-call summary."""
    db.ensure_initialized()
    session = db.get_whatsapp_call_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="WhatsApp call session not found")
    term_result = None
    if session.get("provider_call_id"):
        term_result = terminate_whatsapp_call(session["provider_call_id"])
    final_status = body.final_status.strip().upper()
    summary = summarize_completed_call(
        contact_name=session["contact_name"],
        purpose=session["purpose"],
        status=final_status,
        transcript=session.get("transcript") or [],
    )
    updated = db.update_whatsapp_call_session(session_id, {"status": final_status, "summary": summary})
    return {"session": updated, "terminate_result": term_result}


@router.get("/api/whatsapp/calls")
def list_whatsapp_calls(limit: int = Query(50, ge=1, le=200)):
    db.ensure_initialized()
    return {"calls": db.list_whatsapp_call_sessions(limit=limit), "whatsapp": get_whatsapp_calling_status()}


@router.get("/api/whatsapp/calls/{session_id}")
def get_whatsapp_call(session_id: str):
    db.ensure_initialized()
    session = db.get_whatsapp_call_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="WhatsApp call session not found")
    return {"session": session}


@router.get("/api/whatsapp/webhook")
def verify_whatsapp_webhook(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
):
    """Official Meta webhook challenge verification endpoint."""
    expected = provider_setting("WHATSAPP_WEBHOOK_VERIFY_TOKEN")
    if not expected:
        raise HTTPException(status_code=503, detail="WHATSAPP_WEBHOOK_VERIFY_TOKEN is not configured.")
    if hub_mode == "subscribe" and hub_verify_token == expected and hub_challenge is not None:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed.")


@router.post("/api/whatsapp/webhook")
async def receive_whatsapp_webhook(request: Request):
    """Receive real Meta WhatsApp call lifecycle and call_permission_reply webhooks."""
    db.ensure_initialized()
    app_secret = provider_setting("WHATSAPP_APP_SECRET")
    if not app_secret:
        raise HTTPException(status_code=503, detail="Signed webhook integration is disabled.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 1024 * 1024:
            raise HTTPException(status_code=413, detail="Webhook payload too large.")
        data.extend(chunk)
    raw_body = bytes(data)
    sig = request.headers.get("X-Hub-Signature-256", "")
    if not verify_meta_webhook_signature(raw_body, sig):
        raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256 webhook signature.")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook payload.")

    parsed = parse_whatsapp_webhook_events(payload)
    ts = db.now_str()
    updated_calls = 0
    updated_permissions = 0

    for pe in parsed["permission_events"]:
        db.upsert_whatsapp_call_permission(
            pe["phone_e164"],
            pe["permission_state"],
            expires_at=pe["expires_at"],
        )
        updated_permissions += 1

    for ce in parsed["call_events"]:
        sess = db.get_whatsapp_call_session_by_provider_id(ce["provider_call_id"])
        if sess:
            db.update_whatsapp_call_session(
                sess["id"],
                {"status": ce["mapped_status"], "last_webhook_at": ts},
            )
            updated_calls += 1

    return {
        "received": True,
        "updated_calls": updated_calls,
        "updated_permissions": updated_permissions,
    }
