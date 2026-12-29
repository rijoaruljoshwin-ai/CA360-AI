# CA360 CSV Desk | Local Windows preview

Use invented invoices and contacts only. This is a single-computer evaluation build. The login is simulated and local storage is unencrypted.

## Authenticated Sprint 3 pilot

A separate local authenticated CSV workspace is described in [SECURITY-SPRINT3.md](SECURITY-SPRINT3.md). The original demo below is unchanged. Both modes use synthetic data only.

## Run the first comparison

Save CA360-CSV-Desk.zip in Downloads. Keep it zipped. With Python 3.11 or newer, run this in PowerShell.

    py -3 -I "$HOME\Downloads\CA360-CSV-Desk.zip" --offline

Keep PowerShell open. The app opens at http://127.0.0.1:43168/app/gst. Press Ctrl+C to stop it. The calculation uses Python and runs without an API key, Ollama, a development toolchain or a network connection.

1. Select Synthetic Quick sample (c1), FY 2026–27, November. Choose **Load practice pair**. This loads the same CSV text as the two Practice files in the practice folder. To try manual upload, choose a CSV on each side instead.
2. Check both row counts, totals and recognised columns. Confirm that both inputs are synthetic and select **Run Reconciliation**. The original November comparison is an example. Each new import is calculated from its own rows.
3. Expect five purchase rows totalling ₹16,251.25 and four GSTR-2B rows totalling ₹12,325.74. The signed taxable value gap is ₹3,925.51. The gap includes every input row, including repeats. It cannot establish tax payable or credit eligibility.
4. Inspect AC-880 and select **Open invoice follow-up** to prepare a local request. Or choose **Ask CA360** and ask “Explain AC-880” followed by “Show evidence”. No email is sent.
5. Filter to Exceptions and select **Export filtered**. All filtered rows across all pages are exported. Open CSVs as text when exact IDs or long numbers matter, since spreadsheet programs may convert them.
6. Change a value in a separate synthetic CSV and run again. Use **Saved comparisons** to switch back. Choosing a comparison also changes which snapshot Ask CA360 reads on opening. Refresh other open tabs. Reset inputs clears the staged files only.

| Invoice | Expected observation |
| --- | --- |
| AC-880 | ₹12,000.25 less ₹11,500.24 gives a ₹500.01 mismatch. |
| AC-881 | Zero on both sides is a match. |
| AC-882 | ₹4,000 appears only in the purchase register. |
| AC-883 | Books rows 5 and 6 each show ₹125.50. One duplicate group requires review. No difference is assigned. |
| AC-884 | ₹700 appears only in GSTR-2B. |

## Import rules

- Use flat invoice-level UTF-8 CSVs with a single header, up to 2 MiB and 2,500 data rows per file. Comma, semicolon and tab separators are supported. This parser does not read PDFs, scans, XLSX files, multi-section government downloads or credit notes.
- Include Invoice ID, Taxable Value, and either Supplier ID or Supplier. Supplier GSTIN is an alias for Supplier ID. Every included identity column must be populated. Keys are identifiers only. Registration and validity are not verified.
- If present, Client ID and Period must match the workspace, for example c1 and 2026-11. Without these fields, you must check the scope manually. The three demo clients cover April 2025 to March 2027. Header order can vary. Unrecognised columns are ignored.
- Use one row per supplier and invoice. Both files must use supplier IDs or both must rely on names. Name matching collapses whitespace and ignores case. Check name-only matches manually. Invoice IDs retain leading zeros and punctuation. Outer spaces and letter case are ignored.
- Supply non-negative rupee amounts with up to 17 whole digits and two decimal places. Quote formatted amounts containing the delimiter. Values are compared in integer paise. Empty, negative and malformed amounts stop the import. Up to ten row errors are shown. Each side must contain at least one valid data row.
- A repeated key on either side is a single review group. The duplicate row counter counts all members on the repeated side. The two group sums are shown separately. A missing side has no value. Only unambiguous pairs get a signed difference.
- A failed upload leaves the previous result active. Choose Reset inputs to display it. If another tab saved first, reload the saved run and check it before trying again. Reusing identical parsed inputs with the same names in the same scope reopens the existing comparison and case history. Renaming either file creates a new comparison.
- The selected comparison is available in GST Reconciliation, the dashboard reconciliation summary and Ask CA360. Other practice data, including document checklists and the sample email inbox, remains separate. No tax filing, ledger update or live communication occurs.

## Earlier practice examples

Select Original sample under Saved comparisons for the November session below.

In Ask CA360 expand Invoice follow-up above the conversation. Choose Synthetic Quick sample, November 2026 and INV-003. Prepare a request, choose a simulated reply and enter a unique reference such as MAIL-304. Confirm the details. Enter reviewer code CA-03 and an invented note of 8–80 characters. Accept, reject or request more evidence. Reopening requires a reason. Export the history to a text file. No step sends email, changes a ledger or authenticates a reviewer.

For the repeat trial choose Synthetic Repeat sample, November 2026. Use the two corresponding CSVs under practice/ in the archive as independent source material for the baseline task. Ask staff to identify the two discrepancies, prepare the request, record a reply, review and export. Count staff and reviewer minutes. Alternate the order of manual and CA360 trials. Time the complete manual-upload path separately from a demonstration using the original preloaded example. The pilot tracker remains separate.

Facilitator answer key
- Quick sample. Books 23,000 less 17,500 gives 5,500. INV-002 differs by 500. INV-003 at row 4 has no matching entry, value 5,000.
- Repeat sample. Books 25,800 less 18,400 gives 7,400. INV-422 differs by 800. INV-423 at row 4 has no matching entry, value 6,600.
- The figures are differences in taxable value. No cause or tax outcome is established.

The invoice history is separate from the earlier Document Hub practice mailbox and Review Queue, which still use session storage. Under the current user's home folder, .ca360-pilot/cases-v1.sqlite3 stores original practice case events. The separate .ca360-pilot/csv-v1.sqlite3 database stores parsed invoice evidence, input filenames, run history and imported case events. Use one OS account on a trusted computer and synthetic notes only. This is local unencrypted demonstration storage. Client filtering is not authentication or multi-firm access control. Multiple tabs must refresh after conflicting changes. The records persist across restarts, even if you delete the ZIP. For a fresh run, close the preview and move the applicable database into a private backup folder.

## Optional local model setup

Save CA360-CSV-Desk.zip in Downloads. Leave it zipped. With Python 3.11 or later installed, open PowerShell and run

    py -3 -I "$HOME\Downloads\CA360-CSV-Desk.zip"

The archive is a Python application with a readable __main__.py. It opens http://127.0.0.1:43168/app/gst on this computer. Keep PowerShell open. If a previous version is running on port 43164, use the new tab on 43168. Windows security settings stay unchanged. If security software blocks the package, leave the protection enabled and have the package reviewed.

The default command starts the sample workspace first. It checks for the local Qwen model. When needed it uses WinGet for Ollama, starts a local runtime and downloads qwen2.5:1.5b (about 986 MB in addition to Ollama). Check PowerShell for installer prompts and download progress. A short sample greeting tests actual generation through the CA360 bridge. A green status means a reply succeeded during this session. It does not measure answer quality or guarantee a future reply.

Press Ctrl+C in PowerShell to stop the preview. A separately running Ollama process may remain active. Installed software and model files stay on your laptop. If the ZIP is already running, a second launch opens the same preview. Stop the existing preview before changing options.

| Optional flag at the end of the command | Effect |
| --- | --- |
| --offline | Skip all installations and downloads. Use built-in answers and any already running local model. |
| --check | Check for the local runtime and model without starting them or opening the preview. |
| --dev | Also check for Git, Node with npm, and Python 3.12, installing missing development tools using WinGet. These are optional for this preview. |
| --check --dev | Check all the development tools without installing anything. |
| --no-browser | Print the address without automatically opening a tab. |

## Try the assistant

1. Select Synthetic Quick sample, November, FY 2026-27. Try “Hello”, “How are you?”, “Are you full?” or “வணக்கம்”. These have built-in responses and do not test a language model.
2. Ask “GST difference enna?” The sample compares ₹23,000 with ₹17,500. The taxable value difference of ₹5,500 comprises ₹500 on INV-002 and ₹5,000 on INV-003. It is not a tax or credit determination.
3. Ask “Why is INV-003 missing?” then “Show evidence”. Purchase register row 4 is present. A reason for the absent match cannot be established from the two files alone.
4. Click **Draft invoice follow-up** and **Save review draft**. The text file includes internal evidence for review. The draft is unsent. Check the evidence and remove internal references before any use. Changing client or period clears this conversation.
5. Ask “Why is the sky blue?” to test Qwen. Use **Recheck** for status. If Ollama is stopped or the model is missing, check PowerShell. If setup failed, correct the reported issue and restart. **Stop waiting** discards a late response in the interface. Inference can still occupy the local service until it finishes.

6. Select **GST review checklist** in the records panel and click **Save checklist**. The plain-text file lists the flagged rows, supporting references and checks for a reviewer. Notes entered in that file stay separate from the app.

## Client email and assistant

1. From Ask CA360 choose Client email & reminders. Use Synthetic Quick sample, November, FY 2026-27. Tick the outstanding items you want to request. Choose a past date to test the overdue reminder and click Track deadline.
2. Open email draft hands the message to your configured mail app. Copy draft works when a mail app is unavailable. The example.invalid address is for demonstration only. The preview never sends or polls a mailbox.
3. Choose Load sample reply or paste synthetic text and the corresponding sample sender. Check the suggestions against the actual message. They are keyword matches, including possible negated mentions. TDR requires clarification. Select all applicable categories, confirm them and queue for CA review.
4. Check the Review Queue and record a decision with a note. The preview stores the request, reference, selected topics and review metadata in this browser tab. It does not store the pasted reply in the queue or submit it to Qwen. Matching an address cannot authenticate a sender. Closing the tab can lose the history.
5. In Ask CA360 try “Did my client reply?”, “Mail status”, “Draft reply to MAIL-001” and “Draft a follow-up”. Use the actual MAIL-number from the sample. Approving a reply does not mark documents received or close the collection task.
6. Ask “What is a trial balance?”, “What is B2B?” or “Explain TDR”. Built-in explanations and selected workspace records work offline. For general chat the model receives relevant product notes from a small curated list. The model weights are unchanged. There is no live regulatory research.

The browser test verified the generated draft address, subject and selected items, a mismatched sender, multiple tags, duplicate prevention, reload, approval, scoped status and reply drafting. Launching an external mail application and real delivery remain untested.

## Boundaries

Supported workspace questions use local rules and scoped records. Other questions can go to a local Ollama service at 127.0.0.1:11434. Only the general question, a fixed instruction and up to three prior model exchanges are included. The app does not attach invoices, evidence answers or document files. Avoid pasting anything sensitive. Pattern checks cannot reliably detect every secret. Model text can be incorrect. Professional decisions need source verification and CA review.

The launcher requests local-only operation when it starts its own Ollama server. It does not change settings on existing installations. The install and model pull steps require network access. There is no hosted model integration, API key entry, real email delivery or production access control in this preview.

## Verification and source

The archive includes the React source in project/, compiled browser files and the Python bridge in preview/, tests and the Windows launcher. The included test server in tests/fake_ollama.py is for developers only and never runs during setup.

Verified on Linux with Python 3.12 and Node 24. TypeScript passed, Vite built with a large-bundle warning, 47 JavaScript and 33 Python tests passed. Chromium tested the packaged application with the runtime offline, a missing model and a simulated chat endpoint. The CSV workflow covers manual uploads, exact totals, repeated rows, row evidence, validation, signed CSV export, competing tabs, snapshot selection, imported invoice questions and case history across server restarts. The assistant test covers the draft download, evidence checks, sensitive input filtering, client reset, mobile width and delayed replies. Real Windows installation, real model output and latency have not been tested here.

After extracting a separate source copy, run the Python tests from its root with python -m unittest discover -s tests. Inside project/, use node --test tests/*.test.mjs with Node 24. To rebuild use npm install, npm run typecheck and npm run build inside project/, then python refresh_preview.py from the root. The already bundled UI needs no Node installation. To launch the extracted copy from its root use py -3 -I . --offline. The preview-specific UI uses the designated local origin. This package does not include a production backend.

Official references

- https://docs.python.org/3/using/cmdline.html
- https://docs.ollama.com/windows
- https://ollama.com/library/qwen2.5:1.5b
- https://learn.microsoft.com/en-us/windows/package-manager/winget/install
