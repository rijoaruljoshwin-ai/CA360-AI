"""Authenticated pilot only. Preview, explicitly save and reopen a Tally Day Book."""

import csv
import io
import hashlib
import hmac
import json
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.accounting import forensic_review, trial_balance
from app.accounting.tally import MAX_BYTES, VERSION, DayBookError, analyse
from app.database import db
from app.routes.clients_docs import _store_upload_safely, verified_original
from app.routes.tax_period import financial_year
from app.security.assignments import require_client
from app.security.scope import actor

router = APIRouter(prefix="/api/tally")
SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "synthetic_daybook_nov2026.xml"
)


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS tally_imports(
        document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE RESTRICT,
        review_id TEXT UNIQUE NOT NULL REFERENCES reviews(id) ON DELETE RESTRICT,
        parser_version INTEGER NOT NULL)""")


def _client(client_id, conn=None):
    require_client(client_id)
    client = db.get_client(client_id, conn=conn)
    if not client or client["archived_at"] or client["status"] == "Archived":
        raise HTTPException(404, "Client unavailable.")
    return client


def _parameters(request, keys):
    query = request.query_params
    if set(query) != set(keys) or any(
        len(query.getlist(k)) != 1 or not query[k] for k in keys
    ):
        raise HTTPException(400, "Check the client and period.")
    return [query[k] for k in keys]


async def _payload(request):
    if (
        request.headers.getlist("content-type") != ["application/xml"]
        or "content-encoding" in request.headers
    ):
        raise HTTPException(415, "Send an uncompressed Day Book XML file.")
    size = int(request.headers.get("content-length", 0))
    if size > MAX_BYTES:
        raise HTTPException(413, "Day Book exceeds 5 MiB.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Day Book exceeds 5 MiB.")
        data.extend(chunk)
    if not data or len(data) != size:
        raise HTTPException(400, "Missing or incomplete XML file.")
    return bytes(data)


def _preview_id(request, client, period, digest):
    # Bind confirmation to the authenticated session, client, month and exact bytes.
    key = request.app.state.preview_key
    message = json.dumps(
        [
            request.headers["x-ca360-session"],
            client["id"],
            client["name"],
            period,
            digest,
            VERSION,
        ]
    ).encode()
    return hmac.digest(key, message, "sha256").hex()


def _analyse(content, period, client_name, *, screen_for=None, document_id=None, review_id=None):
    try:
        if screen_for is not None:
            return forensic_review.analyse(content, period, screen_for, client_name=client_name,
                                           document_id=document_id, review_id=review_id)
        return analyse(content, period, client_name=client_name)
    except DayBookError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/sample")
def sample():
    return Response(
        SAMPLE.read_bytes(),
        media_type="application/xml",
        headers={
            "Content-Disposition": 'attachment; filename="synthetic_daybook_nov2026.xml"'
        },
    )


@router.post("/preview")
async def preview(request: Request):
    cid, period = _parameters(request, ("client_id", "period"))
    client = await run_in_threadpool(_client, cid)
    content = await _payload(request)
    report = await run_in_threadpool(_analyse, content, period, client["name"], screen_for=cid)
    digest = hashlib.sha256(content).hexdigest()
    return {
        **report,
        "client_id": cid,
        "client_name": client["name"],
        "trial": await run_in_threadpool(trial_balance.movements, report),
        "preview_id": _preview_id(request, client, period, digest),
    }


def _save(request, client_id, period, content):
    digest = hashlib.sha256(content).hexdigest()
    tokens = request.headers.getlist("x-ca360-preview")
    client = _client(client_id)
    expected = _preview_id(request, client, period, digest)
    if len(tokens) != 1 or not hmac.compare_digest(
        tokens[0].encode(), expected.encode()
    ):
        raise HTTPException(
            409, "Preview this client's file and month again before saving."
        )
    report = _analyse(content, period, client["name"], screen_for=client_id)
    counts = report["counts"]
    checks = report["forensics"]
    flags = len(checks["findings"])
    affected = checks["affected_count"]
    screening = (f"Payment and journal checks v{checks['version']} · "
                 f"{flags} {'flag' if flags == 1 else 'flags'} across "
                 f"{affected} {'voucher' if affected == 1 else 'vouchers'}")
    created = None
    try:
        with db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if _client(client_id, conn)["name"] != client["name"]:
                raise HTTPException(409, "Client changed. Preview again.")
            existing = db.find_document_by_hash(
                client_id, digest, period=period, conn=conn
            )
            if existing:
                link = conn.execute(
                    "SELECT review_id FROM tally_imports WHERE document_id=?",
                    (existing["id"],),
                ).fetchone()
                if not link:
                    raise HTTPException(
                        409, "This file is already registered as a different document."
                    )
                verified_original(existing)
                return {
                    "document_id": existing["id"],
                    "review_id": link[0],
                    "reused": True,
                }

            doc_id = "doc-" + uuid4().hex
            filename = f"DayBook-{period}-{digest[:10]}.xml"
            created = Path(_store_upload_safely(client_id, doc_id, filename, content))
            db.save_document(
                {
                    "id": doc_id,
                    "client_id": client_id,
                    "period": period,
                    "financial_year": financial_year(period),
                    "filename": filename,
                    "storage_path": str(created),
                    "file_hash": digest,
                    "file_size_bytes": len(content),
                    "doc_type": "tally_daybook",
                    "document_category": "TALLY_DAYBOOK",
                    "status": "Exceptions Flagged" if counts["review"] or flags else "Parsed",
                    "extracted": {"counts": counts, "version": VERSION,
                                  "screening": {"version": checks["version"], "flags": flags,
                                                "affected_count": affected}},
                    "flags": [{"severity": "warning", "code": "DAYBOOK_SCREENING",
                               "message": screening}] if flags else [],
                },
                conn=conn,
            )
            summary = (
                f"{len(report['rows'])} vouchers · {counts['included']} included · "
                f"Parser held {counts['review']} for review · {counts['excluded']} excluded · {screening}"
            )
            review = db.create_review(
                {
                    "id": "rev-" + uuid4().hex,
                    "client_id": client_id,
                    "period": period,
                    "category": "Tally Day Book",
                    "updated_by": actor(),
                    "evidence": f"{summary}\nSource {doc_id} · Parser v{VERSION}",
                    "proposed_action": "Review Day Book classifications and exceptions",
                    "draft_content": "Confirm the client, voucher types and posting evidence. Resolve flagged "
                    "items before relying on class totals. Approval records a review only.",
                },
                conn=conn,
            )
            conn.execute(
                "INSERT INTO review_authors(review_id,username) VALUES(?,?)",
                (review["id"], actor()),
            )
            conn.execute(
                "INSERT INTO tally_imports(document_id,review_id,parser_version) VALUES(?,?,?)",
                (doc_id, review["id"], VERSION),
            )
            db.add_audit_log(
                client_id,
                actor(),
                "Imported Tally Day Book for review",
                "QUEUED_FOR_CA_REVIEW",
                summary,
                related_record_id=review["id"],
                conn=conn,
            )
        return {"document_id": doc_id, "review_id": review["id"], "reused": False}
    except Exception:
        # The database transaction has rolled back. Only clean up our new file.
        if created is not None:
            created.unlink(missing_ok=True)
        raise


@router.post("/import")
async def submit(request: Request):
    client_id, period = _parameters(request, ("client_id", "period"))
    require_client(client_id)
    return await run_in_threadpool(
        _save, request, client_id, period, await _payload(request)
    )


def read_linked_document(document_id, client_id, conn, *, screen=False):
    """Recheck assignment, client, provenance and integrity before use."""
    client = _client(client_id, conn)
    doc = db.get_document(document_id, conn=conn)
    if not doc or doc["client_id"] != client_id or doc["doc_type"] != "tally_daybook":
        raise HTTPException(404, "Day Book unavailable.")
    link = conn.execute(
        """SELECT t.parser_version, t.review_id FROM tally_imports t
        JOIN reviews r ON r.id=t.review_id
        WHERE t.document_id=? AND r.client_id=? AND r.period=?""",
        (document_id, client_id, doc["period"]),
    ).fetchone()
    if not link:
        raise HTTPException(404, "Day Book unavailable.")
    if link["parser_version"] != VERSION:
        raise HTTPException(409, "This saved import needs its original parser version.")
    raw = verified_original(doc)
    report = _analyse(raw, doc["period"], client["name"], screen_for=client_id if screen else None,
                      document_id=document_id, review_id=link["review_id"])
    return {
        **report,
        "client_id": client_id,
        "client_name": client["name"],
        "document_id": document_id,
        "review_id": link["review_id"],
    }


@router.get("/documents/{doc_id}")
def inspect(request: Request, doc_id: str):
    (client_id,) = _parameters(request, ("client_id",))
    with db.transaction() as conn:
        report = read_linked_document(doc_id, client_id, conn, screen=True)
        return {**report, "trial": trial_balance.movements(report),
                "trial_columns": trial_balance.COLUMNS}


def _compare_trial(doc_id, cid, raw):
    with db.transaction() as conn:
        report = read_linked_document(doc_id, cid, conn)
        doc = db.get_document(doc_id, conn=conn)
        try:
            result = trial_balance.compare(report, raw)
        except trial_balance.BalanceError as exc:
            raise HTTPException(400, str(exc)) from exc
        evidence = dict(result, client_id=cid, document_id=doc_id, period=report["period"],
                        review_id=report["review_id"], parser_version=report["version"],
                        daybook_sha256=doc["file_hash"], controls_sha256=hashlib.sha256(raw).hexdigest())
        digest = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        db.add_audit_log(cid, actor(), "Compared trial balance", "READ_ONLY",
                         f"Trial balance v{trial_balance.VERSION} · {result['status']} · {digest}",
                         related_record_id=report["review_id"], conn=conn)
        return dict(evidence, fingerprint=digest)


@router.post("/documents/{doc_id}/trial-balance")
async def compare_trial(request: Request, doc_id: str):
    (cid,) = _parameters(request, ("client_id",))
    await run_in_threadpool(_client, cid)
    if request.headers.getlist("content-type") != ["text/csv"] or "content-encoding" in request.headers:
        raise HTTPException(415, "Send an uncompressed UTF-8 CSV.")
    size = int(request.headers.get("content-length", 0))
    if not 0 < size <= trial_balance.MAX_BYTES:
        raise HTTPException(413, "Choose a non-empty CSV up to 2 MiB.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > size:
            raise HTTPException(400, "Check the CSV length.")
        raw.extend(chunk)
    if len(raw) != size:
        raise HTTPException(400, "Incomplete CSV.")
    return await run_in_threadpool(_compare_trial, doc_id, cid, bytes(raw))


def _forensic_csv(report):
    review = report["forensics"]
    output = io.StringIO(newline="")
    fields = ("record", "rule", "group", "role", "voucher_row", "voucher", "date", "status",
              "ledger_line", "allocation", "share_inr", "voucher_debit_inr", "detail", "guidance",
              "client_id", "document_id", "period", "source_sha256", "fingerprint", "version",
              "review_id", "parser_version", "step", "ledger_name", "side", "raw_amount", "cheque_number", "instrument_date")

    def literal(text):
        return "'" + " ".join(text.splitlines()).replace("\t", " ")

    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerow(dict(record="scope", client_id=literal(report["client_id"]),
                         document_id=literal(report["document_id"]), period=report["period"],
                         source_sha256=review["daybook_sha256"], fingerprint=review["fingerprint"],
                         review_id=literal(report["review_id"]), parser_version=review["parser_version"],
                         version=review["version"], detail=json.dumps(report["counts"], sort_keys=True),
                         guidance="Review only. Groups overlap. Do not total rows or infer loss."))
    referenced = set()
    for index, flag in enumerate(review["findings"], 1):
        writer.writerow(dict(record="finding", rule=flag["code"], group=index,
                             detail=json.dumps(flag["detail"], sort_keys=True, ensure_ascii=False),
                             guidance=flag["guidance"]))
        for src in flag["sources"]:
            referenced.add(src["position"])
            row = report["rows"][src["position"]-1]
            writer.writerow(dict(record="source", group=index, role=src["role"], voucher_row=row["position"],
                                 voucher=literal(row["number"]), date=row["date"], status=row["status"],
                                 ledger_line=src.get("line"), allocation=src.get("allocation"),
                                 share_inr=src.get("amount"), voucher_debit_inr=row["debit"], step=src.get("step")))
    # Emit raw lines once, even when a voucher appears in several groups.
    # Held vouchers can contain malformed amounts, so preserve those as text.
    for position in sorted(referenced):
        row = report["rows"][position-1]
        for index, line in enumerate(row["lines"], 1):
            cheque = line.get("cheque") or {}
            writer.writerow(dict(record="ledger_line", voucher_row=position, ledger_line=index,
                                 ledger_name=literal(line["ledger"]), side=line["side"],
                                 raw_amount=literal(line["amount"]),
                                 cheque_number=literal(cheque["number"]) if cheque.get("number") else None,
                                 instrument_date=cheque.get("date")))
    for position in review["unsupported_bill_positions"]:
        writer.writerow(dict(record="unverified_bill_link", voucher_row=position))
    return output.getvalue()


@router.get("/documents/{doc_id}/forensic-report")
def export_forensics(request: Request, doc_id: str):
    cid, expected = _parameters(request, ("client_id", "fingerprint"))
    with db.transaction() as conn:
        report = read_linked_document(doc_id, cid, conn, screen=True)
        digest = report["forensics"]["fingerprint"]
        if expected != digest:
            raise HTTPException(409, "Reopen the Day Book to verify the selected evidence.")
        data = _forensic_csv(report)
        db.add_audit_log(cid, actor(), "Exported Day Book checks", "READ_ONLY",
                         f"Evidence {digest}", related_record_id=report["review_id"], conn=conn)
    return Response(data, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="CA360-Day-Book-checks.csv"'})
