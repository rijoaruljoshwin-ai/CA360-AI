"""AI Control Center, Client Intelligence, Email Automation, Consent, and Workflow routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.ai.call_automation import get_telephony_status
from app.ai.email_automation import (
    build_contextual_email_draft,
    get_email_provider_status,
    send_via_smtp_if_configured,
    summarize_inbound_email,
)
from app.ai.llm import is_elevenlabs_configured, is_gemini_configured
from app.ai.workflow_engine import execute_ai_workflow
from app.database import db

router = APIRouter()


class EmailDraftRequest(BaseModel):
    client_id: str = Field(min_length=1)
    period: Optional[str] = None
    to_email: Optional[str] = None
    purpose: str = Field(default="DOC_REMINDER", max_length=128)


class EmailDecisionRequest(BaseModel):
    decision: str = Field(min_length=4, max_length=16)  # APPROVE | REJECT
    reviewer: str = Field(default="Partner CA", max_length=128)
    reviewer_note: str = Field(default="", max_length=1000)


class EmailIngestRequest(BaseModel):
    client_id: str = Field(min_length=1)
    from_email: str = Field(min_length=3, max_length=255)
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=10000)
    period: Optional[str] = None


class CommPrefsUpdateRequest(BaseModel):
    email_consent: Optional[bool] = None
    call_consent: Optional[bool] = None
    whatsapp_consent: Optional[bool] = None
    preferred_language: Optional[str] = None
    preferred_channel: Optional[str] = None
    contact_phone: Optional[str] = None


class WorkflowToggleRequest(BaseModel):
    enabled: bool


class WorkflowRunRequest(BaseModel):
    client_id: str = Field(min_length=1)
    period: Optional[str] = None


@router.get("/api/ai/control-center")
def get_ai_control_center(client_id: Optional[str] = None):
    """Return real-time operational metrics powering the CA360 AI Control Center."""
    db.ensure_initialized()
    stats = db.get_jarvis_live_stats()
    calls = db.list_call_queue(client_id=client_id)
    emails = db.list_email_queue(client_id=client_id)
    workflows = db.list_ai_workflows()
    runs = db.list_workflow_runs(client_id=client_id, limit=25)
    feedback = db.list_ai_feedback(client_id=client_id, limit=25)
    activity = db.list_activity_logs(client_id=client_id, limit=25)

    outbound_emails = [e for e in emails if e["direction"] == "OUTBOUND"]
    inbound_emails = [e for e in emails if e["direction"] == "INBOUND"]
    completed_runs = [r for r in runs if r["status"] == "COMPLETED"]
    failed_runs = [r for r in runs if r["status"] == "FAILED"]
    human_handovers = [r for r in runs if r["status"] == "NEEDS_HUMAN_REVIEW"]

    return {
        "status": {
            "ai_assistant": "live_gemini" if is_gemini_configured() else "deterministic_rag",
            "elevenlabs_voice": "configured" if is_elevenlabs_configured() else "browser_tts_fallback",
            "database": "connected_sqlite",
            "telephony": get_telephony_status(),
            "email": get_email_provider_status(),
        },
        "metrics": {
            **stats,
            "total_interactions": len(calls) + len(emails) + len(feedback),
            "automated_calls_total": len(calls),
            "calls_pending_approval": sum(1 for c in calls if c["status"] == "PENDING_APPROVAL"),
            "calls_ready_for_dialer": sum(1 for c in calls if c["status"] == "READY_FOR_DIALER"),
            "emails_sent": sum(1 for e in outbound_emails if e["status"] == "SENT_SMTP"),
            "emails_pending_approval": sum(1 for e in outbound_emails if e["status"] == "PENDING_APPROVAL"),
            "emails_approved_ready": sum(1 for e in outbound_emails if e["status"] == "APPROVED_READY"),
            "emails_received": len(inbound_emails),
            "completed_workflows": len(completed_runs),
            "failed_workflows": len(failed_runs),
            "human_handovers": len(human_handovers) + stats["pending_reviews"],
            "feedback_count": len(feedback),
        },
        "workflows": workflows,
        "recent_runs": runs[:10],
        "recent_calls": calls[:10],
        "recent_emails": emails[:10],
        "recent_activity": activity[:15],
    }


@router.get("/api/ai/clients/{client_id}/intelligence")
def get_client_intelligence(client_id: str, period: Optional[str] = None):
    """Return unified Client Intelligence profile aggregating financial, doc, and communication history."""
    db.ensure_initialized()
    client = db.get_client(client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    target_period = period or client["financial_period"]
    missing = db.get_missing_documents_summary(client_id, period=target_period)
    recs = db.list_reconciliation_runs(client_id=client_id, period=target_period)
    if not recs:
        recs = db.list_reconciliation_runs(client_id=client_id)
    return {
        "client": client,
        "period": target_period,
        "comm_prefs": db.get_client_comm_prefs(client_id),
        "reconciliation_latest": recs[0] if recs else None,
        "findings": db.list_findings(client_id=client_id, period=target_period),
        "documents": db.list_documents(client_id=client_id, period=target_period),
        "missing_documents": missing.get("missing_documents", []),
        "tasks": db.list_tasks(client_id=client_id),
        "reviews": db.list_reviews(client_id=client_id),
        "calls": db.list_call_queue(client_id=client_id),
        "emails": db.list_email_queue(client_id=client_id),
        "workflow_runs": db.list_workflow_runs(client_id=client_id, limit=15),
        "trained_rules": db.list_jarvis_knowledge(client_id=client_id, include_firm=False),
        "activity": db.list_activity_logs(client_id=client_id, limit=20),
    }


@router.get("/api/ai/clients/{client_id}/comm-prefs")
def get_comm_prefs(client_id: str):
    db.ensure_initialized()
    if not db.get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    return {"comm_prefs": db.get_client_comm_prefs(client_id)}


@router.patch("/api/ai/clients/{client_id}/comm-prefs")
def update_comm_prefs(client_id: str, body: CommPrefsUpdateRequest):
    db.ensure_initialized()
    if not db.get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    updated = db.upsert_client_comm_prefs(client_id, body.model_dump(exclude_none=True))
    return {"comm_prefs": updated}


@router.get("/api/ai/emails")
def list_emails(client_id: Optional[str] = None, direction: Optional[str] = None, status: Optional[str] = None):
    db.ensure_initialized()
    return {
        "emails": db.list_email_queue(client_id=client_id, direction=direction, status=status),
        "provider": get_email_provider_status(),
    }


@router.post("/api/ai/emails/draft")
def draft_email(body: EmailDraftRequest):
    db.ensure_initialized()
    client = db.get_client(body.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    target_period = body.period or client["financial_period"]
    findings = db.list_findings(client_id=body.client_id, period=target_period)
    evidence = [
        {
            "finding_id": f["finding_id"],
            "invoice_id": f.get("invoice_id") or "",
            "books_value": f.get("original_value"),
            "gstr2b_value": f.get("compared_value"),
            "difference": None
            if f.get("original_value") is None or f.get("compared_value") is None
            else f"{abs(float(f['original_value']) - float(f['compared_value'])):.2f}",
        }
        for f in findings[:10]
    ]
    missing = db.get_missing_documents_summary(body.client_id, period=target_period).get("missing_documents", [])
    subject, email_body = build_contextual_email_draft(client["name"], target_period, body.purpose, evidence, missing)
    prov = get_email_provider_status()
    item = db.create_email_item(
        {
            "client_id": body.client_id,
            "period": target_period,
            "direction": "OUTBOUND",
            "to_email": (body.to_email or client.get("contact_email") or "").strip(),
            "subject": subject,
            "body": email_body,
            "purpose": body.purpose,
            "evidence_ids": [e["finding_id"] for e in evidence],
            "provider_status": prov["status"],
        }
    )
    return {"email": item, "provider": prov}


@router.post("/api/ai/emails/{email_id}/decision")
def decide_email(email_id: str, body: EmailDecisionRequest):
    db.ensure_initialized()
    prov = get_email_provider_status()
    items = db.list_email_queue()
    target = next((e for e in items if e["id"] == email_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Email item not found")
    sent = False
    prov_status = prov["status"]
    if body.decision.strip().upper() == "APPROVE" and prov["provider"] == "smtp":
        sent, prov_status = send_via_smtp_if_configured(target["to_email"], target["subject"], target["body"])
    try:
        updated = db.decide_email_item(
            email_id=email_id,
            decision=body.decision,
            reviewer=body.reviewer,
            reviewer_note=body.reviewer_note,
            provider_status=prov_status,
            sent=sent,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"email": updated, "provider": prov, "sent_live": sent}


@router.post("/api/ai/emails/ingest")
def ingest_inbound_email(body: EmailIngestRequest):
    db.ensure_initialized()
    client = db.get_client(body.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    target_period = body.period or client["financial_period"]
    summary = summarize_inbound_email(body.subject, body.body)
    item = db.create_email_item(
        {
            "client_id": body.client_id,
            "period": target_period,
            "direction": "INBOUND",
            "from_email": body.from_email,
            "subject": body.subject,
            "body": body.body,
            "summary": summary,
            "purpose": "INBOUND_ENQUIRY",
            "status": "RECEIVED",
            "provider_status": "webhook_or_manual_ingest",
        }
    )
    return {"email": item}


@router.get("/api/ai/workflows")
def get_workflows(client_id: Optional[str] = None):
    db.ensure_initialized()
    return {
        "workflows": db.list_ai_workflows(),
        "runs": db.list_workflow_runs(client_id=client_id, limit=30),
    }


@router.patch("/api/ai/workflows/{workflow_id}")
def toggle_workflow(workflow_id: str, body: WorkflowToggleRequest):
    db.ensure_initialized()
    updated = db.set_ai_workflow_enabled(workflow_id, body.enabled)
    if not updated:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"workflow": updated}


@router.post("/api/ai/workflows/{workflow_id}/run")
def run_workflow(workflow_id: str, body: WorkflowRunRequest):
    db.ensure_initialized()
    try:
        run = execute_ai_workflow(workflow_id=workflow_id, client_id=body.client_id, period=body.period or "")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"run": run}
