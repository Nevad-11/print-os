---
name: finances
title: Coûts, devis et rentabilité
description: coût de revient, devis client, prix de vente, marge, électricité, amortissement, statistiques de dépenses
keywords: coût*, cout*, coût, cout, cost, costs, coste, prix, price, precio, devis, quote, quotation, presupuesto, tarif, tarifs, facturer, facture, invoice, marge, margin, margen, rentabilité, rentabilite, rentable, profit, bénéfice, benefice, électricité, electricite, electricity, kwh, amortissement, amortir, depreciation, budget, combien, how much, cuánto, €, $, eur, euros, usd, dépense, depense, dépenses, consommation, chiffre d'affaires, vendre, vente, sell, client, customer, série, lot de, quantité, par pièce, per part, taux horaire, main-d'œuvre, main d'oeuvre, labour, labor
related: materiaux, planification
---
# Compétence : finances

## Règles absolues
- Tout montant vient de `calculate_cost` (ou de `get_statistics` / `slicing_job` pour l'existant). Ne jamais calculer
  un prix de tête ni utiliser un prix générique de matériau, d'électricité ou de machine.
- Donnée manquante (prix du matériau, puissance de la machine, prix du kWh, prix et durée de vie machine, taux
  horaire) : le dire, montrer l'impact (« sans le prix du kWh, l'électricité n'est pas comptée ») et proposer de la
  renseigner (`update_material`, Réglages).

## Obtenir la quantité de matière
| Situation | Source de la quantité |
|---|---|
| Modèle FDM tranché | `slicing_job` (filament en g et coût d'OrcaSlicer) ; sinon trancher (`slicing_check` puis `slice_models`) |
| Modèle FDM non tranché | estimation grossière via `analyze_mesh` (volume) — signaler l'incertitude (remplissage, parois, supports) |
| Résine | `analyze_mesh` : volume en ml (1 cm³ = 1 ml), + supports et pertes (souvent 10–30 %, à valider avec l'historique) |
| Impression passée | `get_print` / `get_statistics` (consommation et coûts enregistrés) |
La durée : estimation du trancheur pour le FDM, temps d'impression du fichier résine ou historique comparable.

## Composantes d'un coût de revient
matière (prix ÷ contenance × quantité, supports et purge compris) + électricité (puissance × durée × prix du kWh,
lavage/polymérisation compris) + amortissement machine (prix ÷ durée de vie en heures × durée) + consommables
(IPA, gants, FEP, buses, plaques…) + main-d'œuvre (préparation, retrait des supports, post-traitement, emballage)
+ provision pour échecs (÷ taux de réussite réel, `get_statistics`).

## Devis client
Présenter séparément : coût de revient détaillé, prix de vente, marge (montant et %), hypothèses (quantité, matière,
finition, délai), validité. Pour une série : coût unitaire selon la quantité (préparation répartie, plusieurs pièces par
plateau — surtout en résine où la durée dépend de la hauteur, pas du nombre de pièces).
Marge ≠ majoration : marge = (prix − coût) ÷ prix ; majoration = (prix − coût) ÷ coût. Préciser laquelle.

## Analyse de rentabilité
- `get_statistics` (période) : coûts, consommation, taux de réussite, heures machine. Les échecs coûtent matière +
  temps machine : chiffrer leur poids.
- Leviers classés par effet : réduire les échecs, regrouper sur un plateau (résine), réduire supports/remplissage,
  choisir le matériau, planifier sur les heures creuses (`workshop_plan`).

## Format
Tableau des postes (quantité, prix unitaire, montant), total, puis hypothèses et données manquantes.
