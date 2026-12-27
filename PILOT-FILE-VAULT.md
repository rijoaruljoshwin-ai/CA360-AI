# GST pilot file encryption

This is a local synthetic-data upgrade for the authenticated GST desk. It protects original uploads and persisted CSV/PDF report files. The underlying databases, JSON report payloads, extracted content, filenames and file metadata remain readable on disk. Multipart parsing may spool plaintext to a temporary file. Browser downloads and OS caches are outside the vault. The separate CSV Desk working data is unchanged. Maintain full-disk protection and keep confidential records out of both pilots.

## First launch / migration

Stop both desks and all provisioning before doing file maintenance. Use Python 3.12 and the existing virtual environment. Install the newly pinned requirements. Create a backup and verify it before migrating an existing pilot. See [PILOT-RECOVERY.md](PILOT-RECOVERY.md).

```powershell
python -m pip install -r requirements.txt
# Run init-key once for a fresh or previously unencrypted pilot.
python -m app.security.file_vault init-key
# Explicitly migrate legacy originals and stored reports with servers stopped.
python -m app.security.file_vault seal
python -m app.security.file_vault verify
python -m app.backend.tenant_pilot
```

The default data folder is `$HOME\.ca360-secure-pilot`. The default 32-byte key file is `$HOME\.ca360-pilot-files.key`. To use a separate pilot, pass both `--data-dir` and `--key-file` to each file-vault command and to the GST server. Use a different, independently generated key per installation. The commands never overwrite a key and the server never generates a replacement. The key must be outside the data folder. Keep it outside Git, cloud-synced project folders and emailed backups. Limit access to the operator's OS account, including Windows ACLs. POSIX key files are checked for owner-only access. Use a private local filesystem with hard-link support (such as NTFS). Store a protected copy of the key separately from the encrypted archive. Do not print, paste or share its bytes.

For an existing installation, `seal` first checks the stored files and then encrypts them in place, keeping the same names and database paths. Replacement uses a temporarily staged encrypted file. An interrupted migration blocks startup until `seal` finishes using the same key. If a migration fails, stop, retain the backup and investigate the reported reason. The ready vault refuses plaintext and damaged files, including during later verification. It does not re-encrypt a damaged ready file as legacy data. Invalid ciphertext or a missing/wrong key can block the whole GST desk at startup. Recover the known good files and key. Never delete the key marker to bypass the check. A crash may leave a `.ca360-stage-*` ciphertext staging file in a backend folder; it does not serve as an original or report. Preserve it until the recovery is verified.

Migration does not securely erase older plaintext disk blocks, temporary files, existing archives or prior exported copies. Keep the pre-migration backup encrypted and protected. File and database updates are not a single atomic transaction. A crash or failed database commit may leave an unreferenced encrypted file. Do not remove orphans without comparing database references and retaining a verified backup.

## Review workflow

The Source documents panel lists the selected client's registered files. Authorized staff, reviewers and administrators can download a registered original for their assigned client. The original is authenticated and its SHA-256 compared against the saved document hash. Seeded demonstration rows have no original. The authenticated document-ID reconciliation checks both stored originals before comparing their parsed rows. It does not establish the integrity or correctness of the unencrypted parsed database values. Duplicate uploads also require a valid original. If storage fails, the application rejects the operation and the operator should consult recovery instructions.

For comparisons, the purchase register and GSTR-2B fields accept CSV or XLSX. The workbook reader uses the active worksheet, and expects a simple invoice table whose first nonblank row is its header. Recommended columns are `invoice_no`, `supplier_gstin` (or a consistent supplier ID/name), `supplier_name`, `taxable_value`, `invoice_date`, and `period`. Export static values rather than relying on cached formulas. Do not use multi-level report layouts, summaries, merged headers or arbitrary Tally reports without normalizing them. This is file import support. Direct Tally connectivity, automatic synchronization and statutory return submission are not implemented. Test using the existing sample CSV files converted to XLSX.

Workbook limits are 32 MiB expanded ZIP content, 1,000 archive entries, 20,001 physical rows including the heading, 128 columns and 500,000 scanned cells. Oversized or unreadable workbooks return a parsing exception with no partial invoice rows. The upload limit continues to apply separately. These limits are pilot choices, not production capacity benchmarks.

## Design and testing

Each file uses AES-256-GCM with a fresh 96-bit nonce. HKDF derives a separate key for each firm from the installation key. The authenticated context includes the internal firm ID and the relative file path. Copying encrypted bytes to another firm, area or filename fails authentication. The application never falls back to plaintext when reading a scoped file. The legacy unscoped demo remains unchanged. The per-file plaintext size cap is 64 MiB. The backup has its own smaller effective capacity because it includes more than the original and report files.

Run the local integration tests using only synthetic fixtures. They cover key mismatch, file corruption, wrong firm/path, interrupted migration, non-overwriting publication, missing scope, file recovery, correct downloads, and the browser workflow. These are implementation tests, not an independent security audit. OS-level protection, database encryption, key rotation and external key management remain future work.

References:
- Cryptography authenticated encryption: https://cryptography.io/en/stable/hazmat/primitives/aead/
- Cryptography key derivation: https://cryptography.io/en/stable/hazmat/primitives/key-derivation-functions/
- Openpyxl security and optimized modes: https://openpyxl.readthedocs.io/en/stable/index.html and https://openpyxl.readthedocs.io/en/stable/optimized.html
