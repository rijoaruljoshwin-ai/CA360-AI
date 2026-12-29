# Trial balance checks in the authenticated pilot

Open **Tally Day Book**, preview one synthetic INR month and expand **Trial balance**. Ledger movements show voucher positions and posting lines. Optional, cancelled, deleted and post-dated entries are excluded. Duplicate or otherwise unresolved vouchers are held for review. A balanced subtotal alone cannot establish completeness.

## Compare an independent control file

Save the Day Book and open **Inspect Day Book** in the review queue. Download the ledger template. Keep the first three columns and exact ledger names as text. Fill in opening and reported closing balances from independent evidence, including any ledgers with no activity. Use the same scope and cut-off as the XML.

The template is UTF-8 CSV, up to 2 MiB and 10,000 ledger accounts. Use ungrouped, non-negative INR amounts with at most two decimal places. Use zero on the unused side. Empty cells, simultaneous debit and credit balances, duplicate or ambiguous names and missing posting accounts are rejected. Do not enter formulas. Prepare the CSV in a text editor if a ledger identifier is unsafe for a spreadsheet.

The following example uses a fictional document ID. Replace the first three values in every row with those from the actual test template.

```csv
client_id,document_id,period,ledger,account_class,opening_dr,opening_cr,closing_dr,closing_cr
c1,doc-example,2026-11,Practice bank,asset,50000,0,58249.50,0
c1,doc-example,2026-11,Opening capital,equity,0,50000,0,50000
c1,doc-example,2026-11,Sales,income,0,0,0,12000
c1,doc-example,2026-11,Rent expense,expense,0,0,3750.50,0
c1,doc-example,2026-11,asset,statement,0,0,58249.50,0
c1,doc-example,2026-11,liability,statement,0,0,0,0
c1,doc-example,2026-11,equity,statement,0,0,0,50000
c1,doc-example,2026-11,income,statement,0,0,0,12000
c1,doc-example,2026-11,expense,statement,0,0,3750.50,0
```

The five optional statement rows represent independent closing totals by class. Include all five or omit the set. Exclude the unclosed result from equity and give contra accounts the class of the related account. Use the same basis for income and expenses as the ledger closing balances. The pilot assumes no intervening year-end closing transfers. Review those separately.

For the example, debit bank and credit sales by 12,000.00. Debit rent and credit bank by 3,750.50. The month result is 8,249.50. Increasing both statement income and statement expenses by 0.01 leaves that result unchanged and raises two class differences. A positive gap means reconstructed debit-positive balance minus reported debit-positive balance is positive.

## Scope and evidence

The period result measures the change in income less expenses. Statement calculations are withheld for unbalanced openings, unresolved vouchers or no included vouchers. An omitted statement set is shown as not supplied. Agreement covers only the selected evidence. The tool cannot verify an omitted inactive account, an incorrect classification repeated in both sources, or the authenticity of the supplied CSV.

The authenticated POST endpoint is `/api/tally/documents/{doc_id}/trial-balance?client_id=...`. Send uncompressed text/csv. Each request reopens the verified Day Book and checks firm, assignment and document scope. The CSV is transient. The comparison fingerprint binds the inputs, source identifiers, versions and result. The audit records the fingerprint. No entry, approval or filing is created. Retain the original CSV separately for replay.

Run `python -m pytest -q tests/test_trial_balance.py tests/test_trial_balance_pilot.py` and `python -m tests.pilot_browser` with the existing pilot dependencies and Chromium.
