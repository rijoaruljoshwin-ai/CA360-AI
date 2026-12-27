# Offline recovery drill for CA360

Use Python 3.12 and synthetic data on a trusted machine. This is a whole-installation operation for the local operator. It includes every firm, account, password hash, assignment, audit record and upload under the authenticated pilot folder. Keep unrelated files out of that folder. Legacy demos and external exports are outside its scope.

Stop both servers and all provisioning before starting. Keep them stopped throughout the drill. If SQLite sidecars remain, investigate clean shutdown before retrying. Never delete sidecars to bypass the check.

From the repository root in PowerShell, with the pilot virtual environment active, choose a new archive filename outside the pilot. Keep a unique long passphrase in a separate password manager. Losing it prevents recovery.

```powershell
python -m pip install -r requirements-backup.txt
python pilot_backup.py backup "$HOME\desk-01.ca360"
python pilot_backup.py verify "$HOME\desk-01.ca360"
python pilot_backup.py restore "$HOME\desk-01.ca360" --destination "$HOME\rehearsal-01"
```

Verify decrypts to a temporary directory and checks SQLite integrity. Restore requires a new folder and clears all login sessions there. Confirm file counts and inspect the recovered copy before any cutover. Keep a verified copy on separate protected storage. A failed write may leave a partial archive. Use a fresh filename on retry.

For actual recovery on the same machine, preserve the current folder separately while both desks are stopped. Restore to the original absolute path (normally $HOME\.ca360-secure-pilot). Uploaded file references can contain absolute paths. A rehearsal at a different location only checks recovery of files and databases. Before reopening access, reconcile account changes, revoked permissions, password resets and audit events since the snapshot. Test login, both desks, access restrictions and a known uploaded document. Keep the previous folder for rollback.

The uncompressed archive including metadata is capped at 64 MiB. AES-GCM protects the archive only. The working directories, temporary verification files and restored files are plaintext. Use a private local directory with restricted permissions. File inventory checks cannot guarantee consistency during concurrent writes. Integrity checks cannot detect a valid older archive replacing a newer one.
