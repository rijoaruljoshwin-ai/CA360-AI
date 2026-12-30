# Day Book checks and supplier allocation history

Use synthetic records in the authenticated CA360 pilot. These checks create review prompts only. They do not certify fraud, cash settlement, recoverability, tax treatment or completeness. No voucher, reconciliation decision or journal is posted or amended by these checks.

## Inspect a Day Book

1. Select a client and month. Preview Tally Day Book XML and expand **Payment and journal checks**. The existing sample has a repeated payment number at vouchers 9 and 10.
2. Filter the findings, open a group and expand its vouchers. The positions start at one within the original XML. The voucher number is a separate business identifier.
3. To export, save the document and reopen it with **Inspect Day Book**. **Export Day Book checks** recomputes the findings from the verified original. Opening a saved document gives a new fingerprint bound to the document and review IDs. Reopen after any change of scope or rules.
4. On new imports the review queue lists held vouchers and screening flags separately. Previously saved review summaries stay unchanged. Reopen a historical document to run the current checks.
5. Review the source, exclusions, unsupported bill links and held vouchers separately. A clean results list cannot prove all transactions are correct.

### Screening rules, version 1

| Signal | Exact selection | Review boundary |
| --- | --- | --- |
| Repeated payment number | Two or more non-excluded payment vouchers with the same case-folded number | Includes held records. Check for re-imports or reused numbers. |
| Reused cheque | At least two complete cheque declarations on payments to the same exact ledger with the same case-folded instrument number | Incomplete declarations cannot establish a pair. Inspect cancellations and bank records. |
| Allocations exceed purchase | Included payments with supported bill allocations exceed a unique supported purchase within this export | Match GSTIN, exact party ledger and invoice. Check opening balances, credit notes, amendments, return entries and bank evidence. |
| Equal allocations without a unique purchase | Repeated equal declared shares on the same supplier, party and bill without a usable purchase limit | Instalments can be valid. No excess amount is inferred. |
| Offset journal | Signed entries cancel to zero separately for every exact ledger in the journal | Check the reason for the gross movement. |
| Opposite journals | Exact inverse multisets of ledger names and signed amounts, ignoring zero lines and line order | One group records both directions. Pairing and chronological sequence are unknown. |
| Circular journals | Three or more two-line journals form a closed cycle with the same amount and exactly one incoming and outgoing edge at each ledger in that amount group | Steps follow credit to debit, starting at the first ledger in lexical order. Branched paths are skipped. The sequence describes accounting links only. |
| High journal amount | At least eight non-offset journals share the exact set of ledger names and posting directions. Compare each debit with the larger of 3 × Q3 and Q3 + 3 × (Q3 − Q1). | Nearest-rank quartiles include the tested entry. Equality stays below the trigger. This is a screening heuristic, with no calibrated fraud probability. |

The Day Book screen covers one INR export at a time. It uses the existing parser's 5 MiB and 2,000 voucher limits. Excluded vouchers contribute to no checks. Only the first two rules inspect held payments. The bill screen reuses the invoice trace's whole-party-line validation. A single counterpart credit can identify a payment posting without establishing a bank match. Explicit supported TDS Payable credits can form part of the supplier allocation. No TDS rate is inferred.

Amounts use integer paise. Payment postings spanning several invoices contribute only the declared shares. A supplier GSTIN and invoice with multiple supported purchase originals cannot establish a unique limit, even across different party ledgers. Case normalisation for bill keys follows the invoice trace. Punctuation is significant. Matching legitimate instalments within a supported original's gross do not raise either bill flag.

### Report format and integrity

The Day Book CSV contains a scope row, finding groups, source references, ledger lines and any unverified bill positions. Join a source to ledger lines by voucher row. Use the group and role columns to distinguish flagged entries from original purchases and peer comparisons. The same voucher may appear in several groups. Each referenced ledger line appears once. Raw ledger amounts, names, instrument identifiers and voucher numbers are literal text for spreadsheet safety. Do not sum the source rows. The UI count excludes purchases and comparison-only peers and counts each affected voucher once.

An assigned user needs the saved document ID, client selection and current fingerprint. The pilot rechecks access, document provenance, parser version and encrypted original before export. The SHA-256 fingerprint covers the source digest, client, period, document and review IDs, parser and rule versions, and results. It is a consistency check, separate from authorization. Successful exports write a read-only audit event.

## Investigate cross-month excess

In the supplier comparison, select an independently approved continuous bank range and its matching GST runs. Open **Excess allocation history** under purchase coverage when a bill exceeds its original gross. The range comparison uses its own corroborated payment links. A single-export flag cannot make a payment eligible here.

An event groups all accepted shares for that invoice by payment voucher date. It shows the day's additions, cumulative allocations and increase in excess over gross. Same-day rows have no assumed order. Positive increments reconcile to the monthly control in paise. Excluded, unresolved and returned payment links stay outside this calculation. Review unallocated vouchers, adjustments and return controls separately.

For the synthetic two-month example, shift ₹0.01 of the December payment from INV-002 to INV-001 without changing the parent debit. The latter reaches ₹11,800.01 against gross ₹11,800.00 on 4 December 2026. INV-002 retains a ₹440.01 gap. The payment includes a withholding credit, so the extra paise cannot be assigned to a cash loss.

Range version 5 adds CSV records `excess_purchase`, `excess_day` and `excess_share`. Link the original and payment voucher rows by period and Day Book position. The allocation position identifies the individual share. The parent voucher holds the bank and withholding evidence once. Reopen old comparisons to regenerate the new fingerprint.

## Reproduce the checks

From the repository root with the existing pilot test environment, run the following commands. Browser checks use Chromium configured through `CA360_CHROMIUM`. The endurance test uses temporary encrypted workspaces and observes the pilot login rate limit. The stress test generates six months of accepted links per seed. It independently recomputes daily prefixes with decimal arithmetic. It does not test XML parsing or bank matching.

```sh
python -m pytest -q tests/test_forensic_review.py tests/test_forensic_pilot.py tests/test_forensic_ranges.py
python -m tests.pilot_browser
python -m tests.supplier_rollforward_browser
python -m tests.forensic_endurance --minutes 15
python -m tests.forensic_stress --trials 10000
```
