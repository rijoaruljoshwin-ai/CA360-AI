"""Official Meta WhatsApp Business Cloud Calling API integration & live AI voice turn engine.

STRICT POLICY:
- Uses real Graph API endpoints (`POST /{phone_number_id}/messages` & `POST /{phone_number_id}/calls`).
- Never opens wa.me links as a substitute for calling, never simulates connected calls,
  and never fabricates SDP offers, provider call IDs, or transcripts.
- WhatsApp Business API does NOT expose personal phone contacts.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.ai.communication_policy import provider_setting

import httpx

from app.ai.llm import generate_gemini_response, is_elevenlabs_configured, is_gemini_configured, synthesize_elevenlabs_speech

DEFAULT_GRAPH_VERSION = "v22.0"


def _ipv4_client(timeout: httpx.Timeout) -> httpx.Client:
    return httpx.Client(timeout=timeout, transport=httpx.HTTPTransport(local_address="0.0.0.0"))


def _wa_env() -> Dict[str, str]:
    return {
        "access_token": provider_setting("WHATSAPP_ACCESS_TOKEN"),
        "phone_number_id": provider_setting("WHATSAPP_PHONE_NUMBER_ID"),
        "waba_id": provider_setting("WHATSAPP_BUSINESS_ACCOUNT_ID"),
        "app_secret": provider_setting("WHATSAPP_APP_SECRET"),
        "verify_token": provider_setting("WHATSAPP_WEBHOOK_VERIFY_TOKEN"),
        "api_version": (os.getenv("WHATSAPP_API_VERSION") or DEFAULT_GRAPH_VERSION).strip(),
        "media_bridge_url": provider_setting("WHATSAPP_MEDIA_BRIDGE_URL"),
    }


def get_whatsapp_calling_status() -> Dict[str, Any]:
    """Honestly report WhatsApp Business Calling API and WebRTC media-bridge readiness."""
    env = _wa_env()
    missing: List[str] = []
    if not env["access_token"]:
        missing.append("WHATSAPP_ACCESS_TOKEN")
    if not env["phone_number_id"]:
        missing.append("WHATSAPP_PHONE_NUMBER_ID")
    configured = not missing
    return {
        "provider": "whatsapp_cloud_api",
        "api_version": env["api_version"],
        "configured": configured,
        "media_bridge_configured": bool(env["media_bridge_url"]),
        "webhook_verify_configured": bool(env["verify_token"]),
        "webhook_signature_configured": bool(env["app_secret"]),
        "template_api_configured": bool(env["waba_id"]),
        "gemini_ready": is_gemini_configured(),
        "elevenlabs_ready": is_elevenlabs_configured(),
        "missing_env": missing,
        "status": (
            "whatsapp_ready_with_bridge"
            if (configured and env["media_bridge_url"])
            else ("whatsapp_signaling_only_no_media_bridge" if configured else "whatsapp_unconfigured")
        ),
        "limitations": [
            "WhatsApp Business API does not expose personal phone contacts.",
            "Requires a phone number registered on Meta WhatsApp Cloud API (not the mobile/desktop WhatsApp Business App).",
            "Outbound business-initiated calls require recipient call permission (call_permission_request); otherwise Meta returns Error 138006.",
            "Live two-way AI voice requires a WebRTC media bridge supplying a real SDP offer (session.sdp_type='offer').",
        ],
    }


def normalize_sdp_for_meta(sdp: str) -> str:
    """Normalize SDP fingerprint hashes to uppercase SHA-256 per Meta Cloud API parser strictness."""
    lines: List[str] = []
    for raw in (sdp or "").replace("\r\n", "\n").splitlines():
        if raw.lower().startswith("a=fingerprint:"):
            parts = raw.split(" ", 1)
            if len(parts) == 2:
                algo = parts[0].split(":", 1)[1].upper()
                fp = parts[1].upper()
                lines.append(f"a=fingerprint:{algo} {fp}")
                continue
        lines.append(raw)
    return "\r\n".join(lines).strip() + "\r\n"


def _graph_url(path: str) -> str:
    env = _wa_env()
    return f"https://graph.facebook.com/{env['api_version']}/{path.lstrip('/')}"


def _meta_digits(phone_e164: str) -> str:
    return re.sub(r"[^0-9]", "", phone_e164 or "")


def send_call_permission_request(
    to_e164: str,
    body_text: str,
    template_name: Optional[str] = None,
    language_code: str = "en_US",
) -> Dict[str, Any]:
    """Send a real Meta WhatsApp call_permission_request (interactive inside 24h or approved template outside)."""
    env = _wa_env()
    if not env["access_token"] or not env["phone_number_id"]:
        return {
            "ok": False,
            "status": "BLOCKED_UNCONFIGURED",
            "error_code": "whatsapp_unconfigured",
            "error_message": "WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID must be configured on the backend.",
            "request_id": None,
        }

    to_digits = _meta_digits(to_e164)
    if template_name:
        payload: Dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "template",
            "template": {
                "name": template_name.strip(),
                "language": {"code": language_code},
            },
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_digits,
            "type": "interactive",
            "interactive": {
                "type": "call_permission_request",
                "action": {"name": "call_permission_request"},
                "body": {"text": (body_text or "May CA360 AI Assistant call you on WhatsApp?").strip()[:1024]},
            },
        }

    try:
        with _ipv4_client(httpx.Timeout(15.0, connect=6.0)) as client:
            resp = client.post(
                _graph_url(f"{env['phone_number_id']}/messages"),
                headers={
                    "Authorization": f"Bearer {env['access_token']}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        data = resp.json() if resp.content else {}
        if resp.status_code in (200, 201) and (data.get("messages") or []):
            msg_id = str(data["messages"][0].get("id") or "")
            return {
                "ok": True,
                "status": "PERMISSION_REQUESTED",
                "request_id": msg_id or None,
                "error_code": None,
                "error_message": None,
            }
        err = data.get("error") or {}
        return {
            "ok": False,
            "status": "PERMISSION_REQUEST_FAILED",
            "request_id": None,
            "error_code": str(err.get("code") or resp.status_code),
            "error_message": str(err.get("message") or f"Meta API HTTP {resp.status_code}"),
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "PERMISSION_REQUEST_FAILED",
            "request_id": None,
            "error_code": type(exc).__name__,
            "error_message": f"Unable to reach Meta Graph API ({type(exc).__name__}).",
        }


def initiate_whatsapp_call(
    to_e164: str,
    sdp_offer: str,
    permission_state: str,
    opaque_data: str = "",
    recipient_wa_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Initiate a genuine Meta Cloud API WhatsApp voice call (never simulates ringing/connected)."""
    env = _wa_env()
    if not env["access_token"] or not env["phone_number_id"]:
        return {
            "ok": False,
            "status": "INITIATION_BLOCKED_UNCONFIGURED",
            "provider_call_id": None,
            "error_code": "whatsapp_unconfigured",
            "error_message": "WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are not configured on the backend.",
        }

    if permission_state not in ("GRANTED_TEMP", "GRANTED_PERMANENT"):
        return {
            "ok": False,
            "status": "PERMISSION_REQUIRED",
            "provider_call_id": None,
            "error_code": "138006",
            "error_message": (
                "Recipient WhatsApp call permission is not granted (Meta Error 138006 guard). "
                "Send a call_permission_request first and wait for recipient approval webhook."
            ),
        }

    cleaned_sdp = (sdp_offer or "").strip()
    if not cleaned_sdp or "v=0" not in cleaned_sdp:
        return {
            "ok": False,
            "status": "INITIATION_BLOCKED_NO_SDP",
            "provider_call_id": None,
            "error_code": "missing_webrtc_sdp_offer",
            "error_message": (
                "Meta WhatsApp Business Calling API requires a real WebRTC SDP offer (session.sdp_type='offer') "
                "generated by an active media bridge. No SDP offer was provided, so no call was placed."
            ),
        }

    payload: Dict[str, Any] = {
        "messaging_product": "whatsapp",
        "to": _meta_digits(to_e164),
        "action": "connect",
        "session": {
            "sdp_type": "offer",
            "sdp": normalize_sdp_for_meta(cleaned_sdp),
        },
    }
    if recipient_wa_id:
        payload["recipient"] = recipient_wa_id.strip()
    if opaque_data:
        payload["biz_opaque_callback_data"] = opaque_data.strip()[:512]

    try:
        with _ipv4_client(httpx.Timeout(15.0, connect=6.0)) as client:
            resp = client.post(
                _graph_url(f"{env['phone_number_id']}/calls"),
                headers={
                    "Authorization": f"Bearer {env['access_token']}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        data = resp.json() if resp.content else {}
        calls = data.get("calls") or []
        call_id = str(calls[0].get("id") or "") if calls else ""
        if resp.status_code in (200, 201) and call_id:
            return {
                "ok": True,
                "status": "RINGING",
                "provider_call_id": call_id,
                "error_code": None,
                "error_message": None,
            }
        err = data.get("error") or {}
        return {
            "ok": False,
            "status": "INITIATION_FAILED",
            "provider_call_id": None,
            "error_code": str(err.get("code") or resp.status_code),
            "error_message": str(err.get("message") or f"Meta Calls API HTTP {resp.status_code} (no call ID returned)"),
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "INITIATION_FAILED",
            "provider_call_id": None,
            "error_code": type(exc).__name__,
            "error_message": f"Unable to reach Meta Calls API ({type(exc).__name__}).",
        }


def terminate_whatsapp_call(provider_call_id: str) -> Dict[str, Any]:
    """Terminate an active Meta Cloud API WhatsApp call by provider call ID."""
    env = _wa_env()
    if not env["access_token"] or not env["phone_number_id"] or not provider_call_id:
        return {"ok": False, "error": "Missing WhatsApp credentials or provider_call_id."}
    try:
        with _ipv4_client(httpx.Timeout(12.0, connect=5.0)) as client:
            resp = client.post(
                _graph_url(f"{env['phone_number_id']}/calls"),
                headers={
                    "Authorization": f"Bearer {env['access_token']}",
                    "Content-Type": "application/json",
                },
                json={
                    "messaging_product": "whatsapp",
                    "call_id": provider_call_id,
                    "action": "terminate",
                },
            )
        return {"ok": resp.status_code in (200, 201), "http_status": resp.status_code}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def verify_meta_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
    """Verify Meta X-Hub-Signature-256 HMAC signature when WHATSAPP_APP_SECRET is configured."""
    secret = _wa_env()["app_secret"]
    if not secret:
        # Reject silently? No — callers check get_whatsapp_calling_status()["webhook_signature_configured"].
        return False
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature_header.split("sha256=", 1)[1].strip()
    return hmac.compare_digest(expected, provided)


def parse_whatsapp_webhook_events(payload: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Extract call lifecycle events and call_permission_reply updates from Meta webhook payloads."""
    call_events: List[Dict[str, Any]] = []
    permission_events: List[Dict[str, Any]] = []

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            # Call lifecycle updates
            for call in value.get("calls") or []:
                call_id = str(call.get("id") or "")
                event = str(call.get("event") or call.get("status") or "").lower()
                if not call_id:
                    continue
                status_map = {
                    "ringing": "RINGING",
                    "accepted": "CONNECTED",
                    "connect": "CONNECTED",
                    "connected": "CONNECTED",
                    "terminate": "TERMINATED",
                    "terminated": "TERMINATED",
                    "completed": "COMPLETED",
                    "reject": "REJECTED",
                    "rejected": "REJECTED",
                    "failed": "INITIATION_FAILED",
                }
                call_events.append(
                    {
                        "provider_call_id": call_id,
                        "raw_event": event,
                        "mapped_status": status_map.get(event, event.upper() or "UPDATED"),
                        "to": str(call.get("to") or ""),
                        "from": str(call.get("from") or ""),
                    }
                )
            # Interactive call_permission_reply messages
            for msg in value.get("messages") or []:
                interactive = msg.get("interactive") or {}
                if interactive.get("type") == "call_permission_reply":
                    reply = interactive.get("call_permission_reply") or {}
                    from_num = str(msg.get("from") or "")
                    response = str(reply.get("response") or "").lower()
                    is_perm = bool(reply.get("is_permanent"))
                    if response == "accept":
                        state = "GRANTED_PERMANENT" if is_perm else "GRANTED_TEMP"
                        expires_at = (
                            None
                            if is_perm
                            else (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
                        )
                    elif response in ("reject", "deny"):
                        state = "DENIED"
                        expires_at = None
                    elif response == "revoke":
                        state = "REVOKED"
                        expires_at = None
                    else:
                        state = "UNKNOWN"
                        expires_at = None
                    if from_num:
                        permission_events.append(
                            {
                                "phone_e164": from_num if from_num.startswith("+") else f"+{from_num}",
                                "permission_state": state,
                                "expires_at": expires_at,
                                "response": response,
                            }
                        )
    return {"call_events": call_events, "permission_events": permission_events}


def build_call_intro_script(contact_name: str, purpose: str) -> str:
    """Build exact AI-disclosed WhatsApp call introduction using the actual resolved contact name."""
    cleaned_purpose = (purpose or "share an update on the CA360 project").strip().rstrip(".")
    return (
        f"Hello, am I speaking with {contact_name}?\n\n"
        "I'm CA360 AI Assistant, calling on behalf of the CA360 project team.\n\n"
        f"I'm calling to inform you that {cleaned_purpose}. Do you have any questions or requirements?"
    )


def generate_live_call_reply(
    contact_name: str,
    purpose: str,
    transcript: List[Dict[str, str]],
    recipient_utterance: str,
) -> Tuple[str, str, bool]:
    """Generate a dynamic AI voice response grounded in actual call transcript (Gemini + ElevenLabs status)."""
    recent_turns = "\n".join(f"{t.get('speaker', 'unknown')}: {t.get('text', '')}" for t in transcript[-8:])
    prompt = (
        "You are CA360 AI Assistant on a live WhatsApp voice call on behalf of the CA360 project team.\n"
        "Keep replies concise (1-3 spoken sentences), warm, clear, and strictly factual. "
        "Never pretend to be a human CA, never invent financial data, deadlines, or approvals.\n"
        f"Recipient: {contact_name}\n"
        f"Purpose of call: {purpose}\n"
        f"Recent transcript:\n{recent_turns}\n"
        f"Recipient just said: {recipient_utterance}\n"
        "Reply naturally to the recipient:"
    )
    reply = generate_gemini_response(prompt)
    mode = "live_gemini"
    if not reply:
        ul = (recipient_utterance or "").lower()
        if any(w in ul for w in ("bye", "thank", "done", "no question", "nothing")):
            reply = f"Thank you for your time, {contact_name}. I will pass your confirmation to the CA360 team. Have a great day!"
        else:
            reply = (
                f"Got it, {contact_name}. I have noted your update regarding {purpose} "
                "and will share it with the CA360 team for follow-up. Is there anything else I should record?"
            )
        mode = "deterministic_fallback"

    audio_bytes, tts_status = synthesize_elevenlabs_speech(reply)
    return reply, f"{mode}|{tts_status}", bool(audio_bytes)


def summarize_completed_call(contact_name: str, purpose: str, status: str, transcript: List[Dict[str, str]]) -> str:
    """Summarize only actual recorded call transcript turns (never invents outcomes)."""
    if not transcript:
        return f"Call session for {contact_name} ended with status {status}. No live audio transcript was recorded."
    joined = "\n".join(f"{t.get('speaker')}: {t.get('text')}" for t in transcript)
    prompt = (
        f"Summarize this actual WhatsApp AI call transcript with {contact_name} (purpose: {purpose}, status: {status}) "
        f"in 2-3 factual bullet points without inventing anything:\n{joined}"
    )
    summary = generate_gemini_response(prompt)
    if summary:
        return summary
    recip_turns = [t.get("text", "") for t in transcript if t.get("speaker") == "recipient"]
    last_reply = recip_turns[-1] if recip_turns else "No recipient reply recorded."
    return f"Status: {status}. Purpose: {purpose}. Recorded turns: {len(transcript)}. Last recipient note: {last_reply}"
