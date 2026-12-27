"""End-to-end API tests with a disposable two-firm identity store."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.backend.tenant_pilot import create_pilot
from app.database import db
from app.security.file_vault import MAGIC

ORIGIN = "http://127.0.0.1:43170"
PASSWORD = "synthetic-tally-pilot"
QUERY = {"client_id": "c1", "period": "2026-11"}
SAMPLE = (
    Path(__file__).resolve().parents[1] / "sample_data/synthetic_daybook_nov2026.xml"
).read_bytes()


def client(stack, app, user):
    c = stack.enter_context(
        TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    )
    if user:
        r = c.post("/api/security/login", json={"username": user, "password": PASSWORD})
        assert r.status_code == 200
        c.headers["X-CA360-Session"] = c.get("/api/security/session").json()["context"]
    return c


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("tally")
    key = os.urandom(32)
    app = create_pilot(root, file_key=key)
    with ExitStack() as stack:
        users = {}
        for firm, user, role in (
            ("A", "owner", "admin"),
            ("A", "clerk", "staff"),
            ("A", "partner", "reviewer"),
            ("B", "other", "admin"),
        ):
            app.state.security.provision(firm, user, role, PASSWORD)
            users[user] = client(stack, app, user)
        for user in ("clerk", "partner"):
            result = users["owner"].post(
                "/api/security/assignments",
                params={"client_id": "c1"},
                json={"username": user, "grant": True},
            )
            assert result.status_code == 200
        users["guest"] = client(stack, app, None)
        yield users, root, key, app


def upload(c, action="preview", raw=SAMPLE, token=None, query=None, **headers):
    h = {"Content-Type": "application/xml"}
    if token is not None:
        h["X-CA360-Preview"] = token
    return c.post(
        "/api/tally/" + action,
        params=QUERY if query is None else query,
        content=raw,
        headers={**h, **headers},
    )


def save(c, raw):
    preview = upload(c, raw=raw)
    assert preview.status_code == 200, preview.text[:100]
    response = upload(c, "import", raw, preview.json()["preview_id"])
    assert response.status_code == 200, response.text[:100]
    return response.json()


def inspect(c, ref, cid="c1"):
    return c.get(
        "/api/tally/documents/" + ref["document_id"], params={"client_id": cid}
    )


def decide(c, ref):
    return c.post(
        "/api/reviews/" + ref["review_id"] + "/decision",
        json={"action": "APPROVE_DRAFT", "comment": "Evidence checked in practice."},
    )


def test_preview_is_read_only_and_confirmation_is_bound(workspace):
    users, _, _, _ = workspace
    c = users["owner"]
    before = c.get("/api/documents?client_id=c1").json()
    sample = c.get("/api/tally/sample")
    assert sample.content == SAMPLE
    r = upload(c)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    token = r.json()["preview_id"]
    assert upload(c, "import").status_code == 409
    assert upload(c, "import", SAMPLE + b" ", token).status_code == 409
    assert (
        upload(c, "import", token=token, query={**QUERY, "client_id": "c2"}).status_code
        == 409
    )
    assert (
        upload(
            c, "import", token=token, query={**QUERY, "period": "2026-10"}
        ).status_code
        == 409
    )
    assert upload(users["other"], "import", token=token).status_code == 409
    assert upload(users["clerk"], "import", token=token).status_code == 409
    assert c.get("/api/documents?client_id=c1").json() == before


def test_request_boundary(workspace):
    users, _, _, _ = workspace
    assert upload(users["guest"]).status_code == 401
    assert upload(users["partner"]).status_code == 403
    assert upload(users["partner"], "import").status_code == 403
    c = users["clerk"]
    assert upload(c, query={**QUERY, "client_id": "c2"}).status_code == 404
    assert upload(c, query={**QUERY, "firm": "other"}).status_code == 400
    assert (
        upload(
            c, query=[("client_id", "c2"), ("client_id", "c1"), ("period", "2026-11")]
        ).status_code
        == 400
    )
    assert upload(c, query={"client_id": "c1"}).status_code == 400
    assert upload(c, **{"X-CA360-Session": "old"}).status_code == 409
    assert upload(c, Origin="https://example.invalid").status_code == 403
    assert upload(c, **{"Content-Type": "text/plain"}).status_code == 415
    assert upload(c, raw=b"<ENVELOPE/>").status_code == 400
    assert upload(c, raw=b"x" * (5 * 1024 * 1024 + 1)).status_code == 413
    assert upload(c, query={**QUERY, "period": "2026-12"}).status_code == 400


def test_import_replay_review_and_privacy(workspace):
    users, root, key, _ = workspace
    c = users["clerk"]
    marker = b"test-private-ledger"
    raw = SAMPLE.replace(b"Practice bank", marker)
    ref = save(c, raw)
    assert not ref["reused"]
    assert save(c, raw) == {**ref, "reused": True}
    assert inspect(users["other"], ref).status_code == 404
    assert inspect(users["partner"], ref, "c2").status_code == 404
    assert inspect(users["owner"], ref, "c2").status_code == 404
    assert inspect(users["guest"], ref).status_code == 401
    r = inspect(users["partner"], ref)
    assert r.status_code == 200 and marker in r.content
    assert r.json()["counts"] == {"included": 8, "review": 4, "excluded": 2}
    assert r.json()["review_id"] == ref["review_id"]
    assert "preview_id" not in r.json()
    doc_path = "/api/documents/" + ref["document_id"]
    response = users["partner"].get(doc_path)
    assert marker not in response.content
    assert response.json()["invoices"] == []
    doc = response.json()["document"]
    assert (
        doc["document_category"] == "TALLY_DAYBOOK"
        and doc["financial_year"] == "2026-27"
    )
    assert Path(doc["storage_path"]).read_bytes().startswith(MAGIC)
    assert marker not in Path(doc["storage_path"]).read_bytes()
    assert users["partner"].get(doc_path + "/download").content == raw
    assert users["other"].get(doc_path + "/download").status_code == 404
    assert users["owner"].delete(doc_path).status_code == 409
    queue = users["partner"].get("/api/reviews?client_id=c1").json()["reviews"]
    reviews = [r for r in queue if r.get("tally_document_id") == ref["document_id"]]
    assert len(reviews) == 1 and reviews[0]["submitted_by"] == "clerk"
    assert marker.decode() not in str(reviews)
    assert decide(users["other"], ref).status_code == 404
    assert decide(users["partner"], ref).json()["review"]["status"] == "APPROVED"
    assert save(c, raw) == {**ref, "reused": True}
    assert decide(users["partner"], ref).status_code == 400
    audit = users["owner"].get("/api/security/audit").text
    assert "/api/tally/import" in audit and marker.decode() not in audit
    assert not any(marker in path.read_bytes() for path in root.rglob("*.sqlite3"))
    with ExitStack() as stack:
        restarted = client(stack, create_pilot(root, file_key=key), "partner")
        assert inspect(restarted, ref).json()["rows"] == r.json()["rows"]


def test_concurrent_imports_and_independent_approval(workspace):
    users, _, _, _ = workspace
    c = users["owner"]
    raw = SAMPLE.replace(b"P-101", b"CONCURRENT-01")
    token = upload(c, raw=raw).json()["preview_id"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(lambda _: upload(c, "import", raw, token), range(3)))
    assert all(r.status_code == 200 for r in responses)
    results = [r.json() for r in responses]
    assert len({r["review_id"] for r in results}) == 1
    assert len({r["document_id"] for r in results}) == 1
    assert sum(not r["reused"] for r in results) == 1
    assert decide(c, results[0]).status_code == 403
    assert decide(users["partner"], results[0]).status_code == 200


def test_failed_save_rolls_back_file_and_review(workspace):
    users, root, _, _ = workspace
    c = users["clerk"]
    raw = SAMPLE.replace(b"P-101", b"ROLLBACK-01")
    token = upload(c, raw=raw).json()["preview_id"]
    files = set(root.rglob("*.xml"))
    docs = c.get("/api/documents?client_id=c1").json()
    reviews = c.get("/api/reviews?client_id=c1").json()
    with patch.object(db, "add_audit_log", side_effect=OSError("test storage failure")):
        assert upload(c, "import", raw, token).status_code == 503
    assert set(root.rglob("*.xml")) == files
    assert c.get("/api/documents?client_id=c1").json() == docs
    assert c.get("/api/reviews?client_id=c1").json() == reviews


def test_damaged_evidence_cannot_be_approved_or_reused(workspace):
    users, _, _, _ = workspace
    c = users["clerk"]
    raw = SAMPLE.replace(b"P-101", b"DAMAGED-01")
    ref = save(c, raw)
    doc = c.get("/api/documents/" + ref["document_id"]).json()["document"]
    path = Path(doc["storage_path"])
    original = path.read_bytes()
    try:
        path.write_bytes(original[:-2])
        assert inspect(users["partner"], ref).status_code == 503
        assert decide(users["partner"], ref).status_code == 503
        token = upload(c, raw=raw).json()["preview_id"]
        assert upload(c, "import", raw, token).status_code == 503
    finally:
        path.write_bytes(original)
    assert decide(users["partner"], ref).status_code == 200


def test_wrong_company_rejected_before_preview(workspace):
    users, _, _, _ = workspace
    xml = SAMPLE.replace(
        b"<REQUESTDESC>",
        b"<REQUESTDESC><STATICVARIABLES><SVCURRENTCOMPANY>Unrelated Synthetic Co</SVCURRENTCOMPANY></STATICVARIABLES>",
    )
    r = upload(users["clerk"], raw=xml)
    assert r.status_code == 400 and "company differs" in r.text
    assert "Unrelated Synthetic Co" not in r.text and "preview_id" not in r.text
