"""Financial preview through the actual pilot authorization boundary."""

import os
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from app.backend.tenant_pilot import create_pilot
from tests.test_financial_intelligence import SAMPLE, register, row

ORIGIN = "http://127.0.0.1:43170"
PASSWORD = "synthetic-financial-test"
QUERY = {"client_id": "c1", "period": "2026-04"}


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("financial")
    app = create_pilot(root, file_key=os.urandom(32))
    with ExitStack() as stack:
        users = {}
        for firm, name, role in (
            ("A", "owner", "admin"),
            ("A", "clerk", "staff"),
            ("A", "review", "reviewer"),
            ("B", "other", "staff"),
        ):
            app.state.security.provision(firm, name, role, PASSWORD)
        for name in ("owner", "clerk", "review", "other", None):
            c = stack.enter_context(
                TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
            )
            if name:
                assert (
                    c.post(
                        "/api/security/login",
                        json={"username": name, "password": PASSWORD},
                    ).status_code
                    == 200
                )
                c.headers["X-CA360-Session"] = c.get("/api/security/session").json()[
                    "context"
                ]
            users[name] = c
        for name in ("clerk", "review"):
            assert (
                users["owner"]
                .post(
                    "/api/security/assignments?client_id=c1",
                    json={"username": name, "grant": True},
                )
                .status_code
                == 200
            )
        yield users, root


def analyse(c, content=None, query=None, **headers):
    return c.post(
        "/api/financial/analyse",
        params=QUERY if query is None else query,
        content=SAMPLE.read_bytes() if content is None else content,
        headers={"Content-Type": "text/csv", **headers},
    )


def test_access_and_no_cross_client(workspace):
    users, _ = workspace
    assert analyse(users[None]).status_code == 401
    assert analyse(users["other"]).status_code == 404
    assert (
        analyse(users["clerk"], query={**QUERY, "client_id": "c2"}).status_code == 404
    )
    for name in ("owner", "clerk", "review"):
        r = analyse(users[name])
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert r.json()["counts"] == {"included": 6, "review": 2, "excluded": 2}
        assert users[name].get("/api/financial/sample").content == SAMPLE.read_bytes()


def test_no_persistence_and_audit_has_no_register(workspace):
    users, root = workspace
    c = users["clerk"]
    before = c.get("/api/documents?client_id=c1").json()
    reviews = c.get("/api/reviews?client_id=c1").json()
    marker = "PRIVATE-DEMO-FINANCIAL-123"
    payload = register(row(transaction_id=marker, base="9876543.21"))
    r = analyse(c, payload)
    assert marker in r.text
    assert c.get("/api/documents?client_id=c1").json() == before
    assert c.get("/api/reviews?client_id=c1").json() == reviews
    audit = users["owner"].get("/api/security/audit").text
    assert "/api/financial/analyse" in audit and marker not in audit
    assert not any(marker.encode() in p.read_bytes() for p in root.rglob("*.sqlite3"))
    assert not any(p for p in root.rglob("*.csv"))


def test_request_validation(workspace):
    users, _ = workspace
    c = users["clerk"]
    assert analyse(c, Origin="https://other.invalid").status_code == 403
    assert analyse(c, **{"X-CA360-Session": "bad"}).status_code == 409
    assert analyse(c, **{"Content-Type": "application/json"}).status_code == 415
    assert analyse(c, **{"Content-Encoding": "gzip"}).status_code == 415
    assert analyse(c, query={**QUERY, "tenant": "B"}).status_code == 400
    assert (
        analyse(
            c, query=[("client_id", "c2"), ("client_id", "c1"), ("period", "2026-04")]
        ).status_code
        == 400
    )
    assert analyse(c, b"x" * (2 * 1024 * 1024 + 1)).status_code == 413
    assert analyse(c, b"wrong\n").status_code == 400
    assert analyse(c, query={**QUERY, "period": "2026-13"}).status_code == 400
    assert c.get("/api/financial/analyse").status_code == 403


def test_revocation_invalidates_session(workspace):
    users, _ = workspace
    c = users["clerk"]
    assert (
        users["owner"]
        .post(
            "/api/security/assignments?client_id=c1",
            json={"username": "clerk", "grant": False},
        )
        .status_code
        == 200
    )
    assert analyse(c).status_code == 401
