# CA360 CSV Desk — Sprint 3 authenticated local pilot

This sprint adds a separate **synthetic-data-only** authenticated workspace on loopback port 43169. The original CSV Desk demo stays on 43168. The [GST review desk](../SECURITY-PILOT.md) on 43170 uses the same operator-managed accounts and separate records. Security controls apply only to the authenticated entry points.

## Run on Windows

From the checked-out repository with Python 3.11 or later, provision individual accounts interactively. Passwords are prompted without echo, and are never passed in command-line arguments. Use a separate username for each person. The firm name is a case-sensitive identity selected by the trusted local operator.

```powershell
py -3 csv-desk/secure.py provision --firm "Practice Firm A" --username practice-staff --role staff
py -3 csv-desk/secure.py provision --firm "Practice Firm A" --username practice-review --role reviewer
py -3 csv-desk/secure.py provision --firm "Practice Firm A" --username practice-admin --role admin
py -3 csv-desk/secure.py provision --firm "Practice Firm B" --username other-admin --role admin
py -3 csv-desk/secure.py serve
```

Open http://127.0.0.1:43169. Try the synthetic practice files in `csv-desk/practice/`. The existing offline demo remains runnable separately. Stop the secure pilot with Ctrl+C. There are no preset accounts or passwords, API keys, email sends, or external AI requests. The database directory defaults to `~/.ca360-secure-pilot` and does not import any previous demo records. The optional `--data-dir` argument precedes the subcommand.

## Assign practice clients

Sign in as practice-admin and select a practice client. Expand **Manage CSV client access**. Grant that client to practice-staff and practice-review, then sign out. Both new and existing non-admin accounts start with no CSV assignments on first upgrade. Reload an already open desk after a grant. The client selector is populated from the authenticated account. The API checks every reconciliation and case request independently.

Assignments cover all practice periods for that client. CSV and GST client identifiers are independent even if both are named c1. Granting access here does not affect GST grants. Revoking access invalidates that user’s sessions on both authenticated desks. Existing requests may finish and prior downloads cannot be recalled. An idle visible CSV tab checks its session every 30 seconds. Account disablement removes grants on both desks. A returning user requires fresh assignments.

Only an independent reviewer or administrator can decide a reply. Anyone who made a request or recorded a reply in the current cycle is excluded, even after a request for more evidence. A cycle with missing preparer identity requires manual review outside this pilot. This checks the case history, not the original CSV uploader. The unauthenticated sample demo is separate.

## Role matrix

| Action | Staff | Reviewer | Admin |
| --- | --- | --- | --- |
| Read reconciliation and case history | Yes | Yes | Yes |
| Validate a CSV | Yes | Yes | Yes |
| Import/select active run | Yes | No | Yes |
| Request evidence / record synthetic reply | Yes | No | Yes |
| Accept, reject, request more, reopen | No | Yes | Yes |
| Read latest 100 firm audit entries | No | No | Yes |

Account provisioning requires access to the local operator's command line. There is no web self-registration or role-change endpoint.

## Security design

- PBKDF2-HMAC-SHA256 (600,000 iterations) with per-account random salt. A local rolling attempt limit applies to all sign-in attempts (12 per minute).
- Random opaque session token; only a digest is stored. Four-hour absolute expiry, explicit logout/revocation, HttpOnly and SameSite=Strict cookie. Loopback HTTP only, with host and same-origin validation for POSTs. A session-context header rejects stale tabs after a change of account.
- Firm ID and role are resolved from the server session. Each firm uses a separate SQLite workspace database under a server-generated identifier. Supplied firm or role override fields are rejected. Both reconciliation and case operations require role authorization. All practice clients belong to their respective synthetic firm.
- Existing integer-paise calculations, version checks and case transitions are reused. Case history records the authenticated actor in the same case transaction. Review codes in older records are legacy labels and do not establish identity.
- Audit records capture actor, firm, action, validated internal scope identifiers, timestamp, request correlation ID and outcome. They exclude passwords, tokens, CSV contents, reviewer comments and model prompts. An audit attempt is committed before permitted work. A separate outcome records success or failure. If the outcome write fails after the workspace transaction, the API reports unavailable and the caller must reload before retrying. The attempt remains visible. Audit storage is not tamper-proof against the OS operator.
- No authenticated workspace data is stored in browser storage. A session-context mismatch rejects writes even if an older tab still displays a previous account's data.

## Verification

Run `py -3 -m unittest discover -s csv-desk/tests -p "test_*.py"`.
Run `python -m unittest discover -s csv-desk/tests` from the repository root. The security tests use a temporary directory, real loopback HTTP requests and synthetic data. They verify anonymous/forged/stale session rejection, origin and host validation, firm separation, staff/reviewer permissions, durable actor attribution, audit isolation, expiry, revocation and rate limiting. The browser JavaScript passed Node syntax checking.

An optional Chromium smoke test is in `csv-desk/tests/security_browser.py`. It requires Playwright and a working Chromium installation (set `CA360_CHROMIUM` to a browser executable if necessary). The browser test could not run in the development environment because the installed Chromium launcher lacked its binary and Playwright had no downloaded browser.

## Scope and limitations

This is a local synthetic pilot. Do not expose it to the network or use real client data. SQLite files are unencrypted. MFA, automated account recovery, independent verification of access controls, tenant-aware encrypted document storage, backups, tamper-evident audit storage, retention, HTTPS and production load testing are pending. The shared loopback service assumes a trusted OS operator; local software with access to the database can bypass the app. The old demo and root FastAPI routes do not inherit these controls. They require a separate authenticated migration and route-by-route authorization review before any real deployment.
