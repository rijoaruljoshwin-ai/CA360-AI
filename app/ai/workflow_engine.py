"""Configurable Human-in-the-Loop CA workflow automation engine (Workflows A–E)."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List

from app.ai.call_automation import build_bilingual_call_script, get_telephony_status
from app.ai.email_automation import build_contextual_email_draft, get_email_provider_status
from app.database import db


def _collect_evidence(client_id: str, period: str) -> List[Dict[str, Any]]:
    findings = db.list_findings(client_id=client_id, period=period)
    if not findings:
        findings = db.list_findings(client_id=client_id)
    out: List[Dict[str, Any]] = []
    for f in findings[:15]:
        ov = f.get("original_value")
        cv = f.get("compared_value")
        diff = None
        if ov is not None and cv is not None:
            try:
                diff = f"{abs(float(ov) - float(cv)):.2f}"
            except Exception:
                diff = None
        out.append(
            {
                "finding_id": f["finding_id"],
                "invoice_id": f.get("invoice_id") or "",
                "status": f.get("category") or "OPEN",
                "books_value": ov,
                "gstr2b_value": cv,
                "difference": diff,
            }
        )
    return out


def execute_ai_workflow(workflow_id: str, client_id: str, period: str = "") -> Dict[str, Any]:
    """Execute a configured AI workflow safely (never auto-sends, auto-dials, or auto-files)."""
    workflows = db.list_ai_workflows()
    wf = next((w for w in workflows if w["id"] == workflow_id or w["code"] == workflow_id), None)
    if not wf:
        raise ValueError(f"Workflow '{workflow_id}' not found.")
    client = db.get_client(client_id)
    if not client:
        raise ValueError(f"Client '{client_id}' not found.")

    if not wf["enabled"]:
        return db.record_workflow_run(
            workflow_id=wf["id"],
            client_id=client_id,
            period=period or client["financial_period"],
            status="FAILED",
            summary=f"Workflow '{wf['name']}' is currently disabled.",
            actions_taken=[],
        )

    target_period = period or client["financial_period"]
    prefs = db.get_client_comm_prefs(client_id)
    missing = db.get_missing_documents_summary(client_id, period=target_period).get("missing_documents", [])
    evidence = _collect_evidence(client_id, target_period)
    email_status = get_email_provider_status()["status"]
    tel_status = get_telephony_status()["status"]
    actions_taken: List[Dict[str, Any]] = []
    code = wf["code"]

    if code == "WORKFLOW_A_NEW_CLIENT":
        if prefs["email_consent"]:
            subj, body = build_contextual_email_draft(client["name"], target_period, "ONBOARDING_WELCOME", evidence, missing)
            eml = db.create_email_item(
                {
                    "client_id": client_id,
                    "period": target_period,
                    "direction": "OUTBOUND",
                    "to_email": client.get("contact_email") or "",
                    "subject": subj,
                    "body": body,
                    "purpose": "ONBOARDING_WELCOME",
                    "provider_status": email_status,
                }
            )
            actions_taken.append({"action": "draft_welcome_email", "record_id": eml["id"], "status": eml["status"]})
        if prefs["call_consent"]:
            s_en, s_ta = build_bilingual_call_script(client["name"], target_period, evidence, missing, "ONBOARDING_CALL")
            call = db.create_call_queue_item(
                {
                    "client_id": client_id,
                    "period": target_period,
                    "contact_name": f"{client['name']} Onboarding Contact",
                    "phone_number": prefs["contact_phone"],
                    "purpose": "ONBOARDING_CALL",
                    "language": prefs["preferred_language"],
                    "script_en": s_en,
                    "script_ta": s_ta,
                    "provider_status": tel_status,
                }
            )
            actions_taken.append({"action": "queue_onboarding_call", "record_id": call["id"], "status": call["status"]})
        summary = f"Onboarding queued {len(actions_taken)} draft action(s) pending CA approval."
        run_status = "COMPLETED" if actions_taken else "SKIPPED_NO_CONSENT"

    elif code == "WORKFLOW_B_DOC_FOLLOWUP":
        if not missing:
            summary = "No missing checklist documents detected; no reminder needed."
            run_status = "COMPLETED"
        elif not prefs["email_consent"]:
            summary = "Client email consent is OFF; skipped outbound reminder draft."
            run_status = "SKIPPED_NO_CONSENT"
        else:
            subj, body = build_contextual_email_draft(client["name"], target_period, "DOC_REMINDER", evidence, missing)
            eml = db.create_email_item(
                {
                    "client_id": client_id,
                    "period": target_period,
                    "direction": "OUTBOUND",
                    "to_email": client.get("contact_email") or "",
                    "subject": subj,
                    "body": body,
                    "purpose": "DOC_REMINDER",
                    "evidence_ids": [e["finding_id"] for e in evidence],
                    "provider_status": email_status,
                }
            )
            actions_taken.append({"action": "draft_doc_reminder_email", "record_id": eml["id"], "status": eml["status"]})
            summary = f"Prepared document reminder draft ({len(missing)} missing doc(s))."
            run_status = "COMPLETED"

    elif code == "WORKFLOW_C_PAYMENT_FOLLOWUP":
        if not evidence:
            summary = "No open GST/invoice discrepancies found for follow-up."
            run_status = "COMPLETED"
        else:
            if prefs["email_consent"]:
                subj, body = build_contextual_email_draft(client["name"], target_period, "GST_EXCEPTION_FOLLOWUP", evidence, missing)
                eml = db.create_email_item(
                    {
                        "client_id": client_id,
                        "period": target_period,
                        "direction": "OUTBOUND",
                        "to_email": client.get("contact_email") or "",
                        "subject": subj,
                        "body": body,
                        "purpose": "GST_EXCEPTION_FOLLOWUP",
                        "evidence_ids": [e["finding_id"] for e in evidence],
                        "provider_status": email_status,
                    }
                )
                actions_taken.append({"action": "draft_exception_email", "record_id": eml["id"], "status": eml["status"]})
            if prefs["call_consent"]:
                s_en, s_ta = build_bilingual_call_script(client["name"], target_period, evidence, missing, "GST_DISCREPANCY_FOLLOWUP")
                call = db.create_call_queue_item(
                    {
                        "client_id": client_id,
                        "period": target_period,
                        "contact_name": f"{client['name']} Accounts Team",
                        "phone_number": prefs["contact_phone"],
                        "purpose": "GST_DISCREPANCY_FOLLOWUP",
                        "language": prefs["preferred_language"],
                        "script_en": s_en,
                        "script_ta": s_ta,
                        "evidence_ids": [e["finding_id"] for e in evidence],
                        "provider_status": tel_status,
                    }
                )
                actions_taken.append({"action": "queue_followup_call", "record_id": call["id"], "status": call["status"]})
            run_status = "COMPLETED" if actions_taken else "SKIPPED_NO_CONSENT"
            summary = f"Queued {len(actions_taken)} follow-up draft(s) for {len(evidence)} exception(s)."

    elif code == "WORKFLOW_D_CLIENT_ENQUIRY":
        summary = "Routed client enquiry to Partner CA review queue with current client context."
        actions_taken.append({"action": "flag_ca_review", "evidence_count": len(evidence)})
        run_status = "NEEDS_HUMAN_REVIEW"

    else:  # WORKFLOW_E_ACCOUNTING_REVIEW
        if missing or evidence:
            task_payload = {
                "id": f"t-{uuid.uuid4().hex[:8]}",
                "client_id": client_id,
                "title": f"Accounting Review: {client['name']} ({target_period})",
                "description": f"Incomplete items: {len(missing)} missing doc(s), {len(evidence)} open finding(s).",
                "assignee": client.get("staff") or "Priya Raghavan",
                "due_date": client.get("next_deadline") or "2026-12-31",
                "priority": "HIGH",
                "status": "TO_DO",
            }
            saved, created = db.create_task_idempotent(task_payload)
            actions_taken.append({"action": "flag_accountant_task", "record_id": saved["id"], "created": created})
            summary = f"{'Created' if created else 'Reused'} accountant review task {saved['id']}."
        else:
            summary = "Records look complete; no review escalation task needed."
        run_status = "COMPLETED"

    return db.record_workflow_run(
        workflow_id=wf["id"],
        client_id=client_id,
        period=target_period,
        status=run_status,
        summary=summary,
        actions_taken=actions_taken,
    )
