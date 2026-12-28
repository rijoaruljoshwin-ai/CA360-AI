"""Only verified, approved, currently accessible evidence may be exported."""

import csv
import io
from pathlib import Path

import pytest

from tests import test_bank_pilot as support
from tests.test_bill_allocations import BOOK, PORTAL, REGISTER, STATEMENT
from tests.test_invoice_trace_pilot import TRACE, gst_run

workspace = support.pilot
EXPORT = "/api/invoice-trace/allocations"


@pytest.fixture(scope="module")
def approved(workspace):
    users, _, _ = workspace
    clerk, reviewer = users["worker"], users["reviewer"]
    gid = gst_run(clerk, register=REGISTER, portal=PORTAL)
    book = support.save(clerk, BOOK)
    bank = support.submit(clerk, book, STATEMENT)
    params = {"client_id": "c1", "review_id": bank["review_id"], "run_id": gid}
    for record in (book, bank):
        assert (
            reviewer.get(EXPORT, params={**params, "fingerprint": "0" * 64}).status_code
            == 409
        )
        assert support.decision(reviewer, record).status_code == 200
    trace = clerk.get(TRACE, params=params).json()
    return users, {**params, "fingerprint": trace["fingerprint"]}, trace


def worksheet(response):
    assert response.status_code == 200, response.text[:120]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"].startswith("text/csv")
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_independent_inspection_and_reproducible_workpaper(approved):
    users, params, trace = approved
    rows = worksheet(users["reviewer"].get(EXPORT, params=params))
    assert rows == worksheet(users["worker"].get(EXPORT, params=params))
    assert trace["shared_total"] == "20800.00"
    assert (
        rows[0]["status"] == "REVIEW_ONLY" and rows[0]["sha256"] == trace["fingerprint"]
    )
    assert {r["sha256"] for r in rows if r["record"] == "source"} == {
        s["sha256"] for s in trace["sources"].values()
    }
    assert [r["payment_inr"] for r in rows if r["payment_inr"]] == ["20800.00"]
    assert [r["bank_signed_inr"] for r in rows if r["bank_signed_inr"]] == ["-20800.00"]
    assert [(r["invoice"], r["linked_inr"]) for r in rows if r["allocation"]] == [
        ("'INV-001", "11800.00"),
        ("'INV-002", "9000.00"),
    ]
    assert {r["daybook_row"] for r in rows if r["case"]} == {"3"}


def test_reject_missing_stale_and_forged_choices(approved):
    users, params, _ = approved
    c = users["worker"]
    assert users["guest"].get(EXPORT, params=params).status_code == 401
    assert users["other"].get(EXPORT, params=params).status_code == 404
    assert c.get(EXPORT, params={**params, "client_id": "c2"}).status_code in (403, 404)
    assert c.get(EXPORT, params={**params, "fingerprint": "0" * 64}).status_code == 409
    assert (
        c.get(
            EXPORT, params={**params, "fingerprint": ["bad", params["fingerprint"]]}
        ).status_code
        == 400
    )
    assert c.get(EXPORT, params={**params, "linked_inr": "500"}).status_code == 400
    assert (
        c.get(
            EXPORT, params={k: v for k, v in params.items() if k != "fingerprint"}
        ).status_code
        == 400
    )


@pytest.mark.parametrize("kind", ["register", "gstr2b", "statement", "daybook"])
def test_export_reopens_each_original(approved, kind):
    users, params, trace = approved
    c = users["reviewer"]
    path = Path(support.doc(c, trace["sources"][kind]["id"])["storage_path"])
    saved = path.read_bytes()
    try:
        path.write_bytes(saved[:-3])
        res = c.get(EXPORT, params=params)
        assert res.status_code == 503
        assert "PAY-77" not in res.text and str(path) not in res.text
    finally:
        path.write_bytes(saved)
    worksheet(c.get(EXPORT, params=params))


def test_unresolved_payment_never_exports_linked_shares(approved):
    users, params, _ = approved
    clerk, reviewer = users["worker"], users["reviewer"]
    book = support.save(clerk, BOOK)
    bank = support.submit(clerk, book, STATEMENT.replace(b"20800,", b"20799.99,"))
    assert support.decision(reviewer, bank).status_code == 200
    selection = {
        "client_id": "c1",
        "review_id": bank["review_id"],
        "run_id": params["run_id"],
    }
    assert clerk.get(EXPORT, params={**params, **selection}).status_code == 409
    trace = clerk.get(TRACE, params=selection).json()
    rows = worksheet(
        clerk.get(EXPORT, params={**selection, "fingerprint": trace["fingerprint"]})
    )
    assert not any(r["linked_inr"] for r in rows)
    assert [r["declared_inr"] for r in rows if r["declared_inr"]] == [
        "11800.00",
        "9000.00",
    ]
    assert next(r for r in rows if r["record"] == "payment")["status"] == "withheld"


def test_revocation_invalidates_previous_selection(approved):
    users, params, _ = approved
    owner = users["owner"]
    clerk = users["worker"]
    endpoint = "/api/security/assignments?client_id=c1"
    assert (
        owner.post(endpoint, json={"username": "worker", "grant": False}).status_code
        == 200
    )
    try:
        assert clerk.get(EXPORT, params=params).status_code == 401
    finally:
        assert (
            owner.post(endpoint, json={"username": "worker", "grant": True}).status_code
            == 200
        )
        assert (
            clerk.post(
                "/api/security/login",
                json={"username": "worker", "password": support.PASSWORD},
            ).status_code
            == 200
        )
        clerk.headers["X-CA360-Session"] = clerk.get("/api/security/session").json()[
            "context"
        ]


def test_rejected_voucher_numbers_are_literal_in_csv(approved):
    users, params, _ = approved
    clerk, reviewer = users["worker"], users["reviewer"]
    book = support.save(clerk, BOOK.replace(b"PAY-77", b"=1+1"))
    bank = support.submit(clerk, book, STATEMENT)
    assert support.decision(reviewer, book).status_code == 200
    assert support.decision(reviewer, bank).status_code == 200
    selection = {
        "client_id": "c1",
        "review_id": bank["review_id"],
        "run_id": params["run_id"],
    }
    trace = reviewer.get(TRACE, params=selection).json()
    rows = worksheet(
        reviewer.get(EXPORT, params={**selection, "fingerprint": trace["fingerprint"]})
    )
    assert next(r["voucher"] for r in rows if r["record"] == "payment") == "'=1+1"
    assert not any(r["linked_inr"] for r in rows)
