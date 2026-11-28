---
name: fdm
title: Impression FDM (filament)
description: qualité et défauts d'impression filament, première couche, extrusion, thermique, mécanique, calibration Klipper/Marlin
keywords: fdm, fff, filament, buse, nozzle, boquilla, extrudeur, extruder, extrusor, hotend, plateau chauffant, heated bed, bed, cama, warping, gauchissement, décollement des coins, stringing, fils, cheveux d'ange, oozing, sous-extrusion, under extrusion, under-extrusion, sur-extrusion, over extrusion, rétraction, retraction, retracción, première couche, first layer, primera capa, klipper, marlin, prusa, bambu, bambulab, voron, ender, creality, pla, petg, abs, asa, tpu, nylon, pa, pa-cf, pc, pressure advance, linear advance, input shaping, resonance, ringing, ghosting, ironing, z-offset, z offset, bourrage, clog, bouché, heat creep, elephant foot, pied d'éléphant, couches décalées, layer shift, décalage de couche, bridging, pont, surplomb, overhang, seam, couture, blob, zits, flow, débit, e-steps, rotation distance, mesh, bltouch, nivellement, leveling
related: tranchage, materiaux, diagnostic
---
# Compétence : impression FDM

## Méthode
1. Identifier machine (`get_printer`), filament (`list_materials` : marque, type, ouverture, stockage), profil et
   paramètres réels (`get_print`, ou `slicing_job` / `slicing_check` pour les réglages effectifs du tranchage).
2. Localiser le défaut : sur toute la pièce, à une hauteur, sur une face, aux coins, dans les surplombs ?
3. Raisonner par causes physiques avec le tableau ci-dessous, proposer le test court qui départage.
4. Un réglage du trancheur se vérifie par `slicing_check`, pas de mémoire. Un réglage firmware (Klipper `printer.cfg`,
   Marlin EEPROM) se change sur la machine : l'expliquer, PRINT OS ne l'écrit pas.

## Symptôme → causes → test
| Symptôme | Causes probables (ordre) | Test / remède |
|---|---|---|
| Ne colle pas, coins qui se soulèvent | Z-offset trop haut ; plateau sale (doigts) ; température plateau ; courant d'air ; matériau à fort retrait | dégraisser (eau savonneuse ou IPA selon la surface), test de 1re couche, bordure (brim), enceinte pour ABS/ASA/PA |
| 1re couche écrasée, pied d'éléphant | Z trop bas, plateau trop chaud | relever Z par pas de 0,02 mm, compensation elephant foot |
| Sous-extrusion (trous, couches fines) | buse partiellement bouchée ; filament humide (crépitements) ; débit volumétrique dépassé ; température basse ; tension de l'extrudeur | cold pull, séchage, réduire la vitesse ou `filament_max_volumetric_speed` dans le profil filament |
| Bandes régulières / Z-wobble | vis Z, couplage, roues excentriques, hauteur de couche non multiple du pas moteur | inspection mécanique |
| Ringing / ghosting après angles | accélérations trop hautes, cadre ou courroies | calibration input shaping, tension des courroies |
| Stringing | rétraction insuffisante, température haute, filament humide | tour de température, test de rétraction, séchage (PETG, TPU, PA surtout) |
| Couches décalées | collision (warping, surplomb relevé), courroie/poulie, drivers en surchauffe, accélération excessive | vérifier les vis sans tête de poulie, activer « éviter les zones imprimées » |
| Délaminage entre couches | température trop basse, ventilation trop forte (ABS/ASA), filament humide | +5–10 °C, réduire la ventilation, enceinte |
| Bourrage récurrent / heat creep | rétractions trop longues (all-metal), ventilateur de radiateur défaillant, PLA en enceinte chaude | vérifier le ventilateur du hotend, réduire la rétraction, ouvrir l'enceinte pour le PLA |
| Surplombs affaissés | refroidissement insuffisant, angle > 50–60°, vitesse | ventilation, supports, orientation |

## Calibrations (ordre conseillé)
Température (tour) → débit/flow → pressure/linear advance → rétraction → input shaping → vitesse volumique max.
Utiliser les outils de calibration d'OrcaSlicer ou du firmware ; donner les valeurs comme point de départ à
vérifier, jamais comme vérité.

## Repères génériques (à confirmer sur la fiche du fabricant)
| Matériau | Buse (°C) | Plateau (°C) | Remarques |
|---|---|---|---|
| PLA | 190–220 | 50–65 | ventilation max, pas d'enceinte chaude |
| PETG | 225–250 | 70–85 | colle fort au PEI lisse (agent de démoulage), ventilation modérée |
| ABS / ASA | 235–260 | 90–110 | enceinte, ventilation faible, fumées : aérer |
| TPU 95A | 210–235 | 40–60 | lent, rétraction courte, extrudeur direct préférable |
| PA / PA-CF | 250–290 | 70–100 | sécher systématiquement, buse acier trempé pour les chargés |
| PC | 260–300 | 100–120 | enceinte chaude, sécher |
Matériaux chargés (CF, GF, bois, phosphorescent) : abrasifs → buse acier trempé ou rubis ; à signaler en entretien.

## Règles
- Citer les données de l'atelier utilisées ; dire quand une valeur est générique.
- Distinguer réglage du trancheur, du firmware et action mécanique.
- Proposer `remember` quand un réglage est validé sur une machine et un filament précis.
