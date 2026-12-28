"""Read-only trace from selected GST originals to approved bank evidence."""

import hashlib
import json

from fastapi import APIRouter, HTTPException, Request

from app.accounting import invoice_trace
from app.database import db
from app.routes import bank
from app.routes.clients_docs import verified_original
from app.routes.tally import _client, _parameters
from app.security.scope import actor

router = APIRouter(prefix="/api/invoice-trace")


@router.get("/sources")
def sources(request: Request):
    (cid,) = _parameters(request, ("client_id",))
    with db.transaction() as conn:
        _client(cid, conn)
        runs = conn.execute(
            """SELECT r.id, r.period, r.created_at, p.filename AS register_name,
                      g.filename AS portal_name
               FROM reconciliation_runs r
               JOIN documents p ON p.id=r.purchase_document_id
               JOIN documents g ON g.id=r.gstr2b_document_id
               WHERE r.client_id=? AND p.client_id=r.client_id AND g.client_id=r.client_id
                 AND p.period=r.period AND g.period=r.period
                 AND p.document_category='PURCHASE_REGISTER' AND g.document_category='GSTR_2B'
                 AND LOWER(p.filename) LIKE '%.csv' AND LOWER(g.filename) LIKE '%.csv'
                 AND r.period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
                 AND p.storage_path != '' AND g.storage_path != ''
                 AND p.file_hash != g.file_hash
               ORDER BY r.created_at DESC,r.rowid DESC LIMIT 100""",
            (cid,),
        )
        return {"runs": [dict(r) for r in runs]}


def _source(conn, cid, period, did, category):
    doc = db.get_document(did, conn=conn)
    if (
        not doc
        or doc["client_id"] != cid
        or doc["period"] != period
        or doc["document_category"] != category
        or not doc["filename"].lower().endswith(".csv")
    ):
        raise HTTPException(
            409, "Select the original register and GSTR-2B CSVs for this month."
        )
    return doc


@router.get("/compare")
def compare(request: Request):
    cid, rid, gid = _parameters(request, ("client_id", "review_id", "run_id"))
    with db.transaction() as conn:
        client = _client(cid, conn)
        gst = conn.execute(
            """SELECT purchase_document_id, gstr2b_document_id, period
               FROM reconciliation_runs WHERE client_id=? AND id=?""",
            (cid, gid),
        ).fetchone()
        if not gst:
            raise HTTPException(404, "GST source pair unavailable.")
        report = bank._read(conn, rid, cid)
        if report["status"] != "APPROVED" or report["daybook_status"] != "APPROVED":
            raise HTTPException(
                409, "Use independently approved bank and Day Book reviews."
            )
        bank._require_consistent_book(report)
        period = report["period"]
        if gst["period"] != period:
            raise HTTPException(409, "Choose sources for the same month.")
        register = _source(
            conn, cid, period, gst["purchase_document_id"], "PURCHASE_REGISTER"
        )
        portal = _source(conn, cid, period, gst["gstr2b_document_id"], "GSTR_2B")
        if register["file_hash"] == portal["file_hash"]:
            raise HTTPException(409, "Choose two distinct CSV originals.")
        daybook = db.get_document(report["daybook_id"], conn=conn)
        try:
            data = invoice_trace.trace(
                verified_original(register),
                verified_original(portal),
                verified_original(daybook),
                report,
            )
        except invoice_trace.TraceError as exc:
            raise HTTPException(400, str(exc)) from exc
        evidence = {
            **data,
            "client_id": cid,
            "run_id": gid,
            "review_id": rid,
            "bank_fingerprint": report["fingerprint"],
            "sources": {
                "register": {"id": register["id"], "sha256": register["file_hash"]},
                "gstr2b": {"id": portal["id"], "sha256": portal["file_hash"]},
                "daybook": {
                    "id": report["daybook_id"],
                    "sha256": report["daybook_sha256"],
                },
                "statement": {
                    "id": report["statement_id"],
                    "sha256": report["statement_sha256"],
                },
            },
        }
        digest = hashlib.sha256(
            json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        db.add_audit_log(
            cid,
            actor(),
            "Inspected invoice payment evidence",
            "READ_ONLY",
            f"GST run {gid} · Bank review {rid} · Evidence {digest}",
            related_record_id=rid,
            conn=conn,
        )
        return {**evidence, "client_name": client["name"], "fingerprint": digest}
