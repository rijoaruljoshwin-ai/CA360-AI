"""Approved monthly and cross-month reversals using disposable firms and synthetic data."""

from pathlib import Path
from unittest.mock import patch

import pytest

from app.accounting import statement_import
from tests import test_bank_periods_pilot as periods
from tests import test_bank_pilot as bank
from tests import test_statement_import_pilot as mapped
from tests.test_bank_periods import MONTHS
from tests.test_bill_allocations import BOOK, PORTAL, REGISTER, STATEMENT
from tests.test_bill_allocations_pilot import EXPORT, worksheet
from tests.test_invoice_trace_pilot import SOURCES, TRACE, gst_run
from tests.test_payment_returns import DEC, MAPPED, NOV
from tests.test_statement_import import settings

workspace = bank.pilot


@pytest.fixture(scope="module")
def approved_window(workspace):
    users, _, _ = workspace
    return prepare(users)


def prepare(users):
    worker, reviewer = users["worker"], users["reviewer"]
    gid = gst_run(worker, register=REGISTER, portal=PORTAL)
    nov = periods.month(
        users, *MONTHS[0], xml_filter=lambda _: BOOK, csv_filter=lambda _: NOV
    )
    dec = periods.month(users, *MONTHS[1], csv_filter=lambda _: DEC)
    runs = [nov, dec]
    preview = periods.preview(worker, runs)
    assert preview["reversal_groups"][0]["status"] == "offset"
    save = worker.post(periods.BASE + "/submit", json=periods.register(worker, runs))
    assert save.status_code == 200, save.text[:180]
    saved = save.json()
    params = {
        "client_id": "c1",
        "review_id": nov["review_id"],
        "run_id": gid,
        "range_id": saved["review_id"],
    }
    assert worker.get(TRACE, params=params).status_code == 409
    assert bank.decision(users["owner"], saved).status_code == 403
    assert bank.decision(worker, saved).status_code == 403
    assert bank.decision(reviewer, saved).status_code == 200
    return users, runs, saved, params


def test_monthly_snapshot_and_reviewed_window_are_distinct(approved_window):
    users, runs, saved, params = approved_window
    c = users["reviewer"]
    response = c.get(SOURCES, params={"client_id": "c1"}).json()
    opt = next(r for r in response["ranges"] if r["id"] == saved["review_id"])
    assert opt["monthly_ids"] == [r["review_id"] for r in runs]
    assert opt["from"] == "2026-11" and opt["through"] == "2026-12"
    brief = {k: v for k, v in params.items() if k != "range_id"}
    original = c.get(TRACE, params=brief).json()
    assert original["shared_total"] == "20800.00"
    assert "return_window" not in original
    traced = c.get(TRACE, params=params)
    assert traced.status_code == 200, traced.text[:130]
    data = traced.json()
    assert data["return_window"]["review_id"] == saved["review_id"]
    assert data["shared_total"] == "0.00" and data["counts"] == {"review": 2}
    assert all(
        row["linked_amount"] is None and row["gross_less_linked"] is None
        for row in data["items"]
    )
    assert data["items"][1]["tax_difference"] == "90.00"
    assert data["unlinked"][0]["return_check"]
    assert "reversal" in data["unlinked"][0]["problem"]
    assert data["reversal_groups"][0]["rows"][1]["id"] == "RET-77"
    assert original["fingerprint"] != data["fingerprint"]
    assert c.get(TRACE, params=brief).json() == original
    assert bank.read(c, runs[0]).json()["counts"] == {"matched": 1}
    assert (
        c.get(EXPORT, params={**brief, "fingerprint": data["fingerprint"]}).status_code
        == 409
    )
    assert (
        c.get(
            EXPORT, params={**params, "fingerprint": original["fingerprint"]}
        ).status_code
        == 409
    )
    rows = worksheet(
        c.get(EXPORT, params={**params, "fingerprint": data["fingerprint"]})
    )
    assert [r["transaction"] for r in rows if r["transaction"]] == [
        "'BANK-77",
        "'RET-77",
    ]
    assert all(not r["linked_inr"] for r in rows)
    assert [r["return_evidence_inr"] for r in rows if r["return_evidence_inr"]] == [
        "20800.00"
    ]
    assert (
        next(r for r in rows if r["record"] == "return_window")["source_id"]
        == "'" + params["range_id"]
    )


def test_range_csv_does_not_add_outstanding_amounts(approved_window):
    users, _, saved, _ = approved_window
    rows = worksheet(periods.read(users["worker"], saved, True))
    reversals = [r for r in rows if r["record"] == "reversal_evidence"]
    assert len(reversals) == 2
    assert {(r["month"], r["row"], r["reversal_group"]) for r in reversals} == {
        ("2026-11", "2", "1"),
        ("2026-12", "2", "1"),
    }
    assert [r["reversal_net_inr_once"] for r in reversals] == ["0.00", ""]
    assert not any(
        r["original_outstanding_inr"] or r["candidate_balance_inr"] for r in reversals
    )


def test_reject_wrong_window_unassigned_client_or_another_monthly_version(
    approved_window,
):
    users, runs, saved, params = approved_window
    c = users["worker"]
    assert users["guest"].get(TRACE, params=params).status_code == 401
    assert users["other"].get(TRACE, params=params).status_code == 404
    assert not users["other"].get(SOURCES, params={"client_id": "c1"}).json()["ranges"]
    assert c.get(TRACE, params={**params, "client_id": "c2"}).status_code in (403, 404)
    assert c.get(TRACE, params={**params, "range_id": "unknown"}).status_code == 404
    assert (
        c.get(
            TRACE, params={**params, "range_id": [saved["review_id"], "unknown"]}
        ).status_code
        == 400
    )
    alternative = bank.submit(c, {"document_id": runs[0]["daybook_id"]}, STATEMENT)
    assert bank.decision(users["reviewer"], alternative).status_code == 200
    response = c.get(TRACE, params={**params, "review_id": alternative["review_id"]})
    assert response.status_code == 400 and "exact monthly" in response.text


@pytest.mark.parametrize("which", ["daybook_id", "statement_id"])
def test_revalidate_later_month_original_even_on_export(approved_window, which):
    users, runs, _, params = approved_window
    c = users["reviewer"]
    preview = c.get(TRACE, params=params).json()
    path = Path(bank.doc(c, runs[1][which])["storage_path"])
    saved = path.read_bytes()
    try:
        path.write_bytes(saved[:-2])
        for endpoint, q in [
            (TRACE, params),
            (EXPORT, {**params, "fingerprint": preview["fingerprint"]}),
        ]:
            response = c.get(endpoint, params=q)
            assert response.status_code == 503
            assert "RET-77" not in response.text and str(path) not in response.text
    finally:
        path.write_bytes(saved)
    assert c.get(TRACE, params=params).json() == preview


def test_mapped_month_approval_and_export_retain_both_transactions(approved_window):
    users, runs, _, params = approved_window
    c = users["worker"]
    doc = {"document_id": runs[0]["daybook_id"]}
    spec = settings(MAPPED)
    bad = settings(MAPPED)
    del bad["columns"]["reversal_of"]
    assert mapped.post(c, doc, MAPPED, bad).status_code == 400
    preview = mapped.post(c, doc, MAPPED, spec).json()
    assert preview["counts"] == {"reversal": 2}
    response = mapped.post(
        c, doc, MAPPED, spec, action="submit", token=preview["preview_id"]
    )
    assert response.status_code == 200
    run = response.json()
    assert bank.read(c, run, True).status_code == 409
    assert bank.decision(c, run).status_code == 403
    assert bank.decision(users["reviewer"], run).status_code == 200
    rows = worksheet(bank.read(c, run, True))
    assert len(rows) == 3
    assert [r["reversal_group"] for r in rows if r["source"] == "bank"] == ["1", "1"]
    assert [r["reversal_of"] for r in rows if r["reversal_of"]] == ["'BANK-77"]
    assert [r["reversal_net_inr_once"] for r in rows if r["reversal_net_inr_once"]] == [
        "0.00"
    ]
    assert not any(r["reversal_group"] for r in rows if r["source"] == "books")
    result = c.get(
        TRACE,
        params={
            "client_id": "c1",
            "run_id": params["run_id"],
            "review_id": run["review_id"],
        },
    ).json()
    assert (
        result["shared_total"] == "0.00"
        and result["reversal_groups"][0]["status"] == "offset"
    )


@pytest.mark.parametrize(
    "blank,approved", [(True, True), (False, False), (False, True)]
)
def test_replay_import_from_before_return_support(approved_window, blank, approved):
    users, runs, _, params = approved_window
    c, reviewer = users["worker"], users["reviewer"]
    doc = {"document_id": runs[0]["daybook_id"]}
    # Construct an import using the old heading vocabulary and the original
    # mapping envelope. Keep the bank file and encrypted settings unmodified.
    suffix = b"BLANK" if blank else b"APPROVED" if approved else b"PENDING"
    raw = MAPPED.replace(b"RET-77", b"RET-" + suffix)
    if blank:
        raw = raw.replace(b",BANK-77\n", b",  \n")
    with patch.dict(statement_import.ALIASES, {"reversal_of": set()}):
        options = settings(raw)
        assert "reversal_of" not in options["columns"]
        old = mapped.post(c, doc, raw, options).json()
        assert old["counts"]["matched"] == 1
        saved = mapped.post(
            c, doc, raw, options, action="submit", token=old["preview_id"]
        ).json()
        if approved:
            assert bank.decision(reviewer, saved).status_code == 200
            original = bank.read(c, saved, True)
            assert original.status_code == 200
    if blank:
        assert bank.read(c, saved).json()["fingerprint"] == old["fingerprint"]
        assert bank.read(c, saved, True).content == original.content
        return

    for response in [bank.read(c, saved), bank.read(c, saved, True)]:
        assert response.status_code == 409
        assert "BANK-77" not in response.text
    if approved:
        q = {
            "client_id": "c1",
            "review_id": saved["review_id"],
            "run_id": params["run_id"],
        }
        assert c.get(TRACE, params=q).status_code == 409
    else:
        assert bank.decision(reviewer, saved).status_code == 409
    fixed = mapped.post(c, doc, raw, settings(raw)).json()
    assert fixed["counts"] == {"reversal": 2}
    # Never change the mapping of the existing review behind the reviewer's back.
    assert (
        mapped.post(
            c, doc, raw, settings(raw), action="submit", token=fixed["preview_id"]
        ).status_code
        == 409
    )


def additional_window(users, november, *, repeated, outside, declared):
    dec = DEC
    if repeated:
        dec = dec.replace(b"RET-77", b"bank-77")
    if outside:
        dec = dec.replace(b"20800,,40000", b"20800,PAY-77,40000")
    if not declared:
        dec = dec.replace(b",BANK-77\n", b",\n")
    later = periods.month(users, *MONTHS[1], csv_filter=lambda _: dec)
    c = users["worker"]
    response = c.post(
        periods.BASE + "/submit", json=periods.register(c, [november, later])
    )
    assert response.status_code == 200
    saved = response.json()
    assert bank.decision(users["reviewer"], saved).status_code == 200
    return saved["review_id"]


@pytest.mark.parametrize(
    "repeated,outside,declared",
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (True, True, False),
        (True, True, True),
        (False, True, True),
    ],
)
def test_reviewed_cross_month_warnings_are_distinct_and_rows_are_unique(
    approved_window, repeated, outside, declared
):
    users, runs, _, params = approved_window
    rid = additional_window(
        users, runs[0], repeated=repeated, outside=outside, declared=declared
    )
    c = users["reviewer"]
    query = {**params, "range_id": rid}
    result = c.get(TRACE, params=query)
    assert result.status_code == 200
    data = result.json()
    expected = []
    if repeated:
        expected.append("repeated_id")
    if outside:
        expected.append("outside_voucher")
    assert [g["status"] for g in data.get("reference_checks", [])] == expected
    assert bool(data.get("reversal_groups")) == declared
    assert data["items"][1]["tax_difference"] == "90.00"
    rows = worksheet(
        c.get(EXPORT, params={**query, "fingerprint": data["fingerprint"]})
    )
    transactions = [r for r in rows if r["transaction"]]
    if not expected:
        # Same amount and opposite sign alone do not establish a relationship.
        assert data["shared_total"] == "20800.00"
        assert len(transactions) == 1
        return
    assert data["shared_total"] == "0.00"
    assert all(i["linked_amount"] is None for i in data["items"])
    assert data["unlinked"][0]["reference_check"]
    assert len(transactions) == 2
    assert [r["period"] for r in transactions] == ["2026-11", "2026-12"]
    for r in transactions:
        assert r["reference_checks"] == "|".join(
            f"{status}-{n}" for n, status in enumerate(expected, 1)
        )
    assert not any(r["linked_inr"] for r in rows)
    assert [r["bank_signed_inr"] for r in transactions] == ["-20800.00", ""]
    assert transactions[1]["reference_evidence_inr"] == ("" if declared else "20800.00")
    assert transactions[1]["return_evidence_inr"] == ("20800.00" if declared else "")


def test_exercise_is_a_fixed_staff_download(approved_window):
    from io import BytesIO
    from zipfile import ZipFile

    from tests.test_invoice_trace import SAMPLES

    users, _, _, _ = approved_window
    url = "/api/bank/sample?returns=true"
    assert users["guest"].get(url).status_code == 401
    assert users["reviewer"].get(url).status_code == 403
    worker = users["worker"]
    for param in ("mapped", "balances"):
        assert worker.get(url + "&" + param + "=true").status_code == 400
    response = worker.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/zip"
    assert response.content == worker.get(url).content
    files = {
        "RETURN-EXERCISE.md",
        "synthetic_group_register.csv",
        "synthetic_group_2b.csv",
        "synthetic_group_payment.xml",
        "synthetic_return_nov2026.csv",
        "synthetic_daybook_dec2026.xml",
        "synthetic_return_dec2026.csv",
        "synthetic_return_mapped.csv",
    }
    with ZipFile(BytesIO(response.content)) as pack:
        assert len(pack.namelist()) == len(files)
        assert set(pack.namelist()) == files
        for name in files:
            assert pack.read(name) == (SAMPLES / name).read_bytes()


def test_replay_preexisting_custom_layout_matching_new_header(approved_window):
    users, runs, _, _ = approved_window
    worker = users["worker"]
    doc = {"document_id": runs[0]["daybook_id"]}
    raw = b"transaction_id,date,ledger,currency,debit,credit,voucher_refs,reversal_of\nLEGACY,2026-11-14,Practice bank,INR,20800,,PAY-77,\n"
    templates = (statement_import.bank.HEADER, statement_import.bank.BALANCE_HEADER)
    with (
        patch.dict(statement_import.ALIASES, {"reversal_of": set()}),
        patch.object(statement_import.bank, "TEMPLATES", templates),
    ):
        opts = settings(raw)
        opts["date_format"] = "YYYY-MM-DD"
        old = mapped.post(worker, doc, raw, opts).json()
        saved = mapped.post(
            worker, doc, raw, opts, action="submit", token=old["preview_id"]
        ).json()
    # New submissions must use the standard template, old evidence remains readable.
    assert mapped.post(worker, doc, raw, opts).status_code == 400
    assert bank.read(worker, saved).json()["fingerprint"] == old["fingerprint"]
    assert bank.decision(users["reviewer"], saved).status_code == 200
    assert bank.read(worker, saved, True).status_code == 200
