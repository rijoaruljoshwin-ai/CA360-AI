"""Authenticated, immutable comparisons of bank statements with saved Day Books."""

import csv
import hashlib
import hmac
import io
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.accounting import statement_import as adapter
from app.accounting.bank import (
    BALANCE_VERSION,
    CONTROL_FIELDS,
    MAX_BYTES,
    VERSION,
    StatementError,
    reconcile,
)
from app.database import db
from app.routes.clients_docs import _store_upload_safely, verified_original
from app.routes.tally import _client, _parameters, read_linked_document
from app.routes.tax_period import financial_year
from app.security.scope import actor

router = APIRouter(prefix="/api/bank")
SAMPLE = Path(__file__).resolve().parents[2] / "sample_data/synthetic_bank_nov2026.csv"


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_runs(
        review_id TEXT PRIMARY KEY REFERENCES reviews(id) ON DELETE RESTRICT,
        daybook_id TEXT NOT NULL REFERENCES tally_imports(document_id) ON DELETE RESTRICT,
        statement_id TEXT NOT NULL REFERENCES documents(id) ON DELETE RESTRICT,
        engine_version INTEGER NOT NULL,
        fingerprint TEXT NOT NULL,
        UNIQUE(daybook_id, statement_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_import_settings(
        review_id TEXT PRIMARY KEY REFERENCES bank_runs(review_id) ON DELETE RESTRICT,
        storage_path TEXT NOT NULL, file_hash TEXT NOT NULL)""")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _compute(conn, client_id, daybook_id, raw, options=None, *, replay=False):
    book = read_linked_document(daybook_id, client_id, conn)
    doc = db.get_document(daybook_id, conn=conn)
    try:
        if options is None:
            comparison = reconcile(raw, book)
        else:
            normalized, mapping = adapter.convert(raw, book, options, replay=replay)
            comparison = reconcile(normalized, book)
            comparison["statement_import"] = mapping
    except StatementError as exc:
        raise HTTPException(400, str(exc)) from exc
    report = {
        **comparison,
        "client_id": client_id,
        "daybook_id": daybook_id,
        "daybook_version": book["version"],
        "daybook_sha256": doc["file_hash"],
        "daybook_review_id": book["review_id"],
        "statement_sha256": _digest(raw),
    }
    fingerprint = _digest(
        json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    )
    # Dynamic review status isn't part of the accounting evidence.
    status = db.get_review(book["review_id"], conn=conn)["status"]
    return {
        **report,
        "client_name": book["client_name"],
        "daybook_status": status,
        "fingerprint": fingerprint,
    }


def _confirmation(request, result):
    message = json.dumps(
        [
            "bank",
            request.headers["x-ca360-session"],
            result["client_name"],
            result["fingerprint"],
        ]
    )
    return hmac.digest(request.app.state.preview_key, message.encode(), "sha256").hex()


async def _input(request, *, inspect_only=False):
    client_id, daybook_id = _parameters(request, ("client_id", "daybook_id"))
    await run_in_threadpool(_client, client_id)
    types = request.headers.getlist("content-type")
    mapped = not inspect_only and types == [adapter.MEDIA]
    if (not mapped and types != ["text/csv"]) or "content-encoding" in request.headers:
        raise HTTPException(415, "Send uncompressed CSV.")
    limit = MAX_BYTES + (adapter.MAX_OPTIONS + 1 if mapped else 0)
    size = int(request.headers.get("content-length", 0))
    if not 0 < size <= limit:
        raise HTTPException(413, "Choose a non-empty CSV up to 2 MiB.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "CSV exceeds 2 MiB.")
        data.extend(chunk)
    if len(data) != size:
        raise HTTPException(400, "Incomplete statement.")
    raw = bytes(data)
    options = None
    if mapped:
        # One bounded UTF-8 JSON line followed by unmodified CSV bytes. Keep
        # client-specific settings out of URLs, logs and multipart temp files.
        settings, separator, raw = raw.partition(b"\n")
        if not separator or not raw:
            raise HTTPException(400, "Missing mapping or statement.")
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, "CSV exceeds 2 MiB.")
        try:
            options = adapter.decode_options(settings)
        except StatementError as exc:
            raise HTTPException(400, str(exc)) from exc
    return client_id, daybook_id, raw, options


def _columns(client_id, daybook_id, raw):
    with db.transaction() as conn:
        book = read_linked_document(daybook_id, client_id, conn)
        if db.get_review(book["review_id"], conn=conn)["status"] == "REJECTED":
            raise HTTPException(409, "Select a Day Book that has not been rejected.")
    try:
        return adapter.columns(raw, book)
    except StatementError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/columns")
async def columns(request: Request):
    client_id, daybook_id, raw, _ = await _input(request, inspect_only=True)
    return await run_in_threadpool(_columns, client_id, daybook_id, raw)


def _return_exercise():
    # Fixed package only. Never collect other files from a sample or upload directory.
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        for name in (
            "RETURN-EXERCISE.md",
            "synthetic_group_register.csv",
            "synthetic_group_2b.csv",
            "synthetic_group_payment.xml",
            "synthetic_return_nov2026.csv",
            "synthetic_daybook_dec2026.xml",
            "synthetic_return_dec2026.csv",
            "synthetic_return_mapped.csv",
        ):
            archive.writestr(
                ZipInfo(name),
                SAMPLE.with_name(name).read_bytes(),
                compress_type=ZIP_DEFLATED,
            )
    return Response(
        out.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="CA360-return-exercise.zip"'
        },
    )


@router.get("/sample")
def sample(balances: bool = False, mapped: bool = False, returns: bool = False):
    if sum((balances, mapped, returns)) > 1:
        raise HTTPException(400, "Select one practice format.")
    if returns:
        return _return_exercise()
    if mapped:
        selected = SAMPLE.with_name("synthetic_statement_export_nov2026.csv")
    elif balances:
        selected = SAMPLE.with_name("synthetic_bank_balances_nov2026.csv")
    else:
        selected = SAMPLE
    return Response(
        selected.read_bytes(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{selected.name}"'},
    )


def _preview(request, client_id, daybook_id, raw, options):
    with db.transaction() as conn:
        result = _compute(conn, client_id, daybook_id, raw, options)
    if result["daybook_status"] == "REJECTED":
        raise HTTPException(409, "Select a Day Book that has not been rejected.")
    return {**result, "preview_id": _confirmation(request, result)}


@router.post("/preview")
async def preview(request: Request):
    return await run_in_threadpool(_preview, request, *await _input(request))


def _store(conn, doc_id, client_id, period, raw, digest, path):
    db.save_document(
        {
            "id": doc_id,
            "client_id": client_id,
            "period": period,
            "financial_year": financial_year(period),
            "filename": f"Bank-{period}-{digest[:10]}.csv",
            "storage_path": str(path),
            "file_hash": digest,
            "file_size_bytes": len(raw),
            "doc_type": "bank_reconciliation_csv",
            "document_category": "BANK_RECONCILIATION",
            "status": "Parsed",
            "extracted": {},
            "flags": [],
        },
        conn=conn,
    )


def _balance_note(balances):
    # Review and audit summaries flag gaps without copying balances into the database.
    if not balances:
        return " · Movements only. Opening and closing balances were not checked."
    if balances["status"] != "consistent":
        return " · Approval blocked. Check the book closing balance and voucher completeness."
    gaps = [
        name
        for name in ("opening", "closing")
        if balances[name + "_difference"] != "0.00"
    ]
    if gaps:
        return " · Investigate the " + " and ".join(gaps) + " balance differences."
    return " · Supplied balances agree. Verify source completeness."


def _save(request, client_id, daybook_id, raw, options):
    tokens = request.headers.getlist("x-ca360-preview")
    if len(tokens) != 1:
        raise HTTPException(409, "Preview the statement first.")
    created = []
    try:
        with db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            report = _compute(conn, client_id, daybook_id, raw, options)
            if not hmac.compare_digest(
                tokens[0].encode(), _confirmation(request, report).encode()
            ):
                raise HTTPException(409, "Source or session changed. Preview again.")
            if report["daybook_status"] == "REJECTED":
                raise HTTPException(409, "The Day Book was rejected.")
            period, digest = report["period"], report["statement_sha256"]
            doc = db.find_document_by_hash(client_id, digest, period=period, conn=conn)
            if doc:
                if doc["doc_type"] != "bank_reconciliation_csv":
                    raise HTTPException(
                        409,
                        "This statement is registered under a different document type.",
                    )
                verified_original(doc)
                doc_id = doc["id"]
                existing = conn.execute(
                    "SELECT review_id, fingerprint FROM bank_runs WHERE daybook_id=? AND statement_id=?",
                    (daybook_id, doc_id),
                ).fetchone()
                if existing:
                    if existing["fingerprint"] != report["fingerprint"]:
                        raise HTTPException(
                            409,
                            "Existing reconciliation evidence differs. Check the saved run.",
                        )
                    _read(conn, existing["review_id"], client_id)
                    return {
                        "review_id": existing["review_id"],
                        "statement_id": doc_id,
                        "reused": True,
                    }
            else:
                doc_id = "doc-" + uuid4().hex
                name = f"Bank-{period}-{digest[:10]}.csv"
                created.append(Path(_store_upload_safely(client_id, doc_id, name, raw)))
                _store(conn, doc_id, client_id, period, raw, digest, created[-1])
            rid = "rev-" + uuid4().hex
            summary = (
                f"{report['bank_rows']} bank rows · {report['book_rows']} vouchers · "
                f"{report['exceptions']} exceptions in transaction matching"
            )
            if options is not None:
                summary += " · Mapped CSV. Verify the column choices and INR ledger."
            if report.get("reversal_groups"):
                summary += f" · {len(report['reversal_groups'])} reversal groups require inspection."
            summary += _balance_note(report.get("balances"))
            db.create_review(
                {
                    "id": rid,
                    "client_id": client_id,
                    "period": period,
                    "category": "Bank reconciliation",
                    "updated_by": actor(),
                    "evidence": f"{summary}\nStatement {doc_id} · Day Book {daybook_id} · Engine v{report['version']}",
                    "proposed_action": "Review bank reconciliation",
                    "draft_content": "Check the bank ledger, statement ownership and open exceptions. Approval records review of these results only.",
                },
                conn=conn,
            )
            conn.execute(
                "INSERT INTO review_authors(review_id,username) VALUES(?,?)",
                (rid, actor()),
            )
            conn.execute(
                """INSERT INTO bank_runs(review_id,daybook_id,statement_id,engine_version,fingerprint)
                            VALUES(?,?,?,?,?)""",
                (rid, daybook_id, doc_id, report["version"], report["fingerprint"]),
            )
            if options is not None:
                settings = adapter.encode_options(options)
                created.append(
                    Path(
                        _store_upload_safely(
                            client_id, rid, "statement-mapping.json", settings
                        )
                    )
                )
                conn.execute(
                    "INSERT INTO bank_import_settings(review_id, storage_path, file_hash) VALUES(?,?,?)",
                    (rid, str(created[-1]), _digest(settings)),
                )
            db.add_audit_log(
                client_id,
                actor(),
                "Submitted bank reconciliation",
                "QUEUED_FOR_CA_REVIEW",
                summary,
                related_record_id=rid,
                conn=conn,
            )
        return {"review_id": rid, "statement_id": doc_id, "reused": False}
    except Exception:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise


@router.post("/submit")
async def submit(request: Request):
    return await run_in_threadpool(_save, request, *await _input(request))


def _read(conn, rid, client_id):
    _client(client_id, conn)
    link = conn.execute(
        """
        SELECT b.*,r.period,r.status,r.updated_by,r.updated_at,r.reviewer_comment,
               a.username AS preparer,t.username AS importer
        FROM bank_runs b JOIN reviews r ON b.review_id=r.id
        JOIN review_authors a ON a.review_id=r.id
        JOIN tally_imports i ON i.document_id=b.daybook_id
        JOIN review_authors t ON t.review_id=i.review_id
        WHERE r.id=? AND r.client_id=?""",
        (rid, client_id),
    ).fetchone()
    if not link:
        raise HTTPException(404, "Reconciliation unavailable.")
    if link["engine_version"] not in (VERSION, BALANCE_VERSION):
        raise HTTPException(409, "This run requires its original matching engine.")
    doc = db.get_document(link["statement_id"], conn=conn)
    if (
        not doc
        or doc["client_id"] != client_id
        or doc["period"] != link["period"]
        or doc["doc_type"] != "bank_reconciliation_csv"
    ):
        raise HTTPException(409, "Check the original statement.")
    settings = conn.execute(
        "SELECT storage_path,file_hash FROM bank_import_settings WHERE review_id=?",
        (rid,),
    ).fetchone()
    options = None
    if settings:
        try:
            options = adapter.decode_options(verified_original(dict(settings)))
        except StatementError as exc:
            raise HTTPException(
                409, "Stored statement mapping is unavailable."
            ) from exc
    try:
        result = _compute(
            conn,
            client_id,
            link["daybook_id"],
            verified_original(doc),
            options,
            replay=True,
        )
    except HTTPException as exc:
        if exc.status_code == 400 and options is not None:
            raise HTTPException(
                409,
                "The saved statement mapping no longer validates. Retain the original and review a corrected source.",
            ) from exc
        raise
    if (
        result["version"] != link["engine_version"]
        or result["period"] != link["period"]
        or result["fingerprint"] != link["fingerprint"]
    ):
        raise HTTPException(409, "Saved evidence differs from the current calculation.")
    return {**result, **dict(link)}


def _require_consistent_book(result):
    if (
        result["version"] == BALANCE_VERSION
        and result["balances"]["status"] != "consistent"
    ):
        raise HTTPException(
            409,
            "Book closing balance cannot be verified. Request evidence or submit corrected sources.",
        )


def validate_decision(conn, rid, action, comment, edited_draft):
    source = conn.execute(
        """SELECT r.client_id FROM bank_runs b JOIN reviews r ON r.id=b.review_id
                             WHERE b.review_id=?""",
        (rid,),
    ).fetchone()
    if not source:
        return
    if edited_draft is not None or not 1 <= len(comment.strip()) <= 2000:
        raise HTTPException(
            400,
            "Keep the bank review unchanged and add a note of up to 2,000 characters.",
        )
    if action == "APPROVE_DRAFT":
        result = _read(conn, rid, source["client_id"])
        if actor() in (result["importer"], result["preparer"]):
            raise HTTPException(
                403, "Approval requires a reviewer independent of both sources."
            )
        if result["daybook_status"] != "APPROVED":
            raise HTTPException(409, "Obtain independent Day Book approval first.")
        _require_consistent_book(result)


@router.get("/runs/{review_id}")
def inspect(request: Request, review_id: str):
    (cid,) = _parameters(request, ("client_id",))
    with db.transaction() as conn:
        return _read(conn, review_id, cid)


def _cell(value):
    # Keep user-supplied identifiers as literal text even in spreadsheet software.
    return "'" + str(value).replace("\r", " ").replace("\n", " ").replace("\t", " ")


BALANCE_TOTALS = [
    *CONTROL_FIELDS,
    "opening_difference",
    "positive_case_total",
    "negative_case_total",
    "books_expected_closing",
    "books_control_difference",
    "closing_difference",
]


def report_csv(run):
    # Legacy exports retain the same columns and byte layout.
    balances = run.get("balances")
    extra_fields = []
    extra_totals = ()
    if balances:
        extra_fields = [
            "running_balance_inr",
            "balance_check",
            *(key + "_inr_once" for key in BALANCE_TOTALS),
        ]
        extra_totals = tuple(balances[key] for key in BALANCE_TOTALS)
    mapping = run.get("statement_import")
    mapping_once = ()
    if mapping:
        extra_fields.extend(
            [
                "mapping_version_once",
                "date_format_once",
                "column_mapping_once",
                "ignored_columns_once",
                "mapping_sha256_once",
                "normalized_sha256_once",
            ]
        )
        mapping_once = (
            mapping["version"],
            _cell(mapping["date_format"]),
            _cell(json.dumps(mapping["columns"], ensure_ascii=False, sort_keys=True)),
            mapping["ignored_columns"],
            mapping["mapping_sha256"],
            mapping["normalized_sha256"],
        )
    group_rows = {}
    if run.get("reversal_groups"):
        extra_fields.extend(
            ["reversal_of", "reversal_group", "reversal_check", "reversal_net_inr_once"]
        )
        for group in run["reversal_groups"]:
            for i, entry in enumerate(group["rows"]):
                group_rows[entry["row"]] = (
                    _cell(entry["reversal_of"]) if entry.get("reversal_of") else "",
                    group["group"],
                    group["status"],
                    group["net"] if not i else None,
                )
    blank_totals = (None,) * len(extra_totals)
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "review_id",
            "decision",
            "preparer",
            "approved_by",
            "approved_at_utc",
            "client_id",
            "month",
            "ledger",
            "statement_id",
            "daybook_id",
            "engine_version",
            "evidence_sha256",
            "statement_sha256",
            "daybook_sha256",
            "daybook_review_id",
            "exception_cases",
            "unvalued_vouchers",
            "review_note_once",
            "bank_net_inr_once",
            "known_books_net_inr_once",
            "bank_less_books_inr_once",
            "case",
            "status",
            "reason",
            "case_difference_inr_once",
            "source",
            "source_row",
            "date",
            "reference",
            "voucher_refs",
            "ledger_lines",
            "signed_amount_inr",
            *extra_fields,
        ]
    )
    meta = [
        run["review_id"],
        run["status"],
        _cell(run["preparer"]),
        _cell(run["updated_by"]),
        run["updated_at"],
        _cell(run["client_id"]),
        run["period"],
        _cell(run["ledger"]),
        run["statement_id"],
        run["daybook_id"],
        run["version"],
        run["fingerprint"],
        run["statement_sha256"],
        run["daybook_sha256"],
        run["daybook_review_id"],
        run["exceptions"],
        run["unvalued"],
    ]
    # Report-wide values occur only once. This also bounds output for long notes.
    summary = (
        _cell(run["reviewer_comment"]),
        run["bank_net"],
        run["books_net"],
        run["difference"],
    )
    for n, case in enumerate(run["cases"], 1):
        delta = case["difference"]
        for source in ("bank", "books"):
            for row in case[source]:
                extra = (
                    (row.get("running_balance"), balances["status"], *extra_totals)
                    if balances
                    else ()
                )
                writer.writerow(
                    [
                        *meta,
                        *summary,
                        n,
                        case["status"],
                        case["reason"],
                        delta,
                        source,
                        row["row"],
                        row["date"],
                        _cell(row["id"]),
                        _cell(row["refs"]) if row.get("refs") else "",
                        "|".join(map(str, row.get("lines", []))),
                        row["amount"],
                        *extra,
                        *mapping_once,
                        *(
                            (
                                group_rows.get(row["row"], (None,) * 4)
                                if source == "bank"
                                else (None,) * 4
                            )
                            if group_rows
                            else ()
                        ),
                    ]
                )
                extra_totals = blank_totals
                mapping_once = (None,) * len(mapping_once)
                delta = None
                summary = (None, None, None, None)
    return output.getvalue().encode("utf-8-sig")


@router.get("/runs/{review_id}/report")
def export(request: Request, review_id: str):
    (cid,) = _parameters(request, ("client_id",))
    with db.transaction() as conn:
        run = _read(conn, review_id, cid)
        if run["status"] != "APPROVED" or run["daybook_status"] != "APPROVED":
            raise HTTPException(
                409, "Only independently approved comparisons can be exported."
            )
        _require_consistent_book(run)
        db.add_audit_log(
            cid,
            actor(),
            "Generated bank reconciliation CSV",
            "APPROVED",
            "Rechecked both originals",
            related_record_id=review_id,
            conn=conn,
        )
    return Response(
        report_csv(run),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="CA360-bank-{run["period"]}.csv"'
        },
    )
