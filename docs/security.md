# Security

- API bound to `127.0.0.1` only, any other interface refused; random 256-bit token generated at each launch and passed through the environment (not on the command line).
- **Phone access** (off by default, Settings › General › Phone): when turned on, a second listener opens on the local network (`0.0.0.0`, port 8770 by default) and serves the interface and the API to a phone or tablet. It only accepts its own **access key** (random, 256 bits, kept in the system credential store, shared as a QR code), never the desktop token; the desktop listener does not accept that key. From the phone, phone access itself cannot be changed and the API documentation is hidden. "Revoke devices" replaces the key at once. Plain HTTP: anyone on the same network who obtains the link can drive the workshop, so keep it for a trusted home or workshop network and use a VPN (e.g. Tailscale) from outside rather than opening a port on the internet router.
- API keys and printer credentials are kept in the **system credential store**; never in the database, never in backups, never sent back in clear to the interface. Without a credential store (Linux without Secret Service), a local encrypted fallback is used and reported as less secure.
- Strict CSP in the WebView; no shell permission on the interface side.
- File paths checked (no directory traversal); backup archives verified (manifest, SHA-256, `PRAGMA integrity_check`) before a restore, with an automatic safety backup.
- Assistant actions require confirmation and are logged; machine commands are limited to the capabilities announced by the printer.

[← Back to the README](../README.md)
