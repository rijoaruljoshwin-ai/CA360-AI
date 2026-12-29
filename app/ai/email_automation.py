"""Provider-independent email automation engine (drafts, honest SMTP/Gmail status, inbound logging)."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import Any, Dict, List, Tuple

from app.ai.communication_policy import provider_setting


def get_email_provider_status() -> Dict[str, Any]:
    """Honestly report whether SMTP or Gmail API credentials are configured."""
    smtp_host = provider_setting("SMTP_HOST")
    smtp_user = provider_setting("SMTP_USER")
    smtp_pass = provider_setting("SMTP_PASSWORD")
    gmail_creds = provider_setting("GMAIL_CREDENTIALS_JSON")
    if smtp_host and smtp_user and smtp_pass:
        return {"configured": True, "provider": "smtp", "status": "smtp_configured"}
    if gmail_creds:
        return {"configured": True, "provider": "gmail_api", "status": "gmail_configured"}
    return {
        "configured": False,
        "provider": None,
        "status": "email_unconfigured",
        "note": "No SMTP/Gmail credentials configured. Approved emails stay in APPROVED_READY (demo-safe).",
    }


def build_contextual_email_draft(
    client_name: str,
    period: str,
    purpose: str,
    evidence: List[Dict[str, Any]],
    missing_docs: List[str],
) -> Tuple[str, str]:
    """Generate a personalized, DB-grounded email subject and body (always draft pending CA review)."""
    clean_purpose = (purpose or "DOC_REMINDER").upper()

    if clean_purpose == "ONBOARDING_WELCOME":
        subject = f"Welcome to CA360 AI Practice — Onboarding Checklist ({period})"
        body = (
            f"Dear {client_name} Team,\n\n"
            f"Welcome aboard! We have set up your {period} compliance workspace.\n"
            f"Initial pending checklist items: {', '.join(missing_docs) if missing_docs else 'None currently pending'}.\n\n"
            "Kindly share the requested documents at your convenience or let us know a good time for a brief onboarding call.\n\n"
            "Regards,\nEngagement Team — CA360 AI\n\n"
            "[AI-generated draft — Partner CA approval required before sending.]"
        )
        return subject, body

    if clean_purpose in ("GST_EXCEPTION_FOLLOWUP", "PAYMENT_FOLLOWUP"):
        lines = []
        for ev in evidence[:6]:
            inv = ev.get("invoice_id") or ev.get("finding_id") or "Invoice"
            books = ev.get("books_value")
            g2b = ev.get("gstr2b_value")
            if g2b is None:
                lines.append(f"- {inv}: Books INR {books} (Missing in GSTR-2B)")
            else:
                lines.append(f"- {inv}: Books INR {books} vs GSTR-2B INR {g2b} (Diff: INR {ev.get('difference')})")
        detail = "\n".join(lines) if lines else "- Current reconciliation exceptions pending verification."
        subject = f"Action Requested: GST Reconciliation & Invoice Clarification ({period})"
        body = (
            f"Dear {client_name} Team,\n\n"
            f"During review of your {period} records, we identified the following item(s) requiring supporting documentation:\n"
            f"{detail}\n\n"
            "Please share the original tax invoice(s), supplier confirmation, or credit/debit notes so our CA team can complete verification.\n\n"
            "Regards,\nEngagement Team — CA360 AI\n\n"
            "[AI-generated draft — Partner CA approval required before sending.]"
        )
        return subject, body

    docs_list = "\n".join(f"- {d}" for d in missing_docs[:8]) if missing_docs else "- Confirm current period records are complete."
    subject = f"Friendly Reminder: Pending Documents for {period}"
    body = (
        f"Dear {client_name} Team,\n\n"
        f"We are preparing your {period} compliance review. The following checklist document(s) are currently pending:\n"
        f"{docs_list}\n\n"
        "Please upload or reply with the documents when convenient.\n\n"
        "Regards,\nEngagement Team — CA360 AI\n\n"
        "[AI-generated draft — Partner CA approval required before sending.]"
    )
    return subject, body


def summarize_inbound_email(subject: str, body: str) -> str:
    """Produce a concise, deterministic summary of an incoming client email without inventing facts."""
    snippet = " ".join((body or "").strip().split())[:220]
    if len((body or "").strip()) > 220:
        snippet += "..."
    return f"Subject: {(subject or 'No subject').strip()} | Summary: {snippet or 'Empty body'}"


def send_via_smtp_if_configured(to_email: str, subject: str, body: str) -> Tuple[bool, str]:
    """Attempt real SMTP delivery ONLY when explicit SMTP_* env vars are configured."""
    status = get_email_provider_status()
    if status["provider"] != "smtp":
        return False, status["status"]
    if not to_email:
        return False, "missing_recipient_email"
    host = os.environ["SMTP_HOST"].strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"].strip()
    password = os.environ["SMTP_PASSWORD"].strip()
    from_addr = (os.getenv("SMTP_FROM") or user).strip()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_email
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.starttls()
            server.login(user, password)
            server.send_message(msg)
        return True, "sent_smtp"
    except Exception as exc:
        return False, f"smtp_error:{type(exc).__name__}"
