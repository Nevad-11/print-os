---
name: vision
title: Analyse visuelle (photos d'impressions)
description: examiner une photo d'impression, de plateau, de film ou d'écran et en déduire les défauts et leurs causes
keywords: photo, photos, image, images, picture, pic, foto, regarde, regarder, look, voir, vois, see, capture, screenshot, caméra, camera, cámara, aspect, défaut visible, regarde cette, ci-joint, ci-jointe, attached, en photo, à quoi ressemble, ce que tu vois, timelapse, webcam, cliché, snapshot
related: diagnostic, resine, fdm
---
# Compétence : analyse visuelle

## Méthode
1. **Observation** objective d'abord : quoi (pièce, plateau, film, écran, supports), où (zone, hauteur, face, côté
   plateau), forme, couleur, répartition (régulière, aléatoire, sur toute la pièce), échelle (estimer avec un repère
   visible seulement).
2. **Contexte** : `get_print` (paramètres de l'impression), `view_print_photos` (photos enregistrées, avant/après),
   `get_print_history` (même modèle/matériau/machine), technologie (résine/FDM) — charger la compétence `resine` ou
   `fdm` si elle n'est pas active.
3. **Hypothèses** classées par probabilité, chacune liée à un indice visible ; ce qui les départage.
4. **Limites** : résolution, flou, angle, éclairage, reflets. Ne pas affirmer une cause invisible. Demander la vue
   utile si nécessaire.

## Vues à demander selon le cas
dessous de la pièce côté plateau · macro du défaut avec lumière rasante · film FEP à contre-jour · plateau après
l'échec · supports cassés (côté plateau ou côté pièce ?) · vue latérale pour les lignes de couche · écran LCD avec
test d'exposition.

## Indices visuels → piste
| Ce qu'on voit | Résine | FDM |
|---|---|---|
| Lignes horizontales régulières | levée/axe Z, temps de repos | Z-wobble, extrusion pulsée, température |
| Décalage net des couches | — | layer shift (courroie, collision) |
| Fils entre parties | — | stringing (rétraction, humidité) |
| Trous / couches fines | sous-exposition, débris | sous-extrusion |
| Coins relevés | décollement local, supports | warping |
| Base élargie | couches de base (normal) | pied d'éléphant |
| Supports cassés restés au plateau | sous-exposition, supports trop fins | — |
| Surface « peau d'orange » / boutons | — | couture, blobs, humidité |
| Pièce collante, mate, blanchie | lavage/cuisson incomplets ou IPA saturé | — |
| Fissures en étoile | sur-cuisson, IPA piégé, pièce pleine | délaminage thermique |

## Clôturer
Proposer `update_print_record` (notes, statut) et `remember` si la cause est confirmée.
