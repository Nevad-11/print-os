# Installing PRINT OS

Download the file for your computer from the [Releases](../../releases) page. Your data stays on the computer (SQLite + files) and is kept when you update.

| System | File | Notes |
|---|---|---|
| Windows 10 / 11 (64-bit) | `PRINT.OS_x.y.z_x64-setup.exe` (or the `.msi`) | Used on a real Windows PC |
| macOS 11 or later, Apple Silicon (M1–M4) | `PRINT.OS_x.y.z_aarch64.dmg` | Built and tested on GitHub's Macs; not yet used on a real Mac |
| macOS 11 or later, Intel | `PRINT.OS_x.y.z_x64.dmg` | Same |
| Linux 64-bit (most distributions) | `PRINT.OS_x.y.z_amd64.AppImage` | Same, on Ubuntu 22.04; the app was also started on Ubuntu 24.04 |
| Debian / Ubuntu | `PRINT.OS_x.y.z_amd64.deb` | Same |

The installers are not signed with a paid certificate, so each system shows a warning the first time.

## Windows

Run the `.exe`. If SmartScreen says "Windows protected your PC": **More info › Run anyway**.

## macOS

1. Open the `.dmg` and drag **PRINT OS** to **Applications**.
2. Open it once from Applications. macOS refuses: the app is not signed with an Apple Developer account.
3. Open **System Settings › Privacy & Security**, scroll down to "PRINT OS was blocked…" and click **Open Anyway**, then confirm.

If macOS says the app "is damaged and can't be opened" (this happens with downloaded apps that are not notarized), run this once in Terminal, then open it again:
```bash
xattr -dr com.apple.quarantine "/Applications/PRINT OS.app"
```

On first use macOS asks whether PRINT OS may find devices on the **local network**: answer **Allow**, otherwise the printers and network cameras cannot be reached (it can be changed later in Privacy & Security › Local Network).

Choose the Apple Silicon file on M1, M2, M3, M4 Macs ( › About This Mac shows "Chip Apple M…"), the Intel file otherwise.

## Linux

**AppImage** (any distribution):
```bash
chmod +x PRINT.OS_*_amd64.AppImage
./PRINT.OS_*_amd64.AppImage
```
Some distributions need `libfuse2` to start an AppImage (Ubuntu 22.04 and later: `sudo apt install libfuse2t64`, or `libfuse2` on 22.04).

**.deb** (Debian, Ubuntu, Mint…):
```bash
sudo apt install ./PRINT.OS_*_amd64.deb
```
PRINT OS is then in the applications menu.

To use a printer over **USB / serial**, your user must be allowed to open serial ports: `sudo usermod -aG dialout $USER`, then log out and back in.

API keys of the AI assistant are stored in the session keyring (GNOME Keyring, KWallet). Without one, PRINT OS falls back to an encrypted file in its data folder.

## Separate programs

Each is optional and installed separately; PRINT OS finds it by itself in the usual places, or you give its path in Settings.

| Program | Used for | Windows | macOS | Linux |
|---|---|---|---|---|
| OrcaSlicer 2.5+ | Slicing | Installer from the official page | `.dmg` from the official page, in Applications | AppImage (in your PATH), Flathub, or your distribution's package |
| CalculiX | Mechanical simulation | PrePoMax or calculix.de binaries, path of `ccx.exe` in Settings › Simulation | `brew install calculix-ccx` | package `calculix-ccx` |
| FFmpeg | Cameras, timelapses | Bundled | Bundled | Bundled |

## Where the data is

| System | Folder |
|---|---|
| Windows | `%APPDATA%\app.printos.desktop` |
| macOS | `~/Library/Application Support/app.printos.desktop` |
| Linux | `~/.local/share/app.printos.desktop` |

Settings › General shows the exact folder.

[← Back to the README](../README.md)
