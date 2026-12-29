# Returned supplier payments and GST review

## Reproduce the cash check

Use the authenticated pilot's supplier comparison with two to six consecutive, independently approved bank months. Select a GST comparison for each month. Expand **Returned payment checks** in the results. The React demo's assistant and this pilot use separate application surfaces.

Each returned voucher with supported allocations is considered once. The engine rebuilds the selected months' bank links, then checks the original debit, each declared later credit, the supplier debit, and any separate TDS credit in integer paise. It keeps the original debit negative in the statement detail. The cash summary displays the outward magnitude as positive.

- A voucher for ₹19,800 split between two invoices with ₹19,600 bank debit and ₹200 recorded TDS has a cash outflow of ₹19,580.01 after a ₹19.99 return. Neither bill gets the ₹19.99 assigned automatically. The TDS posting stays unchanged.
- If one ₹410 leg receives ₹410.01 back, the whole calculation is withheld even when a separate ₹590 leg could absorb the difference. A withheld row has no net value.
- Only a single bill without withholding can enter the separate adjustment scenario. A scenario never posts an entry or changes accepted payments.
- A return needs an explicit original transaction ID, a separate credit in a later month and no conflicting voucher reference. Unresolved cases still need original evidence and CA review.

The version 4 response adds `return_controls`. Reopen earlier comparisons before exporting. The export checks the current evidence fingerprint. Join `return_statement` rows to `return_control` by voucher period and Day Book row. Match statement evidence by statement period and row. The `review_*` columns overlap source detail and must stay separate from accepted totals.

## Assistant boundaries

For GST review, provider output selects current finding IDs or categories. The backend renders amounts from the selected records. Summaries and follow-up drafts require complete references. Named INV and ADV references must have an unambiguous current finding for evidence review. A manual reminder can still be created without a linked finding. An unverified invoice cannot generate a CA review draft.

The review gateway still receives the question and selected evidence when configured. Chat history and firm-wide context are excluded from that request. Keep real client data out of the demo. Provider tests use mocks. Matching a regulatory passage does not establish that the underlying corpus is complete or current.

## Local verification

Run from the repository root with the existing project dependencies and Chromium available.

```sh
python -m pytest -q tests/test_return_controls.py tests/test_finding_review.py tests/test_supplier_adjustments_pilot.py
python -m tests.supplier_rollforward_browser
```
