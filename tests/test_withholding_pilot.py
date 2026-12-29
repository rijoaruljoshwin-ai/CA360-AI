"""Exercise review, original verification, export and cross-month reversal rules."""

from contextlib import ExitStack
from pathlib import Path

import pytest

from app.backend.tenant_pilot import create_pilot
from tests import test_bank_periods_pilot as periods
from tests import test_bank_pilot as bank
from tests.test_bank_periods import MONTHS
from tests.test_bill_allocations import REGISTER, PORTAL
from tests.test_bill_allocations_pilot import EXPORT, worksheet
from tests.test_invoice_trace_pilot import TRACE, gst_run
from tests.test_payment_returns import NOV, DEC
from tests.test_tally_pilot import client
from tests.test_withholding import BOOK, STATEMENT, TOTALS, blocked

workspace = bank.pilot


@pytest.fixture(scope="module")
def selected(workspace):
    users, root, key = workspace
    staff, reviewer = users["worker"], users["reviewer"]
    gst = gst_run(staff, register=REGISTER, portal=PORTAL)
    daybook = bank.save(staff, BOOK)
    review = bank.submit(staff, daybook, STATEMENT)
    params = {"client_id": "c1", "review_id": review["review_id"], "run_id": gst}
    for record in daybook, review:
        assert staff.get(TRACE, params=params).status_code == 409
        assert bank.decision(staff, record).status_code == 403
        assert bank.decision(reviewer, record).status_code == 200
    report = reviewer.get(TRACE, params=params).json()
    assert report["withholding_totals"] == TOTALS
    assert report["counts"] == {"review": 2}
    return users, params, report, root, key


def test_worksheet_after_restart(selected):
    users, params, report, root, key = selected
    query = {**params, "fingerprint": report["fingerprint"]}
    first = users["worker"].get(EXPORT, params=query)
    rows = worksheet(first)
    with ExitStack() as stack:
        app = create_pilot(root, file_key=key)
        reviewer = client(stack, app, "reviewer")
        export = reviewer.get(EXPORT, params=query)
        assert export.status_code == 200 and export.content == first.content
    assert not any(r["linked_inr"] or r["payment_inr"] for r in rows)
    assert [r["bank_signed_inr"] for r in rows if r["record"] == "bank"] == ["-20600.00"]
    (p,) = [r for r in rows if r["record"] == "payment"]
    assert p["status"] == "review" and p["tds_ledger"] == "'TDS Payable"
    assert p["supplier_debit_inr"] == "20800.00" and p["bank_credit_inr"] == "20600.00"
    assert [r["tds_credit_inr"] for r in rows if r["tds_credit_inr"]] == ["200.00"]
    assert [r["supplier_allocation_inr"] for r in rows if r["allocation"]] == ["11800.00", "9000.00"]
    assert [(r["invoice"], r["gross_less_allocated_inr"], r["tax_difference_inr"])
            for r in rows if r["record"] == "invoice_review"] == [
        ("'INV-001", "0.00", "0.00"), ("'INV-002", "440.00", "90.00"),
    ]


def test_scoped_export_and_preview_binding(selected):
    users, params, report, _, _ = selected
    query = {**params, "fingerprint": report["fingerprint"]}
    staff = users["worker"]
    assert users["other"].get(EXPORT, params=query).status_code == 404
    assert users["guest"].get(EXPORT, params=query).status_code == 401
    assert staff.get(EXPORT, params={**query, "client_id": "c2"}).status_code in (403, 404)
    assert staff.get(EXPORT, params={**query, "tds_credit": "200"}).status_code == 400
    assert staff.get(EXPORT, params={**query, "fingerprint": "0" * 64}).status_code == 409


@pytest.mark.parametrize("kind", ["register", "gstr2b", "daybook", "statement"])
def test_tampered_original(selected, kind):
    users, params, report, _, _ = selected
    c = users["reviewer"]
    query = {**params, "fingerprint": report["fingerprint"]}
    path = Path(bank.doc(c, report["sources"][kind]["id"])["storage_path"])
    raw = path.read_bytes()
    try:
        path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        for url, args in ((TRACE, params), (EXPORT, query)):
            response = c.get(url, params=args)
            assert response.status_code == 503
            assert "PAY-77" not in response.text and str(path) not in response.text
    finally:
        path.write_bytes(raw)
    worksheet(c.get(EXPORT, params=query))


def test_later_return_blocks_payment_but_preserves_gst_difference(selected):
    users, params, _, _, _ = selected
    staff, reviewer = users["worker"], users["reviewer"]
    nov = NOV.replace(b"20800", b"20600").replace(b"19200", b"19400")
    dec = DEC.replace(b"20800", b"20600").replace(b"19200", b"19400").replace(b"13800", b"14000")
    months = [
        periods.month(users, *MONTHS[0], xml_filter=lambda _: BOOK, csv_filter=lambda _: nov),
        periods.month(users, *MONTHS[1], csv_filter=lambda _: dec),
    ]
    query = {**params, "review_id": months[0]["review_id"]}
    month = reviewer.get(TRACE, params=query).json()
    assert month["withholding_totals"] == TOTALS
    saved = staff.post(periods.BASE + "/submit", json=periods.register(staff, months)).json()
    assert bank.decision(reviewer, saved).status_code == 200
    query["range_id"] = saved["review_id"]
    assert staff.get(EXPORT, params={**query, "fingerprint": month["fingerprint"]}).status_code == 409
    report = reviewer.get(TRACE, params=query).json()
    blocked(report)
    assert report["items"][1]["tax_difference"] == "90.00"
    assert report["unlinked"][0]["return_check"]
    rows = worksheet(reviewer.get(EXPORT, params={**query, "fingerprint": report["fingerprint"]}))
    assert not any(r["tds_credit_inr"] or r["supplier_allocation_inr"] or r["linked_inr"] for r in rows)
    assert [r["transaction"] for r in rows if r["transaction"]] == ["'BANK-77", "'RET-77"]
