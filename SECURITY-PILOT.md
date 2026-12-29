# CA360 GST review desk

Use invented data on one trusted computer. This pilot supports a staff member preparing a GST exception and a different person reviewing the draft. Approval records a decision. It sends no mail and files no return.

## Start on Windows

Run from the repository root on the `codex/ca360-cross-period-review` branch with Python 3.12. Skip provisioning for accounts already created in the authenticated CSV Desk. The commands prompt for passwords. Give each person their own unique username. Firm names are case-sensitive.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe csv-desk/secure.py provision --firm "Practice A" --username prep-a --role staff
.\.venv\Scripts\python.exe csv-desk/secure.py provision --firm "Practice A" --username review-a --role reviewer
.\.venv\Scripts\python.exe csv-desk/secure.py provision --firm "Practice A" --username admin-a --role admin
# First launch only: create and separately protect the file key.
.\.venv\Scripts\python.exe -m app.security.file_vault init-key
.\.venv\Scripts\python.exe -m app.backend.tenant_pilot
```

If upgrading an existing pilot, stop both desks and follow [file encryption and migration](PILOT-FILE-VAULT.md) before launch. Skip key creation if the original key already exists.

Open http://127.0.0.1:43170 in a dedicated browser profile. Keep other local HTTP services off while testing. Loopback cookies can be sent to other ports on the same host. Stop the app with Ctrl+C. The old demo, hosted API and React app do not acquire these controls automatically.

## Assign clients before the first review

Existing and new staff and reviewer accounts start with no GST desk client access after this upgrade. Admins retain access to all clients within their firm. Sign in as admin-a, select the intended client, expand Manage client access and verify the name and ID. Grant access to prep-a and review-a for c1. Sign out. A signed-in staff member can select Refresh to load new assignments.

The assignment applies to the entire client across tax periods. Revoke access removes that client and invalidates the user's sessions on both authenticated desks. A request already running can finish. Disabling an account clears its assignments. Reactivation requires fresh grants. Changes and the administrator's identity are recorded in the firm security log. Prior exports and previously displayed data cannot be recalled.

This control is specific to the authenticated GST desk on port 43170. The [authenticated CSV Desk](csv-desk/SECURITY-SPRINT3.md) on 43169 has separate assignments. Matching client IDs on different desks do not imply shared access. No assignments are inferred from display names or task assignees. Local operators with filesystem access remain trusted. This change does not secure the legacy demo.

## Walk through a review

1. Sign in as prep-a, choose the practice client with ID c1 and expand the comparison panel. Use November 2026 and the two CSV files in sample_data named purchase_register_nov2026.csv and gstr2b_export_nov2026.csv.
2. Expect two exceptions. Inspect invoice, source row, values and run ID. Enter the proposed action and draft for one finding. Submit once. If a second tab submits the same finding, refresh to see the existing open review.
3. Sign out. As review-a, select the same client and check the evidence. Enter a note and choose a decision. A request for evidence or correction stays open. A final decision cannot be changed through the desk. The authenticated upload route requires both source files and rejects the demo flag for direct reconciliation. Use the separate demo for generated examples. The selected tax month determines the financial year for new uploads and runs. A corrected reconciliation creates a new run. Older reviews remain in history.
4. Open Final decisions and download the monthly review CSV. Check the review ID, preparer, reviewer and note. The export includes the selected client's reviews for the selected month, including any legacy entries. Only authenticated decisions have verified attribution. Protect downloaded files separately.
5. Open Source documents to download a preserved original file. Compare it with the imported source. The seeded demonstration documents have no registered original.
6. As admin-a, inspect the latest 100 security events. To test separation, provision a different firm. Both firms start with synthetic examples, so use a unique draft to check separation.

## Tally Day Book voucher review

1. Sign in to the authenticated pilot on port 43170 as assigned staff or an administrator. Select a practice client. Open **Tally Day Book · Review vouchers** and select **Try November 2026 sample**. To test file selection, choose November 2026, select [the same synthetic XML](sample_data/synthetic_daybook_nov2026.xml) and choose **Preview vouchers**.
2. Expect 14 vouchers. Eight contribute to totals, four need review and two are excluded. Search **Needs review** for `J-18` and expand the entry. The debit is ₹600.00 and the credit is ₹599.99. Both copies of payment `PV-16` and a custom purchase type also need review. Switch to **Included** and search for `Components` to inspect the three postings in purchase `P-101`.
3. Verify the client manually. The sample omits the company name. The pilot rejects a conflicting `SVCURRENTCOMPANY` in `STATICVARIABLES`, multiple named companies or dates outside the chosen month. A matching name alone cannot prove ownership. Preview creates no document or review. **Discard preview** clears the selection.
4. **Save and submit for review** records one review for the entire file, including rows hidden by the filters. A different assigned reviewer or administrator can open **Inspect Day Book**, check the original and request evidence or record a decision. Approval rechecks the stored file and records a decision only. Resolve exceptions separately. The pilot never posts to Tally, synchronizes a company, creates GST invoices or files a return.

### What the importer checks

Use only synthetic, single-month INR vouchers in well-formed XML (Data Interchange). Version 1 supports selected Tally message and collection layouts. Limits are 5 MiB, 2,000 vouchers, 500 postings per active voucher, 100,000 XML elements and depth 40. DTDs and external entities are blocked. Unsupported XML layouts may be rejected. Compatibility has been checked with synthetic fixtures only. Validate representative synthetic exports from the intended TallyPrime installation before extending the pilot.

The parser uses exact voucher types for Sales, Purchase, Receipt, Payment, Journal, Contra, Credit note and Debit note. It checks signed ledger amounts against posting direction in integer paise. It counts one side of each included balanced voucher once, including supported inventory accounting allocations. Repeated bill and batch amounts do not contribute. Class totals can include tax and cannot determine taxable turnover or ITC. Missing or conflicting data, unbalanced entries and repeated identifiers or type/number pairs within the file require review. Cancelled, optional, deleted and post-dated entries are excluded.

The preview confirmation is tied to the session, client, month, file bytes and parser version. A restart requires a fresh preview. Saving encrypts the original in the firm's file vault and stores counts, attribution and the review link in the local database. Linked originals cannot be deleted through the desk. Repeating identical bytes for the same client and month reuses the review, even after a final decision. Different files can overlap. Never add their totals together without reconciling the underlying vouchers. Saved evidence requires its original parser version.

See Tally's [export guide](https://help.tallysolutions.com/export-data-in-tally/), [sample voucher XML](https://help.tallysolutions.com/sample-xml/) and [posting direction reference](https://help.tallysolutions.com/article/DeveloperReference/faq/8855.html). Run `python -m pytest -q tests/test_tally.py tests/test_tally_pilot.py` and the pilot browser check below.

## Bank reconciliation with a saved Tally Day Book

Use synthetic records only. This compares monthly INR movements in **one named ledger**. Check the bank, account ownership, selected client, period and coverage of both exports yourself. The pilot cannot confirm that a ledger is a bank account. The optional extended template also checks supplied opening, running and closing balances. The pilot does not read live feeds, post entries or instruct payments.

1. As assigned staff or an administrator, save the November Day Book above. Open **Bank reconciliation · Compare statement with Tally** and select that saved import. Choose **Try November bank statement** or upload [the synthetic statement](sample_data/synthetic_bank_nov2026.csv) and choose **Preview bank reconciliation**. A preview creates no document or review.
2. Check seven bank rows against three vouchers in `Practice bank`. The six cases include a ₹11,800 payment and two deposits totalling ₹17,700 linked to one receipt. The four exceptions are a ₹500 shortfall on `C-01`, a ₹35.40 debit in the statement only and both copies of a ₹125 debit. The statement includes every row, so bank movement is ₹3,614.60 and book movement is ₹3,400.00. The signed difference is ₹214.60. Investigate every exception even if differences cancel out.
3. Expand a case to inspect the CSV row, date, voucher and ledger line. Search and filters only change the display. **Submit bank reconciliation** saves the entire comparison for review. The original statement is encrypted in the pilot vault. The same statement bytes and saved Day Book reuse the same review, even after a final decision. A changed file creates a separate comparison. Check for overlap before combining results.
4. A different assigned reviewer or administrator uses **Inspect reconciliation** in the review queue. The Day Book must be independently approved first. The bank approver may be the Day Book reviewer but cannot be its importer or the bank preparer. Record a note and request evidence, return for correction, reject or approve. Approval records review of the comparison. All unresolved exceptions stay visible.
5. Under **Final decisions**, choose **Download bank report** on an approved comparison. Reopening, approval and export recheck the originals, parser and matching versions and the evidence fingerprint. Protect the downloaded CSV separately. It includes one line per source record, both file hashes, the review identifiers and a signed difference once per case. The first record carries the note and control totals. Import identifiers as text to preserve their formatting. User text is prefixed with an apostrophe. Blank unavailable amounts must never be treated as zero.

### Map a statement export

Use a synthetic INR statement from a single account with one header row, one transaction per physical line and separate withdrawal and deposit columns. Keep the CSV unedited for the review. This pilot uses a generic column mapper. No specific bank or production export format has been certified.

1. Save the November 2026 practice Day Book. Choose **Download practice statement** or use [the synthetic export](sample_data/synthetic_statement_export_nov2026.csv). Select that file in the bank panel and choose **Map statement columns**.
2. Choose `Practice bank` and `DD/MM/YYYY`. Check the suggestions against the original file. Withdrawal is column 4, deposit is column 5 and running balance is column 6. Verify the client and account independently. The ledger list includes non-bank accounts.
3. Enter bank opening ₹10,000.00, bank closing ₹13,614.60, books opening ₹10,200.00 and books closing ₹13,600.00. Use digits with optional valid grouping commas and a minus sign for an overdraft. Omit the rupee symbol.
4. Confirm the mapping and select **Preview bank reconciliation**. Check the seven transactions and four exceptions. The net movement difference should be ₹214.60 and the closing difference ₹14.60. Editing a setting clears the preview and requires confirmation again.
5. Submit for independent review. Expand **Statement column mapping** to compare the selected columns and date convention with the original. Approved reports include the mapping, adapter version, ignored column count and fingerprints on the first CSV record. The original file is available under the client's original documents. Treat downloaded statements as untrusted data and import text fields as text.

#### What the importer checks

- Use a UTF-8 comma-separated file up to 2 MiB, with 4–64 unique non-empty headings and up to 10,000 transactions. The converted CSV has the same byte limit. Remove summary banners, footer totals and merged or multiline records at the export source. Excel workbooks and single signed amount columns are unsupported.
- Select one explicit date format from `DD/MM/YYYY`, `DD-MM-YYYY` or `YYYY-MM-DD`. Every date must belong to the Day Book month. The importer accepts Indian and international digit grouping in quoted amounts such as `"1,23,456.78"` and `"123,456.78"`.
- Supply a stable transaction ID. The importer never generates one from a row number. Map only explicit voucher headings such as `Voucher No` or `Voucher Refs`. Leave that field unmapped if the statement has only bank references or narration. An amount-only candidate still requires manual review.
- Recognised currency and running balance columns must be used. Every mapped currency must be INR. Recognised account number columns must be non-empty and constant, and recognised ledger columns must agree with the selected ledger. Custom headings can escape these checks. Confirm ownership, currency and completeness manually. If running balances are present, provide all four independent controls. A statement without running balances supports movement comparison only.
- The pilot encrypts the original bytes and settings separately and rechecks both on subsequent review, approval and export. Column inspection and preview create no documents. Changing the original or settings invalidates preview confirmation. A saved Day Book and statement pair has one immutable mapping. A conflicting mapping for the same pair is rejected. Check the choices before submitting.
- Test with `python -m pytest -q tests/test_statement_import.py tests/test_statement_import_pilot.py` and `python -m tests.pilot_browser`.

### Statement format and matching rules

Use **Download bank template** for the required column order. The reader accepts UTF-8 with an optional BOM, up to 2 MiB and 10,000 data rows. One invalid row rejects the statement. Use **Map statement columns** for supported exports with different headings.

| Column | Requirement |
| --- | --- |
| `transaction_id` | Use a stable ID of 1–80 characters. Start with an ASCII letter or digit. Remaining characters may also include a dot, slash, hyphen or underscore. |
| `date` | Use YYYY-MM-DD in the Day Book month. |
| `ledger` | Use the same exact Tally ledger name throughout. |
| `currency` | Use INR. |
| `debit`, `credit` | Put a positive plain amount in one column and zero or blank in the other. Use at most two decimal places and no grouping separators. |
| `voucher_refs` | Optional. Use up to eight distinct voucher numbers in the ID format above, separated by a vertical bar. Use the same voucher number on separate instalments. |

The engine compares integer paise on the named bank posting. Incoming statement credits and Day Book bank debits are positive. Outgoing statement debits and Day Book bank credits are negative. Excluded vouchers contribute nothing. A flagged voucher or multiple postings to the same ledger within one voucher can leave a value unknown. The desk then shows known book movements separately and withholds the full difference.

Matching requires explicit case-insensitive references, compatible directions and exact totals within three calendar days of each linked posting. This is a pilot tolerance within a single month. One-to-many and many-to-one groups may match for ordinary transfers. A shortfall or excess stays open. Repeated transaction IDs or identical date, signed amount and references flag potential duplicates within the statement. Overlapping many-to-many groups require manual allocation. Without a reference, a same-day amount match is only a candidate. The pilot never removes suspected duplicates or assigns an entry twice.

Statement references must use the ASCII format above before any case conversion. Leading zeroes matter. The desk preserves original Tally numbers, so a reference such as `STRASSE` cannot identify a voucher numbered `Straße`.

For an explicitly declared cheque, the pilot requires a single full debit for one voucher. Inspect the number and instrument date in the Day Book. Incomplete details, number reuse on the same ledger within the month, or an instrument date after the voucher or debit prevent a match. Split or combined cheque payments remain exceptions even at ₹0.00 difference. Check the monthly report reason against the original allocation and statement before recording a decision. These are conservative review rules for the supported XML layout.

### Check opening, running and closing balances

Select a saved November 2026 Day Book and choose **Try with balances**. Use **Download balance template** for [the extended CSV](sample_data/synthetic_bank_balances_nov2026.csv). The original seven-column format continues to compare movements only. The new format adds five columns in the following order.

| Field | What to enter |
| --- | --- |
| `running_balance` | Bank balance immediately after each transaction, on every row |
| `bank_opening`, `bank_closing` | Statement opening and closing balances for the selected month, on CSV row 2 only |
| `books_opening`, `books_closing` | Opening and closing balances from the same ledger and month, on CSV row 2 only |

Use plain INR amounts to paise precision. Enter an overdraft with a minus sign, enter a known zero explicitly and leave the last four fields empty on later rows. Use posting order or the complete reverse of posting order, including same-day entries. If all dates are identical, either direction is accepted only when the entire sequence agrees with the declared balances. The pilot never rearranges individual transactions. Row 2 always means the first physical data row. The uploaded order and original row numbers are retained for evidence.

Each running balance must equal the previous balance plus credits less debits. A broken sequence or a closing balance inconsistent with the last posting rejects the statement before saving. Open a case to see the running balance and source row. The pilot also adds the signed Day Book movement to the supplied book opening. A mismatch of even ₹0.01 with the supplied book closing, or an unvalued posting in this ledger, blocks approval and export for the extended format. A reviewer can request evidence or reject that comparison. Submit corrected sources for a new review.

| November example | Bank | Books | Bank less books |
| --- | ---: | ---: | ---: |
| Opening | ₹10,000.00 | ₹10,200.00 | −₹200.00 |
| Movement | ₹3,614.60 | ₹3,400.00 | ₹214.60 |
| Closing | ₹13,614.60 | ₹13,600.00 | ₹14.60 |

The four transaction exceptions contribute ₹500.00 in positive differences and −₹285.40 in negative differences. Adding the net movement difference to the opening gap explains the closing gap. Check the opening difference against the prior reconciliation. Transaction exception counts exclude balance gaps. Both can require attention even if the other is zero.

The submitted balances are declarations in the normalized CSV. Check them against separate records and verify account ownership and coverage. A consistent arithmetic check does not prove completeness. Independent approval records a review with any remaining bank-versus-book differences visible. The extended CSV export adds running balances to bank rows and includes the control totals once on the first output row. The original format retains its version, evidence fingerprints and export layout. Select earlier approved periods explicitly for a cross-month review.

See [NCERT Accountancy, chapter 5](https://ncert.nic.in/textbook/pdf/keac105.pdf) for the bank reconciliation method and [TallyPrime reconciliation reports](https://help.tallysolutions.com/bank-recon-reports/) for source report context. The template and approval controls are CA360 pilot choices.

Run `python -m pytest -q tests/test_bank.py tests/test_bank_balances.py tests/test_bank_pilot.py` and `python -m tests.pilot_browser` to check the matching rules, evidence controls and approval workflow.

### Outstanding cheques and cross-month payments

Use **Outstanding cheques and cross-month payments** in the authenticated pilot. Compare two to six consecutive months for a single assigned client and one exact bank ledger. Each month needs a separately approved Day Book and an approved bank comparison with balances. Select only one version of each month. Check bank and account ownership against the originals, especially if a ledger name is reused. Each comparison supports up to 24,000 source records across both sides and 24,000 voucher references.

#### Try the year-end example

1. Open **Practice with two months** and download the XML and CSV for each practice month. The same synthetic files are available here for [December vouchers](sample_data/synthetic_daybook_dec2026.xml), [December bank statement](sample_data/synthetic_bank_balances_dec2026.csv), [January vouchers](sample_data/synthetic_daybook_jan2027.xml) and [January bank statement](sample_data/synthetic_bank_balances_jan2027.csv).
2. Choose December 2026 in the Day Book panel. Import its XML and submit its CSV against that saved import. Repeat for January 2027. An independent reviewer must inspect and approve each Day Book before approving its monthly comparison.
3. Refresh the desk, select the two reports and choose **Compare selected months**. The preview rechecks the originals and leaves all items unchanged. Add the November 2026 balance example above to see another payment of ₹500 against voucher `C-01`.
4. Open **Closing difference** and choose **Explain 2026-12**. The desk retrieves the selected monthly review again and checks its evidence fingerprint. It recomputes bank and book movements separately in paise, checks every case difference and shows exceptions in descending order of absolute difference. Expand a case to find its original CSV rows and voucher lines. Choose another month to replace the explanation.
5. Inspect each item. **Cheques only** filters by explicit instrument information. Search for `000321` and expand it to compare the voucher number, ledger line and statement row. Filter by age to check older vouchers. The full review includes items hidden by these filters.

| December item | Original signed outstanding | January evidence | Interpretation at 31 January 2027 |
| --- | ---: | --- | --- |
| Payment CH-101, cheque 000321 | −₹6,200 | JAN-01, CSV row 2 | One possible settlement. Confirm the actual instrument with the bank. |
| Payment CH-102, cheque 000322 | −₹1,200 | No later voucher reference | Open, 31 days since posting |
| Receipt R-221 | ₹2,000 | JAN-02, CSV row 3 | ₹700 remains if the proposed ₹1,300 allocation is confirmed. |

The opening difference was ₹14.60. In December the two book-only payments increased it by ₹7,400. The unmatched bank payment and part-received voucher reduced it by ₹2,500. December closed at ₹4,914.60. In January, a ₹6,200 debit and ₹1,300 credit reduced the difference by ₹4,900, bringing it back to ₹14.60. The arithmetic explains the movement while the individual allocations still need review. The December payment against the earlier `C-01` remains in that month's statement even if November is outside the selected range.

#### What the review establishes

- The desk checks bank and book continuity separately. Even equal breaks on both sides block approval. Opening bank less books, plus the signed monthly movement differences and net breaks, must reproduce the final closing difference.
- The worklist includes book-only items and partial cases with one identifiable voucher. Other cases remain in the monthly reviews. A later entry needs an explicit voucher reference, a compatible direction and an available bank-only row. Reused IDs, duplicate voucher or instrument numbers, multiple references and conflicting amounts require inspection. No amount-only inference, posting or automatic clearance occurs.
- **Earlier statement evidence** shows rows that reference a unique outstanding voucher before its posting month. The pilot withholds a possible balance even if a later payment agrees. Check for an advance, a reversal or a reused reference.
- **References outside matched months** compares a uniquely numbered matched or split voucher with explicit references in other selected months. Inspect both sets of bank rows. A second reference alone cannot prove duplicate payment. These warnings do not add to outstanding amounts or change monthly decisions. The CSV links `matched_voucher`, `matched_bank` and `outside_reference` rows by item. The `earlier` rows belong to outstanding items. A shared statement row may appear in multiple warnings.
- The pilot recognises a narrow synthetic XML layout. One direct ledger entry must carry a single `BANKALLOCATIONS.LIST` with `TRANSACTIONTYPE` equal to Cheque, an instrument number, a valid instrument date and an amount agreeing with the full credit to the named bank ledger. A cheque requires one later debit for the full amount. Validate the mapping against synthetic exports from the intended Tally installation. Other layouts or missing transaction types may appear as ordinary postings.
- When an allocation declares a cheque but its fields are incomplete, conflicting or unsupported, select **Incomplete cheque details**. This filter appears only for affected outstanding items. The review keeps later evidence visible, leaves the possible balance blank and explains the problem in the CSV. A readable number on a malformed allocation can also flag a duplicate. **Cheques only** lists instruments with complete details. Approval documents the findings and never clears a payment.
- The pilot rechecks saved evidence on read, approval and export. If these checks change a saved result, the pilot blocks use of the outdated result, including export. Retain the originals and start a fresh review with corrected source documents.
- Age is elapsed calendar days from the voucher date to the selected month-end. The bands are internal workload categories. They do not determine cheque validity. The table keeps gross payment and receipt amounts separate and never deducts suggested clearances.
- **Submit cross-month review** saves the ordered source references, version and evidence fingerprint. Submitting the same selection again reopens its review. An independent reviewer who prepared none of the sources can inspect the worklist and record a decision with a note. If the period breaks, request evidence or reject the review and submit corrected monthly sources.
- Under **Final decisions**, choose **Download outstanding items CSV**. Each inspection, approval and export rechecks the linked originals and fingerprints. Report rows distinguish monthly controls, book items, original and later statement evidence, and repeated ID warnings. Evidence can appear again under a warning. Use the book rows for original outstanding amounts and the first month row for overall differences. Never sum different record types. Approval records inspection only. Other reviews and the accounting records remain unchanged.

See TallyHelp on [opening BRS](https://help.tallysolutions.com/bank-recon/bank-recon-setup/) and [bank allocation fields](https://help.tallysolutions.com/tally-prime/import-data/download-sample-excel-files-with-data-for-import/). The matching rules and input limits are CA360 pilot choices.

The automated evaluation mixes 1,000 synthetic vouchers across 20 labelled scenarios. It runs the same set in both statement directions, including reversals, partial payments, one-paise differences, absent references and duplicate numbers. It checks classifications, possible balances and exact source rows against separately constructed expectations. This measures behaviour on the fixtures only. Real bank formats require separate validation.

A separate monthly evaluation shuffles 1,000 synthetic vouchers and 1,200 statement rows, then repeats the exercise in reverse order. The net difference is ₹0.00 in both runs. The test requires all 700 individual exceptions to remain visible and every source row to appear exactly once. Run `python -m pytest -q tests/test_settlement_integrity.py tests/test_settlement_integrity_pilot.py` for the monthly exercise, cross-month warnings and API access checks.

Run `python -m pytest -q tests/test_bank_periods.py tests/test_bank_periods_pilot.py tests/test_bank_periods_evaluation.py`, `python -m tests.pilot_browser` and `python -m tests.dual_desk_access` in an isolated checkout.

## Trace invoices to bank debits

Use the authenticated desk to inspect four sources for one assigned client and month. The trace gives a reviewer the register and GSTR-2B differences, the supplier credit in Tally and the bank rows linked to payment vouchers. It cannot establish payment clearance, tax credit entitlement or a balance due. Check advances, deductions, credit notes, other accounts and later periods separately. The trace writes an inspection audit entry and leaves accounting records and review decisions unchanged.

### Try November 2026 with synthetic records

1. Use **Compare purchase register with GSTR-2B** with [the register](sample_data/purchase_register_nov2026.csv) and [the GSTR-2B sample](sample_data/gstr2b_export_nov2026.csv). Use CSV for both files and select November 2026.
2. Import [the bill allocation Day Book](sample_data/synthetic_bill_trace_nov2026.xml). Against that saved Day Book, submit [the matching bank statement](sample_data/synthetic_bill_trace_nov2026.csv). Ask an independent reviewer to inspect and approve the Day Book and then the bank review.
3. Open **Trace invoices to bank debits** and choose **Find saved comparisons**. Select the approved bank review and the GST source pair by their IDs. If prompted, choose the evidence period. Choose **Trace selected invoices**. The selector lists the latest 100 compatible CSV pairs by client, then filters by the bank month.
4. Expand each invoice to see the original CSV row numbers, Day Book positions, payment vouchers and statement rows. Check the source IDs and fingerprints before using the evidence. Change any source or the evidence period to clear the results.

| Invoice | Register less GSTR-2B | Payment evidence |
| --- | --- | --- |
| INV-001 | Taxable ₹0 and tax ₹0 | Statement rows 2 and 3 support P-01. ₹5,000 plus ₹6,800 equals the ₹11,800 register gross. |
| INV-002 | Taxable ₹500 and tax ₹90 | Statement row 4 supports P-02. ₹9,440 gross less ₹9,000 linked debits leaves a ₹440 difference to investigate. |
| INV-003 | No GSTR-2B row | No linked payment. Both comparisons remain unavailable. |

### Evidence boundaries

- Use one invoice per line in UTF-8 CSV, up to 2 MiB and 10,000 rows per file. Required columns are `supplier_gstin`, `invoice_no`, `invoice_date`, `taxable_value` and `tax_amount`. Optional columns are `supplier_name`, `gst_rate`, `ims_status`, `period`, `currency` and `total_value`. Use ISO dates in the selected month, plain nonnegative INR values with at most two decimal places, and a period such as `2026-11` or `Nov 2026`. Gross equals taxable value plus recorded tax. A supplied total must agree. Rates and IMS status do not determine findings.
- The key is a 15-character alphanumeric supplier GSTIN and an invoice number in the bank reference format. Both use ASCII case-insensitive comparison. This is a format check only. The trace retains duplicate rows and withholds comparisons that require a unique row. It reads the original files independently of saved GST totals.
- The pilot accepts a narrow synthetic Tally layout. Purchase and Payment vouchers must specify `PARTYGSTIN`, `PARTYLEDGERNAME` and one direct party ledger entry. Each purchase needs one `BILLALLOCATIONS.LIST`. Payments may carry several on that same line. Each `NAME` must identify a bill and the signed amounts together must cover the party line and agree in magnitude with the voucher total. Use `New Ref` for purchases and `Agst Ref` for payments. A purchase `REFERENCE`, if present, must agree. See the [TallyHelp XML field reference](https://help.tallysolutions.com/sample-xml/). Confirm the layout and conventions on representative exports before expanding this pilot.
- A purchase needs a unique supplier credit matching register gross and date. Each payment needs the same party ledger, one bank credit and a resolved monthly bank case for that voucher alone. Several debits may support one ordinary payment. Shared bank rows are never divided by guesswork. Conflicting allocations with identifiable references flag the affected invoices. Inspect unlinked vouchers and bank exceptions even when an individual invoice agrees. Unavailable amounts remain distinct from zero.
- The authenticated API rechecks client assignment, source categories, periods, independent approvals, stored originals and bank evidence on every comparison. The GST run identifies the two source documents. The trace has no approval or posting action of its own.

Run `python -m pytest -q tests/test_invoice_trace.py tests/test_invoice_trace_pilot.py` and `python -m tests.pilot_browser`. The synthetic evaluation repeats the same five invoice numbers and identical gross amounts across 100 suppliers. Two deterministic shuffles separately check all 500 classifications and the associated source rows. These are fixture expectations, not estimates of real-world accuracy.

### One payment covering several invoices

**Trace invoices to bank debits** now checks payments with 2–500 bill allocations on a single supplier line. A linked amount describes evidence in the selected files. Check other accounts, advances, deductions and later months before deciding whether a balance is due.

To try it, repeat the November 2026 walkthrough with [the grouped payment register](sample_data/synthetic_group_register.csv), [GSTR-2B](sample_data/synthetic_group_2b.csv), [Day Book](sample_data/synthetic_group_payment.xml) and [bank statement](sample_data/synthetic_group_statement.csv). Choose the GST run and independently approved bank comparison created from those files. Open INV-002, choose **Inspect payment PAY-77**, then **Return to invoice**.

| Bill | Register gross | Explicit share of PAY-77 | Gross less share | Register less GSTR-2B |
| --- | ---: | ---: | ---: | --- |
| INV-001 | ₹11,800 | ₹11,800 | ₹0 | No difference |
| INV-002 | ₹9,440 | ₹9,000 | ₹440 | ₹500 taxable and ₹90 tax |

The statement shows a single ₹20,800 debit. Both shares add to ₹20,800. The remaining ₹440 and the GST differences describe different comparisons. Do not add them together.

- Each bill requires a distinct reference, a negative INR `Agst Ref` amount and the same supplier GSTIN and party ledger as its purchase. The amounts must reproduce the supplier debit, voucher total and bank movement to the paise. Each bill needs one register entry and one supported purchase. The voucher and bank movements must be on or after all the purchase dates.
- Several resolved bank debits may support one payment. A statement row shared by multiple payment vouchers remains for manual review. A missing or mismatched GSTR-2B row stays visible separately from the payment calculation.
- If one bill cannot be verified, the entire payment is withheld. Other payments sharing an unresolved bill also require review. This check follows connected references regardless of row order. It never distributes an amount in proportion to outstanding values.
- **Download allocation worksheet** rechecks access, approvals, original files and the displayed trace fingerprint. The review-only CSV covers multi-bill payments, including withheld cases. It has no posting or approval action. Keep downloaded copies protected. Import identifiers and large money fields as text to preserve exact digits in spreadsheets.
- Use `daybook_row` to connect the payment, bank and allocation records. Each column has a separate purpose. Sum only `linked_inr` for the accepted shares. `declared_inr` records readable allocations, including those withheld for incomplete evidence. `payment_inr` and `bank_signed_inr` record the separate voucher and statement amounts. Missing allocation rows indicate unusable declarations. Inspect the original XML and the numbered bank case in that situation.
- The trace keeps bank rows once per shared voucher. Invoice links point to the Day Book row and bill position. Existing layouts remain available. See the return workflow below for conditional fields.

Run `python -m pytest -q tests/test_bill_allocations.py tests/test_bill_allocations_pilot.py` for payment allocation, export, access and tampering checks. The shuffled evaluation uses 250 suppliers, 500 invoices, 250 payment vouchers and 250 bank debits. Fifty debits are one paise short. In each ordering the expected outcome is 200 linked payments totalling ₹41,60,000 and 50 withheld payments. This tests the documented synthetic layout only.

### Payments with a TDS Payable credit

Trace version 3 adds a synthetic, read-only example for November 2026. Use the [grouped register](sample_data/synthetic_group_register.csv) and [GSTR-2B](sample_data/synthetic_group_2b.csv) with the [TDS Day Book](sample_data/synthetic_tds_payment.xml) and [net bank statement](sample_data/synthetic_tds_statement.csv). Have a second user approve the Day Book and bank comparison. Under **Trace invoices to bank debits**, select that bank review, the matching GST run and the evidence period. Open INV-002 and choose **Inspect payment PAY-77**.

| Evidence | Amount | Interpretation |
| --- | ---: | --- |
| Day Book row 3, line 1 | ₹20,800 | Supplier debit allocated as ₹11,800 and ₹9,000 |
| Day Book row 3, line 2 | ₹20,600 | Bank ledger credit matched to statement debit BANK-77 |
| Day Book row 3, line 3 | ₹200 | Credit labelled TDS Payable, requiring independent verification |
| INV-002 | ₹440 | ₹9,440 register gross less ₹9,000 allocated to the bill |
| INV-002 | ₹90 | ₹1,440 register tax less ₹1,350 in GSTR-2B |

The voucher supplies one withholding credit for both bills. Both invoices stay in review, including INV-001 with a zero allocation gap. The trace leaves per-bill cash amounts blank. It cannot establish the applicable tax rate, deposit, compliance, credit eligibility or outstanding debt. Check supporting records separately.

The accepted layout has one supplier debit, one bank credit and one separate positive credit named exactly `TDS Payable`. Each account must be distinct. The supplier bill references must cover the full debit. The statement debits must reproduce the bank credit exactly. Other names, additional postings and ambiguous references require manual review. The same rejection rules apply to unresolved payments, repeated references and declared reversals in the selected evidence period.

The API keeps these vouchers in `withholding_payments` separately from the ordinary multi-bill payments. The worksheet reports `supplier_debit_inr`, `bank_credit_inr` and `tds_credit_inr` once per supported voucher. Use `supplier_allocation_inr` for its bill shares. Read `invoice_review` once per bill for differences across all accepted allocations. Never sum statement rows, credits and bill shares together. Reopen the trace before exporting an older preview.

Run `python -m pytest -q tests/test_withholding.py tests/test_withholding_pilot.py`, `python -m tests.pilot_browser` and `python -m tests.returns_browser`. The last check holds the document response open during refresh and verifies that new Day Book controls become usable after loading.

### Supplier allocations across approved months

Open **Trace invoices to bank debits → Find saved comparisons → Supplier allocations across approved months**. Select an independently approved range of two to six consecutive months and one GST comparison for every month. Each monthly comparison needs distinct register and GSTR-2B CSV originals. Months without invoice rows and opening balances are outside this initial layout.

Use the eight `sample_data/synthetic_rollforward_*` files for a synthetic November–December 2026 exercise. Run GST for each month, save the corresponding Day Book and bank statement, obtain independent approvals, and submit and approve the bank range. Then compare selected supplier allocations.

| Evidence | Selected amount |
| --- | ---: |
| November payment PART-01 | ₹1,000 |
| December supplier debit PAY-77 | ₹19,800 |
| December bank debit | ₹19,600 |
| December TDS Payable credit | ₹200 |
| Total corroborated supplier debits | ₹20,800 |
| INV-001 allocated across both months | ₹11,800 |
| INV-002 allocation gap | ₹440 |
| INV-002 recorded GST difference | ₹90 |

INV-003 has no declared payment. Its allocation remains unavailable. Both paid bills require review for TDS evidence. The review is based only on the selected period and explicit references, including across financial-year boundaries. It cannot establish the total payable balance, opening liabilities, actual withholding deposit or ITC eligibility.

Each range reopens all encrypted originals, rechecks prior approvals and bank/book balance continuity, uses physical row positions qualified by month, and hashes the calculated evidence. Repeated voucher identifiers, returned payments, ambiguous allocations and unverifiable purchases block connected bills. Credit/debit notes and referenced journals are surfaced as adjustments for manual review. They do not reduce invoice balances without independently verified adjustment evidence. Unknown supplier or reference information is exposed for review. Unsupported cases, advances, multi-account transfers and arbitrary many-to-many bank allocations remain outside automatic attribution.

The exported CSV requires the displayed fingerprint, and separates source records, invoice evidence, physical purchase rows, vouchers, statement movements, declarations and conflicts. The invoice allocation column is a per-bill aggregate. Voucher totals and bank debits must be summed independently. No voucher or payment is posted, and there is no approval action on the trace.

Verification: `python -m pytest -q tests/test_supplier_rollforward.py tests/test_supplier_rollforward_pilot.py` and `python -m tests.supplier_rollforward_browser`. Two seeded runs test 80 suppliers each with 20 deliberately short December debits. Both connected payments are withheld for each affected supplier. Tests use synthetic inputs only.

### Returned payments and repeated references

Open **Bank reconciliation → Practice a returned payment → Download return exercise ZIP** as staff or an administrator. Extract the seven synthetic inputs and [walkthrough](sample_data/RETURN-EXERCISE.md). This is a review exercise. It cannot post an entry, establish that an invoice is unpaid or decide a tax claim.

- The standard and balance templates accept a final optional `reversal_of` column. Put the original bank transaction ID on each return row. Retain the return's own unique ID. Use the same ASCII format as `transaction_id`. Case is ignored and leading zeros matter. Keep debit and credit as positive magnitudes in their respective columns.
- For a custom statement, the mapper recognises **Reversal Of**, **Reversal Of Transaction ID**, **Reversal Of Txn ID** and **Reversed Transaction ID**. Confirm the original reference column. A populated recognised field cannot be omitted. A bank reference, generic original ID, narration or an equal opposite movement is insufficient. If the export uses another convention, check its meaning against the bank file before preparing a supported template. The pilot cannot detect an undeclared return from free text.
- A group comprises rows connected by original transaction IDs. The desk distinguishes exact, partial and excess offsets, conflicts in direction or date, missing originals and ambiguous IDs or chains. A missing original can be in a different month. A zero net amount still needs review. Search by transaction ID, original ID or voucher. For large result sets, each page holds up to 20 groups.
- Statement totals include each original and return once. A return affecting one leg of a split or one share of a payment blocks allocation of the whole payment. Connected payments with an unresolved bill also require inspection. The original gap on a partial payment remains in the ageing workload. The desk does not infer a replacement payment or deduct an unconfirmed settlement.
- Previously saved imports keep their original files and settings. Legacy mappings with an ignored blank return field remain readable. A legacy mapping that omitted a populated recognised return column cannot be replayed for inspection, approval, trace or export. Retain the original, reconcile the original ID into a corrected CA360 template, submit it as a separate source and obtain fresh independent approval. A new mapping cannot overwrite an existing Day Book and statement pair.

#### Choose the evidence period

**Selected month only** reproduces the monthly position. In the practice example it links ₹20,800 across two November invoices. The trace does not search other periods automatically. When a compatible approved range is available, the user must choose a scope. A November–December check finds the December return, withholds both shares and leaves the ₹90 tax difference visible. The linked multi-bill total becomes ₹0. The individual invoice fields remain unavailable. The November approval is unchanged.

The selector considers the latest 100 approved ranges for the client with the current comparison version. The range must include the exact selected monthly review. Each range uses two to six consecutive months of approved balance comparisons on the same ledger. The trace checks the other months for declared returns, repeated transaction IDs and other references to uniquely matched vouchers. Reference warnings are separate from declared returns. Verify them against the original documents. A repeated reference alone cannot establish a duplicate. Other months do not contribute purchase or payment amounts to the selected month.

- In **Trace invoices to bank debits**, expand a flagged invoice and choose **Inspect withheld payment**. Check all its declared allocations, linked statement rows and any cross-month warnings. **Return to invoice** restores keyboard focus. Changing sources clears the trace.
- The compare and allocation endpoints accept an optional `range_id`. Supply the same selection and trace `fingerprint` for download. The server verifies the original files, independent approvals and range fingerprint again. A fingerprint from another scope cannot be reused, even when dates and linked totals agree.
- The monthly CSV includes reversal links on relevant statement rows. The range CSV adds `reversal_evidence` records. `reversal_net_inr_once` is a signed group amount for investigation. Range evidence rows can appear in other warnings. Never add them to statement totals, ageing or outstanding balances.
- The allocation worksheet identifies the selected range in `return_window`. A bank row involved in several warnings appears once, keyed by month and statement row. Extra evidence uses `return_evidence_inr` or `reference_evidence_inr`. Only `linked_inr` contributes to accepted shares. Empty linked fields indicate withheld evidence.

#### Verify the return workflow

Run `python -m pytest -q tests/test_payment_returns.py tests/test_payment_returns_pilot.py tests/test_return_evaluation.py` and `python -m tests.returns_browser`. For repeated application reinitialisation over a disposable root, run `python -m tests.returns_endurance --minutes 6`. This checks independent sessions, access removal, cross-firm denial, evidence selection and identical CSV bytes after restart. It does not simulate a machine crash.

Each of three shuffles uses the same 240 synthetic suppliers and 480 invoices. The labelled expectations are 180 groups, 90 accepted payments totalling ₹18,72,000 and 150 withheld payments. These checks cover the supplied examples and generated variations only. They do not measure accuracy on a firm's live data.

## Access and offboarding

Staff can compare and submit. Reviewers can decide. Administrators can do both, manage clients through the API and read security events. Staff and reviewers can read and export only assigned clients. Their collection requests require a client ID, except for the filtered client list. The shared dashboard and shared client selection API are administrator-only. Even an administrator cannot decide their own review. Legacy approvals are read-only in the pilot. Reviews without a verified author require a new submission.

The trusted machine operator can run any of the following commands separately. Reset is for active users. Reactivation requires a new password. Each command invalidates every session for the named account across the two authenticated services. A running request can finish. The browser checks active sessions every 30 seconds when visible and idle, and on focus. It also listens for account changes across tabs. A background tab or suspended browser can still retain displayed content. Sign out before leaving the computer.

```powershell
.\.venv\Scripts\python.exe csv-desk/secure.py disable --firm "Practice A" --username prep-a
.\.venv\Scripts\python.exe csv-desk/secure.py reactivate --firm "Practice A" --username prep-a
.\.venv\Scripts\python.exe csv-desk/secure.py reset-password --firm "Practice A" --username prep-a
```

## Data and recovery

The default root is ~/.ca360-secure-pilot. For a separate test root supply --data-dir PATH before the operator subcommand and after the tenant_pilot module name. The identity database and security events are shared. The GST pilot now requires its original file key. Uploaded originals and stored CSV/PDF report files are encrypted with separate derived keys for each firm. See [key management and offline migration](PILOT-FILE-VAULT.md) and [backup recovery](PILOT-RECOVERY.md). The two workspaces keep separate business records. Each firm's backend database, uploads and generated reports are under firms/&lt;internal-id&gt;/backend. Use a new test root for a clean trial. No old demo data is imported.

A failed audit attempt prevents the business operation. A failed outcome write can follow a successful business commit. Refresh before retrying. Uploads and reconciliation are separate requests. An earlier upload can persist if the next step fails. Do not infer that an exported file reached a recipient from an HTTP success event.

## Verification

Use an isolated checkout because legacy tests can write local sample databases and uploads. Install pytest and Playwright as test dependencies. Install Chromium through Playwright or set CA360_CHROMIUM to a local browser executable.

```sh
python -m pytest -q tests
python -m unittest discover -s csv-desk/tests
python -m tests.pilot_browser
python -m tests.pilot_endurance --minutes 14
```

The endurance test re-creates the application over the same temporary databases. It does not simulate OS crashes. Browser coverage includes two independent firms and an authenticated CSV download.

## Before accepting private records

Keep the service on loopback. The pilot seeds sample data. SQLite contents, extracted invoice data, identity records, JSON report payloads, upload temporary files, and the CSV Desk working data remain unencrypted by this module. The local operator can edit the audit database. File encryption does not make the pilot suitable for confidential records. A firm still needs secure hosting, TLS, identity management with MFA, independent verification of access policies, protected backups and restore testing, independent audit retention, privacy review and validation against representative accounting exports. The application does not certify GST treatment or prove that a reviewer is a licensed CA.

## Ask CA360 · Indian accounting and tax reference

Sign in on port 43170 and expand the Indian accounting and tax reference panel. Ask a short English question about a single topic. Examples include “Can I revise a filed GSTR-3B?” and “When do I recompute GSTR-2B after IMS changes?”

The pilot trains a small multinomial Naive Bayes topic classifier in memory on 248 original example questions covering 43 topics across GST, income tax, company law, accounting and auditing. The versioned knowledge pack is app/ai/official_topics.json, alongside the original topics in app/ai/gst_reference.py. Equal topic priors and Laplace smoothing are used. The classifier scores matching forms; exactly one matching topic cue must agree with the winner. Answers are fixed original paraphrases, with 36 distinct official source URLs across the GST Portal, Income Tax Department, MCA and ICAI. This is not a general-purpose LLM or personalized professional advice. No client records or user questions enter the training set. The security log stores the actor and match outcome. Opening a citation leaves the offline application.

Coverage is limited to the 43 listed reference topics. The sources include older advisories. The checked date records retrieval, not legal validity for any tax period. The classifier can misroute questions. Never rely on it for entitlement, filing, deadlines or rates. No general language model weights changed. The legacy assistant is separate.

For updates, check the linked official publication and later amendments, revise the answer and source date, add examples and independent questions, then run tests/test_gst_reference.py, tests/test_official_knowledge.py and the pilot browser check. The small regression set is not a field accuracy estimate.

## Income Tax Department notices

Open the CBDT notices panel and use Refresh from portal to check https://www.incometax.gov.in/iec/foportal/latest-news. Opening the panel alone reads a saved list. Only the server contacts the fixed public URL, with no client records, queries or credentials. The application limits refresh attempts to one per five minutes per process. Results are held in memory. Restarting restores the bundled 27 December 2026 snapshot. Network or parsing failures retain the last usable list.

This is a partial index of numbered notifications on the first news page. When a description contains multiple notification numbers, the parser requires a unique matching departmental PDF filename or skips that row. An older listing or one with less than half the previous row count keeps the saved list. Smaller omissions remain possible. Check the original publication before using any date, label or reference. The displayed posting date is separate from the check timestamp and legal effective date. The feed does not automatically change the assistant's answers or train it on unreviewed text.


## Cross-desk checks

Run `python -m tests.dual_desk_access` with the test dependencies above. Add `--minutes 27` for a longer check. It starts temporary synthetic workspaces, grants the same person different clients on each desk, checks allowed and denied requests concurrently, then tests session revocation from each desk. No existing pilot data is used.

## PIB regulatory announcements

Open the Press Information Bureau panel to see a curated selection of four press releases checked 27 December 2026. Refresh requests the fixed official RSS endpoint from the server, without user queries, client files or credentials. Only bounded XML, recognized official release links, publication dates and broad topic labels are accepted. The app retains previously saved entries, caps the list at 100, and distinguishes an unavailable feed from a successfully parsed feed with no relevant items. Refresh is limited to once per five minutes per process; results are in memory, and restart restores the bundled seed. The parser and refresh behavior are tested with fixtures; current live RSS retrieval depends on the server's network and has not been verified end to end in the restricted development environment. Press releases are discovery pointers, not legal authority. They do not alter training examples or issue automatic compliance actions.

## Knowledge verification requirements

- Source-check date records when a reference was researched, not the date its legal provisions apply. The new Act and Rules entries explicitly identify their 1 April 2026 transition and require subsequent amendments and applicable periods to be checked.
- The user chooses a topic or enters one short question; questions requiring rates, dates, amounts, thresholds, eligibility or other individualized conclusions are outside coverage. The guards are intentionally conservative and do not guarantee every possible ambiguous wording will be detected.
- Review sources and subsequent amendments with a qualified CA before use in a real engagement. For every new topic, write original examples and a short source-grounded answer. Keep an independent test set and add negative tests. Do not copy long official publications into the model or train on private client data.
- This release adds 25 independently worded held-out question checks, plus regression checks for conflicting topics, identifiers, year-specific requests, feed parsing, stale-cache behavior and example counts. The constructed evaluation fixtures measure coverage of those cases only; they are not an estimate of real-world accuracy.

## Offline regulatory evidence retrieval and practice cases

Open **Regulatory research** in the authenticated desk. The local BM25 index ranks 43 versioned official-source answer passages using titles, passage terms and original examples. It retrieves at most three passages. A single-topic answer is returned only through the existing conservative intent gate; unresolved questions yield clearly labelled research leads or no result. A selected consecutive financial year (YYYY-YY) forces research-only output: the local corpus has no comprehensive amendment/effective-date table. The category filter actually limits retrieval. This is an extractive retrieval-assisted system, not LLM-generated RAG or fine-tuning; there is no vector service, model API, external search call or autonomous legal decision.

Six new source-checked workflow topics cover GSTR-2B export (GST Portal FAQ Q2–4), GSTR-1 e-invoice Excel export, Know TAN Details, income-tax challan payment history, CSI file (Income Tax Department General Questions FAQ Q18–22) and e-Proceedings. Source-check date: 27 December 2026. Stored text is an original paraphrase; open the citation to inspect the full original. The separate public regulatory announcement feeds do not modify this corpus.

The local `POST /api/reference/research` requires an authenticated session context and same-origin JSON; accepts only question and optional period/category. Input size and length are bounded. Common identifiers and credential/contact indicators are rejected before retrieval; these pattern checks cannot detect all personal information. Questions, financial years and query terms are not retained in the security log, which records only actor and outcome. `GET /api/reference/scenarios` serves six fixed synthetic cases, with exact decimal differences and explicit missing/duplicate values. No client records are used. Cases are not uploads, diagnoses of tax compliance, or accounting entries.

Regression checks: six held-out questions for the new topics, five non-template retrieval checks, unsupported conclusions, period/category validation, private input handling, authenticated API/audit isolation, and synthetic arithmetic. Browser coverage checks the research panel, source link, period-specific refusal, six cases and session cleanup. The test set is deliberately constructed, not a measured real-world accuracy benchmark.

## Financial intelligence · normalized invoice register

Open **Financial intelligence · Analyse register** in the authenticated pilot and select an assigned client. Use **Try April 2026 register**, or download the CSV template and analyse a single-month synthetic register. This is a read-only calculation and evidence preview. It does not register a document, save a report, post a voucher, change a review or transmit the data to an external model. The existing security log records route attempts and outcomes. The response is local and has no-store caching. Refresh, input changes, client changes and sign-out clear the display. As elsewhere, an in-flight request may finish after access is revoked.

The template has 11 columns in fixed order. All dates use YYYY-MM-DD, monetary fields are nonnegative plain decimals with at most two fraction digits, currency is explicitly INR and each row is one unique transaction. Supported kinds are sale, sales_return, purchase, purchase_return and expense. Returns use positive input magnitudes and negative contributions. TDS is a supplied withholding amount for purchases/expenses. Enter the earlier of credit/payment for tds_event_date only when known. No tax is inferred from document dates, labels or business categories. Unknown event dates and references require review. Formula values, alternate currencies, invalid dates and unsupported directions cannot contribute. All repeated IDs within the file are excluded, including repeated IDs with an invalid peer. Accepted rows with warnings are distinct from invalid rows. Warned rows contribute to arithmetic, but require review; excluded rows do not contribute. Missing money is invalid and never silently zero. The template requires explicit zeroes for known-zero tax fields.

Each result supplies its SHA-256 source fingerprint, parser version, physical row numbers, row status, and the signed contributions for 11 totals. The example has 10 rows, with six accepted without warnings, two accepted with warnings and two excluded as duplicate IDs. Expected net sales base is ₹22,000, net purchase base ₹5,500, expenses ₹3,500, difference of supplied bases ₹13,000 and recorded TDS ₹270. This difference is not profit. Recorded inward tax is not eligible ITC. An incomplete register cannot establish statutory liability, cash flow or profitability. Source notes refer to the official CBIC section 16 compilation (historical), utilization circular and Income Tax Department transition FAQs. Verify current legislation, amendments, event dates and classification before forming a professional conclusion.

The CSV reader accepts UTF-8 including BOM, up to 2 MiB and 10,000 physical data rows. It rejects malformed/multiline records, incorrect headers, oversized fields and excessive rows rather than truncating. Source ownership and register completeness are not independently verified. Verify the selected client before uploading. Use synthetic records only.

Run locally without a server:
```sh
python -m app.accounting.financial_intelligence sample_data/synthetic_financial_register_apr2026.csv --month 2026-04
python -m pytest -q tests/test_financial_intelligence.py tests/test_financial_pilot.py
```

The tests include exact integer-paise arithmetic, distinct zero/missing/invalid handling, signed returns, source identity and read-only operation, TDS event transition cases, cross-firm/client boundaries, session revocation, bounded inputs, a 10,000-row check and a seeded independent Decimal oracle. They do not measure language model accuracy or verify tax compliance. Generic bank statement, mixed currency, raw Excel and Tally journal mappings are separate future integration work.

## Supplier coverage and regulatory transition checks

On the authenticated pilot, open the invoice trace and compare supplier allocations for an approved continuous range. Version 2 recomputes the evidence fingerprint including the new controls. Refresh any earlier comparison before exporting it.

- Purchase coverage considers only unique register bills with a supported purchase voucher of matching date and gross, without conflicting links. GSTR-2B discrepancies remain separate review findings. Unallocated transactions and adjustments require review. Missing payment evidence leaves the selected gross uncovered. This does not establish actual unpaid balances.
- Each payment must reconcile independently. The supplier debit equals statement debits plus recorded withholding, and equals its declared bill shares. Each statement row and each share can be used once in its month. The control applies a share only up to the remaining gross on that bill and records the excess separately. It never allocates the cash or TDS portion of a batch to individual bills.
- Monthly opening uncovered starts at zero for the chosen purchase cohort. Closing uncovered equals prior uncovered plus included purchases less applied shares. Month-end age bands use calendar days since invoice date through the last day of the final month. They do not measure delinquency. All calculations use integer paise.
- In the synthetic November and December example, closing uncovered moves from ₹20,240 to ₹12,240. The latter includes ₹11,800 without payment evidence and ₹440 with partial evidence. CSV coverage, monthly, supplier and bill rows summarize the same evidence at different levels. Keep them separate when aggregating exports.

In Regulatory research, use **Check a regulatory transition** with synthetic inputs. Free text produces leads for these topics. Only exact structured dates select a historical reference. The endpoint accepts one transition per request, rejects duplicate keys, checks the optional expected financial year and logs only the outcome with an opaque request ID. No live legal update service runs here.

- Contractor TDS requires both credit and payment dates and assumes a transaction subject to the earlier-event rule. Coverage for that event runs from 1 April 2025 to 29 December 2026. See [Income Tax Department TDS compliance FAQs 1–5](https://www.incometax.gov.in/iec/foportal/help/all-topics/e-filing-services/tds-compliance).
- Original IMS credit notes for monthly recipients require the applicable GSTR-2B month. Coverage runs from November 2024 to November 2026. Compare [October 2024 FAQ 10](https://tutorial.gst.gov.in/downloads/news/additional_faqs_ims_17_10_2024.pdf#page=2) with [October 2025 FAQs 1–4](https://tutorial.gst.gov.in/downloads/news/creative_faq_on_gstr9_for_24_25_dt_15_oct_25_v6_final.pdf#page=2). Check current status, amendments, deadlines and eligibility independently.

Coverage limits define the curated examples only. Refresh source checks, date intervals and boundary fixtures together. Run the focused tests with `python -m pytest -q tests/test_supplier_controls.py tests/test_supplier_rollforward*.py tests/test_regulatory_transitions.py tests/test_tenant_pilot.py`. Browser exercises are `python -m tests.supplier_rollforward_browser` and `python -m tests.pilot_browser`.

## Supplier adjustment scenarios and opening checks (version 3)

Open **Supplier allocations across approved months** in the authenticated invoice trace. Choose an approved range and a GST comparison for each month. To check the first opening, choose a preceding bank review. Without that selection both opening amounts remain visible and their verification status is **unverified**.

The optional `prior_review_id` on the rollforward and report endpoints must identify an independently approved, balance-checked run with an approved Day Book for the immediately preceding month, same client and exact bank ledger. The server replays its originals and compares bank and books separately. Each gap is the selected opening less the corresponding previous closing. Matching amounts corroborate continuity of these files only. They cannot establish completeness, supplier opening liabilities or the correctness of a bank statement. The first opening is outside the selected payment range. Selecting the prior review never imports its invoices or payment activity.

### Review scenarios

Primary allocation controls still withhold affected payments. The separate worksheet recomputes the effect of a narrow set of adjustments over the selected invoices. It never posts, approves, changes a tax calculation or alters accepted totals.

- A supported note needs an included, balanced INR credit or debit note, one supplier debit and an explicit Agst Ref bill allocation for its entire debit. Both references, GSTIN and party ledger must agree with a unique corroborated purchase. The note cannot predate that purchase. Counterpart postings must be credits outside the selected bank and TDS Payable ledgers. Verify the original commercial note independently.
- Repeated note numbers, cumulative reductions above gross and unresolved linked vouchers remain subject to review. Unsupported notes stay in the original adjustments list. Conflicting links propagate through shared payments.
- A return needs an exact reversal reference from a later month. Only standalone, unallocated credits against one matched bank debit for a single bill without withholding are modelled. A partial or complete return can comprise multiple distinct credits. Same-month, excessive, duplicate, chained, split-debit and ambiguous returns remain outside this calculation.
- The scenario computes gross less supported reductions less supplier shares plus returned cash. Positive differences are uncovered and negative differences appear separately as excess. No cash or withholding is prorated across bills. A missing or withheld scenario does not mean a zero adjustment.

For the synthetic split return test, gross ₹11,800 less notes ₹120 less supplier shares ₹11,800 plus returned cash ₹1,000 leaves ₹880 uncovered. **Adjustment scenarios** lists each event with its date, source row and reference. CSV summary rows use separate scenario columns. Event amounts are positive magnitudes whose direction follows their record type. Avoid adding event rows to summary rows. Export rechecks the approved range, prior evidence if selected and the full comparison fingerprint. Reopen any older comparison before exporting.

Run `python -m pytest -q tests/test_supplier_adjustments*.py` and `python -m tests.supplier_rollforward_browser` for the focused tests. Fixtures are synthetic and run in temporary workspaces.
