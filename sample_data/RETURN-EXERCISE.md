# Investigate a returned supplier payment

This exercise uses synthetic INR records for a single practice client. Extract the ZIP first. Keep all uploads under that same client. Use separate staff and reviewer accounts with access to it. Do not use real bank files.

## 1. Establish the November position

- Under **Compare purchase register with GSTR-2B**, select November 2026. Upload `synthetic_group_register.csv` and `synthetic_group_2b.csv` in their respective fields. Run the comparison and note its ID.
- Under **Tally Day Book**, preview and save `synthetic_group_payment.xml` for November 2026.
- Under **Bank reconciliation**, select that Day Book. Preview `synthetic_return_nov2026.csv` using the standard template path. Submit the comparison.
- Have a separate reviewer inspect the original Day Book and then the bank comparison. Record each decision with a note. Only approved evidence can be used in the trace.
- Refresh, open **Trace invoices to bank debits** and choose **Find saved comparisons**. Select the November bank review, GST run and **Selected month only**. Trace the invoices.

November shows BANK-77 as a single ₹20,800 debit against PAY-77. The invoice shares are ₹11,800 and ₹9,000. The register gross for INV-002 exceeds its share by ₹440. The separate GST comparison for that invoice shows a taxable difference of ₹500 and a recorded tax difference of ₹90.

## 2. Inspect the December return

- Repeat the Day Book and bank steps for December 2026 using `synthetic_daybook_dec2026.xml` and `synthetic_return_dec2026.csv`. RET-77 refers to a November transaction. The original is absent from December alone.
- After both December approvals, refresh. In **Outstanding cheques and cross-month payments**, select those two monthly bank reviews, oldest first. Choose **Compare selected months**. Open the declared reversal group. Inspect both rows and verify that the November closing balances carry into December.
- Submit the cross-month review. A separate reviewer must inspect the comparison and decide. Review of the evidence does not clear the payment.
- Refresh and find the saved comparisons again. Keep the same November bank review and GST run. Choose the approved November–December range. Trace the invoices again.

The bank movements offset. Both invoice shares are now withheld. The sum of linked multi-bill payments is ₹0, while the amount linked to each affected invoice is unavailable. Do not treat that as a confirmed unpaid balance. Check any replacement payment separately. The GST differences remain unchanged.

Expand INV-001 and choose **Inspect withheld payment PAY-77**. Use **Return to invoice** to go back. Download the allocation worksheet. Check the range ID, BANK-77 and RET-77. The declared amounts are present and the linked amounts are blank. Do not total amounts across different record types.

## 3. Optional same-month comparison

Use the November Day Book again. Select `synthetic_return_mapped.csv`, choose **Map statement columns**, select **Practice bank** and **DD/MM/YYYY**, and verify all suggestions including **Reversal Of**. Confirm and preview. In this alternative scenario both entries occur in November. Expect one offset group and two bank cases for review. Keep this movement-only example separate from the balance comparisons in step 2.
