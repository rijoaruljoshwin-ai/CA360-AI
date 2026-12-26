"""Optional real Chromium smoke test. Requires Playwright and Chromium."""
from pathlib import Path
import sys
import os
import tempfile
import threading
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import secure

PASSWORD="browser-test-password"

def sign_in(page,user):
    page.locator('[name=username]').fill(user)
    page.locator('[name=password]').fill(PASSWORD)
    page.get_by_role("button",name="Sign in",exact=True).click()
    expect(page.locator("#identity")).to_contain_text(user)
    expect(page.locator("#status")).to_have_text("Ready.")

with tempfile.TemporaryDirectory() as tmp, secure.server_for(tmp,0) as server:
    for firm,user,role in [("Alpha","alpha-admin","admin"),("Alpha","alpha-staff","staff"),("Alpha","alpha-review","reviewer"),("Beta","beta-admin","admin")]:
        server.security.provision(firm,user,role,PASSWORD)
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get("CA360_CHROMIUM"))
            context=browser.new_context(viewport={"width":1000,"height":800})
            page=context.new_page()
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            url=f"http://127.0.0.1:{server.server_port}"
            page.goto(url)
            sign_in(page,"alpha-staff")
            expect(page.locator("#empty")).to_be_visible()
            expect(page.locator("#records")).to_be_hidden()
            page.locator("#logout").click()
            expect(page.locator("#login")).to_be_visible()
            sign_in(page,"alpha-admin")
            page.locator("#access summary").click()
            for user in ("alpha-staff","alpha-review"):
                page.get_by_role("button",name="Grant access for "+user).click()
                expect(page.get_by_role("button",name="Revoke access for "+user)).to_be_visible()
            page.locator("#logout").click()
            expect(page.locator("#login")).to_be_visible()
            sign_in(page,"alpha-staff")
            expect(page.locator("#client option")).to_have_count(1)
            expect(page.locator("#access")).to_be_hidden()
            for id,name,total in [("books","books.csv","100"),("two","two.csv","90")]:
                page.locator("#"+id).set_input_files({"name":name,"mimeType":"text/csv","buffer":f"Invoice ID,Supplier,Taxable Value\nPILOT1,Practice, {total}".encode()})
            page.get_by_role("button",name="Run reconciliation").click()
            expect(page.locator("#findings")).to_contain_text("PILOT1")
            expect(page.locator("#summary")).to_contain_text("10.00")
            expect(page.locator("#action")).to_have_value("request")
            page.get_by_role("button",name="Save action").click()
            expect(page.locator("#action")).to_have_value("reply")
            page.locator("#detail").fill("MAIL-123 · Invoice supplied")
            page.get_by_role("button",name="Save action").click()
            expect(page.locator("#history")).to_contain_text("alpha-staff")
            expect(page.locator("#case-action")).to_be_hidden()
            other=context.new_page()
            other.goto(url)
            expect(other.locator("#identity")).to_contain_text("alpha-staff")
            other.get_by_role("button",name="Sign out").click()
            expect(page.locator("#workspace")).to_be_hidden()
            sign_in(other,"alpha-review")
            expect(other.locator("#findings")).to_contain_text("PILOT1")
            expect(other.locator("#import")).to_be_hidden()
            other.locator("#action").select_option("accept")
            other.locator("#detail").fill("Checked practice invoice")
            other.get_by_role("button",name="Save action").click()
            expect(other.locator("#history")).to_contain_text("alpha-review")
            other.get_by_role("button",name="Sign out").click()
            sign_in(other,"beta-admin")
            expect(other.locator("#findings")).not_to_contain_text("PILOT1")
            other.get_by_role("button",name="Refresh activity").click()
            expect(other.locator("#events")).to_contain_text("beta-admin")
            expect(other.locator("#events")).not_to_contain_text("alpha-staff")
            other.locator("#logout").click()
            expect(other.locator("#login")).to_be_visible()
            sign_in(other,"alpha-admin")
            other.locator("#access summary").click()
            other.once("dialog",lambda dialog:dialog.accept())
            other.get_by_role("button",name="Revoke access for alpha-staff").click()
            expect(other.get_by_role("button",name="Grant access for alpha-staff")).to_be_visible()
            other.locator("#logout").click()
            expect(other.locator("#login")).to_be_visible()
            sign_in(other,"alpha-staff")
            expect(other.locator("#empty")).to_be_visible()
            expect(other.locator("#client option")).to_have_count(0)
            assert not errors, errors
            browser.close()
            print("PASS: Chromium sign-in, import, staff review restriction, cross-tab sign-out, reviewer approval, tenant switch, audit isolation.")
    finally:
        server.shutdown()
        worker.join()
