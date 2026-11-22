# Releasing a version

The Windows installers are built and published by the **Release** workflow (`.github/workflows/release.yml`).

## New version

1. Add the version's section at the top of [CHANGELOG.md](../CHANGELOG.md) (`## 1.4.0 — date`).
2. Set the number everywhere (interface, engine, Tauri, Cargo):
   ```bash
   python scripts/set_version.py 1.4.0
   ```
3. Commit and push to `main`. The workflow sees that version 1.4.0 has no release yet: it runs the tests, builds the `.msi` and the `.exe`, creates the `v1.4.0` tag on that commit and the release page with the CHANGELOG notes (about 15 min). A push that does not change the number publishes nothing.

Pushing a `v1.4.0` tag yourself also publishes that version.

## Publishing an older version

GitHub › Actions › **Release** › *Run workflow*: enter the number (e.g. `1.1.0`) and the commit to build. The tag is created if it does not exist; the notes come from the current CHANGELOG.

## Numbering

`major.minor.patch`: new feature → minor (1.3.0 → 1.4.0), fix only → patch (1.3.0 → 1.3.1).

[← Back to the README](../README.md)
