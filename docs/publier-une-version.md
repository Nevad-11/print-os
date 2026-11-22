# Publier une version

Les installeurs Windows sont construits et publiés par le workflow **Release** (`.github/workflows/release.yml`).

## Nouvelle version

1. Ajoutez la section de la version en haut de [CHANGELOG.md](../CHANGELOG.md) (`## 1.4.0 — date`).
2. Mettez le numéro partout (interface, moteur, Tauri, Cargo) :
   ```bash
   python scripts/set_version.py 1.4.0
   ```
3. Commitez, puis créez et poussez le tag :
   ```bash
   git tag v1.4.0
   ```
   ```bash
   git push origin main v1.4.0
   ```
4. Le workflow lance les tests, construit le `.msi` et le `.exe`, puis crée la page de la version avec les notes du CHANGELOG (environ 15 min).

## Republier une ancienne version

Le tag doit déjà exister. GitHub › Actions › **Release** › *Run workflow*, saisissez le tag (ex. `v1.1.0`). Le code de ce tag est construit ; les notes viennent du CHANGELOG actuel.

## Numérotation

`majeure.mineure.correctif` : nouvelle fonction → mineure (1.3.0 → 1.4.0), correction seule → correctif (1.3.0 → 1.3.1).

[← Retour au README](../README.md)
