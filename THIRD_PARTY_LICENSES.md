# Licences des composants tiers

PRINT OS est distribué sous **GPL-3.0-or-later** (voir [LICENSE](LICENSE)). L'installeur Windows contient les composants ci-dessous, chacun sous sa propre licence. Les licences ont été relevées dans les métadonnées des paquets installés (versions de `backend/requirements.txt`, `frontend/package.json`, `src-tauri/Cargo.lock`).

## Composants sous licence GPL (raison du choix de la GPL pour PRINT OS)

| Composant | Version | Licence | Rôle |
|---|---|---|---|
| [Gmsh](https://gmsh.info) | 4.15.2 | GPL-2.0-or-later | Maillage volumique pour la simulation |
| [FFmpeg](https://ffmpeg.org) (via imageio-ffmpeg) | 9.0.2 | GPL-3.0-or-later (compilé avec `--enable-gpl --enable-version3 --enable-libx264`) | Caméras RTSP/USB, encodage des timelapses |

La licence de FFmpeg a été vérifiée sur le binaire Linux d'imageio-ffmpeg ; le binaire Windows est fourni par le même projet. Le code source de FFmpeg est disponible sur https://ffmpeg.org, celui de Gmsh sur https://gmsh.info.

CalculiX (GPL-2.0) n'est **pas** inclus : il est installé séparément par l'utilisateur.

## Moteur Python

| Paquet | Version | Licence |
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
| imageio-ffmpeg | 0.8.1 | BSD-2-Clause (le binaire FFmpeg : voir plus haut) |
| manifold3d | 3.5.5 | Apache-2.0 |

Les dépendances indirectes de ces paquets gardent leur propre licence (voir les métadonnées de chaque paquet).

## Interface et application de bureau

| Composant | Version | Licence |
|---|---|---|
| react, react-dom | 18.3.1 | MIT |
| three | 0.170.0 | MIT |
| @tauri-apps/api | 2.12.5 | Apache-2.0 OR MIT |
| @tauri-apps/plugin-shell | 2.6.0 | MIT OR Apache-2.0 |
| @tauri-apps/plugin-notification | 2.8.1 | MIT OR Apache-2.0 |
| tauri (crate Rust) | 2.12.7 | Apache-2.0 OR MIT |
| tauri-plugin-shell / tauri-plugin-notification (crates) | 2.6.0 / 2.8.1 | Apache-2.0 OR MIT |

Les autres crates Rust compilées dans l'application sont listées dans `src-tauri/Cargo.lock`.
