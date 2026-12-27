# Third-party licenses

PRINT OS is distributed under **GPL-3.0-or-later** (see [LICENSE](LICENSE)). The Windows installer contains the components below, each under its own license. Licenses were read from the metadata of the installed packages (versions from `backend/requirements.txt`, `frontend/package.json`, `src-tauri/Cargo.lock`).

## GPL components (the reason PRINT OS is GPL)

| Component | Version | License | Role |
|---|---|---|---|
| [Gmsh](https://gmsh.info) | 4.15.2 | GPL-2.0-or-later | Volume meshing for the simulation |
| [FFmpeg](https://ffmpeg.org) (through imageio-ffmpeg) | 9.0.2 | GPL-3.0-or-later (built with `--enable-gpl --enable-version3 --enable-libx264`) | RTSP/USB cameras, timelapse encoding |

The FFmpeg license was checked on imageio-ffmpeg's Linux binary; the Windows binary comes from the same project. FFmpeg source code is available at https://ffmpeg.org, Gmsh source code at https://gmsh.info.

CalculiX (GPL-2.0) is **not** included: the user installs it separately.

## Python engine

| Package | Version | License |
|---|---|---|
| fastapi | 0.165.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| trimesh | 5.2.1 | MIT |
| networkx | 3.7 | BSD-3-Clause |
| lxml | 6.1.3 | BSD-3-Clause |
| keyring | 25.7.0 | MIT |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| anthropic | 2.12.0 | Apache-2.0 |
| openai | 3.57.0 | Apache-2.0 |
| websockets | 17.4 | BSD-3-Clause |
| httpx | 0.28.1 | BSD-3-Clause |
| pillow | 13.0.0 | MIT-CMU |
| imageio-ffmpeg | 0.8.1 | BSD-2-Clause (the FFmpeg binary: see above) |
| manifold3d | 3.5.5 | Apache-2.0 |
| pyserial | 3.5 | BSD-3-Clause |
| paho-mqtt | 2.2.0 | EPL-2.0 OR BSD-3-Clause |

The indirect dependencies of these packages keep their own licenses (see each package's metadata).

## Interface and desktop application

| Component | Version | License |
|---|---|---|
| react, react-dom | 18.3.1 | MIT |
| three | 0.170.0 | MIT |
| qrcode-generator | 1.4.4 | MIT |
| @tauri-apps/api | 2.12.5 | Apache-2.0 OR MIT |
| @tauri-apps/plugin-shell | 2.6.0 | MIT OR Apache-2.0 |
| @tauri-apps/plugin-notification | 2.8.1 | MIT OR Apache-2.0 |
| tauri (Rust crate) | 2.12.7 | Apache-2.0 OR MIT |
| tauri-plugin-shell / tauri-plugin-notification (crates) | 2.6.0 / 2.8.1 | Apache-2.0 OR MIT |

The other Rust crates compiled into the application are listed in `src-tauri/Cargo.lock`.

## PRINT OS Cloud (web service, not in the installers)

It uses fastapi, uvicorn, pydantic, python-multipart, numpy, cryptography and httpx from the list above, and none of the GPL components. It adds:

| Package | Version | License |
|---|---|---|
| psycopg, psycopg-binary | 3.3.11 | LGPL-3.0-only |
| psycopg-pool | 3.3.4 | LGPL-3.0-only |

## Tailscale helper (printos-tailnet)

| Component | Version | License |
|---|---|---|
| [tailscale.com](https://github.com/tailscale/tailscale) (tsnet) | 1.106.1 | BSD-3-Clause |
| Go standard library and runtime | 1.27.4 | BSD-3-Clause |

The other Go modules compiled into the helper are listed in `tailnet/go.sum` (BSD, MIT and Apache-2.0 licenses). Signing in uses Tailscale's coordination service, under Tailscale's own terms; PRINT OS does not use Funnel.
