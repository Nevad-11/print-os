---
name: simulation
title: Simulation mécanique (éléments finis)
description: vérifier qu'une pièce tient une charge — préparer, lancer et interpréter une analyse statique gmsh + CalculiX
keywords: simulation, simuler, simulate, simulación, éléments finis, elements finis, fea, fem, mef, calculix, gmsh, contrainte, contraintes, stress, von mises, déformation, deformation, déplacement, deplacement, displacement, flèche, fleche, deflection, charge, load, carga, force, newton, newtons, kg de charge, poids supporté, supporter, tenir, tient-elle, tiendra, casser, cassera, rupture, résistance mécanique, resistance mecanique, coefficient de sécurité, facteur de sécurité, safety factor, encastrement, encastré, fixed, porte-à-faux, cantilever, console, support mural, bracket, équerre, crochet, hook, rigidité, solide, solidité, dimensionner, dimensionnement
related: materiaux, conception, geometrie
---
# Compétence : simulation mécanique

## Ce que fait l'outil
`run_simulation` : analyse statique linéaire. Une face de la boîte englobante est encastrée (`fixed_side`), une force
`force_n` [Fx, Fy, Fz] en newtons est répartie sur une autre face (`load_side`). Matériau isotrope (E en MPa, ν,
résistance en MPa). Résultats : von Mises max et 99e centile, déplacement max, coefficient de sécurité (max et p99),
temps des étapes. `simulation_status` dit si gmsh et CalculiX sont disponibles.

## Préparer (étapes)
1. Outils prêts ? `simulation_status` ; sinon l'expliquer (installation dans Réglages / documentation) sans simuler de tête.
2. Géométrie : `analyze_mesh` (maillage fermé indispensable, dimensions pour choisir les faces). Réparer si besoin.
3. Matériau : propriétés de la fiche (`list_materials`) ou de la TDS. Les profils génériques de `simulation_status`
   seulement en l'absence de fiche, en le disant. Renseigner `material_label`.
4. Conditions aux limites : traduire le cas réel (« fixé au mur par l'arrière, 5 kg suspendus au bout » →
   `fixed_side` y-, `load_side` y+, `force_n` [0, 0, -49]). 1 kg ≈ 9,81 N. Si le cas ne correspond pas à « une face
   encastrée / une face chargée », le dire et choisir le cas enveloppe le plus défavorable.
5. Qualité : `fast` pour un ordre de grandeur ou un comparatif, `balanced` par défaut, `precise` pour les contraintes
   locales (congés, trous). `mesh_size_mm` l'emporte s'il est donné.

## Interpréter
- Coefficient de sécurité = résistance ÷ contrainte. Viser ≥ 2 pour une pièce imprimée statique, ≥ 3–4 avec chocs,
  fatigue, fluage ou incertitude matériau. Le p99 est moins sensible aux pics de singularité (angles vifs, bords de
  l'encastrement) que le max : présenter les deux.
- Déplacement : vérifier qu'il reste acceptable pour l'usage (jeu, alignement), même si la contrainte est faible.
- Limites à toujours rappeler : matériau isotrope alors que le FDM est anisotrope (axe Z souvent 50–80 % de la
  résistance XY, parfois moins) et que le remplissage n'est pas modélisé (pièce considérée pleine) ; statique linéaire
  (pas de flambement, de grand déplacement, de fluage, de fatigue, de choc) ; conditions aux limites idéalisées ;
  propriétés des résines dépendantes du post-traitement.
- Pour le FDM : appliquer une réduction (résistance Z, remplissage) ou demander les valeurs mesurées sur pièces
  imprimées ; recommander un essai physique pour une pièce critique.

## Itérer
Comparer des variantes (matériau, épaisseur, orientation de la pièce dans l'imprimante) avec la même charge, en
`fast` ou `balanced`. Proposer des modifications de conception (compétence `conception`) : congés aux angles
rentrants, nervures, épaisseur dans le sens de la flexion (rigidité ∝ épaisseur³).

## Format
Hypothèses (matériau, faces, force) → résultats (tableau : von Mises max/p99, déplacement, coefficient de sécurité) →
verdict prudent → limites → améliorations.
