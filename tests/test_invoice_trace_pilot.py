"""Recheck actual vault originals and scoped approvals on every trace."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from tests import test_bank_pilot as support
from tests.test_invoice_trace import BOOK, PORTAL, REGISTER, STATEMENT

workspace = support.pilot
SOURCES = "/api/invoice-trace/sources"
TRACE = "/api/invoice-trace/compare"


def gst_run(c, period="2026-11", register=REGISTER, portal=PORTAL):
    data = {"client_id": "c1", "period": period}
    sources = {}
    for key, category, raw in [
        ("purchase_document_id", "PURCHASE_REGISTER", register),
        ("gstr2b_document_id", "GSTR_2B", portal),
    ]:
        response = c.post(
            "/api/documents/upload",
            data={**data, "document_category": category},
            files={"file": (category + ".csv", raw, "text/csv")},
        )
        assert response.status_code == 200, response.text[:135]
        sources[key] = response.json()["document"]["id"]
    response = c.post("/api/reconcile/gst", json={**data, **sources})
    assert response.status_code == 200, response.text[:135]
    return response.json()["run_id"]


@pytest.fixture(scope="module")
def selected(workspace):
    users, root, _ = workspace
    c, reviewer = users["worker"], users["reviewer"]
    gid = gst_run(c)
    book = support.save(c, BOOK)
    run = support.submit(c, book, STATEMENT)
    params = {"client_id": "c1", "review_id": run["review_id"], "run_id": gid}
    assert reviewer.get(TRACE, params=params).status_code == 409
    assert support.decision(reviewer, book).status_code == 200
    assert reviewer.get(TRACE, params=params).status_code == 409
    assert support.decision(reviewer, run).status_code == 200
    for path in root.rglob("workspace.sqlite3"):
        with closing(sqlite3.connect(path)) as con:
            if con.execute(
                "SELECT 1 FROM bank_runs WHERE review_id=?", (run["review_id"],)
            ).fetchone():
                yield users, params, con
                return
    pytest.fail("Missing fixture bank review")


def test_explicit_sources_authenticated_and_audited(selected):
    users, params, db = selected
    for name in ("worker", "reviewer", "owner"):
        c = users[name]
        sources = c.get(SOURCES, params={"client_id": "c1"})
        assert sources.status_code == 200
        assert params["run_id"] in {r["id"] for r in sources.json()["runs"]}
        response = c.get(TRACE, params=params)
        assert response.status_code == 200, response.text[:150]
        data = response.json()
        assert data["counts"] == {"consistent": 1, "review": 2}
        assert len(data["sources"]) == 4 and "storage_path" not in response.text
        assert response.headers["cache-control"] == "no-store"
        if name == "worker":
            original = data
        assert data == original
        detail = db.execute(
            "SELECT detail FROM audit_logs WHERE action=? AND agent_name=? ORDER BY rowid DESC LIMIT 1",
            ("Inspected invoice payment evidence", name),
        ).fetchone()[0]
        assert data["fingerprint"] in detail and "INV-001" not in detail


def test_reject_cross_client_firm_and_ambiguous_parameters(selected):
    users, params, _ = selected
    c = users["worker"]
    assert users["guest"].get(TRACE, params=params).status_code == 401
    assert users["other"].get(TRACE, params=params).status_code == 404
    assert users["other"].get(SOURCES, params={"client_id": "c1"}).json()["runs"] == []
    assert c.get(TRACE, params={**params, "client_id": "c2"}).status_code in (403, 404)
    assert c.get(TRACE, params={**params, "review_id": "missing"}).status_code == 404
    assert c.get(TRACE, params={**params, "client_id": ["c1", "c2"]}).status_code == 400
    assert c.get(TRACE, params={**params, "amount": 1}).status_code == 400
    wrong = gst_run(c, "2026-10")
    assert c.get(TRACE, params={**params, "run_id": wrong}).status_code == 409


@pytest.mark.parametrize("kind", ["register", "gstr2b", "daybook", "statement"])
def test_original_damage_blocks_cached_success(selected, kind):
    users, params, db = selected
    c = users["reviewer"]
    result = c.get(TRACE, params=params).json()
    doc = result["sources"][kind]["id"]
    path = Path(
        db.execute("SELECT storage_path FROM documents WHERE id=?", (doc,)).fetchone()[
            0
        ]
    )
    original = path.read_bytes()
    try:
        path.write_bytes(original[:-5])
        response = c.get(TRACE, params=params)
        assert response.status_code == 503
        assert "INV-001" not in response.text and str(path) not in response.text
    finally:
        path.write_bytes(original)
    assert c.get(TRACE, params=params).json() == result


def test_trace_does_not_trust_cached_gst_rows(selected):
    users, params, db = selected
    c = users["reviewer"]
    original = c.get(TRACE, params=params).json()
    gid = params["run_id"]
    old = db.execute(
        "SELECT rows_json FROM reconciliation_runs WHERE id=?", (gid,)
    ).fetchone()[0]
    try:
        with db:
            db.execute(
                "UPDATE reconciliation_runs SET rows_json='[]' WHERE id=?", (gid,)
            )
        assert c.get(TRACE, params=params).json() == original
    finally:
        with db:
            db.execute(
                "UPDATE reconciliation_runs SET rows_json=? WHERE id=?", (old, gid)
            )
