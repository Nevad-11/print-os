# Releasing a version

The installers are built and published by the **Release** workflow (`.github/workflows/release.yml`): Windows (`.exe`, `.msi`), macOS Apple Silicon and Intel (`.dmg`, ad-hoc signature, no Apple Developer account), Linux (`.AppImage`, `.deb`, built on Ubuntu 22.04). The four builds run in parallel, each with the engine tests; the release is published once they are all done. A platform whose build fails is left out (warning in the run) without blocking the others; the Windows installers are required.

The Windows build also attaches the Bridge on its own (`printos-bridge_1.4.0_x64.zip`), for a workshop computer without the application: a folder to unpack where it will stay ([what it is](saas/architecture.md#the-bridge-on-its-own)). It is not signed, so Windows warns the first time it is opened.

## Platforms

For now only **Windows** is built and published. To build the others again, set the repository variable
`RELEASE_PLATFORMS` (GitHub › Settings › Secrets and variables › Actions › Variables) to a comma-separated list,
for example `windows,macos-apple-silicon,macos-intel,linux`, or fill the **platforms** field of *Run workflow*.
Windows is always built.

## New version

1. Add the version's section at the top of [CHANGELOG.md](../CHANGELOG.md) (`## 1.4.0 — date`).
2. Set the number everywhere (interface, engine, Tauri, Cargo):
   ```bash
   python scripts/set_version.py 1.4.0
   ```
3. Commit and push to `main`. The workflow sees that version 1.4.0 has no release yet: it runs the tests, builds the installers of every platform, creates the `v1.4.0` tag on that commit and the release page with the CHANGELOG notes (about 20 min). A push that does not change the number publishes nothing.

Pushing a `v1.4.0` tag yourself also publishes that version.

## Publishing an older version

GitHub › Actions › **Release** › *Run workflow*: enter the number (e.g. `1.1.0`) and the commit to build. The tag is created if it does not exist; the notes come from the current CHANGELOG. Untick **Publish** to only build the installers (downloadable from the run's artifacts), e.g. to try a branch.

## Numbering

`major.minor.patch`: new feature → minor (1.3.0 → 1.4.0), fix only → patch (1.3.0 → 1.3.1).

[← Back to the README](../README.md)
