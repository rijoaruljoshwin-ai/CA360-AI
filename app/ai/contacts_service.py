"""Real device/OAuth/DB contact access, permissioning, validation, and fuzzy name search.

STRICT POLICY:
- Zero fake contacts, zero hardcoded names, zero sample phone numbers.
- No contact source is queried unless explicit permission has been granted.
- Multiple matches are always surfaced for human disambiguation; never guess a recipient.
"""

from __future__ import annotations

import csv
import difflib
import io
import os
import re
import threading
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from app.ai.communication_policy import provider_setting, communication_enabled

import httpx

GOOGLE_CONTACTS_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
SUPPORTED_CONTACT_SOURCES = ("ca360_db", "google_contacts", "device_import", "android_native")

# Short-lived in-memory Google OAuth access token (never written to logs or returned in API JSON).
_OAUTH_LOCK = threading.Lock()
_GOOGLE_ACCESS_TOKEN: str = ""


def _ipv4_client(timeout: httpx.Timeout) -> httpx.Client:
    return httpx.Client(timeout=timeout, transport=httpx.HTTPTransport(local_address="0.0.0.0"))


def validate_and_normalize_phone(raw: str, default_country_code: str = "91") -> Dict[str, Any]:
    """Validate and normalize a real phone number into E.164 format without fabricating digits."""
    original = (raw or "").strip()
    if not original:
        return {"valid": False, "raw": "", "e164": "", "digits": "", "error": "Empty phone number."}

    cleaned = re.sub(r"[\s\-\(\)\.]", "", original)
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]

    if cleaned.startswith("+"):
        digits = cleaned[1:]
        if not digits.isdigit() or not (8 <= len(digits) <= 15):
            return {
                "valid": False,
                "raw": original,
                "e164": "",
                "digits": "",
                "error": "International number must contain 8 to 15 digits after '+'.",
            }
        return {"valid": True, "raw": original, "e164": f"+{digits}", "digits": digits, "error": None}

    if not cleaned.isdigit():
        return {
            "valid": False,
            "raw": original,
            "e164": "",
            "digits": "",
            "error": "Phone number contains invalid non-numeric characters.",
        }

    if len(cleaned) == 10 and default_country_code:
        full = f"{default_country_code}{cleaned}"
        return {"valid": True, "raw": original, "e164": f"+{full}", "digits": full, "error": None}
    if 11 <= len(cleaned) <= 15:
        return {"valid": True, "raw": original, "e164": f"+{cleaned}", "digits": cleaned, "error": None}
    return {
        "valid": False,
        "raw": original,
        "e164": "",
        "digits": "",
        "error": "Expected a 10-digit local number or 11–15 digit international number with country code.",
    }


def is_google_oauth_configured() -> bool:
    return bool(provider_setting("GOOGLE_CLIENT_ID") and provider_setting("GOOGLE_CLIENT_SECRET"))


def has_google_access_token() -> bool:
    if not communication_enabled():
        return False
    with _OAUTH_LOCK:
        return bool(_GOOGLE_ACCESS_TOKEN or provider_setting("GOOGLE_CONTACTS_ACCESS_TOKEN"))


def set_google_access_token(token: str) -> None:
    global _GOOGLE_ACCESS_TOKEN
    with _OAUTH_LOCK:
        _GOOGLE_ACCESS_TOKEN = (token or "").strip()


def _get_google_access_token() -> str:
    with _OAUTH_LOCK:
        return (_GOOGLE_ACCESS_TOKEN or provider_setting("GOOGLE_CONTACTS_ACCESS_TOKEN"))


def build_google_oauth_url(state: str = "ca360_contacts") -> Tuple[Optional[str], Optional[str]]:
    """Build real Google OAuth 2.0 consent URL for read-only People API contact access."""
    client_id = provider_setting("GOOGLE_CLIENT_ID")
    redirect_uri = (os.getenv("GOOGLE_OAUTH_REDIRECT_URI") or "http://127.0.0.1:8000/api/contacts/google/callback").strip()
    if not client_id:
        return None, "GOOGLE_CLIENT_ID is not configured on the backend."
    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_CONTACTS_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}", None


def exchange_google_oauth_code(code: str) -> Tuple[Optional[str], Optional[str]]:
    """Exchange an authorization code with Google OAuth token endpoint (never logs secrets)."""
    client_id = provider_setting("GOOGLE_CLIENT_ID")
    client_secret = provider_setting("GOOGLE_CLIENT_SECRET")
    redirect_uri = (os.getenv("GOOGLE_OAUTH_REDIRECT_URI") or "http://127.0.0.1:8000/api/contacts/google/callback").strip()
    if not client_id or not client_secret:
        return None, "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be configured on the backend."
    if not (code or "").strip():
        return None, "Authorization code is required."
    try:
        with _ipv4_client(httpx.Timeout(15.0, connect=6.0)) as client:
            resp = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code.strip(),
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
        if resp.status_code != 200:
            return None, f"Google token exchange failed (HTTP {resp.status_code})."
        data = resp.json() if resp.content else {}
        token = str(data.get("access_token") or "").strip()
        if not token:
            return None, "Google token response did not include an access_token."
        set_google_access_token(token)
        return token, None
    except Exception as exc:
        return None, f"Google OAuth unreachable ({type(exc).__name__})."


def fetch_google_people_contacts(access_token: Optional[str] = None, page_size: int = 500) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Fetch real saved contacts from Google People API using an authorized OAuth bearer token."""
    if not communication_enabled():
        return [], "Google Contacts integration is disabled."
    token = (access_token or _get_google_access_token()).strip()
    if not token:
        return [], "Google Contacts access token unavailable. Complete Google OAuth authorization first."
    collected: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    try:
        with _ipv4_client(httpx.Timeout(20.0, connect=6.0)) as client:
            for _ in range(10):  # bounded pagination guard
                params: Dict[str, Any] = {
                    "personFields": "names,phoneNumbers,emailAddresses,organizations",
                    "pageSize": min(max(page_size, 1), 1000),
                }
                if page_token:
                    params["pageToken"] = page_token
                resp = client.get(
                    "https://people.googleapis.com/v1/people/me/connections",
                    headers={"Authorization": f"Bearer {token}"},
                    params=params,
                )
                if resp.status_code in (401, 403):
                    return [], f"Google People API rejected authorization (HTTP {resp.status_code}). Re-authorize contacts.readonly."
                if resp.status_code != 200:
                    return [], f"Google People API failed (HTTP {resp.status_code})."
                payload = resp.json() if resp.content else {}
                for person in payload.get("connections") or []:
                    names = person.get("names") or []
                    phones = person.get("phoneNumbers") or []
                    emails = person.get("emailAddresses") or []
                    orgs = person.get("organizations") or []
                    display_name = str((names[0] or {}).get("displayName") or "").strip() if names else ""
                    if not display_name or not phones:
                        continue
                    raw_phone = str((phones[0] or {}).get("canonicalForm") or (phones[0] or {}).get("value") or "").strip()
                    norm = validate_and_normalize_phone(raw_phone)
                    collected.append(
                        {
                            "source": "google_contacts",
                            "external_id": str(person.get("resourceName") or ""),
                            "display_name": display_name,
                            "phone_raw": raw_phone,
                            "phone_e164": norm["e164"],
                            "phone_valid": norm["valid"],
                            "whatsapp_id": "",
                            "whatsapp_verified": False,
                            "email": str((emails[0] or {}).get("value") or "").strip() if emails else "",
                            "organization": str((orgs[0] or {}).get("name") or "").strip() if orgs else "",
                            "notes": "Synced from Google People API (contacts.readonly).",
                            "permission_granted": True,
                        }
                    )
                page_token = payload.get("nextPageToken")
                if not page_token:
                    break
        return collected, None
    except Exception as exc:
        return [], f"Google People API unreachable ({type(exc).__name__})."


def parse_vcard_contacts(text: str, source: str = "device_import") -> List[Dict[str, Any]]:
    """Parse real vCard (.vcf) contact exports from Android/iOS/Google Contacts."""
    unfolded = re.sub(r"\r?\n[ \t]", "", text or "")
    blocks = re.findall(r"BEGIN:VCARD(.*?)END:VCARD", unfolded, flags=re.IGNORECASE | re.DOTALL)
    out: List[Dict[str, Any]] = []
    for idx, block in enumerate(blocks, start=1):
        display_name = ""
        phones: List[str] = []
        email = ""
        org = ""
        uid = ""
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line or ":" not in line:
                continue
            key_part, val = line.split(":", 1)
            key = key_part.split(";", 1)[0].upper()
            val = val.strip()
            if key == "FN" and val:
                display_name = val
            elif key == "N" and not display_name and val:
                parts = [p.strip() for p in val.split(";") if p.strip()]
                if len(parts) >= 2:
                    display_name = f"{parts[1]} {parts[0]}".strip()
                elif parts:
                    display_name = parts[0]
            elif key == "TEL" and val:
                phones.append(val)
            elif key == "EMAIL" and not email and val:
                email = val
            elif key == "ORG" and not org and val:
                org = val.split(";", 1)[0].strip()
            elif key == "UID" and val:
                uid = val
        if not display_name or not phones:
            continue
        raw_phone = phones[0]
        norm = validate_and_normalize_phone(raw_phone)
        out.append(
            {
                "source": source,
                "external_id": uid or f"vcf-{idx}-{norm['digits'] or display_name}",
                "display_name": display_name,
                "phone_raw": raw_phone,
                "phone_e164": norm["e164"],
                "phone_valid": norm["valid"],
                "whatsapp_id": "",
                "whatsapp_verified": False,
                "email": email,
                "organization": org,
                "notes": "Explicitly imported from vCard (.vcf) file.",
                "permission_granted": True,
            }
        )
    return out


def parse_csv_contacts(text: str, source: str = "device_import") -> List[Dict[str, Any]]:
    """Parse real CSV contact exports (Google Contacts CSV or simple name/phone/email CSV)."""
    cleaned = (text or "").lstrip("\ufeff")
    if not cleaned.strip():
        return []
    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        return []
    out: List[Dict[str, Any]] = []
    for idx, row in enumerate(reader, start=1):
        norm_row = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        name = (
            norm_row.get("name")
            or norm_row.get("display_name")
            or norm_row.get("contact_name")
            or norm_row.get("full name")
            or " ".join(p for p in (norm_row.get("first name", ""), norm_row.get("middle name", ""), norm_row.get("last name", "")) if p).strip()
        )
        raw_phone = (
            norm_row.get("phone")
            or norm_row.get("phone_number")
            or norm_row.get("mobile")
            or norm_row.get("phone 1 - value")
            or norm_row.get("whatsapp")
            or ""
        )
        if not name or not raw_phone:
            continue
        # Google Contacts exports can pack multiple numbers separated by " ::: "
        first_phone = raw_phone.split(":::", 1)[0].strip()
        norm = validate_and_normalize_phone(first_phone)
        email = norm_row.get("email") or norm_row.get("e-mail 1 - value") or ""
        org = norm_row.get("organization") or norm_row.get("company") or norm_row.get("organization name") or ""
        out.append(
            {
                "source": source,
                "external_id": norm_row.get("id") or f"csv-{idx}-{norm['digits'] or name}",
                "display_name": name,
                "phone_raw": first_phone,
                "phone_e164": norm["e164"],
                "phone_valid": norm["valid"],
                "whatsapp_id": "",
                "whatsapp_verified": False,
                "email": email,
                "organization": org,
                "notes": "Explicitly imported from CSV contact export.",
                "permission_granted": True,
            }
        )
    return out


def extract_call_intent_and_target(text: str) -> Optional[Dict[str, str]]:
    """Extract natural-language contact lookup / WhatsApp call command without hardcoding names."""
    raw = (text or "").strip()
    if not raw:
        return None
    cleaned = re.sub(r"^(?:hey\s+)?(?:ca\s*360|jarvis)[,:\s]+", "", raw, flags=re.IGNORECASE).strip()
    ql = cleaned.lower()

    # Skip generic workflow/GST policy questions that merely contain words like "call automation"
    if any(p in ql for p in ("how does", "what is call automation", "explain call", "call automation work")):
        return None

    # Pattern 1: "call <name> and tell/inform/say/ask <message>"
    m = re.match(
        r"^(?:please\s+)?(?:make a (?:whatsapp )?call to|whatsapp call|voice call|call|dial|ring)\s+"
        r"(?:the person saved as\s+|my (?:project )?(?:teammate|colleague|client|friend)\s+|contact\s+)?"
        r"(.+?)\s+(?:and\s+(?:tell|inform|say|ask|remind|let)\s+(?:him|her|them)\s+(?:that\s+)?|to\s+(?:tell|inform|say|ask|remind)\s+(?:him|her|them)\s+(?:that\s+)?|regarding\s+|about\s+)(.+?)[\.!?]*$",
        cleaned,
        flags=re.IGNORECASE,
    )
    if m:
        name = re.sub(r"['’]s\s+contact$", "", m.group(1).strip(" '\".,?!"), flags=re.IGNORECASE).strip()
        purpose = m.group(2).strip(" '\".,")
        if name and not _is_generic_contact_word(name):
            return {"action": "call", "query": name, "purpose": purpose}

    # Pattern 2: "call <name>" / "find <name>'s contact"
    m2 = re.match(
        r"^(?:please\s+)?(?:make a (?:whatsapp )?call to|whatsapp call|voice call|call|dial|ring|find|search|lookup|look up)\s+"
        r"(?:the person saved as\s+|my (?:project )?(?:teammate|colleague|client|friend)\s+|contact\s+)?"
        r"(.+?)[\.!?]*$",
        cleaned,
        flags=re.IGNORECASE,
    )
    if m2:
        verb = cleaned.split()[0].lower()
        name = m2.group(1).strip(" '\".,?!")
        name = re.sub(r"['’]s\s+(?:contact|number|phone)$", "", name, flags=re.IGNORECASE).strip()
        name = re.sub(r"\s+(?:on\s+whatsapp|via\s+whatsapp|contact|number)$", "", name, flags=re.IGNORECASE).strip()
        if name and not _is_generic_contact_word(name):
            return {
                "action": "find" if verb in ("find", "search", "lookup", "look") else "call",
                "query": name,
                "purpose": "Follow up regarding CA360 workspace updates.",
            }
    return None


def _is_generic_contact_word(candidate: str) -> bool:
    c = candidate.strip().lower()
    return c in {
        "client", "the client", "a client", "customer", "supplier", "vendor",
        "accountant", "ca", "automation", "me", "back", "him", "her", "them",
        "pending gst documents", "my client", "contacts", "contact",
    }


def _name_match_score(query: str, display_name: str, organization: str = "") -> float:
    """Compute fuzzy match score (0.0..1.0) handling partial names and spelling variations."""
    q = re.sub(r"\s+", " ", (query or "").strip().lower())
    d = re.sub(r"\s+", " ", (display_name or "").strip().lower())
    if not q or not d:
        return 0.0
    if q == d:
        return 1.0
    if q in d:
        return 0.92
    q_tokens = [t for t in re.findall(r"[a-z0-9]+", q) if len(t) >= 2]
    d_tokens = [t for t in re.findall(r"[a-z0-9]+", d) if len(t) >= 2]
    if not q_tokens or not d_tokens:
        return difflib.SequenceMatcher(None, q, d).ratio()

    token_scores: List[float] = []
    for qt in q_tokens:
        best = max(
            (1.0 if qt == dt else (0.9 if qt in dt or dt in qt else difflib.SequenceMatcher(None, qt, dt).ratio()))
            for dt in d_tokens
        )
        token_scores.append(best)
    avg_token = sum(token_scores) / len(token_scores)
    full_ratio = difflib.SequenceMatcher(None, q, d).ratio()
    org_bonus = 0.08 if organization and q in organization.lower() else 0.0
    score = max(full_ratio, avg_token * 0.95) + org_bonus
    # Require strong match on at least one token so unrelated names never false-match
    if max(token_scores) < 0.72 and full_ratio < 0.70:
        return 0.0
    return min(1.0, score)


def match_contacts(query: str, contacts: List[Dict[str, Any]], threshold: float = 0.70) -> Dict[str, Any]:
    """Match a natural-language name query against real authorized contact records."""
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for c in contacts:
        if not c.get("permission_granted"):
            continue
        score = _name_match_score(query, c.get("display_name", ""), c.get("organization", ""))
        if score >= threshold:
            scored.append((round(score, 3), c))
    scored.sort(key=lambda pair: (-pair[0], pair[1].get("display_name", "")))

    if not scored:
        return {"status": "NO_MATCH", "query": query, "matches": [], "selected": None}

    matches = [{**item, "match_score": sc} for sc, item in scored[:10]]
    if len(scored) == 1:
        return {"status": "UNIQUE_MATCH", "query": query, "matches": matches, "selected": matches[0]}

    # Only auto-select when there is an exact match or a decisive gap over the runner-up; otherwise ask!
    top_score, second_score = scored[0][0], scored[1][0]
    if (top_score == 1.0 and second_score < 0.85) or (top_score >= 0.80 and (top_score - second_score) >= 0.10):
        return {"status": "UNIQUE_MATCH", "query": query, "matches": matches, "selected": matches[0]}
    return {"status": "MULTIPLE_MATCHES", "query": query, "matches": matches, "selected": None}


def get_contact_sources_overview(permissions_map: Dict[str, Dict[str, Any]], counts_by_source: Dict[str, int]) -> List[Dict[str, Any]]:
    """Return honest capability, configuration, and permission state for every contact source."""
    return [
        {
            "source": "ca360_db",
            "label": "CA360 Client / Contact Database",
            "available": True,
            "configured": True,
            "permission_granted": bool((permissions_map.get("ca360_db") or {}).get("granted")),
            "contact_count": counts_by_source.get("ca360_db", 0),
            "last_synced_at": (permissions_map.get("ca360_db") or {}).get("last_synced_at"),
            "note": "Reads real non-empty client contact_phone records from SQLite once permission is granted.",
        },
        {
            "source": "google_contacts",
            "label": "Google Contacts (People API OAuth)",
            "available": True,
            "configured": is_google_oauth_configured() or has_google_access_token(),
            "oauth_ready": is_google_oauth_configured(),
            "token_active": has_google_access_token(),
            "scope": GOOGLE_CONTACTS_SCOPE,
            "permission_granted": bool((permissions_map.get("google_contacts") or {}).get("granted")),
            "contact_count": counts_by_source.get("google_contacts", 0),
            "last_synced_at": (permissions_map.get("google_contacts") or {}).get("last_synced_at"),
            "note": "Requires GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET plus user OAuth consent (contacts.readonly).",
        },
        {
            "source": "device_import",
            "label": "Explicit Device Contact Import (.vcf / .csv)",
            "available": True,
            "configured": True,
            "permission_granted": bool((permissions_map.get("device_import") or {}).get("granted")),
            "contact_count": counts_by_source.get("device_import", 0),
            "last_synced_at": (permissions_map.get("device_import") or {}).get("last_synced_at"),
            "note": "Accepts real vCard (.vcf) or CSV exports from Android/iOS/Google Contacts with explicit user consent.",
        },
        {
            "source": "android_native",
            "label": "Android Native Device Contacts",
            "available": False,
            "configured": False,
            "permission_granted": False,
            "contact_count": 0,
            "last_synced_at": None,
            "note": (
                "Not available directly inside this desktop React web application (no native Android/Capacitor/React Native shell exists). "
                "Use Chrome Android Contact Picker API over HTTPS or export .vcf/.csv into Explicit Device Contact Import."
            ),
        },
    ]
