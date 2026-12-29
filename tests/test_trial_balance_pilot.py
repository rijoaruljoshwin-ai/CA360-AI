"""The controls CSV is transient. The saved XML is always authenticated and re-read."""
from pathlib import Path

import pytest

from tests.test_tally import envelope, voucher
from tests.test_tally_pilot import save, workspace
from tests.test_trial_balance import BASE, STATEMENTS, sheet


@pytest.fixture(scope="module")
def selection(workspace):
    users, _, _, _ = workspace
    saved = save(users["clerk"], envelope(voucher()))
    return users, saved["document_id"]


def compare(c, doc, *, cid="c1", data=None, mime="text/csv", query=None):
    return c.post("/api/tally/documents/"+doc+"/trial-balance",
                  params=query or {"client_id":cid}, headers={"Content-Type":mime},
                  content=sheet(BASE+STATEMENTS,doc) if data is None else data)


def test_permissions_and_reproducible_result(selection):
    users, doc = selection
    assert compare(users["guest"],doc).status_code == 401
    assert compare(users["other"],doc).status_code == 404
    assert compare(users["partner"],doc,cid="c2").status_code == 404
    assert compare(users["owner"],doc,cid="c2").status_code == 404
    assert compare(users["owner"],doc,query=[("client_id","c1")]*2).status_code==400
    before=users["clerk"].get("/api/reviews?client_id=c1").json()
    reply=compare(users["partner"],doc)
    assert reply.status_code==200 and reply.headers["cache-control"]=="no-store"
    result=reply.json()
    assert result["status"]==result["statement_check"]=="agrees"
    assert result["statements"]["period_result"]=="24.50"
    assert compare(users["clerk"],doc).json()==result
    altered=compare(users["owner"],doc,data=sheet(BASE,doc).replace(b"24.50",b"24.51")).json()
    assert altered["daybook_sha256"]==result["daybook_sha256"]
    assert altered["controls_sha256"]!=result["controls_sha256"]
    assert altered["fingerprint"]!=result["fingerprint"]
    assert users["clerk"].get("/api/reviews?client_id=c1").json()==before


def test_misbound_control_files_and_request_limits(selection):
    users,doc=selection
    c=users["clerk"]
    for data in (sheet(BASE,"other"),sheet(BASE,doc,client="c2"),sheet(BASE,doc,period="2026-12"),
                 b"\xff",b"wrong,header\n",sheet(BASE,doc)+b'malformed"'):
        assert compare(c,doc,data=data).status_code==400
    assert compare(c,doc,data=b"x"*(2*1024*1024+1)).status_code==413
    assert compare(c,doc,mime="application/json").status_code==415


def test_changed_vault_original_blocks_comparison(selection):
    users,doc=selection
    c=users["clerk"]
    info=c.get("/api/documents/"+doc).json()["document"]
    path=Path(info["storage_path"])
    raw=path.read_bytes()
    try:
        path.write_bytes(raw[:-1])
        assert compare(users["partner"],doc).status_code==503
    finally:
        path.write_bytes(raw)
    assert compare(c,doc).status_code==200
