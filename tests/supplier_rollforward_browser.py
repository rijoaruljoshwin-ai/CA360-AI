"""Chromium end-to-end over a disposable authenticated cross-month workspace."""
import csv
import os
import socket
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from playwright.sync_api import expect, sync_playwright

from app.backend.tenant_pilot import create_pilot
from tests.pilot_browser import sign_in
from tests.test_supplier_rollforward_pilot import seed
from tests.test_forensic_ranges import shifted
from tests.test_supplier_adjustments_pilot import adjusted_seed
from tests.test_tally_pilot import PASSWORD, client


def exercise(adjusted, excess=False):
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        root, key = Path(tmp), os.urandom(32)
        app = create_pilot(root, file_key=key)
        with ExitStack() as stack:
            users = {}
            for user, role in (("owner","admin"),("worker","staff"),("reviewer","reviewer")):
                app.state.security.provision("A",user,role,PASSWORD)
                users[user] = client(stack,app,user)
                if user != "owner":
                    res = users["owner"].post("/api/security/assignments?client_id=c1",
                                               json={"username":user,"grant":True})
                    assert res.status_code == 200
            query = adjusted_seed(users) if adjusted else seed(users, shifted() if excess else None)
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_pilot(root,port,file_key=key),
                                               log_level="error",access_log=False))
        worker = Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started: break
                time.sleep(.05)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("CA360_CHROMIUM"))
                try:
                    for role,width in (("worker",390),("reviewer",1280)):
                        page = browser.new_page(viewport={"width":width,"height":820})
                        errors=[]
                        page.on("pageerror",lambda e:errors.append(str(e)))
                        sign_in(page,role,f"http://127.0.0.1:{port}",PASSWORD)
                        page.locator("#trace-panel > summary").click()
                        page.locator("#trace-load").click()
                        page.locator("#rollforward-panel > summary").click()
                        page.locator("#rollforward-range").select_option(query["range_id"])
                        for select,gid in zip(page.locator("#rollforward-pairs select").all(),
                                              query["run_ids"].split(","),strict=True):
                            select.select_option(gid)
                        if adjusted:
                            page.locator("#rollforward-prior").select_option(query["prior_review_id"])
                        page.get_by_role("button",name="Compare supplier allocations").click()
                        result=page.locator("#rollforward-results")
                        if excess:
                            result.get_by_text("Excess allocation history (1)",exact=True).click()
                            panel = result.locator(".bank-case").filter(has_text="First exceeded 2026-12-04")
                            panel.locator("summary").focus()
                            page.keyboard.press("Enter")
                            expect(panel).to_contain_text("Running total ₹11,800.01")
                            expect(panel).to_contain_text("New excess ₹0.01")
                            expect(panel).to_contain_text("PART-01 · Day Book row 3")
                            expect(panel).to_contain_text("PAY-77 · Day Book row 2")
                            expect(panel).to_contain_text("Voucher includes withholding")
                        elif adjusted:
                            expect(result).to_contain_text("Opening check · agrees")
                            expect(result).to_contain_text("Bank gap ₹0.00")
                            result.get_by_text("Returned payment checks (1)",exact=True).click()
                            expect(result).to_contain_text("Net cash outflow ₹0.00")
                            expect(result).to_contain_text("RET-0 against PART-BANK")
                            result.get_by_text("Adjustment scenarios (1)",exact=True).click()
                            panel = result.locator(".bank-case").filter(has_text="INV-001")
                            panel.locator("summary").focus()
                            page.keyboard.press("Enter")
                            expect(panel).to_contain_text("Scenario uncovered ₹880.00")
                            expect(panel).to_contain_text("RET-1 against PART-BANK")
                        else:
                            expect(result).to_contain_text("Supplier debit ₹20,800.00")
                            expect(result).to_contain_text("Bank debit ₹20,600.00")
                            expect(result).to_contain_text("TDS credit ₹200.00")
                            expect(result).to_contain_text("Uncovered gross ₹12,240.00")
                            result.get_by_text("Monthly movements (2)",exact=True).click()
                            expect(result).to_contain_text("Prior uncovered ₹20,240.00")
                            result.get_by_text("Supplier age analysis (1)",exact=True).click()
                            expect(result).to_contain_text("31–60 days ₹440.00")
                            result.get_by_text("Invoice evidence (3)",exact=True).click()
                            bill=result.locator(".bank-case").filter(has_text="INV-002")
                            bill.locator("summary").focus()
                            page.keyboard.press("Enter")
                            expect(bill).to_contain_text("Gross less allocations ₹440.00")
                            expect(bill).to_contain_text("GST difference ₹90.00")
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                        with page.expect_download() as download:
                            result.get_by_role("button",name="Download supplier evidence CSV").click()
                        with download.value.path().open(encoding="utf-8-sig") as stream:
                            rows=list(csv.DictReader(stream))
                        if excess:
                            assert [r["excess_increase_inr"] for r in rows if r["record"]=="excess_day"] == ["0.00","0.01"]
                            page.locator("#rollforward-pairs select").first.select_option("")
                        elif adjusted:
                            assert [r["scenario_uncovered_inr"] for r in rows if r["record"]=="scenario"]==["880.00"]
                            page.locator("#rollforward-prior").select_option("")
                        else:
                            assert [r["bank_signed_inr"] for r in rows if r["record"]=="bank"]==["-1000.00","-19600.00"]
                            assert [r["uncovered_inr"] for r in rows if r["record"]=="monthly_control"]==["20240.00","12240.00"]
                            assert [r["age_31_60_inr"] for r in rows if r["record"]=="supplier_age"]==["440.00"]
                            page.locator("#rollforward-pairs select").first.select_option("")
                        expect(result).to_be_empty()
                        page.locator("#refresh").click()
                        expect(page.locator("#rollforward-panel")).to_be_hidden()
                        assert not errors,errors
                        page.close()
                finally:
                    browser.close()
                print("Passed supplier range compare, evidence, keyboard, mobile and desktop, CSV and selection reset.")
        finally:
            server.should_exit=True
            worker.join(5)


if __name__=="__main__":
    exercise(False)
    exercise(True)
    exercise(False, excess=True)
