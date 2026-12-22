"""Local-only conversational model. Never reads a key or contacts a cloud endpoint."""
import http.client
import json
import re
import threading

MODEL = "qwen2.5:1.5b"
LIMIT = 24576
SYSTEM = """You are CA360's local conversational assistant for a student developer.
Answer everyday questions plainly and briefly. You are an AI without a body, feelings,
appetite, or personal relationships. Treat the user appropriately as under 18.
Do not provide unsafe, age-restricted, explicit or dangerous assistance. Never
request passwords, tokens or confidential personal data. You cannot access the
client's documents, books, accounts, websites, or other AI services. Do not give
professional tax, legal, medical or financial conclusions, or invent CA360 records.
For accounting or tax questions, direct the user to CA360's evidence workspace
and professional review. Do not claim to have taken an action."""
# Retrieve only product guidance. Never ingest raw correspondence or client data.
GUIDES = [
    (r"\b(?:ca360|workspace|workflow|onboard)\b", "CA360 is a synthetic CA workspace. Select the client and period first. Use Document Hub, GST Reconciliation, Tasks and Review Queue. Do not imply that a demo action is a live service."),
    (r"\b(?:communication|contact|correspondence|client|reminder|mailbox)\b", "Client email in Document Hub prepares a draft and tracks an agreed delivery date. No automatic send or inbox sync. Review the original sender and period, paste a synthetic reply, confirm labels and queue for human review. A reply is not proof of document receipt."),
    (r"\b(?:evidence|review|checking|discrepancy|exception)\b", "Ask about an invoice, choose Show evidence and inspect original source rows. Save review drafts and the GST review checklist. A missing match does not establish a cause. Never infer amounts."),
    (r"\b(?:local|ollama|qwen|offline|model)\b", "General questions use local Qwen through Ollama. Greetings and supported workspace checks work without Qwen. Recheck reads local status. Never request an API key."),
]
def instructions(question):
    snippets = [note for pattern,note in GUIDES if re.search(pattern,question,re.I)]
    return SYSTEM + ("\nCA360 product notes for this question\n"+"\n".join(snippets[:2]) if snippets else "")

LOCK = threading.BoundedSemaphore(1)
SECRET = re.compile(r"(?:\b(?:api[ _-]?key|password|secret|bearer|token)\s*[:= ]\s*\S{6,}|\b[A-Za-z0-9._-]{32,}\b)", re.I)

class ModelError(Exception):
    pass

def complete(payload):
    if not isinstance(payload, dict) or set(payload) != {"messages"}:
        raise ValueError("Invalid request.")
    messages = payload["messages"]
    if not isinstance(messages, list) or not 1 <= len(messages) <= 7:
        raise ValueError("Invalid conversation.")
    clean = []
    for i, m in enumerate(messages):
        expected = "user" if i % 2 == 0 else "assistant"
        if not isinstance(m, dict) or set(m) != {"role", "content"} or m["role"] != expected:
            raise ValueError("Invalid message order.")
        content = m["content"]
        if not isinstance(content, str) or not content.strip() or len(content) > 900 or SECRET.search(content):
            raise ValueError("Remove sensitive or oversized text.")
        clean.append({"role": expected, "content": content.strip()})
    if clean[-1]["role"] != "user":
        raise ValueError("The last message must be a question.")
    if not LOCK.acquire(blocking=False):
        raise ModelError("The local model is busy. Please try again.")
    conn = None
    try:
        # Fixed loopback address and local model. No redirects, proxy, URL or model
        # override, credentials, tool invocation, or automated external actions.
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=110)
        data = {"model": MODEL, "stream": False, "messages":[{"role":"system","content":instructions(clean[-1]["content"])}, *clean],
                "options":{"num_predict":180,"num_ctx":2048,"temperature":0.35}}
        conn.request("POST", "/api/chat", json.dumps(data).encode("utf-8"), {"Content-Type":"application/json"})
        r = conn.getresponse()
        if r.status == 404:
            raise ModelError("Local model is missing. Load the documented local model first.")
        if r.status != 200:
            raise ModelError("Local inference did not complete.")
        raw = r.read(65537)
        if len(raw) > 65536:
            raise ModelError("The local response was too large.")
        decoded = json.loads(raw)
        answer = decoded["message"]["content"]
        if not isinstance(answer,str) or not answer.strip():
            raise ModelError("No text was returned by the local model.")
        if decoded.get("model") != MODEL or decoded.get("done") is not True:
            raise ModelError("Unexpected model response.")
        return answer.strip()[:1800]
    except ModelError:
        raise
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, RecursionError):
        raise ModelError("The local model is unavailable. Check whether the offline runtime is running.") from None
    finally:
        if conn: conn.close()
        LOCK.release()

def status():
    """Model discovery never invokes generation or installs a package."""
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=2)
        conn.request("GET", "/api/tags")
        r = conn.getresponse()
        if r.status != 200:
            return "invalid"
        raw = r.read(262145)
        if len(raw) > 262144:
            return "invalid"
        listing = json.loads(raw)
        models = listing.get("models") if isinstance(listing, dict) else None
        if not isinstance(models, list) or any(not isinstance(i, dict) or
            not isinstance(i.get("name"), str) for i in models):
            return "invalid"
        return "detected" if any(i["name"] == MODEL for i in models) else "missing"
    except ConnectionRefusedError:
        return "offline"
    except (TimeoutError, OSError):
        return "unreachable"
    except (ValueError, http.client.HTTPException, RecursionError):
        return "invalid"
    finally:
        if conn: conn.close()
