"""Optional end-to-end Chromium check. Uses temporary credentials and two firms."""

import csv
from io import StringIO
import os
import socket
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from openpyxl import Workbook
from playwright.sync_api import expect, sync_playwright

from app.backend.tenant_pilot import create_pilot

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"
PASSWORD = "browse-synthetic-only"


def sign_in(page, user, url, password=PASSWORD):
    page.goto(url)
    page.get_by_label("Username").fill(user)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("#status")).to_have_text("Ready.")
    expect(page.locator("#identity")).to_contain_text(user)
    page.locator("#client").select_option("c1")
    expect(page.locator("#refresh")).to_be_enabled()


def exercise_forensic_preview(staff, panel):
    from tests.test_forensic_review import edge, envelope, repeated_batch

    def preview(raw):
        staff.locator("#tally-file").set_input_files({
            "name": "synthetic.xml", "mimeType": "application/xml", "buffer": raw,
        })
        staff.get_by_role("button", name="Preview vouchers").click()
        header = panel.locator("summary").filter(has_text="Payment and journal checks")
        header.focus()
        staff.keyboard.press("Enter")
        expect(panel.get_by_role("button", name="Export Day Book checks")).to_have_count(0)

    def discard():
        assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
        panel.get_by_role("button", name="Discard preview").click()
        expect(panel).to_be_empty()

    preview(repeated_batch())
    panel.locator("summary").filter(has_text="INV-002 · Payment allocations").click()
    expect(panel).to_contain_text("₹8,560.00")
    expect(panel).to_contain_text("Bill 2 · ₹9,000.00")
    discard()

    rows = [edge(str(i), f"A{i:02d}", f"A{(i+1)%21:02d}") for i in range(21)]
    for n in range(22):
        rows.append(edge(f"J-{n}", "Accrual", "Expense", 9999 if n == 21 else 100))
    preview(envelope(*reversed(rows[:21]), *rows[21:]))
    choose = panel.locator("[name=forensic_rule]")
    choose.select_option("journal_cycle")
    case = panel.locator(".bank-case").filter(has_text="Circular journal")
    case.locator("summary").first.click()
    expect(case).to_contain_text("Step 1 · Voucher 21")
    expect(case).to_contain_text("A00 → A01")
    case.get_by_role("button", name="Next rows").click()
    expect(case.get_by_role("status")).to_be_focused()
    expect(case).to_contain_text("Step 21 · Voucher 1")
    choose.select_option("journal_outlier")
    expect(case).to_have_count(0)
    case = panel.locator(".bank-case").filter(has_text="High journal amount")
    case.locator("summary").first.click()
    expect(case).to_contain_text("Above cutoff · Voucher 43 · Debit ₹9,999.00")
    expect(case.locator(".bank-proof").first).to_contain_text("J-21")
    discard()


def exercise_daybook(staff, reviewer, other):
    staff.locator("#daybook summary").click()
    panel = staff.locator("#tally-results")
    exercise_forensic_preview(staff, panel)
    # Paging, search reset and ordinary text rendering with no retained file.
    vouchers = "".join(
        f'<VOUCHER VCHTYPE="Journal"><DATE>20261101</DATE>'
        f"<VOUCHERNUMBER>Page-{i:02d}</VOUCHERNUMBER></VOUCHER>"
        for i in range(1, 22)
    )
    staff.locator("#tally-file").set_input_files({
        "name": "synthetic.xml", "mimeType": "application/xml",
        "buffer": f"<ENVELOPE><TALLYMESSAGE>{vouchers}</TALLYMESSAGE></ENVELOPE>".encode(),
    })
    staff.get_by_role("button", name="Preview vouchers").click()
    expect(panel.locator(".voucher")).to_have_count(20)
    panel.get_by_role("button", name="Next vouchers").click()
    expect(panel.locator(".voucher")).to_have_count(1)
    expect(panel.locator(".voucher")).to_contain_text("Page-21")
    expect(panel.get_by_role("status")).to_be_focused()
    panel.get_by_role("button", name="Previous vouchers").click()
    expect(panel.locator(".voucher").first).to_contain_text("Page-01")
    panel.get_by_role("button", name="Next vouchers").click()
    panel.get_by_role("searchbox").fill("Page-05")
    expect(panel.locator(".voucher")).to_contain_text("Page-05")
    panel.get_by_role("button", name="Discard preview").click()
    expect(panel).to_be_empty()
    expect(staff.locator("#tally-file")).to_have_value("")
    staff.locator("#tally-sample").click()
    expect(panel.locator(".tally-stats .included b")).to_have_text("8")
    expect(panel.locator("h3")).to_be_in_viewport()
    assert panel.locator("h3").bounding_box()["y"] >= staff.locator("#status").bounding_box()["height"]
    expect(panel.locator(".voucher")).to_have_count(4)
    expect(panel.locator(".voucher-totals")).to_contain_text("₹17,700.00")
    search = panel.get_by_role("searchbox")
    search.fill("J-18")
    expect(panel.locator(".voucher")).to_have_count(1)
    panel.locator(".voucher summary").click()
    expect(panel).to_contain_text("Debits and credits differ")
    expect(panel).to_contain_text("Credit ₹599.99")
    expect(panel).to_contain_text("Out of balance by ₹0.01")
    expect(panel).to_contain_text("No company header found")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    staff.locator("#tally-month").fill("2026-12")
    expect(panel).to_be_empty()
    staff.locator("#tally-file").set_input_files(SAMPLES / "synthetic_daybook_nov2026.xml")
    staff.get_by_role("button", name="Preview vouchers").click()
    expect(staff.locator("#status")).to_contain_text("outside the chosen month")
    expect(panel).to_be_empty()
    staff.locator("#tally-month").fill("2026-11")
    staff.get_by_role("button", name="Preview vouchers").click()
    expect(panel.locator("#tally-save")).to_be_visible()
    panel.locator("#tally-save").click()
    expect(staff.locator("#status")).to_contain_text("Submitted Day Book")
    expect(panel).to_be_empty()
    expect(staff.locator("#reviews")).to_contain_text("4 for review")
    other.locator("#refresh").click()
    expect(other.locator("#refresh")).to_be_enabled()
    expect(other.locator("#reviews")).not_to_contain_text("Review Day Book")
    reviewer.locator("#refresh").click()
    card = reviewer.locator("#reviews article").filter(has_text="Review Day Book")
    card.get_by_role("button", name="Inspect Day Book").click()
    saved = reviewer.locator("#tally-results")
    expect(saved).to_contain_text("Saved Day Book")
    expect(reviewer.locator("#tally-form")).to_be_hidden()
    expect(saved.locator("#tally-save")).to_have_count(0)
    saved.get_by_text("Payment and journal checks · 1 flag", exact=True).click()
    saved.locator("[name=forensic_rule]").select_option("repeated_payment_number")
    saved.get_by_text("Repeated payment number · 2 source records", exact=True).click()
    expect(saved).to_contain_text("Payment · Voucher 9")
    expect(saved).to_contain_text("Payment · Voucher 10")
    with reviewer.expect_download() as checks:
        saved.get_by_role("button", name="Export Day Book checks").click()
    with checks.value.path().open(encoding="utf-8", newline="") as stream:
        sources = [row for row in csv.DictReader(stream) if row["record"] == "source"]
    assert [row["voucher_row"] for row in sources] == ["9", "10"]
    saved.get_by_text("Payment and journal checks · 1 flag", exact=True).click()
    saved.get_by_text("Trial balance ·", exact=False).first.click()
    saved.get_by_text("Ledger movements and voucher lines", exact=True).click()
    saved.get_by_text("Components · Dr", exact=False).first.click()
    expect(saved).to_contain_text("Voucher 1 (P-101) · Line 1")
    with reviewer.expect_download() as template:
        saved.get_by_role("button", name="Download ledger template").click()
    with template.value.path().open(encoding="utf-8", newline="") as f:
        header, *ledger_rows = csv.reader(f)
    assert header[3] == "ledger" and all(len(r) == 9 for r in ledger_rows)
    test_csv = StringIO()
    writer = csv.writer(test_csv)
    writer.writerow(header)
    for r in ledger_rows:
        writer.writerow([*r[:4], "asset", 0, 0, 0, 0])
    file = saved.locator("[name=trial_file]")
    file.set_input_files({"name":"balances.csv","mimeType":"text/csv","buffer":test_csv.getvalue().encode()})
    saved.get_by_role("button",name="Check balances").click()
    expect(saved).to_contain_text("Ledger check · incomplete")
    expect(saved).to_contain_text("Statement totals withheld")
    reviewer.set_viewport_size({"width":390,"height":820})
    assert reviewer.evaluate("document.documentElement.scrollWidth <= innerWidth")
    reviewer.set_viewport_size({"width":1280,"height":820})
    file.set_input_files([])
    expect(saved).not_to_contain_text("Ledger check · incomplete")
    saved.locator("[name=tally_status]").select_option("included")
    expect(saved.locator(".voucher")).to_have_count(8)
    saved.get_by_role("searchbox").fill("Components")
    saved.locator(".voucher summary").click()
    expect(saved).to_contain_text("P-101")
    expect(saved).to_contain_text("Debit ₹11,800.00")
    saved.get_by_role("button", name="Close evidence").click()
    expect(saved).to_be_empty()
    expect(card.get_by_role("button", name="Inspect Day Book")).to_be_focused()
    card.locator("select").select_option("REQUEST_MORE_EVIDENCE")
    card.locator("textarea").fill("Check the one-paise difference against the ledger.")
    card.get_by_role("button", name="Record decision").click()
    expect(reviewer.locator("#status")).to_contain_text("Decision recorded")
    staff.locator("#refresh").click()
    expect(staff.locator("#reviews")).to_contain_text("one-paise difference")
    staff.get_by_role("button", name="Inspect Day Book").click()
    expect(panel).to_contain_text("Saved Day Book")


def exercise_financial(staff, reviewer):
    staff.locator("#financial-panel summary").click()
    staff.locator("#financial-sample").click()
    panel = staff.locator("#financial-results")
    expect(panel).to_contain_text("Net recorded sales base · ₹22,000.00")
    expect(panel).to_contain_text("Difference of supplied bases · ₹13,000.00")
    expect(panel).to_contain_text("Incomplete register")
    expect(panel).to_contain_text("gst payable unavailable")
    expect(panel.locator(".voucher")).to_have_count(2)
    panel.locator(".financial-metric summary").first.click()
    expect(panel.locator(".financial-contributions")).to_contain_text("CSV row 5 · −₹1,000.00")
    panel.locator("[name=financial_status]").select_option("review")
    expect(panel.locator(".voucher")).to_have_count(2)
    panel.locator(".voucher summary").first.click()
    expect(panel).to_contain_text("legacy tds reference after transition")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    staff.locator("#financial-month").fill("2026-05")
    expect(panel).to_be_empty()
    staff.locator("#financial-file").set_input_files(SAMPLES / "synthetic_financial_register_apr2026.csv")
    staff.get_by_role("button", name="Analyse register", exact=True).click()
    expect(panel).to_contain_text("No valid records")
    staff.locator("#financial-month").fill("2026-04")
    staff.get_by_role("button", name="Analyse register", exact=True).click()
    expect(panel).to_contain_text("₹22,000.00")
    with staff.expect_download() as saved:
        staff.get_by_role("button", name="Download CSV template").click()
    assert saved.value.path().read_bytes() == (SAMPLES / "synthetic_financial_register_apr2026.csv").read_bytes()
    panel.get_by_role("button", name="Clear analysis").click()
    expect(panel).to_be_empty()
    expect(staff.locator("#financial-file")).to_have_value("")
    reviewer.locator("#financial-panel summary").click()
    reviewer.locator("#financial-sample").click()
    expect(reviewer.locator("#financial-results")).to_contain_text("₹13,000.00")
    reviewer.locator("#financial-results").get_by_role("button", name="Clear analysis").click()
    staff.locator("#financial-sample").click()
    expect(panel).to_contain_text("₹22,000.00")


def exercise_bank(staff, reviewer, other):
    sample = SAMPLES / "synthetic_bank_nov2026.csv"
    staff.locator("#bank-panel > summary").click()
    with staff.expect_download() as template:
        staff.locator("#bank-template").click()
    assert template.value.path().read_bytes() == sample.read_bytes()
    staff.locator("#bank-sample").click()
    results = staff.locator("#bank-results")
    expect(results).to_contain_text("₹214.60")
    expect(results.locator(".bank-case")).to_have_count(4)
    expect(results).to_contain_text("Day Book needs independent approval")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results.get_by_role("searchbox").fill("C-01")
    expect(results.locator(".bank-case")).to_have_count(1)
    results.locator(".bank-case summary").click()
    expect(results).to_contain_text("Difference ₹500.00")
    expect(results).to_contain_text("CSV row 5")
    expect(results).to_contain_text("Voucher 5 · Ledger line 2")
    results.get_by_role("searchbox").fill("")
    results.locator("[name=bank_status]").select_option("split")
    results.locator(".bank-case summary").click()
    expect(results).to_contain_text("₹17,700.00")
    expect(results.locator(".bank-line")).to_have_count(3)
    results.get_by_role("button", name="Discard bank preview").click()
    expect(results).to_be_empty()
    staff.locator("#bank-file").set_input_files(sample)
    compare = staff.get_by_role("button", name="Preview bank reconciliation")
    compare.click()
    expect(results).to_contain_text("₹214.60")
    staff.locator("#bank-file").set_input_files(SAMPLES / "purchase_register_nov2026.csv")
    expect(results).to_be_empty()
    compare.click()
    expect(staff.locator("#status")).to_contain_text("bank template")
    staff.locator("#bank-file").set_input_files(sample)
    compare.click()
    results.get_by_role("button", name="Submit bank reconciliation").click()
    expect(staff.locator("#status")).to_contain_text("Bank reconciliation submitted")
    expect(results).to_be_empty()
    expect(staff.locator("#reviews")).to_contain_text("4 exceptions")
    other.locator("#refresh").click()
    expect(other.locator("#refresh")).to_be_enabled()
    expect(other.locator("#reviews")).not_to_contain_text("Review bank reconciliation")

    reviewer.locator("#refresh").click()
    expect(reviewer.locator("#refresh")).to_be_enabled()
    card = reviewer.locator("#reviews article").filter(has_text="Review bank reconciliation")
    expect(card.get_by_role("button", name="Download bank report")).to_have_count(0)
    card.get_by_role("button", name="Inspect reconciliation").click()
    panel = reviewer.locator("#bank-results")
    expect(panel).to_contain_text("₹214.60")
    expect(reviewer.locator("#bank-form")).to_be_hidden()
    panel.get_by_role("button", name="Close reconciliation").click()
    expect(card.get_by_role("button", name="Inspect reconciliation")).to_be_focused()

    def approve(item, comment):
        item.locator("select").select_option("APPROVE_DRAFT")
        item.locator("textarea").fill(comment)
        item.get_by_role("button", name="Record decision").click()

    approve(card, "Checked all sources.")
    expect(reviewer.locator("#status")).to_contain_text("Day Book approval first")
    approve(reviewer.locator("#reviews article").filter(has_text="Review Day Book"),
            "Reviewed the sample. J-18 remains excluded.")
    expect(reviewer.locator("#status")).to_contain_text("Decision recorded")
    approve(card, "Reviewed the report with four unresolved exceptions.")
    expect(card).to_have_count(0)
    reviewer.locator("#filter").select_option("closed")
    with reviewer.expect_download() as download:
        card.get_by_role("button", name="Download bank report").click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as stream:
        entries = list(csv.DictReader(stream))
    assert len(entries) == 10
    assert {r["status"] for r in entries} == {"partial", "bank_only", "matched", "split", "duplicate"}
    assert all(r["decision"] == "APPROVED" for r in entries)
    staff.locator("#refresh").click()
    expect(staff.locator("#refresh")).to_be_enabled()
    staff.locator("#filter").select_option("closed")
    staff.get_by_role("button", name="Inspect reconciliation").click()
    expect(results).to_contain_text("APPROVED")
    expect(results).to_contain_text("₹214.60")
    staff.get_by_role("button", name="Inspect Day Book").click()
    expect(staff.locator("#tally-results")).to_contain_text("Saved Day Book")


def exercise_balance_checks(staff, reviewer):
    sample = SAMPLES / "synthetic_bank_balances_nov2026.csv"
    results = staff.locator("#bank-results")
    results.get_by_role("button", name="Close reconciliation").click()
    with staff.expect_download() as template:
        staff.locator("#bank-balance-template").click()
    assert template.value.path().read_bytes() == sample.read_bytes()
    staff.locator("#bank-balance-sample").click()
    table = results.get_by_role("table", name="Balance comparison")
    expect(table.get_by_role("row", name="Opening", exact=False)).to_contain_text("−₹200.00")
    expect(table.locator("tbody tr").last).to_contain_text("₹14.60")
    expect(results).to_contain_text("−₹285.40")
    expect(results).to_contain_text("All running balances agree")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    results.locator("[name=bank_status]").select_option("matched")
    results.locator(".bank-case summary").click()
    expect(results).to_contain_text("Running balance −₹1,800.00")

    def alter(old, new):
        staff.locator("#bank-file").set_input_files({
            "name": "synthetic.csv", "mimeType": "text/csv",
            "buffer": sample.read_bytes().replace(old, new, 1),
        })
        expect(results).to_be_empty()
        staff.get_by_role("button", name="Preview bank reconciliation").click()

    alter(b"8200.00", b"8200.01")
    expect(staff.locator("#status")).to_contain_text("Running balance does not agree on CSV row 3")
    expect(results).to_be_empty()
    alter(b"13600.00", b"13600.01")
    expect(results).to_contain_text("Approval blocked")
    expect(results).to_contain_text("differs by ₹0.01")
    staff.locator("#bank-file").set_input_files(sample)
    staff.get_by_role("button", name="Preview bank reconciliation").click()
    expect(table).to_contain_text("₹14.60")
    results.get_by_role("button", name="Submit bank reconciliation").click()
    expect(staff.locator("#status")).to_contain_text("Bank reconciliation submitted")
    reviewer.locator("#refresh").click()
    expect(reviewer.locator("#refresh")).to_be_enabled()
    reviewer.locator("#filter").select_option("open")
    card = reviewer.locator("#reviews article").filter(has_text="Engine v2")
    card.get_by_role("button", name="Inspect reconciliation").click()
    panel = reviewer.locator("#bank-results")
    expect(panel).to_contain_text("₹14.60")
    panel.get_by_role("button", name="Close reconciliation").click()
    card.locator("select").select_option("APPROVE_DRAFT")
    card.locator("textarea").fill("Reviewed the ₹14.60 closing gap and open exceptions.")
    card.get_by_role("button", name="Record decision").click()
    expect(card).to_have_count(0)
    reviewer.locator("#filter").select_option("closed")
    with reviewer.expect_download() as download:
        card.get_by_role("button", name="Download bank report").click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as stream:
        entries = list(csv.DictReader(stream))
    assert len(entries) == 10
    assert entries[0]["closing_difference_inr_once"] == "14.60"
    assert sum(bool(r["running_balance_inr"]) for r in entries) == 7

    staff.locator("#refresh").click()
    expect(staff.locator("#refresh")).to_be_enabled()
    staff.locator("#filter").select_option("closed")
    staff.locator("#reviews article").filter(has_text="Engine v2").get_by_role("button", name="Inspect reconciliation").click()
    expect(table).to_contain_text("₹14.60")
    staff.get_by_role("button", name="Inspect Day Book").click()
    expect(staff.locator("#tally-results")).to_contain_text("Saved Day Book")


def exercise_periods(staff, reviewer, other):
    def reload(page):
        page.locator("#refresh").click()
        expect(page.locator("#refresh")).to_be_enabled()

    def approve(card):
        card.locator("select").select_option("APPROVE_DRAFT")
        card.locator("textarea").fill("Checked synthetic monthly evidence.")
        card.get_by_role("button", name="Record decision").click()
        expect(card).to_have_count(0)
        expect(reviewer.locator("#refresh")).to_be_enabled()

    def submit_month(month, suffix, xml, *, prior_reference=False):
        staff.locator("#daybook > summary").click()
        staff.locator("#tally-month").fill(month)
        staff.locator("#tally-file").set_input_files(xml)
        staff.get_by_role("button", name="Preview vouchers").click()
        if month == "2026-12":
            voucher = staff.locator("#tally-results .voucher").filter(has_text="CH-101")
            voucher.locator("summary").click()
            expect(voucher).to_contain_text("Incomplete details" if prior_reference else "000321 · 2026-12-30")
        staff.locator("#tally-save").click()
        expect(staff.locator("#status")).to_contain_text("Submitted Day Book")
        staff.locator("#bank-panel > summary").click()
        option = staff.locator("#bank-book option").filter(has_text=month).filter(has_text="PENDING REVIEW")
        staff.locator("#bank-book").select_option(option.get_attribute("value"))
        statement = SAMPLES / f"synthetic_bank_balances_{suffix}.csv"
        if month == "2026-12" and not prior_reference:
            staff.locator("#bank-file").set_input_files({
                "name": "split.csv", "mimeType": "text/csv",
                "buffer": b"transaction_id,date,ledger,currency,debit,credit,voucher_refs\n"
                          b"A,2026-12-30,Practice bank,INR,4200,,CH-101\n"
                          b"B,2026-12-31,Practice bank,INR,2000,,CH-101\n",
            })
            staff.get_by_role("button", name="Preview bank reconciliation").click()
            results = staff.locator("#bank-results")
            results.locator("[name=bank_status]").select_option("conflict")
            expect(results.locator(".bank-case")).to_have_count(1)
            results.locator(".bank-case summary").click()
            expect(results).to_contain_text("Difference ₹0.00")
            expect(results).to_contain_text("A cheque needs a single debit")
            expect(results).to_contain_text("CSV row 3")
        if prior_reference:
            statement = {"name":"prior.csv", "mimeType":"text/csv",
                         "buffer":statement.read_bytes().replace(b",C-01,",b",JAN-10,")}
        staff.locator("#bank-file").set_input_files(statement)
        staff.get_by_role("button", name="Preview bank reconciliation").click()
        staff.get_by_role("button", name="Submit bank reconciliation").click()
        expect(staff.locator("#status")).to_contain_text("Bank reconciliation submitted")
        reload(reviewer)
        reviewer.locator("#filter").select_option("open")
        cards = reviewer.locator("#reviews article").filter(has_text=month)
        approve(cards.filter(has_text="Review Day Book"))
        approve(cards.filter(has_text="Review bank reconciliation"))

    for month, suffix in (("2026-12", "dec2026"), ("2027-01", "jan2027")):
        reload(staff)
        staff.locator("#period-panel > summary").click()
        staff.locator("#period-inputs details summary").click()
        staff.locator("#period-example").select_option(month)
        for button, name in (("period-xml", f"synthetic_daybook_{suffix}.xml"),
                             ("period-csv", f"synthetic_bank_balances_{suffix}.csv")):
            with staff.expect_download() as download:
                staff.locator("#" + button).click()
            assert download.value.path().read_bytes() == (SAMPLES / name).read_bytes()
        submit_month(month, suffix, SAMPLES / f"synthetic_daybook_{suffix}.xml")

    reload(staff)
    staff.locator("#period-panel > summary").click()
    choices = staff.locator("#period-choices input")
    expect(choices).to_have_count(3)
    original_december = choices.nth(1).get_attribute("value")
    choices.first.check()
    choices.last.check()
    staff.locator("#period-preview").click()
    expect(staff.locator("#status")).to_contain_text("consecutive month")
    choices.nth(1).check()
    staff.locator("#period-preview").click()
    panel = staff.locator("#period-results")
    expect(panel.locator(".bank-case")).to_have_count(4)
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(panel).to_contain_text("Closing difference · ₹14.60")
    gap = panel.locator("summary").filter(has_text="Closing difference")
    gap.click()
    december = panel.get_by_role("button", name="Explain 2026-12")
    december.click()
    movement = panel.locator(".monthly-evidence")
    expect(movement.get_by_role("heading", name="2026-12 · Bank less books")).to_be_focused()
    expect(movement).to_contain_text("Opening gap ₹14.60 → Closing gap ₹4,914.60")
    expect(movement).to_contain_text("Positive differences ₹7,400.00")
    expect(movement).to_contain_text("Negative differences −₹2,500.00")
    expect(movement).to_contain_text("Net movement ₹4,900.00")
    expect(movement.locator(".bank-case")).to_have_count(4)
    largest = movement.locator(".bank-case").first
    expect(largest).to_contain_text("Case 4")
    expect(largest).to_contain_text("CH-101")
    largest.locator("summary").click()
    expect(largest).to_contain_text("Voucher 3 · Ledger line 2")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.get_by_role("button", name="Explain 2027-01").click()
    expect(movement).to_contain_text("Net movement −₹4,900.00")
    expect(movement).not_to_contain_text("Case 4")
    first = movement.locator(".bank-case").first
    first.locator("summary").click()
    expect(first).to_contain_text("JAN-01")
    expect(first).to_contain_text("CSV row 2")
    expect(first).to_contain_text("Running balance ₹6,914.60")

    # Even a plausible replacement report must be rejected if it is for the
    # wrong saved evidence or no longer adds up. Hide the previous result too.
    for corrupt in ("fingerprint", "amount", "offsets", "repeated_row"):
        def alter(route, corrupt=corrupt):
            original = route.fetch()
            data = original.json()
            if corrupt == "fingerprint":
                data["fingerprint"] = "0" * 64
            elif corrupt == "offsets":
                matched = data["cases"][1]
                matched["bank"][0]["amount"] = matched["books"][0]["amount"] = "-999.99"
            elif corrupt == "repeated_row":
                data["cases"][1]["bank"][0]["row"] = data["cases"][0]["bank"][0]["row"]
            else:
                data["cases"][0]["bank"][0]["amount"] = "-500.01"
            route.fulfill(response=original, json=data)

        staff.route("**/api/bank/runs/*", alter, times=1)
        december.click()
        expect(staff.locator("#status")).to_contain_text("Monthly evidence changed")
        expect(movement).to_have_count(0)
    december.click()
    expect(movement).to_contain_text("Net movement ₹4,900.00")
    panel.get_by_role("button", name="Close monthly explanation").click()
    expect(december).to_be_focused()
    expect(movement).to_have_count(0)
    gap.click()
    panel.get_by_text("Ageing of original outstanding amounts", exact=True).click()
    expect(panel.locator("table")).to_contain_text("₹7,400.00")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.locator("[name=period_age]").select_option("61–90")
    expect(panel.locator(".bank-case")).to_have_count(1)
    panel.locator("[name=period_age]").select_option("all")
    panel.locator("[name=period_status]").select_option("cheques")
    expect(panel.locator(".bank-case")).to_have_count(2)
    panel.get_by_role("searchbox").fill("000321")
    panel.locator(".bank-case summary").click()
    expect(panel).to_contain_text("JAN-01")
    expect(panel).to_contain_text("Remaining if confirmed · ₹0.00")
    choices.first.uncheck()
    expect(panel).to_be_empty()
    choices.first.check()
    staff.locator("#period-preview").click()
    panel.get_by_role("button", name="Submit cross-month review").click()
    expect(staff.locator("#status")).to_contain_text("Cross-month review submitted")
    reload(other)
    expect(other.locator("#reviews")).not_to_contain_text("Review outstanding bank items")
    reload(reviewer)
    card = reviewer.locator("#reviews article").filter(has_text="Review outstanding bank items")
    card.get_by_role("button", name="Inspect cross-month evidence").click()
    proof = reviewer.locator("#period-results")
    expect(proof).to_contain_text("Cheque 000322")
    proof.locator("summary").filter(has_text="Closing difference").click()
    proof.get_by_role("button", name="Explain 2026-11").click()
    breakdown = proof.locator(".monthly-evidence")
    expect(breakdown).to_contain_text("Net movement ₹214.60")
    expect(breakdown.locator(".bank-case").filter(has_text="Possible duplicate")).to_have_count(2)
    proof.locator(".bank-case").filter(has_text="R-221").locator("summary").click()
    expect(proof).to_contain_text("Remaining if confirmed · ₹700.00")
    proof.get_by_role("button", name="Close cross-month evidence").click()
    expect(card.get_by_role("button", name="Inspect cross-month evidence")).to_be_focused()
    approve(card)
    reviewer.locator("#filter").select_option("closed")
    with reviewer.expect_download() as report:
        card.get_by_role("button", name="Download outstanding items CSV").click()
    with report.value.path().open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len([r for r in rows if r["record"] == "month"]) == 3
    assert any(r["cheque"] == "'000322" and r["status"] == "open" for r in rows)

    # Import a second December Day Book with the same debit but no cheque number.
    reload(staff)
    data = (SAMPLES / "synthetic_daybook_dec2026.xml").read_bytes()
    submit_month("2026-12", "dec2026", {
        "name": "incomplete.xml", "mimeType": "application/xml",
        "buffer": data.replace(b"<INSTRUMENTNUMBER>000321</INSTRUMENTNUMBER>", b""),
    }, prior_reference=True)
    reload(staff)
    staff.locator("#period-panel > summary").click()
    expect(choices).to_have_count(4)
    for choice in choices.all():
        if choice.get_attribute("data-month") in {"2026-12", "2027-01"} and choice.get_attribute("value") != original_december:
            choice.check()
    staff.locator("#period-preview").click()
    expect(panel).to_contain_text("Check incomplete cheque details")
    panel.get_by_text("References outside matched months · 1", exact=True).click()
    warning = panel.locator(".reference-card")
    warning.locator("summary").click()
    expect(warning).to_contain_text("JAN-10 · Matched 2027-01")
    expect(warning).to_contain_text("JAN-03")
    expect(warning).to_contain_text("DEC-01")
    expect(warning).to_contain_text("CSV row 2")
    panel.locator("[name=period_status]").select_option("instrument")
    expect(panel.locator(".bank-case")).to_have_count(1)
    panel.locator(".bank-case summary").click()
    expect(panel).to_contain_text("CH-101")
    expect(panel).to_contain_text("JAN-01")
    expect(panel).not_to_contain_text("Remaining if confirmed")
    expect(panel).not_to_contain_text("000321")
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.locator("[name=period_status]").select_option("cheques")
    expect(panel.locator(".bank-case")).to_have_count(1)
    expect(panel).to_contain_text("Cheque 000322")
    reload(staff)
    staff.locator("#filter").select_option("closed")
    staff.get_by_role("button", name="Inspect cross-month evidence").click()
    expect(panel).to_contain_text("APPROVED")
    panel.locator("summary").filter(has_text="Closing difference").click()
    panel.get_by_role("button", name="Explain 2027-01").click()
    expect(panel.locator(".monthly-evidence")).to_contain_text("Closing gap ₹14.60")
    staff.get_by_role("button", name="Inspect reconciliation").first.click()
    expect(staff.locator("#bank-results")).to_contain_text("APPROVED")
    staff.get_by_role("button", name="Inspect Day Book").first.click()
    expect(staff.locator("#tally-results")).to_contain_text("Saved Day Book")


def exercise_statement_mapping(staff, reviewer):
    raw = SAMPLES / "synthetic_statement_export_nov2026.csv"
    panel = staff.locator("#bank-results")
    panel.get_by_role("button", name="Close reconciliation").click()
    with staff.expect_download() as template:
        staff.get_by_role("button", name="Download practice statement").click()
    assert template.value.path().read_bytes() == raw.read_bytes()
    book = staff.locator("#bank-book option").filter(has_text="2026-11")
    staff.locator("#bank-book").select_option(book.get_attribute("value"))
    staff.locator("#bank-file").set_input_files(raw)
    staff.get_by_role("button", name="Map statement columns").click()
    fields = staff.locator("#bank-mapping")
    expect(fields).to_contain_text("7 statement rows")
    expect(fields.locator("[name=map_debit]")).to_have_value("3")
    expect(fields.locator("[name=map_credit]")).to_have_value("4")
    fields.locator("[name=map_ledger]").select_option("Practice bank")
    fields.locator("[name=map_format]").select_option("DD/MM/YYYY")
    for name, value in [("bank_opening","10,000"), ("bank_closing","13614.60"),
                        ("books_opening","10200"), ("books_closing","13600")]:
        fields.locator(f"[name=map_{name}]").fill(value)
    assert staff.evaluate("document.documentElement.scrollWidth <= innerWidth")
    confirm = fields.get_by_role("checkbox")
    confirm.check()
    preview = staff.get_by_role("button", name="Preview bank reconciliation")
    preview.click()
    expect(panel).to_contain_text("Statement column mapping")
    expect(panel).to_contain_text("Debit / withdrawal ← 4 · Withdrawal Amt.")
    expect(panel).to_contain_text("₹14.60")
    expect(panel).not_to_contain_text("Synthetic fee")
    fields.locator("[name=map_bank_closing]").fill("13614.61")
    expect(panel).to_be_empty()
    expect(confirm).not_to_be_checked()
    confirm.check()
    preview.click()
    expect(staff.locator("#status")).to_contain_text("closing balance")
    fields.locator("[name=map_bank_closing]").fill("13614.60")
    confirm.check()
    preview.click()
    panel.get_by_role("button", name="Submit bank reconciliation").click()
    expect(staff.locator("#status")).to_contain_text("Bank reconciliation submitted")
    expect(fields).to_be_empty()
    expect(staff.locator("#bank-file")).to_have_value("")
    reviewer.locator("#refresh").click()
    expect(reviewer.locator("#refresh")).to_be_enabled()
    reviewer.locator("#filter").select_option("open")
    card = reviewer.locator("#reviews article").filter(has_text="Mapped CSV")
    card.get_by_role("button", name="Inspect reconciliation").click()
    evidence = reviewer.locator("#bank-results")
    expect(evidence).to_contain_text("Statement column mapping · DD/MM/YYYY")
    expect(evidence).to_contain_text("Credit / deposit ← 5 · Deposit Amt.")
    evidence.get_by_role("button", name="Close reconciliation").click()
    card.locator("select").select_option("APPROVE_DRAFT")
    card.locator("textarea").fill("Checked debit and credit columns against the practice CSV.")
    card.get_by_role("button", name="Record decision").click()
    expect(card).to_have_count(0)
    reviewer.locator("#filter").select_option("closed")
    with reviewer.expect_download() as report:
        card.get_by_role("button", name="Download bank report").click()
    with report.value.path().open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 10 and "Withdrawal Amt." in rows[0]["column_mapping_once"]
    assert sum(bool(row["mapping_sha256_once"]) for row in rows) == 1
    staff.locator("#refresh").click()
    expect(staff.locator("#refresh")).to_be_enabled()
    staff.locator("#filter").select_option("closed")
    staff.get_by_role("button", name="Inspect cross-month evidence").click()
    expect(staff.locator("#period-results")).to_contain_text("APPROVED")
    staff.get_by_role("button", name="Inspect Day Book").first.click()
    expect(staff.locator("#tally-results")).to_contain_text("Saved Day Book")
    staff.locator("#reviews article").filter(has_text="Mapped CSV").get_by_role("button", name="Inspect reconciliation").click()
    expect(panel).to_contain_text("Statement column mapping")


def exercise_trace(staff, reviewer, other, *, grouped=False, tds=False):
    book, statement, register, portal = (
        ("synthetic_group_payment.xml", "synthetic_group_statement.csv",
         "synthetic_group_register.csv", "synthetic_group_2b.csv") if grouped else
        ("synthetic_bill_trace_nov2026.xml", "synthetic_bill_trace_nov2026.csv",
         "purchase_register_nov2026.csv", "gstr2b_export_nov2026.csv")
    )
    if tds:
        book, statement = "synthetic_tds_payment.xml", "synthetic_tds_statement.csv"

    def refresh(page):
        page.locator("#refresh").click()
        expect(page.locator("#refresh")).to_be_enabled()

    refresh(staff)
    staff.locator("#daybook > summary").click()
    staff.locator("#tally-month").fill("2026-11")
    staff.locator("#tally-file").set_input_files(SAMPLES / book)
    staff.get_by_role("button", name="Preview vouchers").click()
    staff.locator("#tally-save").click()
    expect(staff.locator("#status")).to_contain_text("Submitted Day Book")
    staff.locator("#bank-panel > summary").click()
    option = staff.locator("#bank-book option").filter(has_text="2026-11").filter(has_text="PENDING REVIEW")
    staff.locator("#bank-book").select_option(option.get_attribute("value"))
    staff.locator("#bank-file").set_input_files(SAMPLES / statement)
    staff.get_by_role("button", name="Preview bank reconciliation").click()
    staff.get_by_role("button", name="Submit bank reconciliation").click()
    expect(staff.locator("#status")).to_contain_text("Bank reconciliation submitted")
    refresh(reviewer)
    reviewer.locator("#filter").select_option("open")
    for title in ("Review Day Book", "Review bank reconciliation"):
        card = reviewer.locator("#reviews article").filter(has_text="2026-11").filter(has_text=title)
        card.locator("select").select_option("APPROVE_DRAFT")
        if title == "Review bank reconciliation":
            rid = card.locator("p").first.inner_text().split(" · ")[-1]
        card.locator("textarea").fill("Checked the bill references.")
        card.get_by_role("button", name="Record decision").click()
        expect(card).to_have_count(0)
        expect(reviewer.locator("#refresh")).to_be_enabled()
    refresh(staff)
    if not staff.locator("#import").evaluate("el => el.open"):
        staff.locator("#import > summary").click()
    staff.locator("[name=period]").fill("2026-11")
    staff.locator("[name=books]").set_input_files(SAMPLES / register)
    staff.locator("[name=tax]").set_input_files(SAMPLES / portal)
    staff.get_by_role("button", name="Run reconciliation", exact=True).click()
    count = 1 if grouped else 2
    expect(staff.locator("#status")).to_contain_text(f"Exceptions found {count}")
    gid = staff.locator("#status").inner_text().split()[1]
    if tds:
        count = 2
    for page in [reviewer, staff]:
        page.locator("#trace-panel > summary").click()
        page.locator("#trace-load").click()
        page.locator("#trace-bank").select_option(rid)
        page.locator("#trace-gst").select_option(gid)
        page.get_by_role("button", name="Trace selected invoices").click()
        results = page.locator("#trace-results")
        expect(results).to_contain_text(f"{count} to review")
        results.locator("[name=trace_status]").select_option("review")
        expect(results.locator(".bank-case")).to_have_count(count)
        case = results.locator(".bank-case").filter(has_text="INV-002")
        case.locator("summary").click()
        if grouped:
            expect(case).to_contain_text("Invoice share ₹9,000.00")
            inspect = case.get_by_role("button", name="Inspect payment PAY-77")
            inspect.click()
            proof = results.locator(".trace-payments")
            expect(proof).to_contain_text("Bill 1 · INV-001")
            expect(proof).to_contain_text("Bill 2 · INV-002")
            expect(proof).to_contain_text("Statement row 2 · BANK-77")
            if tds:
                expect(proof).to_contain_text("Supplier debit ₹20,800.00")
                expect(proof).to_contain_text("Bank debit on statement ₹20,600.00")
                expect(proof).to_contain_text("TDS Payable (line 3) ₹200.00")
                expect(case).to_contain_text("Verify the TDS Payable credit")
            else:
                expect(proof).to_contain_text("₹20,800.00 across linked payments")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            proof.get_by_role("button", name="Return to invoice").click()
            expect(inspect).to_be_focused()
            with page.expect_download() as download:
                proof.get_by_role("button", name="Download allocation worksheet").click()
            with download.value.path().open(encoding="utf-8-sig", newline="") as worksheet:
                rows = list(csv.DictReader(worksheet))
            column = "supplier_allocation_inr" if tds else "linked_inr"
            assert [r[column] for r in rows if r[column]] == ["11800.00", "9000.00"]
            if tds:
                assert not any(r["linked_inr"] for r in rows)
                assert [r["tds_credit_inr"] for r in rows if r["tds_credit_inr"]] == ["200.00"]
            expect(page.locator("#refresh")).to_be_enabled()
        else:
            expect(case).to_contain_text("Statement row 4")
        expect(case).to_contain_text("Taxable ₹500.00 · Tax ₹90.00")
        expect(case).to_contain_text("Gross less allocations ₹440.00" if tds else "Gross less linked debits ₹440.00")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if page is reviewer:
            page.locator("#trace-gst").select_option("")
            expect(results).to_be_empty()
    refresh(other)
    other.locator("#trace-panel > summary").click()
    other.locator("#trace-load").click()
    expect(other.locator("#trace-note")).to_contain_text("No common month")
    expect(other.locator("#trace-results")).to_be_empty()


def main():
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        app = create_pilot(Path(tmp), port, file_key=os.urandom(32))
        for firm, user, role in [
            ("Alpha", "principal", "admin"),
            ("Alpha", "clerk", "staff"),
            ("Alpha", "partner", "reviewer"),
            ("Beta", "manager", "admin"),
        ]:
            app.state.security.provision(firm, user, role, PASSWORD)
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", access_log=False)
        )
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=os.getenv("CA360_CHROMIUM")
                )
                errors = []

                def page_for(user, width):
                    page = browser.new_context(
                        viewport={"width": width, "height": 820}
                    ).new_page()
                    page.set_default_timeout(5000)
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    sign_in(page, user, url)
                    return page

                principal = page_for("principal", 1100)
                principal.locator("#access summary").click()
                for user in ("clerk", "partner"):
                    principal.get_by_role(
                        "button", name="Grant access for " + user
                    ).click()
                    expect(
                        principal.get_by_role(
                            "button", name="Revoke access for " + user
                        )
                    ).to_be_visible()
                expect(principal.locator("#members")).not_to_contain_text("manager")
                staff = page_for("clerk", 390)
                expect(staff.locator("#client option")).to_have_count(1)
                expect(staff.locator("#access")).to_be_hidden()
                staff.locator("#import summary").click()
                staff.locator("[name=period]").fill("2027-04")
                staff.locator("#refresh").click()
                expect(staff.locator("#refresh")).to_be_enabled()
                expect(staff.locator("[name=period]")).to_have_value("2027-04")
                staff.locator("[name=period]").fill("2026-11")
                staff.locator("[name=month]").evaluate(
                    "(input) => input.value = '2026-10'"
                )
                staff.locator("[name=books]").set_input_files(
                    SAMPLES / "purchase_register_nov2026.csv"
                )
                workbook = Workbook()
                sheet = workbook.active
                sheet.title = "GSTR-2B"
                with (SAMPLES / "gstr2b_export_nov2026.csv").open(newline="", encoding="utf-8") as source:
                    for row in csv.reader(source):
                        sheet.append(row)
                tax_file = Path(tmp) / "gstr2b_export_nov2026.xlsx"
                workbook.save(tax_file)
                workbook.close()
                staff.locator("[name=tax]").set_input_files(tax_file)
                staff.get_by_text("Run reconciliation", exact=True).click()
                expect(staff.locator("#status")).to_contain_text("Exceptions found 2")
                assert staff.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                expect(staff.locator("[name=month]")).to_have_value("2026-11")
                draft = "Please verify the invoice against the purchase register."
                form = staff.locator("#findings form").first
                form.locator("textarea").fill(draft)
                form.locator("button").click()
                expect(staff.locator("#status")).to_contain_text("Submitted")
                expect(staff.locator("#reviews")).to_contain_text(draft)
                expect(staff.locator("#reviews button")).to_have_count(0)
                other = page_for("manager", 360)
                expect(other.locator("#reviews")).not_to_contain_text(draft)
                other.locator("#audit summary").click()
                expect(other.locator("#events")).to_contain_text("manager")
                assert other.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                reviewer = page_for("partner", 1280)
                reviewer.locator("#source-files summary").click()
                with reviewer.expect_download() as original:
                    reviewer.get_by_role("button", name="Download original purchase_register_nov2026.csv").click()
                assert original.value.path().read_bytes() == (SAMPLES / "purchase_register_nov2026.csv").read_bytes()
                other.locator("#source-files summary").click()
                expect(other.locator("#documents")).to_contain_text("No original file registered.")
                expect(other.get_by_role("button", name="Download original purchase_register_nov2026.csv")).to_have_count(0)
                with reviewer.expect_download() as excel:
                    reviewer.get_by_role("button", name="Download original gstr2b_export_nov2026.xlsx").click()
                assert excel.value.path().read_bytes() == tax_file.read_bytes()
                card = reviewer.locator("#reviews article").filter(has_text=draft)
                card.locator("select").select_option("APPROVE_DRAFT")
                card.locator("textarea").fill("Evidence checked.")
                card.locator("button").click()
                expect(reviewer.locator("#status")).to_contain_text("Decision recorded")
                staff.locator("#refresh").click()
                expect(staff.locator("#refresh")).to_be_enabled()
                staff.locator("#filter").select_option("closed")
                expect(staff.locator("#reviews")).to_contain_text("Evidence checked.")
                reviewer.locator("#export summary").click()
                with reviewer.expect_download() as download:
                    reviewer.get_by_text("Download review CSV").click()
                content = download.value.path().read_text()
                assert (
                    "clerk" in content
                    and "partner" in content
                    and "Evidence checked." in content
                )
                exercise_daybook(staff, reviewer, other)
                exercise_bank(staff, reviewer, other)
                exercise_balance_checks(staff, reviewer)
                exercise_periods(staff, reviewer, other)
                exercise_statement_mapping(staff, reviewer)
                exercise_financial(staff, reviewer)
                exercise_trace(staff, reviewer, other)
                exercise_trace(staff, reviewer, other, grouped=True)
                exercise_trace(staff, reviewer, other, grouped=True, tds=True)
                principal.once("dialog", lambda dialog: dialog.accept())
                principal.get_by_role("button", name="Revoke access for clerk").click()
                expect(
                    principal.get_by_role("button", name="Grant access for clerk")
                ).to_be_visible()
                staff.locator("#refresh").click()
                expect(staff.locator("#login")).to_be_visible()
                expect(staff.locator("#reviews")).to_be_empty()
                expect(staff.locator("#documents")).to_be_empty()
                expect(staff.locator("#tally-results")).to_be_empty()
                expect(staff.locator("#financial-results")).to_be_empty()
                expect(staff.locator("#trace-results")).to_be_empty()
                expect(staff.locator("#trace-bank option")).to_have_count(0)
                expect(staff.locator("#period-results")).to_be_empty()
                expect(staff.locator("#period-choices")).to_be_empty()
                expect(staff.locator("#bank-results")).to_be_empty()
                expect(staff.locator("#bank-book option")).to_have_count(0)
                reviewer.locator("#notices summary").click()
                expect(reviewer.locator("#checked")).to_contain_text("Saved")
                reviewer.locator("#notice-filter").fill("153/2026")
                expect(reviewer.locator("#notice-list article")).to_have_count(1)
                expect(reviewer.locator("#notice-list")).to_contain_text(
                    "Transfer pricing"
                )
                reviewer.locator("#press summary").click()
                expect(reviewer.locator("#press-checked")).to_contain_text("Saved")
                reviewer.locator("#press-filter").fill("2320934")
                expect(reviewer.locator("#press-list article")).to_have_count(1)
                expect(reviewer.locator("#press-list a")).to_have_attribute("href","https://www.pib.gov.in/PressReleasePage.aspx?PRID=2320934&lang=1&reg=3")
                reviewer.locator("#reference summary").click()
                expect(reviewer.locator("#coverage")).to_contain_text("43 reference topics")
                reviewer.locator("#topic-choice").select_option(label="Locate the notified Income-tax Rules, 2026")
                reviewer.locator("#ask button").click()
                expect(reviewer.locator("#guidance")).to_contain_text("1 April 2026")
                reviewer.locator("#ask input").fill("How do I submit AIS feedback?")
                reviewer.locator("#ask button").click()
                expect(reviewer.locator("#guidance a")).to_contain_text(
                    "Income Tax Department"
                )
                reviewer.locator("#ask input").fill("Is GSTR-1A optional?")
                reviewer.locator("#ask button").click()
                expect(reviewer.locator("#guidance a")).to_have_attribute(
                    "href", "https://tutorial.gst.gov.in/userguide/returns/GSTR_1.htm"
                )
                reviewer.locator("#research-panel summary").click()
                reviewer.locator("#research input[name=question]").fill("Download GSTR2B Excel")
                reviewer.locator("#research button").click()
                expect(reviewer.locator("#research-results")).to_contain_text("Source-grounded answer")
                expect(reviewer.locator("#research-results a")).to_have_attribute("href","https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm")
                reviewer.locator("#research input[name=financial_year]").fill("2026-27")
                reviewer.locator("#research button").click()
                expect(reviewer.locator("#research-results")).to_contain_text("Research leads")
                form = reviewer.locator("#transition-check")
                output = reviewer.locator("#transition-results")
                form.locator("[name=credit_date]").fill("2026-03-31")
                form.locator("[name=payment_date]").fill("2026-04-01")
                form.locator("button").click()
                expect(output).to_contain_text("FY 2025-26")
                expect(output.locator("article").first).to_contain_text("Selected · Contractor TDS")
                form.locator("select").select_option("ims_credit_note")
                expect(output).to_be_empty()
                expect(form.locator("[name=credit_date]")).to_be_hidden()
                form.locator("[name=gstr2b_period]").fill("2025-10")
                form.locator("button").click()
                expect(output).to_contain_text("Pending became an option")
                expect(output.locator("article").last).to_contain_text("Other period")
                reviewer.locator("#practice summary").click()
                reviewer.locator("#load-cases").click()
                expect(reviewer.locator("#cases article")).to_have_count(6)
                expect(reviewer.locator("#cases")).to_contain_text("₹500.00")
                switched = reviewer.context.new_page()
                sign_in(switched, "manager", url)
                expect(reviewer.locator("#login")).to_be_visible()
                expect(reviewer.locator("#reviews")).to_be_empty()
                expect(reviewer.locator("#guidance")).to_be_empty()
                expect(reviewer.locator("#research-results")).to_be_empty()
                expect(output).to_be_empty()
                expect(form.locator("[name=gstr2b_period]")).to_have_value("")
                expect(reviewer.locator("#cases")).to_be_empty()
                expect(reviewer.locator("#documents")).to_be_empty()
                switched.locator("#logout").click()
                expect(switched.locator("#login")).to_be_visible()
                # Return to the original firm and verify an explicit sign-out too.
                sign_in(reviewer, "partner", url)
                reviewer.locator("#logout").click()
                expect(reviewer.locator("#login")).to_be_visible()
                assert not errors, errors
                browser.close()
                print(
                    "Passed: bill allocations and worksheet, invoice trace, mapped statement review, cross-month cheque review, bank balances, bank reconciliation, independent approval and CSV export, financial register evidence, Day Book preview and independent review, reconciliation, original download, independent review, firm separation, mobile width, revocation and logout."
                )
        finally:
            server.should_exit = True
            worker.join(5)


if __name__ == "__main__":
    main()
