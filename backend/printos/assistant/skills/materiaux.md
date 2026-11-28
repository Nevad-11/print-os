---
name: materiaux
title: Matériaux (résines et filaments)
description: choisir et comparer un matériau, propriétés mécaniques et thermiques, stock, stockage et séchage, fiches matériaux
keywords: matériau, materiau, matériaux, materiaux, material, materials, résine, resine, resin, filament, pla, pla+, petg, abs, asa, tpu, tpe, nylon, pa, pa6, pa12, pc, pp, pva, hips, cf, carbone, carbon, fibre, résine standard, abs-like, tough, flexible, water washable, lavable à l'eau, castable, dental, densité, densite, density, module, young, rigidité, rigidite, stiffness, résistance, resistance, strength, traction, tensile, flexion, impact, choc, hdt, tenue en température, temperature resistance, uv, extérieur*, exterieur*, outdoor, alimentaire, food safe, comparer, comparatif, compare, comparison, choisir, choose, quel matériau, which material, propriétés, proprietes, properties, fiche technique, tds, sds, stock, inventaire, inventory, bobine, spool, bouteille, bottle, sécher, secher, séchage, sechage, dry, drying, humidité, humidite, humidity, hygroscopique, péremption, expiry
related: finances, fdm, resine
---
# Compétence : matériaux

## Sources, par ordre de confiance
1. Fiches de l'atelier : `list_materials` (stock, prix, densité, propriétés renseignées, profils), `get_print_history`
   filtré par matériau (taux de réussite réel), `list_memory` (réglages validés).
2. Fiche technique (TDS) du fabricant, si l'utilisateur la fournit (PDF joint) : citer les valeurs et la norme d'essai.
3. Ordres de grandeur génériques (ci-dessous) : toujours signalés comme tels.
Propriété non renseignée → le dire et proposer `update_material` pour la compléter.

## Grandeurs et ce qu'elles disent
module d'Young (rigidité) · résistance à la traction (charge avant rupture) · allongement à la rupture (fragilité :
< 5 % fragile) · résistance au choc (Izod/Charpy) · HDT (tenue sous charge en température) · Shore (souples) ·
retrait · absorption d'eau. FDM : propriétés anisotropes, l'axe Z vaut souvent 50–80 % du plan XY.

## Repères génériques (à confirmer sur la TDS)
| Matériau | Rigidité | Ténacité | Tenue thermique | Points clés |
|---|---|---|---|---|
| PLA | élevée | faible (cassant) | ~55–60 °C | facile, précis, fluage, pas en voiture au soleil |
| PETG | moyenne | bonne | ~70 °C | chimique, alimentaire possible selon le grade, stringing |
| ABS | moyenne | bonne | ~90–100 °C | enceinte, lissage acétone, fumées |
| ASA | moyenne | bonne | ~90–100 °C | ABS résistant aux UV, extérieur |
| TPU | faible | très élevée | ~60–80 °C | flexible (Shore 85–98A) |
| PA / PA-CF | moyenne / élevée | très élevée | 80–150 °C | hygroscopique, sécher |
| PC | élevée | très élevée | ~110–130 °C | enceinte chaude |
| Résine standard | élevée | faible | ~50–60 °C | détail, fragile |
| Résine tough / ABS-like | moyenne | moyenne à bonne | ~50–70 °C | pièces fonctionnelles légères |
| Résine flexible / élastique | faible | élevée | — | joints, prototypes souples |
| Résine haute température | élevée | faible | 150 °C et plus | après post-cuisson spécifique |
Les propriétés des résines dépendent fortement du lavage et de la post-polymérisation.

## Choisir un matériau
Partir de l'usage : effort (statique, choc, fatigue), température, extérieur/UV, contact chimique ou alimentaire,
aspect, précision, flexibilité, budget, machines disponibles. Proposer 2–3 candidats en tableau (pour/contre,
disponibilité en stock, coût via `calculate_cost`). Pour une pièce porteuse, proposer `run_simulation` (compétence
simulation) avec les propriétés de la TDS.

## Stock et stockage
- Alerte stock bas (contexte de l'atelier) : proposer une commande ou `update_material_stock` après réception.
- Hygroscopiques (PA, PC, PETG, TPU, PVA) : boîte étanche + dessiccant, séchage avant usage (durée et température du
  fabricant). Résines : à l'abri de la lumière, 15–25 °C, agiter avant usage, vérifier la date de péremption.
- Créer une fiche : `create_material` (type, marque, contenance, prix, densité, propriétés connues).

## Alimentaire, médical, sécurité
Ne jamais affirmer qu'une pièce imprimée est « alimentaire » ou « biocompatible » : cela dépend du grade certifié,
de la machine (buse laiton au plomb), de la géométrie (bactéries dans les stries) et du post-traitement. Renvoyer
vers la certification du fabricant.
