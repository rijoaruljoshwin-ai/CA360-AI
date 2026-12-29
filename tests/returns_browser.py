"""Run with python -m tests.returns_browser using disposable firms and Chromium."""

import csv
import os
import socket
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

import uvicorn
from playwright.sync_api import expect, sync_playwright

from app.backend.tenant_pilot import create_pilot
from tests.pilot_browser import SAMPLES, sign_in
from tests.returns_endurance import seed
from tests.test_tally_pilot import PASSWORD


def check_trace(page, params, other_range):
    page.locator("#trace-panel > summary").click()
    page.locator("#trace-load").click()
    page.locator("#trace-bank").select_option(params["review_id"])
    page.locator("#trace-gst").select_option(params["run_id"])
    scope = page.locator("#trace-range")
    expect(scope).to_have_value("")
    assert not scope.evaluate("el => el.checkValidity()")
    trace = page.get_by_role("button", name="Trace selected invoices")
    results = page.locator("#trace-results")
    scope.select_option("monthly")
    trace.click()
    expect(results).to_contain_text("Monthly evidence only")
    expect(results).to_contain_text("₹20,800.00 across linked payments")
    scope.select_option(params["range_id"])
    expect(results).to_be_empty()
    trace.click()
    expect(results).to_contain_text(
        "Declared returns checked from 2026-11 through 2026-12"
    )
    expect(results).to_contain_text("₹0.00 across linked payments")
    expect(results).to_contain_text("2 to review")
    group = results.locator(".return-group")
    group.locator("summary").focus()
    page.keyboard.press("Enter")
    expect(group).to_contain_text("Reversal of BANK-77")
    expect(group).to_contain_text("RET-77")
    expect(group.locator(".bank-line")).to_have_count(2)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    first = results.locator(".bank-case").filter(has_text="INV-001")
    first.locator("summary").click()
    inspect = first.get_by_role("button", name="Inspect withheld payment PAY-77")
    inspect.click()
    detail = results.locator(".trace-payments")
    expect(detail).to_contain_text("Withheld for reversal review")
    expect(detail).to_contain_text("Declared amounts withheld")
    expect(detail).to_contain_text("₹11,800.00")
    back = detail.get_by_role("button", name="Return to invoice")
    expect(back).to_be_focused()
    back.click()
    expect(inspect).to_be_focused()
    with page.expect_download() as download:
        results.get_by_role("button", name="Download allocation worksheet").click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert not any(r["linked_inr"] for r in rows)
    assert [r["transaction"] for r in rows if r["transaction"]] == [
        "'BANK-77",
        "'RET-77",
    ]
    assert any(r["source_id"] == "'" + params["range_id"] for r in rows)
    scope.select_option(other_range)
    expect(results).to_be_empty()
    trace.click()
    expect(results).to_contain_text("References across months")
    expect(results.locator(".return-group")).to_have_count(0)
    expect(results.locator(".reference-group")).to_have_count(2)
    expect(results).to_contain_text("Repeated transaction ID")
    expect(results).to_contain_text("Voucher in another month")
    expect(results).to_contain_text("₹0.00 across linked payments")
    results.locator(".reference-group > summary").first.click()
    expect(results).to_contain_text("2026-12-02")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    scope.select_option("monthly")
    expect(results).to_be_empty()


def check_delayed_documents(page, book):
    """Hold the response until the new review card is on screen."""
    page.locator("#filter").select_option("closed")
    page.locator("#source-files > summary").click()
    expect(page.locator("#documents article").first).to_be_visible()
    pending = []
    pattern = "**/api/documents?metadata_only=true*"
    page.route(pattern, lambda route: pending.append(route))
    inspect = page.locator("#inspect-" + book)
    with page.expect_request(pattern):
        page.locator("#refresh").click()
    expect(inspect).to_be_visible()
    try:
        assert inspect.is_disabled(), "New review action is clickable while refresh is busy"
    finally:
        pending[0].continue_()
        page.unroute(pattern)
    expect(inspect).to_be_enabled()
    inspect.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#tally-results")).to_contain_text("Saved Day Book")
    expect(page.locator("#status")).to_have_text("Opened saved Day Book.")
    page.locator("#source-files > summary").click()


def check_range(page, params):
    page.locator("#filter").select_option("closed")
    inspect = page.locator("#period-inspect-" + params["range_id"])
    card = page.locator("#reviews article").filter(has=inspect)
    inspect.click()
    proof = page.locator("#period-results")
    expect(proof).to_contain_text("Declared reversals")
    group = proof.locator(".return-group")
    group.locator("summary").click()
    expect(group).to_contain_text("Reversal of BANK-77")
    expect(group).to_contain_text("2026-11-14")
    expect(group).to_contain_text("2026-12-02")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    proof.get_by_role("button", name="Close cross-month evidence").click()
    expect(inspect).to_be_focused()
    with page.expect_download() as download:
        card.get_by_role("button", name="Download outstanding items CSV").click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["record"] == "reversal_evidence"]
    assert [r["month"] for r in rows] == ["2026-11", "2026-12"]
    assert [r["reversal_net_inr_once"] for r in rows] == ["0.00", ""]


def check_map(page, book):
    page.locator("#bank-panel > summary").click()
    page.get_by_text("Practice a returned payment", exact=True).click()
    with page.expect_download() as starter:
        page.get_by_role("button", name="Download return exercise ZIP").click()
    with ZipFile(starter.value.path()) as pack:
        assert (
            pack.read("synthetic_return_mapped.csv")
            == (SAMPLES / "synthetic_return_mapped.csv").read_bytes()
        )
    page.locator("#bank-book").select_option(book)
    page.locator("#bank-file").set_input_files(SAMPLES / "synthetic_return_mapped.csv")
    page.get_by_role("button", name="Map statement columns").click()
    fields = page.locator("#bank-mapping")
    expect(fields.locator("[name=map_reversal_of]")).to_have_value("5")
    fields.locator("[name=map_ledger]").select_option("Practice bank")
    fields.locator("[name=map_format]").select_option("DD/MM/YYYY")
    fields.get_by_role("checkbox").check()
    page.get_by_role("button", name="Preview bank reconciliation").click()
    group = page.locator("#bank-results .return-group")
    expect(group).to_contain_text("Amounts offset")
    group.locator("summary").click()
    expect(group).to_contain_text("Reversal of BANK-77")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def check_paging(page):
    rows = ["transaction_id,date,ledger,currency,debit,credit,voucher_refs,reversal_of"]
    for n in range(25):
        rows.extend(
            [
                f"A{n:02},2026-11-18,Practice bank,INR,{10 + n},,,",
                f"R{n:02},2026-11-19,Practice bank,INR,,{10 + n},,A{n:02}",
            ]
        )
    page.locator("#bank-file").set_input_files(
        {
            "name": "synthetic_paged.csv",
            "mimeType": "text/csv",
            "buffer": "\n".join(rows).encode(),
        }
    )
    expect(page.locator("#bank-results")).to_be_empty()
    page.get_by_role("button", name="Preview bank reconciliation").click()
    proof = page.locator("#bank-results .return-evidence")
    expect(proof).to_contain_text("25 to check")
    expect(proof.locator(".return-group")).to_have_count(20)
    proof.get_by_role("button", name="Next rows").click()
    expect(proof.locator(".return-group")).to_have_count(5)
    query = proof.locator("[name=reversal_search]")
    query.fill("r01")
    expect(proof.locator(".return-group")).to_have_count(1)
    proof.locator(".return-group > summary").click()
    expect(proof).to_contain_text("Reversal of A01")
    query.fill("NoSuchTransaction")
    expect(proof).to_contain_text("No matching references found.")
    query.clear()
    expect(proof.locator(".return-group")).to_have_count(20)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def main():
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        root, key = Path(tmp), os.urandom(32)
        params, book, other_range = seed(root, key)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = create_pilot(root, port, file_key=key)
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
                for user, width in (("worker", 390), ("reviewer", 1280)):
                    page = browser.new_page(viewport={"width": width, "height": 820})
                    page.set_default_timeout(5000)
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    sign_in(page, user, f"http://127.0.0.1:{port}", PASSWORD)
                    check_delayed_documents(page, book)
                    check_trace(page, params, other_range)
                    check_range(page, params)
                    if user == "worker":
                        check_map(page, book)
                        check_paging(page)
                    page.close()
                browser.close()
                assert not errors, errors
        finally:
            server.should_exit = True
            worker.join(5)
    print(
        "Passed mapped returns, monthly and cross-month evidence, keyboard, layout and exports."
    )


if __name__ == "__main__":
    main()
