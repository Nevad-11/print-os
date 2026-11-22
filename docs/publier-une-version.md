# Publier une version

Les installeurs Windows sont construits et publiés par le workflow **Release** (`.github/workflows/release.yml`).

## Nouvelle version

1. Ajoutez la section de la version en haut de [CHANGELOG.md](../CHANGELOG.md) (`## 1.4.0 — date`).
2. Mettez le numéro partout (interface, moteur, Tauri, Cargo) :
   ```bash
   python scripts/set_version.py 1.4.0
   ```
3. Commitez et poussez sur `main`. Le workflow voit qu'il n'existe pas encore de version 1.4.0 : il lance les tests, construit le `.msi` et le `.exe`, crée le tag `v1.4.0` sur ce commit et la page de la version avec les notes du CHANGELOG (environ 15 min). Une poussée sans changement de numéro ne publie rien.

Pousser soi-même un tag `v1.4.0` publie aussi cette version.

## Publier une ancienne version

GitHub › Actions › **Release** › *Run workflow* : saisissez le numéro (ex. `1.1.0`) et le commit à construire. Le tag est créé s'il n'existe pas ; les notes viennent du CHANGELOG actuel.

## Numérotation

`majeure.mineure.correctif` : nouvelle fonction → mineure (1.3.0 → 1.4.0), correction seule → correctif (1.3.0 → 1.3.1).

[← Retour au README](../README.md)
