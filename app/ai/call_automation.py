"""Provider-independent outbound call script generator and CA-approval-gated dialer queue."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from app.ai.communication_policy import provider_setting


def get_telephony_status() -> Dict[str, Any]:
    """Honestly report whether an external telephony provider (Twilio / Exotel) is configured."""
    has_twilio = bool(provider_setting("TWILIO_ACCOUNT_SID") and provider_setting("TWILIO_AUTH_TOKEN"))
    has_exotel = bool(provider_setting("EXOTEL_SID") and provider_setting("EXOTEL_TOKEN"))
    if has_twilio:
        return {"configured": True, "provider": "twilio", "status": "twilio_configured"}
    if has_exotel:
        return {"configured": True, "provider": "exotel", "status": "exotel_configured"}
    return {
        "configured": False,
        "provider": None,
        "status": "telephony_unconfigured",
        "note": "No live PSTN provider configured. Approved calls stay queued in READY_FOR_DIALER.",
    }


def build_bilingual_call_script(
    client_name: str,
    period: str,
    evidence: List[Dict[str, Any]],
    missing_docs: List[str],
    purpose: str = "GST_DISCREPANCY_FOLLOWUP",
) -> Tuple[str, str]:
    """Generate grounded English and Tamil outbound follow-up call scripts strictly from live evidence."""
    inv_lines_en: List[str] = []
    inv_lines_ta: List[str] = []
    for ev in evidence[:4]:
        inv_id = ev.get("invoice_id") or ev.get("finding_id") or "Invoice"
        status = ev.get("status") or "EXCEPTION"
        books = ev.get("books_value")
        g2b = ev.get("gstr2b_value")
        if g2b is None:
            inv_lines_en.append(f"{inv_id} ({status}, books INR {books}, missing in GSTR-2B)")
            inv_lines_ta.append(f"{inv_id} (Books INR {books}, GSTR-2B-ல் விடுபட்டுள்ளது)")
        else:
            inv_lines_en.append(f"{inv_id} ({status}, books INR {books} vs GSTR-2B INR {g2b})")
            inv_lines_ta.append(f"{inv_id} (Books INR {books}, GSTR-2B INR {g2b})")

    items_en = "; ".join(inv_lines_en)
    items_ta = "; ".join(inv_lines_ta)
    docs_en = ", ".join(missing_docs[:4])
    docs_ta = ", ".join(missing_docs[:4])

    detail_en = []
    if items_en:
        detail_en.append(f"we noticed reconciliation item(s) requiring verification: {items_en}")
    if docs_en:
        detail_en.append(f"we are awaiting these pending document(s): {docs_en}")
    if not detail_en:
        detail_en.append("we are confirming receipt of your current period compliance records")

    detail_ta = []
    if items_ta:
        detail_ta.append(f"பின்வரும் invoice விவரங்களை சரிபார்க்க வேண்டியுள்ளது: {items_ta}")
    if docs_ta:
        detail_ta.append(f"பின்வரும் ஆவணங்கள் நிலுவையில் உள்ளன: {docs_ta}")
    if not detail_ta:
        detail_ta.append("தற்போதைய மாத ஆவணங்களின் நிலையை உறுதிப்படுத்த அழைக்கிறோம்")

    script_en = (
        f"Hello, this is a courtesy follow-up call from the CA firm for {client_name} regarding {period} "
        f"({purpose.replace('_', ' ').title()}). During review, {' and '.join(detail_en)}. "
        "Could you please share the updated documents or supplier confirmation at your earliest convenience? "
        "Thank you. [Draft script — Partner CA approval required before dialing.]"
    )
    script_ta = (
        f"வணக்கம். {client_name}-க்காக {period} காலகட்டம் தொடர்பாக CA அலுவலகத்திலிருந்து அழைக்கிறோம். "
        f"ஆய்வின் போது, {' மற்றும் '.join(detail_ta)}. "
        "தயவுசெய்து சம்பந்தப்பட்ட ஆவணங்களை விரைவில் பகிர முடியுமா? நன்றி. "
        "[வரைவு உரை — அழைக்கும் முன் Partner CA ஒப்புதல் அவசியம்.]"
    )
    return script_en, script_ta
