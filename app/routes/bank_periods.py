"""Review cross-month evidence without changing any source or posting a payment."""

import csv
import hashlib
import hmac
import io
import json
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app.accounting import bank_periods as engine
from app.database import db
from app.routes import bank
from app.routes.clients_docs import verified_original
from app.routes.tally import _client, _parameters
from app.security.scope import actor

router = APIRouter(prefix="/api/bank/periods")


@router.get("/sample/{month}/{kind}")
def sample(month: str, kind: str):
    suffix = {"2026-12": "dec2026", "2027-01": "jan2027"}.get(month)
    if not suffix or kind not in {"bank", "book"}:
        raise HTTPException(404, "Practice file unavailable.")
    filename = (
        f"synthetic_bank_balances_{suffix}.csv"
        if kind == "bank"
        else f"synthetic_daybook_{suffix}.xml"
    )
    return Response(
        bank.SAMPLE.with_name(filename).read_bytes(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    client_id: str = Field(min_length=1, max_length=128)
    review_ids: list[str] = Field(min_length=2, max_length=engine.MAX_MONTHS)


class Confirmation(Selection):
    preview_id: str = Field(pattern="^[a-f0-9]{64}$")


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS bank_period_reviews(
        review_id TEXT PRIMARY KEY REFERENCES reviews(id) ON DELETE RESTRICT,
        version INTEGER NOT NULL,
        sources TEXT NOT NULL UNIQUE,
        fingerprint TEXT NOT NULL)""")


async def _selection(request, model):
    if (
        request.query_params
        or request.headers.getlist("content-type") != ["application/json"]
        or "content-encoding" in request.headers
    ):
        raise HTTPException(400, "Use a JSON selection only.")
    if not 0 < int(request.headers.get("content-length", 0)) <= 2048:
        raise HTTPException(413, "Select at most six statements.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 2048:
            raise HTTPException(413, "Selection too large.")
        raw.extend(chunk)
    try:
        selected = model.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(
            400, "Select two to six saved monthly comparisons."
        ) from exc
    return selected


def _calculate(conn, cid, ids):
    client = _client(cid, conn)
    if (
        not isinstance(ids, list)
        or not 2 <= len(ids) <= engine.MAX_MONTHS
        or any(not isinstance(v, str) or not 1 <= len(v) <= 96 for v in ids)
        or len(set(ids)) != len(ids)
    ):
        raise HTTPException(400, "Choose distinct monthly comparisons.")
    sources = []
    records = 0
    for rid in ids:
        run = bank._read(conn, rid, cid)
        if (
            run["version"] != bank.BALANCE_VERSION
            or run["status"] != "APPROVED"
            or run["daybook_status"] != "APPROVED"
        ):
            raise HTTPException(
                409,
                "Select independently approved monthly reports with balance checks.",
            )
        records += run["bank_rows"] + run["book_rows"]
        if records > engine.MAX_RECORDS:
            raise HTTPException(
                413, "Use a shorter range of at most 24,000 source records."
            )
        # Parse only optional instrument fields. The same verified XML underlies the saved review.
        doc = db.get_document(run["daybook_id"], conn=conn)
        instruments = engine.cheque_evidence(verified_original(doc), run["ledger"])
        sources.append((run, instruments))
    try:
        evidence = engine.compare(sources)
    except engine.PeriodError as exc:
        raise HTTPException(409, str(exc)) from exc
    fingerprint = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {**evidence, "fingerprint": fingerprint, "client_name": client["name"]}


def _token(request, report):
    payload = json.dumps(
        [
            "bank-periods",
            request.headers["x-ca360-session"],
            report["client_name"],
            report["fingerprint"],
        ]
    )
    return hmac.digest(request.app.state.preview_key, payload.encode(), "sha256").hex()


def _preview(request, selected):
    with db.transaction() as conn:
        report = _calculate(conn, selected.client_id, selected.review_ids)
    return {**report, "preview_id": _token(request, report)}


@router.post("/preview")
async def preview(request: Request):
    return await run_in_threadpool(
        _preview, request, await _selection(request, Selection)
    )


def _submit(request, selected):
    cid = selected.client_id
    sources = json.dumps(selected.review_ids, separators=(",", ":"))
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        report = _calculate(conn, cid, selected.review_ids)
        if not hmac.compare_digest(selected.preview_id, _token(request, report)):
            raise HTTPException(
                409, "Selection or session changed. Preview the selected months again."
            )
        prior = conn.execute(
            "SELECT review_id FROM bank_period_reviews WHERE sources=?", (sources,)
        ).fetchone()
        if prior:
            _read(conn, prior["review_id"], cid)
            return {"review_id": prior["review_id"], "reused": True}
        months = report["months"]
        summary = (
            f"{months[0]['period']} to {months[-1]['period']} · {len(report['items'])} book items · "
            f"{report['cheque_count']} identified cheques · {len(report['repeated_ids'])} repeated IDs across months."
        )
        incomplete = sum(bool(item.get("instrument_check")) for item in report["items"])
        if incomplete:
            summary += f" Incomplete cheque details · {incomplete} to check."
        if report.get("reference_alerts"):
            summary += f" References outside matched months · {len(report['reference_alerts'])} to check."
        earlier = sum(bool(item.get("earlier")) for item in report["items"])
        if earlier:
            summary += f" Prior references on outstanding items · {earlier}."
        if report.get("reversal_groups"):
            summary += (
                f" Bank reversal groups · {len(report['reversal_groups'])} to check."
            )
        if not report["continuity"]:
            summary += " Approval blocked. Check month-end balances."
        rid = "rev-" + uuid4().hex
        db.create_review(
            {
                "id": rid,
                "client_id": cid,
                "period": months[-1]["period"],
                "category": "Cross-period bank review",
                "updated_by": actor(),
                "evidence": summary,
                "proposed_action": "Review outstanding bank items",
                "draft_content": "Verify carry-forward balances, cheque details and later entries. Approval records a review only. No item is cleared.",
            },
            conn=conn,
        )
        conn.execute(
            "INSERT INTO review_authors(review_id,username) VALUES(?,?)", (rid, actor())
        )
        conn.execute(
            "INSERT INTO bank_period_reviews(review_id,version,sources,fingerprint) VALUES(?,?,?,?)",
            (rid, engine.VERSION, sources, report["fingerprint"]),
        )
        db.add_audit_log(
            cid,
            actor(),
            "Submitted cross-period comparison",
            "QUEUED_FOR_CA_REVIEW",
            summary,
            related_record_id=rid,
            conn=conn,
        )
        return {"review_id": rid, "reused": False}


@router.post("/submit")
async def submit(request: Request):
    return await run_in_threadpool(
        _submit, request, await _selection(request, Confirmation)
    )


def _read(conn, rid, cid):
    _client(cid, conn)
    link = conn.execute(
        """SELECT p.*,r.status,r.period,r.updated_by,r.updated_at,r.reviewer_comment,a.username AS preparer
        FROM bank_period_reviews p JOIN reviews r ON r.id=p.review_id JOIN review_authors a ON a.review_id=r.id
        WHERE p.review_id=? AND r.client_id=?""",
        (rid, cid),
    ).fetchone()
    if not link:
        raise HTTPException(404, "Cross-period review unavailable.")
    if link["version"] != engine.VERSION:
        raise HTTPException(409, "Check the original cross-period review version.")
    try:
        ids = json.loads(link["sources"])
    except (ValueError, TypeError, RecursionError) as exc:
        raise HTTPException(409, "Saved comparison sources unavailable.") from exc
    report = _calculate(conn, cid, ids)
    if (
        link["fingerprint"] != report["fingerprint"]
        or link["period"] != report["months"][-1]["period"]
    ):
        raise HTTPException(409, "Saved cross-period evidence no longer agrees.")
    return {
        **report,
        **{
            k: link[k]
            for k in (
                "review_id",
                "status",
                "updated_by",
                "updated_at",
                "reviewer_comment",
                "preparer",
            )
        },
    }


def _check_approval(report, username):
    if username == report["preparer"] or any(
        username in (m["preparer"], m["importer"]) for m in report["months"]
    ):
        raise HTTPException(
            403, "Approval requires a reviewer independent of every source preparer."
        )
    if not report["continuity"]:
        raise HTTPException(
            409, "Resolve gaps in bank and book balances before approval."
        )


def validate_decision(conn, rid, action, comment, edited_draft):
    link = conn.execute(
        """SELECT r.client_id FROM bank_period_reviews p JOIN reviews r ON r.id=p.review_id
        WHERE p.review_id=?""",
        (rid,),
    ).fetchone()
    if not link:
        return
    if edited_draft is not None or not 1 <= len(comment.strip()) <= 2000:
        raise HTTPException(
            400, "Keep the comparison unchanged and record a review note."
        )
    if action == "APPROVE_DRAFT":
        _check_approval(_read(conn, rid, link["client_id"]), actor())


@router.get("/{review_id}")
def inspect(request: Request, review_id: str):
    (cid,) = _parameters(request, ("client_id",))
    with db.transaction() as conn:
        return _read(conn, review_id, cid)


def report_csv(report):
    output = io.StringIO(newline="")
    fields = [
        "record",
        "review_id",
        "version",
        "fingerprint",
        "decision",
        "approved_by",
        "approved_at_utc",
        "note_once",
        "as_of",
        "client_id",
        "ledger",
        "month",
        "source_review",
        "source_fingerprint",
        "bank_opening",
        "bank_closing",
        "books_opening",
        "books_closing",
        "bank_gap",
        "books_gap",
        "movement_difference",
        "opening_difference_once",
        "movement_total_once",
        "net_gaps_once",
        "closing_difference_once",
        "item",
        "status",
        "reason",
        "case",
        "row",
        "ledger_line",
        "date",
        "voucher",
        "cheque",
        "instrument_date",
        "age_days",
        "age_band",
        "signed_inr",
        "original_outstanding_inr",
        "candidate_balance_inr",
        "transaction",
        "references",
        "source_status",
    ]
    if report.get("reversal_groups"):
        fields.extend(
            ["reversal_of", "reversal_group", "reversal_check", "reversal_net_inr_once"]
        )
    writer = csv.DictWriter(output, fields, quoting=csv.QUOTE_ALL)
    writer.writeheader()
    meta = {
        "review_id": report["review_id"],
        "version": engine.VERSION,
        "fingerprint": report["fingerprint"],
        "decision": report["status"],
        "approved_by": bank._cell(report["updated_by"]),
        "approved_at_utc": report["updated_at"],
        "note_once": bank._cell(report["reviewer_comment"]),
        "as_of": report["as_of"],
        "client_id": bank._cell(report["client_id"]),
        "ledger": bank._cell(report["ledger"]),
    }
    bridge = {
        "opening_difference_once": report["bridge"]["opening"],
        "movement_total_once": report["bridge"]["movements"],
        "net_gaps_once": report["bridge"]["net_gaps"],
        "closing_difference_once": report["bridge"]["closing"],
    }
    for month in report["months"]:
        writer.writerow(
            {
                **meta,
                "record": "month",
                **bridge,
                "movement_difference": month["movement_difference"],
                "month": month["period"],
                "source_review": month["review_id"],
                "source_fingerprint": month["fingerprint"],
                **{
                    k: month[k]
                    for k in (
                        "bank_opening",
                        "bank_closing",
                        "books_opening",
                        "books_closing",
                        "bank_gap",
                        "books_gap",
                    )
                },
            }
        )
        meta.pop("note_once", None)
        bridge = {}

    def transaction(kind, row, item=None, **extra):
        writer.writerow(
            {
                **meta,
                "record": kind,
                **extra,
                "item": item,
                "month": row["period"],
                "case": row["case"],
                "row": row["row"],
                "date": row["date"],
                "signed_inr": row["amount"],
                "transaction": bank._cell(row["id"]),
                "references": bank._cell(row["refs"]) if row["refs"] else "",
                "source_status": row["source_status"],
            }
        )

    for n, item in enumerate(report["items"], 1):
        instrument = item["cheque"]
        writer.writerow(
            {
                **meta,
                "record": "book",
                "age_band": bank._cell(item["age_band"]),
                "month": item["period"],
                "item": n,
                **{
                    k: item[k]
                    for k in (
                        "status",
                        "reason",
                        "case",
                        "row",
                        "date",
                        "age_days",
                        "source_status",
                    )
                },
                "ledger_line": item["line"],
                "voucher": bank._cell(item["voucher"]),
                "cheque": bank._cell(instrument["number"]) if instrument else "",
                "instrument_date": instrument["date"] if instrument else "",
                "signed_inr": item["amount"],
                "original_outstanding_inr": item["outstanding"],
                "candidate_balance_inr": item["candidate_balance"],
            }
        )
        for key in ("earlier", "original_bank", "later"):
            for row in item.get(key, []):
                transaction(key, row, n)
    for n, warning in enumerate(
        report.get("reference_alerts", []), len(report["items"]) + 1
    ):
        # Matching evidence has no outstanding or proposed amount. Keep
        # source case numbers and a distinct linkage to the warning instead.
        writer.writerow(
            {
                **meta,
                "record": "matched_voucher",
                "item": n,
                "month": warning["period"],
                "status": "check_reference",
                "reason": warning["reason"],
                "source_status": warning["source_status"],
                "case": warning["case"],
                "row": warning["row"],
                "ledger_line": warning["line"],
                "date": warning["date"],
                "voucher": bank._cell(warning["voucher"]),
                "signed_inr": warning["amount"],
            }
        )
        for row in warning["matched_bank"]:
            transaction("matched_bank", row, n)
        for row in warning["outside"]:
            transaction("outside_reference", row, n)
    for group in report.get("reversal_groups", []):
        for i, row in enumerate(group["rows"]):
            transaction(
                "reversal_evidence",
                row,
                reversal_group=group["group"],
                reversal_check=group["status"],
                reason=group["reason"],
                reversal_of=bank._cell(row["reversal_of"])
                if row.get("reversal_of")
                else "",
                reversal_net_inr_once=group["net"] if not i else None,
            )
    for group in report["repeated_ids"]:
        for row in group:
            transaction("repeated_id", row)
    return output.getvalue().encode("utf-8-sig")


@router.get("/{review_id}/report")
def export(request: Request, review_id: str):
    (cid,) = _parameters(request, ("client_id",))
    with db.transaction() as conn:
        report = _read(conn, review_id, cid)
        if report["status"] != "APPROVED":
            raise HTTPException(
                409, "Only approved cross-period reviews can be exported."
            )
        _check_approval(report, report["updated_by"])
        db.add_audit_log(
            cid,
            actor(),
            "Generated cross-period bank CSV",
            "APPROVED",
            "Rechecked monthly evidence",
            related_record_id=review_id,
            conn=conn,
        )
    return Response(
        report_csv(report),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="CA360-outstanding-{report["as_of"]}.csv"'
        },
    )
