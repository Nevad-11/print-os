# Security

- API bound to `127.0.0.1` only, any other interface refused; random 256-bit token generated at each launch and passed through the environment (not on the command line).
- API keys and printer credentials are kept in the **system credential store**; never in the database, never in backups, never sent back in clear to the interface. Without a credential store (Linux without Secret Service), a local encrypted fallback is used and reported as less secure.
- Strict CSP in the WebView; no shell permission on the interface side.
- File paths checked (no directory traversal); backup archives verified (manifest, SHA-256, `PRAGMA integrity_check`) before a restore, with an automatic safety backup.
- Assistant actions require confirmation and are logged; machine commands are limited to the capabilities announced by the printer.

[← Back to the README](../README.md)
