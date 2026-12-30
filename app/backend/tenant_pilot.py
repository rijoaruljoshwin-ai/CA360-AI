"""Authenticated local CA360 API pilot; never use the legacy server for private data.

Run with python -m app.backend.tenant_pilot. Shares the CSV Desk identity store,
but uses independent per-firm main backend databases, uploads and reports.
"""

from __future__ import annotations

import argparse
import hmac
import importlib.util
import json
import secrets
import sqlite3
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.routing import compile_path

from app.ai.gst_reference import answer as gst_answer
from app.ai.gst_reference import catalog
from app.ai.pib_notices import PressFeed
from app.ai.regulatory_transitions import check_transition
from app.ai.regulatory_retrieval import research, scenarios
from app.ai.tax_notices import NoticeFeed
from app.backend.main import app as legacy
from app.database import db
from app.routes import bank, bank_periods, financial_intelligence, invoice_trace, tally
from app.security import assignments
from app.security.file_vault import (
    DEFAULT_KEY,
    load_key,
    prepare_installation,
    scoped_files,
)
from app.security.scope import firm_scope

# Reuse the identical security implementation shipped in the standalone CSV Desk.
# The static path is repository-owned; never import from a request-controlled path.
_SOURCE = Path(__file__).resolve().parents[2] / "csv-desk" / "preview" / "security.py"
_spec = importlib.util.spec_from_file_location("ca360_local_identity", _SOURCE)
identity = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(identity)

HOST = "127.0.0.1"
PORT = 43170
DEFAULT = Path.home() / ".ca360-secure-pilot"
COOKIE = "ca360_backend_session"
MAX_BODY = 22 * 1024 * 1024
ALL = frozenset(("staff", "reviewer", "admin"))
STAFF = frozenset(("staff", "admin"))
REVIEW = frozenset(("reviewer", "admin"))
ADMIN = frozenset(("admin",))

# Explicit method + route permissions. New or legacy routes are unavailable
# until reviewed. Never authorize arbitrary paths by an /api prefix.
ROUTES = {
    "GET": {
        ALL: (
            "/api/clients",
            "/api/clients/{client_id}",
            "/api/clients/{client_id}/missing-documents",
            "/api/documents",
            "/api/documents/{doc_id}",
            "/api/documents/{doc_id}/download",
            "/api/reconcile/{run_id}",
            "/api/reconcile/{run_id}/findings",
            "/api/reconciliation/demo",
            "/api/findings",
            "/api/findings/{finding_id}",
            "/api/tasks",
            "/api/tasks/{task_id}",
            "/api/reviews",
            "/api/approvals",
            "/api/reports",
            "/api/reports/{client_id}",
            "/api/reports/{client_id}/pdf",
            "/api/reports/{report_id}/download",
            "/api/activity",
            "/api/invoice-trace/sources",
            "/api/invoice-trace/compare",
            "/api/invoice-trace/allocations",
            "/api/invoice-trace/rollforward",
            "/api/invoice-trace/rollforward-report",
            "/api/bank/runs/{review_id}",
            "/api/bank/runs/{review_id}/report",
            "/api/bank/periods/{review_id}",
            "/api/bank/periods/{review_id}/report",
            "/api/tally/documents/{doc_id}",
            "/api/tally/documents/{doc_id}/forensic-report",
            "/api/financial/sample",
            "/api/regulations",
            "/api/regulatory/updates",
        ),
        STAFF: ("/api/tally/sample", "/api/bank/sample", "/api/bank/periods/sample/{month}/{kind}"),
        ADMIN: ("/api/dashboard", "/api/audit-logs", "/api/security/assignments"),
    },
    "POST": {
        STAFF: (
            "/api/bank/columns",
            "/api/bank/preview",
            "/api/bank/submit",
            "/api/bank/periods/preview",
            "/api/bank/periods/submit",
            "/api/tally/preview",
            "/api/tally/import",
            "/api/documents/check",
            "/api/documents/upload",
            "/api/reconcile/gst",
            "/api/reconciliation/run",
            "/api/verify",
            "/api/tasks",
            "/api/reviews",
            "/api/findings/{finding_id}/notes",
        ),
        REVIEW: ("/api/reviews/{review_id}/decision",),
        ALL: ("/api/reports/generate", "/api/financial/analyse", "/api/tally/documents/{doc_id}/trial-balance"),
        ADMIN: (
            "/api/clients",
            "/api/clients/{client_id}/select",
            "/api/security/assignments",
            "/api/clients/{client_id}/archive",
            "/api/clients/{client_id}/restore",
        ),
    },
    "PATCH": {STAFF: ("/api/tasks/{task_id}",), ADMIN: ("/api/clients/{client_id}",)},
    "DELETE": {ADMIN: ("/api/documents/{doc_id}", "/api/tasks/{task_id}")},
}
COMPILED = [
    (method, compile_path(path)[0], roles, path)
    for method, policies in ROUTES.items()
    for roles, paths in policies.items()
    for path in paths
]


def route_policy(method, path):
    for allowed_method, pattern, roles, template in COMPILED:
        if method == allowed_method and pattern.fullmatch(path):
            return roles, template
    return frozenset(), None


def response(status, message):
    return JSONResponse(
        {"detail": message},
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate research field.")
    return fields


def create_pilot(data_dir=DEFAULT, port=PORT, *, file_key: bytes):
    data_dir = Path(data_dir)
    prepare_installation(data_dir, file_key)
    store = identity.Security(data_dir)
    api = FastAPI(
        title="CA360 authenticated synthetic API pilot",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    api.state.security = store
    api.state.preview_key = secrets.token_bytes(32)
    api.include_router(tally.router)
    api.include_router(bank.router)
    api.include_router(bank_periods.router)
    api.include_router(invoice_trace.router)
    api.include_router(financial_intelligence.router)
    assignments.initialize_access(store)
    feed = NoticeFeed()
    press = PressFeed()
    init_lock = Lock()
    initialized = set()
    origin = f"http://{HOST}:{port}"

    def initialize(root):
        # ContextVars are copied to the worker; do not mutate process env.
        with init_lock:
            if root not in initialized:
                db.ensure_initialized()
                with db.transaction() as conn:
                    conn.execute("""CREATE TABLE IF NOT EXISTS review_authors(
                        review_id TEXT PRIMARY KEY REFERENCES reviews(id) ON DELETE CASCADE,
                        username TEXT NOT NULL)""")
                    tally.initialize(conn)
                    bank.initialize(conn)
                    bank_periods.initialize(conn)
                initialized.add(root)

    @api.middleware("http")
    async def security_boundary(request: Request, call_next):
        path = request.url.path
        method = request.method
        # Strict host and same-origin writes. No permissive CORS in this layer.
        if request.headers.getlist("host") != [f"{HOST}:{port}"]:
            return response(403, "Local requests only.")
        if request.headers.get("sec-fetch-site") == "cross-site":
            return response(403, "Cross-site requests denied.")
        if method not in ("GET", "HEAD"):
            if request.headers.getlist("origin") != [origin] or request.headers.get(
                "transfer-encoding"
            ):
                return response(403, "Same-origin requests required.")
            lengths = request.headers.getlist("content-length")
            try:
                size = (
                    int(lengths[0]) if len(lengths) == 1 else 0 if not lengths else -1
                )
            except ValueError:
                size = -1
            if not 0 <= size <= MAX_BODY:
                return response(413, "Invalid request length.")

        token = request.cookies.get(COOKIE, "")
        public = {"/": "index.html", "/desk.js": "desk.js", "/desk.css": "desk.css", "/bank.js": "bank.js", "/periods.js": "periods.js", "/trace.js": "trace.js"}
        if method == "GET" and path in public:
            return FileResponse(
                Path(__file__).with_name("pilot_ui") / public[path],
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer",
                    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'",
                },
            )
        try:
            if path == "/api/security/login" and method == "POST":
                if (
                    size > 4096
                    or request.headers.get("content-type") != "application/json"
                ):
                    return response(400, "Expected bounded JSON login.")
                body = await request.json()
                if not isinstance(body, dict) or set(body) != {"username", "password"}:
                    return response(400, "Invalid login.")
                new_token = await run_in_threadpool(
                    store.login, body["username"], body["password"]
                )
                try:
                    previous = await run_in_threadpool(store.session, token)
                    await run_in_threadpool(store.logout, token, previous)
                except identity.Denied:
                    pass
                result = JSONResponse(
                    {"ok": True}, headers={"Cache-Control": "no-store"}
                )
                result.set_cookie(
                    COOKIE,
                    new_token,
                    max_age=identity.TTL,
                    httponly=True,
                    samesite="strict",
                    path="/",
                )
                return result

            actor = await run_in_threadpool(store.session, token)
            context = identity.token_digest(token)[:32]
            if path == "/api/security/session" and method == "GET":
                return JSONResponse(
                    {
                        **{k: actor[k] for k in ("username", "role", "name")},
                        "context": context,
                    },
                    headers={"Cache-Control": "no-store"},
                )
            if not hmac.compare_digest(
                request.headers.get("x-ca360-session", "").encode(), context.encode()
            ):
                return response(409, "Session changed. Sign in again.")
            if path == "/api/reference/scenarios" and method == "GET":
                return JSONResponse({"cases": scenarios()}, headers={"Cache-Control": "no-store"})
            if path == "/api/reference/research" and method == "POST":
                if size > 2048 or request.headers.get("content-type") != "application/json":
                    return response(400, "Expected a short JSON research query.")
                raw = await request.body()
                if len(raw) != size:
                    return response(400, "Invalid research query length.")
                try:
                    payload = json.loads(raw, object_pairs_hook=_unique_fields)
                except (ValueError, RecursionError):
                    return response(400, "Use a JSON object with unique research fields.")
                if not isinstance(payload, dict):
                    return response(400, "Expected a research query.")
                try:
                    if "transition" in payload:
                        reply = check_transition(payload)
                    elif "question" in payload and set(payload) <= {"question", "period", "category"}:
                        reply = research(payload["question"], payload.get("period"), payload.get("category"))
                    else:
                        return response(400, "Provide only question, optional period and category.")
                except ValueError as exc:
                    return response(400, str(exc))
                await run_in_threadpool(store.audit, actor, "reference.research", reply["mode"], secrets.token_hex(12))
                return JSONResponse(reply, headers={"Cache-Control": "no-store"})
            if path == "/api/reference/catalog" and method == "GET":
                return JSONResponse(catalog(), headers={"Cache-Control": "no-store"})
            if path in ("/api/reference/notices", "/api/reference/press") and method in ("GET", "POST"):
                if method == "POST" and (size > 32 or await request.json() != {}):
                    return response(400, "Refresh accepts no parameters.")
                selected = press if path.endswith("/press") else feed
                result = await run_in_threadpool(selected.read, method == "POST")
                await run_in_threadpool(
                    store.audit,
                    actor,
                    "reference.press" if selected is press else "reference.notices",
                    result["mode"],
                    secrets.token_hex(12),
                )
                return JSONResponse(result, headers={"Cache-Control": "no-store"})
            if (
                path in ("/api/reference/gst", "/api/reference/tax")
                and method == "POST"
            ):
                if (
                    size > 2048
                    or request.headers.get("content-type") != "application/json"
                ):
                    return response(400, "Expected a short JSON question.")
                payload = await request.json()
                if not isinstance(payload, dict) or set(payload) != {"question"}:
                    return response(400, "Provide only a question.")
                question = payload["question"]
                if (
                    not isinstance(question, str)
                    or not 1 <= len(question.strip()) <= 300
                ):
                    return response(400, "Enter a question of up to 300 characters.")
                reply = gst_answer(question)
                await run_in_threadpool(
                    store.audit,
                    actor,
                    "reference.gst",
                    "matched" if reply["topic"] else "unanswered",
                    secrets.token_hex(12),
                )
                return JSONResponse(reply, headers={"Cache-Control": "no-store"})
            if path == "/api/security/logout" and method == "POST":
                await run_in_threadpool(store.logout, token, actor)
                result = JSONResponse(
                    {"ok": True}, headers={"Cache-Control": "no-store"}
                )
                result.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
                return result
            if path == "/api/security/audit" and method == "GET":
                outcome = "success" if actor["role"] == "admin" else "denied"
                await run_in_threadpool(
                    store.audit, actor, "audit.read", outcome, secrets.token_hex(12)
                )
                if actor["role"] != "admin":
                    return response(403, "Administrator access required.")
                return JSONResponse(
                    {"events": await run_in_threadpool(store.history, actor)},
                    headers={"Cache-Control": "no-store"},
                )
            allowed, template = route_policy(method, path)
            rid = secrets.token_hex(12)
            event = "backend." + method.lower()
            target = template or "unlisted-route"
            if actor["role"] not in allowed:
                await run_in_threadpool(
                    store.audit, actor, event, "denied", rid, target
                )
                return response(403, "Operation not permitted in this pilot.")
            # Only a server-resolved firm path may be used. Never use headers or
            # request parameters as tenant identifiers.
            root = store.database(actor).parent / "backend"
            await run_in_threadpool(store.audit, actor, event, "attempt", rid, target)
            allowed_clients = await run_in_threadpool(
                assignments.assigned, store, actor
            )
            with (
                firm_scope(root, actor["username"]),
                scoped_files(root, actor["firm"], file_key),
                assignments.restrict(allowed_clients),
            ):
                try:
                    await run_in_threadpool(initialize, root)
                    if path == "/api/security/assignments":
                        cid = request.query_params.get("client_id")
                        if not cid or not await run_in_threadpool(db.get_client, cid):
                            raise HTTPException(404, "Client unavailable.")
                        change = None
                        if method == "POST":
                            if (
                                size > 512
                                or request.headers.get("content-type")
                                != "application/json"
                            ):
                                raise HTTPException(400, "Expected JSON.")
                            try:
                                change = await request.json()
                            except ValueError as exc:
                                raise HTTPException(400, "Invalid JSON.") from exc
                            if (
                                not isinstance(change, dict)
                                or set(change) != {"username", "grant"}
                                or not isinstance(change["username"], str)
                                or not isinstance(change["grant"], bool)
                            ):
                                raise HTTPException(400, "Invalid assignment.")
                        users = await run_in_threadpool(
                            assignments.manage, store, actor, cid, change
                        )
                        result = JSONResponse({"users": users})
                    else:
                        result = await call_next(request)
                except HTTPException as exc:
                    result = response(exc.status_code, exc.detail)
                except Exception:  # noqa: BLE001 - fail closed without exposing backend details
                    await run_in_threadpool(
                        store.audit, actor, event, "error", rid, target
                    )
                    return response(503, "Workspace unavailable.")
                outcome = "success" if result.status_code < 400 else "rejected"
                await run_in_threadpool(store.audit, actor, event, outcome, rid, target)
            result.headers["Cache-Control"] = "no-store"
            result.headers["X-Content-Type-Options"] = "nosniff"
            # Remove cross-origin authorization inherited from the legacy app.
            for header in tuple(result.headers.keys()):
                if header.lower().startswith("access-control-"):
                    del result.headers[header]
            return result
        except identity.Denied:
            return response(401, "Sign in required or credentials unavailable.")
        except (ValueError, TypeError, json.JSONDecodeError):
            return response(400, "Invalid request.")
        except (sqlite3.Error, OSError):
            return response(503, "Workspace unavailable. Reload before retrying.")

    # Mounted application does not run its standalone lifespan, which seeds a
    # legacy shared database. Initialization occurs inside the authenticated scope.
    api.mount("/", legacy)
    return api


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT)
    parser.add_argument("--key-file", type=Path, default=DEFAULT_KEY)
    args = parser.parse_args()
    try:
        key = load_key(args.key_file, args.data_dir)
        pilot = create_pilot(args.data_dir, file_key=key)
    except OSError as exc:
        parser.exit(1, f"Pilot storage unavailable: {exc}\n")
    uvicorn.run(pilot, host=HOST, port=PORT, access_log=False)


if __name__ == "__main__":
    main()
