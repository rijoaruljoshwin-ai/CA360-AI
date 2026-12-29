"""Read-only range trace, fingerprint binding and firm scope on disposable data."""
from pathlib import Path

import pytest

from tests import test_bank_pilot as bank
from tests import test_bank_periods_pilot as periods
from tests.test_invoice_trace_pilot import gst_run
from tests.test_bill_allocations_pilot import worksheet
from tests.test_supplier_rollforward import fixture

workspace = bank.pilot
API = "/api/invoice-trace/rollforward"
CSV = API + "-report"


def seed(users, files=None):
    staff, reviewer = users["worker"], users["reviewer"]
    runs, ids = [], []
    for label, period, name in (("nov2026","2026-11","nov"),("dec2026","2026-12","dec")):
        register, portal, xml, statement = fixture(name) if files is None else files[len(runs)]
        ids.append(gst_run(staff, period, register, portal))
        runs.append(periods.month(users,label,period,xml_filter=lambda _:xml,csv_filter=lambda _:statement))
    res = staff.post(periods.BASE+"/submit",json=periods.register(staff,runs))
    assert res.status_code == 200, res.text
    saved = res.json()
    query = dict(client_id="c1",range_id=saved["review_id"],run_ids=",".join(ids))
    assert staff.get(API,params=query).status_code == 409
    assert bank.decision(staff,saved).status_code == 403
    assert bank.decision(reviewer,saved).status_code == 200
    return query


@pytest.fixture(scope="module")
def approved(workspace):
    users,_,_ = workspace
    query = seed(users)
    result = users["reviewer"].get(API,params=query)
    assert result.status_code == 200, result.text
    return users,query,result.json()


def test_report_and_permissions(approved):
    users,q,data = approved
    staff = users["worker"]
    assert data["items"][1]["gross_less_allocated"] == "440.00"
    assert data["totals"]["tds_credit"] == "200.00"
    query = {**q,"fingerprint":data["fingerprint"]}
    rows = worksheet(staff.get(CSV,params=query))
    assert [r["bank_signed_inr"] for r in rows if r["record"]=="bank"] == ["-1000.00","-19600.00"]
    assert len([r for r in rows if r["record"]=="source"]) == 8
    assert users["guest"].get(API,params=q).status_code == 401
    assert users["other"].get(API,params=q).status_code == 404
    assert users["other"].get(CSV,params=query).status_code == 404
    assert staff.get(CSV,params={**query,"fingerprint":"0"*64}).status_code == 409
    assert staff.get(API,params={**q,"run_ids":",".join(reversed(q["run_ids"].split(",")))}).status_code == 409
    assert staff.get(API,params={**q,"extra":"1"}).status_code == 400


@pytest.mark.parametrize("kind", ["register","gstr2b","daybook","statement"])
def test_later_source_damage_invalidates_export(approved,kind):
    users,q,data = approved
    c = users["reviewer"]
    path = Path(bank.doc(c,data["sources"][1][kind]["id"])["storage_path"])
    raw = path.read_bytes()
    try:
        path.write_bytes(raw[:-1])
        assert c.get(CSV,params={**q,"fingerprint":data["fingerprint"]}).status_code == 503
    finally:
        path.write_bytes(raw)
    assert c.get(CSV,params={**q,"fingerprint":data["fingerprint"]}).status_code == 200


def test_restart_preserves_exact_export(approved, workspace):
    from contextlib import ExitStack
    from app.backend.tenant_pilot import create_pilot
    from tests.test_tally_pilot import client

    users,q,data = approved
    _,root,key = workspace
    query = {**q,"fingerprint":data["fingerprint"]}
    before = users["worker"].get(CSV,params=query)
    with ExitStack() as stack:
        resumed = client(stack,create_pilot(root,file_key=key),"reviewer")
        after = resumed.get(CSV,params=query)
        assert after.status_code == 200 and after.content == before.content


def test_revocation_blocks_prior_fingerprint(approved):
    from tests.test_tally_pilot import PASSWORD
    users,q,data = approved
    staff,owner = users["worker"],users["owner"]
    target="/api/security/assignments?client_id=c1"
    assert owner.post(target,json={"username":"worker","grant":False}).status_code==200
    try:
        assert staff.get(CSV,params={**q,"fingerprint":data["fingerprint"]}).status_code==401
    finally:
        assert owner.post(target,json={"username":"worker","grant":True}).status_code==200
        assert staff.post("/api/security/login",json={"username":"worker","password":PASSWORD}).status_code==200
        staff.headers["X-CA360-Session"]=staff.get("/api/security/session").json()["context"]
