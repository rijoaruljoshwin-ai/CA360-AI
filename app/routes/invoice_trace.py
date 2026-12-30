"""Read-only trace from selected GST originals to approved bank evidence."""

import csv
import hashlib
import io
import json

from fastapi import APIRouter, HTTPException, Request, Response

from app.accounting import invoice_trace, supplier_rollforward
from app.database import db
from app.routes import bank, bank_periods
from app.routes.clients_docs import verified_original
from app.routes.tally import _client, _parameters
from app.security.scope import actor

router = APIRouter(prefix="/api/invoice-trace")


def _ranges(conn, cid):
    """Expose only month IDs already available to this assigned client."""
    candidates = []
    monthly = set()
    for row in conn.execute(
        """SELECT b.review_id, b.sources FROM bank_period_reviews b
           JOIN reviews r ON r.id=b.review_id
           WHERE r.client_id=? AND r.status='APPROVED' AND b.version=?
           ORDER BY r.created_at DESC,r.rowid DESC LIMIT 100""",
        (cid, bank_periods.engine.VERSION),
    ):
        try:
            ids = json.loads(row["sources"])
        except (ValueError, TypeError, RecursionError):
            continue
        if (
            isinstance(ids, list)
            and 2 <= len(ids) <= bank_periods.engine.MAX_MONTHS
            and all(isinstance(i, str) and 1 <= len(i) <= 96 for i in ids)
            and len(set(ids)) == len(ids)
        ):
            candidates.append((row["review_id"], ids))
            monthly.update(ids)
    if not monthly:
        return []
    # At most 100 ranges x 6 months. Do not load every comparison in a firm's
    # history to populate one client's selector. Bind all IDs as values.
    marks = ",".join("?" for _ in monthly)
    approved = dict(
        conn.execute(
            """SELECT r.id, r.period FROM bank_runs b JOIN reviews r ON r.id=b.review_id
               WHERE r.status='APPROVED' AND r.client_id=? AND r.id IN ("""
            + marks
            + ")",
            (cid, *monthly),
        )
    )
    choices = []
    for rid, ids in candidates:
        if all(i in approved for i in ids):
            choices.append(
                {
                    "id": rid,
                    "monthly_ids": ids,
                    "from": approved[ids[0]],
                    "through": approved[ids[-1]],
                }
            )
    return choices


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
        return {"runs": [dict(r) for r in runs], "ranges": _ranges(conn, cid)}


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


def _selection(request, *, exporting=False):
    keys = ["client_id", "review_id", "run_id"]
    if exporting:
        keys.append("fingerprint")
    if "range_id" in request.query_params:
        keys.append("range_id")
    return dict(zip(keys, _parameters(request, keys), strict=True))


@router.get("/compare")
def compare(request: Request):
    return _evaluate(**_selection(request))


@router.get("/allocations")
def export(request: Request):
    return _evaluate(**_selection(request, exporting=True))


def _evaluate(client_id, review_id, run_id, fingerprint=None, range_id=None):
    cid, rid, gid, expected = client_id, review_id, run_id, fingerprint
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
        window = (
            bank_periods._read(conn, range_id, cid) if range_id is not None else None
        )
        if window and window["status"] != "APPROVED":
            raise HTTPException(409, "Use an independently approved range review.")
        daybook = db.get_document(report["daybook_id"], conn=conn)
        try:
            data = invoice_trace.trace(
                verified_original(register),
                verified_original(portal),
                verified_original(daybook),
                report,
                window=window,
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
        if expected is not None:
            if expected != digest:
                raise HTTPException(
                    409, "Evidence changed. Open the invoice trace again."
                )
            worksheet = _worksheet(evidence, digest)
        db.add_audit_log(
            cid,
            actor(),
            "Inspected invoice payment evidence"
            if expected is None
            else "Generated bill allocation worksheet",
            "READ_ONLY",
            f"GST run {gid} · Bank review {rid} · Evidence {digest}"
            + (f" · Range {range_id}" if range_id else ""),
            related_record_id=rid,
            conn=conn,
        )
        if expected is None:
            return {**evidence, "client_name": client["name"], "fingerprint": digest}
    return Response(
        worksheet,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="CA360-bill-allocations-{period}.csv"'
        },
    )


def _worksheet_links(evidence, payments):
    """Index by source row so overlapping alerts never duplicate a movement."""
    cases = {v["case"] for v in payments}
    rows = {}
    for kind in ("reversal_groups", "reference_checks"):
        for group in evidence.get(kind, []):
            if not any(
                r["period"] == evidence["period"] and r["case"] in cases
                for r in group["rows"]
            ):
                continue
            for r in group["rows"]:
                _, link = rows.setdefault(
                    (r["period"], r["row"]), (r, {"period": r["period"]})
                )
                if kind == "reversal_groups":
                    link.update(
                        reversal_group=group["group"],
                        reversal_of=bank._cell(r["reversal_of"])
                        if r.get("reversal_of")
                        else "",
                        reversal_check=group["status"],
                    )
                else:
                    link.setdefault("reference_checks", []).append(
                        f"{group['status']}-{group['group']}"
                    )
    for _, link in rows.values():
        if "reference_checks" in link:
            link["reference_checks"] = "|".join(link["reference_checks"])
    return rows


def _worksheet(evidence, digest):
    """Separate the payment, bank and bill amounts so each is recorded once."""
    payments = evidence["shared_payments"] + evidence.get("withholding_payments", []) + [
        v for v in evidence["unlinked"] if v.get("problem")
    ]
    if not payments:
        raise HTTPException(409, "No allocation worksheet for this selection.")
    out = io.StringIO(newline="")
    fields = (
        "record",
        "period",
        "source",
        "source_id",
        "sha256",
        "daybook_row",
        "voucher",
        "date",
        "case",
        "bank_status",
        "payment_inr",
        "statement_row",
        "transaction",
        "bank_signed_inr",
        "allocation",
        "gstin",
        "invoice",
        "declared_inr",
        "linked_inr",
        "status",
        "reason",
    )
    window = evidence.get("return_window")
    if window or evidence.get("reversal_groups"):
        fields += (
            "reversal_group",
            "reversal_of",
            "reversal_check",
            "return_evidence_inr",
        )
    if evidence.get("reference_checks"):
        fields += ("reference_checks", "reference_evidence_inr")
    has_tds = any("withholding" in v for v in payments)
    if has_tds:
        fields += (
            "supplier_line", "bank_line", "tds_line", "tds_ledger",
            "supplier_debit_inr", "bank_credit_inr", "tds_credit_inr",
            "supplier_allocation_inr", "gross_less_allocated_inr", "tax_difference_inr",
        )
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    writer.writerow(
        {
            "record": "trace",
            "period": evidence["period"],
            "sha256": digest,
            "status": "REVIEW_ONLY",
            "reason": (
                "See return_window for reviewed months. "
                if window
                else "Monthly evidence only. Other months are outside this trace. "
            )
            + "Separate payment, bank and allocation amounts. No entry posted.",
        }
    )
    for name, doc in evidence["sources"].items():
        writer.writerow(
            {
                "record": "source",
                "source": name,
                "source_id": bank._cell(doc["id"]),
                "sha256": doc["sha256"],
            }
        )
    if window:
        writer.writerow(
            {
                "record": "return_window",
                "source_id": bank._cell(window["review_id"]),
                "period": window["from"] + " to " + window["through"],
                "sha256": window["fingerprint"],
            }
        )
    group_rows = _worksheet_links(evidence, payments)
    for v in sorted(payments, key=lambda r: r["row"]):
        tds = v.get("withholding")
        common = {
            "daybook_row": v["row"],
            "case": v["case"],
            "status": "withheld" if not v["supported"] else ("review" if tds else "linked"),
        }
        credits = {}
        if tds:
            credits = {
                "supplier_line": tds["supplier_line"],
                "bank_line": tds["bank_line"],
                "tds_line": tds["tds_line"],
                "tds_ledger": bank._cell(tds["ledger"]),
            }
            if v["supported"]:
                credits.update(
                    supplier_debit_inr=v["amount"],
                    bank_credit_inr=tds["bank_credit"],
                    tds_credit_inr=tds["tds_credit"],
                    reason="Ledger evidence only. Verify withholding separately. No per-bill cash split.",
                )
        writer.writerow(
            {
                **common,
                "record": "payment",
                "voucher": bank._cell(v["voucher"]),
                "date": v["date"],
                "payment_inr": v["amount"] if not tds and v.get("allocations") else None,
                "bank_status": v["bank_status"],
                "reason": v.get("problem", ""),
                **credits,
            }
        )
        for row in v["bank"]:
            writer.writerow(
                {
                    **common,
                    **group_rows.pop((evidence["period"], row["row"]), (None, {}))[1],
                    "record": "bank",
                    "statement_row": row["row"],
                    "date": row["date"],
                    "transaction": bank._cell(row["id"]),
                    "bank_signed_inr": row["amount"],
                }
            )
        for a in v.get("allocations", []):
            writer.writerow(
                {
                    **common,
                    "record": "allocation",
                    "allocation": a["position"],
                    "gstin": bank._cell(a["gstin"]),
                    "invoice": bank._cell(a["invoice"]),
                    "declared_inr": a["amount"],
                    "linked_inr": a["amount"] if v["supported"] and not tds else None,
                    **({"supplier_allocation_inr": a["amount"]} if tds and v["supported"] else {}),
                }
            )
    if has_tds:
        # A bill may occur in several payments. Emit differences once per bill.
        for item in evidence["items"]:
            if "supplier_allocated" in item:
                writer.writerow({
                    "record": "invoice_review",
                    "status": "review",
                    "gstin": bank._cell(item["gstin"]),
                    "invoice": bank._cell(item["invoice"]),
                    "gross_less_allocated_inr": item["gross_less_allocated"],
                    "tax_difference_inr": item["tax_difference"],
                    "reason": " ".join(item["issues"]),
                })
    for row, link in group_rows.values():
        kind = "reversal" if "reversal_group" in link else "reference"
        column = (
            "return_evidence_inr" if kind == "reversal" else "reference_evidence_inr"
        )
        writer.writerow(
            {
                **link,
                "record": kind + "_evidence",
                "statement_row": row["row"],
                "case": row["case"],
                "date": row["date"],
                "transaction": bank._cell(row["id"]),
                column: row["amount"],
            }
        )
    return out.getvalue().encode("utf-8-sig")


@router.get("/rollforward")
def rollforward(request: Request):
    return _rollforward(request)


@router.get("/rollforward-report")
def rollforward_report(request: Request):
    return _rollforward(request, exporting=True)


def _rollforward(request, exporting=False):
    keys = ["client_id", "range_id", "run_ids"] + (["fingerprint"] if exporting else [])
    if "prior_review_id" in request.query_params:
        keys.append("prior_review_id")
    selection = dict(zip(keys, _parameters(request, keys), strict=True))
    cid, rid = selection["client_id"], selection["range_id"]
    ids = selection["run_ids"].split(",")
    if (
        not 2 <= len(ids) <= bank_periods.engine.MAX_MONTHS
        or len(set(ids)) != len(ids)
        or any(not 1 <= len(i) <= 96 for i in [cid, rid, *ids])
    ):
        raise HTTPException(400, "Choose one distinct GST comparison per selected month.")
    with db.transaction() as conn:
        client = _client(cid, conn)
        window = bank_periods._read(conn, rid, cid)
        if window["status"] != "APPROVED" or not window["continuity"]:
            raise HTTPException(409, "Use an independently approved continuous range.")
        if len(ids) != len(window["months"]):
            raise HTTPException(400, "Choose one GST comparison for every month.")
        prior = None
        if "prior_review_id" in selection:
            if len(selection["prior_review_id"]) > 96:
                raise HTTPException(400, "Check the preceding month review ID.")
            prior = bank._read(conn, selection["prior_review_id"], cid)
        inputs, originals = [], []
        hashes = set()
        for gid, month in zip(ids, window["months"], strict=True):
            run = conn.execute(
                "SELECT * FROM reconciliation_runs WHERE id=? AND client_id=?", (gid, cid)
            ).fetchone()
            if not run or run["period"] != month["period"]:
                raise HTTPException(409, "Select GST source pairs for the approved months in order.")
            period = month["period"]
            register = _source(conn, cid, period, run["purchase_document_id"], "PURCHASE_REGISTER")
            portal = _source(conn, cid, period, run["gstr2b_document_id"], "GSTR_2B")
            # Distinct originals within and across periods. A monthly re-upload
            # must not silently multiply invoices or portal evidence.
            for doc in (register, portal):
                if doc["file_hash"] in hashes:
                    raise HTTPException(409, "Use distinct monthly register and GSTR-2B originals.")
                hashes.add(doc["file_hash"])
            report = bank._read(conn, month["review_id"], cid)
            bank._require_consistent_book(report)
            daybook = db.get_document(report["daybook_id"], conn=conn)
            inputs.append((verified_original(register), verified_original(portal),
                           verified_original(daybook), report))
            originals.append({
                "period": period, "run_id": gid, "review_id": month["review_id"],
                "bank_fingerprint": report["fingerprint"],
                "register": {"id": register["id"], "sha256": register["file_hash"]},
                "gstr2b": {"id": portal["id"], "sha256": portal["file_hash"]},
                "daybook": {"id": report["daybook_id"], "sha256": report["daybook_sha256"]},
                "statement": {"id": report["statement_id"], "sha256": report["statement_sha256"]},
            })
        try:
            data = supplier_rollforward.compare(inputs, window, prior=prior)
        except invoice_trace.TraceError as exc:
            raise HTTPException(400, str(exc)) from exc
        evidence = {**data, "client_id": cid, "client_name": client["name"], "range_id": rid,
                    "range_fingerprint": window["fingerprint"], "sources": originals}
        digest = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if exporting and selection["fingerprint"] != digest:
            raise HTTPException(409, "Evidence changed. Open the supplier comparison again.")
        db.add_audit_log(cid, actor(), "Exported supplier rollforward" if exporting else "Inspected supplier rollforward",
                         "READ_ONLY", f"Bank range {rid} · Evidence {digest}", related_record_id=rid, conn=conn)
        if not exporting:
            return {**evidence, "fingerprint": digest}
        return Response(_rollforward_csv(evidence, digest), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="CA360-supplier-rollforward.csv"'})


def _rollforward_csv(data, digest):
    out = io.StringIO(newline="")
    fields = ("record", "period", "source", "source_id", "sha256", "daybook_row",
              "statement_row", "source_row", "voucher", "transaction", "gstin", "invoice", "position",
              "source_gross_inr", "source_tax_inr", "supplier_debit_inr", "bank_signed_inr", "tds_credit_inr", "declared_inr",
              "supplier_allocated_inr", "gross_less_allocated_inr", "tax_difference_inr", "status", "reason",
              "as_of", "included", "excluded", "age_days", "opening_uncovered_inr", "matched_gross_inr",
              "applied_inr", "uncovered_inr", "excess_inr", "age_0_30_inr", "age_31_60_inr",
              "age_61_plus_inr", "month_bank_debit_inr", "month_tds_credit_inr", "month_supplier_debit_inr",
              "prior_closing_inr", "opening_inr", "opening_gap_inr", "original_transaction",
              "scenario_gross_inr", "note_reductions_inr", "scenario_shares_inr", "returned_inr", "scenario_uncovered_inr",
              "scenario_excess_inr", "event_amount_inr", "event_date", "review_supplier_inr",
              "review_bank_inr", "review_tds_inr", "review_returned_inr", "review_net_outflow_inr",
              "review_statement_signed_inr", "voucher_period",
              "first_excess_date", "day_allocations_inr", "cumulative_allocations_inr",
              "excess_increase_inr", "share_inr", "voucher_has_withholding")
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    writer.writerow(dict(record="comparison", sha256=digest, status="REVIEW_ONLY",
                         reason="Selected evidence only. No opening balance, statutory conclusion or entry posted."))
    writer.writerow(dict(record="range", source_id=bank._cell(data["range_id"]),
                         sha256=data["range_fingerprint"], status="APPROVED"))
    for source in data["sources"]:
        for kind in ("register", "gstr2b", "daybook", "statement"):
            writer.writerow(dict(record="source", period=source["period"], source=kind,
                                 source_id=bank._cell(source[kind]["id"]), sha256=source[kind]["sha256"]))
    opening = data["opening_check"]
    for ledger in ("bank", "books"):
        writer.writerow(dict(record="opening_check", period=opening["period"], source=ledger,
                             source_id=bank._cell(opening["review_id"]) if "review_id" in opening else "",
                             sha256=opening.get("fingerprint"), status=opening["status"],
                             prior_closing_inr=opening.get(ledger + "_closing"),
                             opening_inr=opening[ledger + "_opening"], opening_gap_inr=opening.get(ledger + "_gap")))
    if "review_id" in opening:
        for kind in ("statement", "daybook"):
            writer.writerow(dict(record="prior_source", period=opening["prior_period"], source=kind,
                                 source_id=bank._cell(opening["review_id"]), sha256=opening[kind + "_sha256"]))
    for check in data["return_controls"]:
        parent = dict(voucher=bank._cell(check["voucher"]), daybook_row=check["row"],
                      voucher_period=check["period"], status=check["status"])
        writer.writerow(dict(record="return_control", **parent, period=check["period"], source="daybook",
                             reason=check["reason"], review_supplier_inr=check.get("supplier_debit"),
                             review_bank_inr=check.get("bank_debit"), review_tds_inr=check.get("tds_credit"),
                             review_returned_inr=check.get("returned"), review_net_outflow_inr=check.get("net_outflow")))
        for event in check["events"]:
            writer.writerow(dict(record="return_statement", **parent, period=event["period"],
                                 source="statement", statement_row=event["row"], event_date=event["date"],
                                 transaction=bank._cell(event["id"]), review_statement_signed_inr=event["amount"],
                                 original_transaction=bank._cell(event["reversal_of"]) if "reversal_of" in event else ""))
    for item in data["adjustment_scenarios"]:
        ref = dict(gstin=bank._cell(item["gstin"]), invoice=bank._cell(item["invoice"]), status=item["status"])
        writer.writerow(dict(record="scenario", **ref, scenario_gross_inr=item["gross"],
                             note_reductions_inr=item.get("reductions"), scenario_shares_inr=item.get("shares"),
                             returned_inr=item.get("returned"), scenario_uncovered_inr=item.get("uncovered"),
                             scenario_excess_inr=item.get("excess"), reason="Review only. Excluded from primary totals."))
        for event in item["events"]:
            is_return = event["kind"] == "bank_return"
            writer.writerow(dict(record=event["kind"], **ref, event_date=event["date"], period=event["period"],
                                 source="statement" if is_return else "daybook", source_row=event["row"],
                                 position=event.get("line"), event_amount_inr=event["amount"],
                                 voucher="" if is_return else bank._cell(event["reference"]),
                                 transaction=bank._cell(event["reference"]) if is_return else "",
                                 original_transaction=bank._cell(event["original"]) if is_return else ""))
    controls = data["controls"]
    writer.writerow(dict(record="coverage", as_of=controls["as_of"], included=controls["included"],
                         excluded=controls["excluded"], uncovered_inr=controls["uncovered"],
                         excess_inr=controls["excess"], status="REVIEW_ONLY",
                         reason="Selected purchases only. Age from invoice date, not overdue days. Summaries overlap detail."))
    for bill in controls["excess_history"]:
        ref = dict(gstin=bank._cell(bill["gstin"]), invoice=bank._cell(bill["invoice"]))
        writer.writerow(dict(record="excess_purchase", **ref, period=bill["purchase_period"],
                             daybook_row=bill["purchase_row"], first_excess_date=bill["first_excess_date"],
                             status="REVIEW_ONLY", reason="Supplier allocations only. No cash loss inferred."))
        for event in bill["events"]:
            day = event["date"]
            writer.writerow(dict(record="excess_day", **ref, period=day[:7], event_date=day,
                                 day_allocations_inr=event["subtotal"], cumulative_allocations_inr=event["cumulative"],
                                 excess_increase_inr=event["increase"]))
            for link in event["sources"]:
                writer.writerow(dict(record="excess_share", **ref, period=day[:7], event_date=day,
                                     daybook_row=link["row"], position=link["allocation"],
                                     voucher=bank._cell(link["voucher"]), share_inr=link["amount"],
                                     voucher_has_withholding="yes" if link["has_withholding"] else "no"))
    for m in controls["monthly"]:
        writer.writerow(dict(record="monthly_control", period=m["period"], opening_uncovered_inr=m["opening"],
                             matched_gross_inr=m["gross"], applied_inr=m["applied"], uncovered_inr=m["closing"],
                             excess_inr=m["excess"], month_bank_debit_inr=m["bank_debit"],
                             month_tds_credit_inr=m["tds_credit"], month_supplier_debit_inr=m["supplier_debit"]))
    for r in controls["suppliers"]:
        writer.writerow(dict(record="supplier_age", gstin=bank._cell(r["gstin"]), as_of=controls["as_of"],
                             included=r["included"], excluded=r["excluded"], matched_gross_inr=r["gross"],
                             uncovered_inr=r["uncovered"], excess_inr=r["excess"], age_0_30_inr=r["age_0_30"],
                             age_31_60_inr=r["age_31_60"], age_61_plus_inr=r["age_61_plus"]))
    for item in data["items"]:
        c = item["control"] or {}
        writer.writerow(dict(record="bill_control", gstin=bank._cell(item["gstin"]), invoice=bank._cell(item["invoice"]),
                             as_of=controls["as_of"], age_days=c.get("age_days"), uncovered_inr=c.get("uncovered"),
                             excess_inr=c.get("excess"), status="excluded" if not c else
                             "allocated" if c["has_payment_evidence"] else "no_payment_evidence"))
        writer.writerow(dict(record="invoice", gstin=bank._cell(item["gstin"]), invoice=bank._cell(item["invoice"]),
                             supplier_allocated_inr=item["supplier_allocated"], gross_less_allocated_inr=item["gross_less_allocated"],
                             tax_difference_inr=item["tax_difference"], status=item["status"], reason=" ".join(item["issues"])))
        for kind in ("register", "gstr2b"):
            for src in item[kind]:
                writer.writerow(dict(record="invoice_source", source=kind, period=src["period"], source_row=src["row"],
                                     gstin=bank._cell(item["gstin"]), invoice=bank._cell(item["invoice"]),
                                     source_gross_inr=src["gross"], source_tax_inr=src["tax"]))
        for purchase in item["purchases"]:
            writer.writerow(dict(record="purchase", period=purchase["period"], daybook_row=purchase["row"],
                                 voucher=bank._cell(purchase["voucher"]), gstin=bank._cell(item["gstin"]),
                                 invoice=bank._cell(item["invoice"]), status="declared"))
        for conflict in item["conflicting_rows"]:
            writer.writerow(dict(record="conflict", period=conflict["period"], daybook_row=conflict["row"],
                                 gstin=bank._cell(item["gstin"]), invoice=bank._cell(item["invoice"]), status="review"))
    for row in data["payments"] + data["unlinked"]:
        accepted = row["supported"] and bool(row.get("allocations"))
        common = dict(period=row["period"], daybook_row=row["row"], voucher=bank._cell(row["voucher"]),
                      status="selected_evidence" if accepted else "withheld")
        writer.writerow(dict(record="voucher", **common, supplier_debit_inr=row["amount"] if accepted else None,
                             tds_credit_inr=row.get("withholding", {}).get("tds_credit") if accepted else None,
                             reason=row.get("problem", "")))
        for movement in row.get("bank", []):
            writer.writerow(dict(record="bank", **common, statement_row=movement["row"],
                                 transaction=bank._cell(movement["id"]), bank_signed_inr=movement["amount"]))
        for part in row.get("allocations", []):
            writer.writerow(dict(record="allocation", **common, gstin=bank._cell(part["gstin"]),
                                 invoice=bank._cell(part["invoice"]), position=part["position"], declared_inr=part["amount"]))
    for row in data["adjustments"]:
        writer.writerow(dict(record="adjustment", period=row["period"], daybook_row=row["row"],
                             voucher=bank._cell(row["voucher"]), status="review", reason=row["reason"]))
    return out.getvalue().encode("utf-8-sig")
