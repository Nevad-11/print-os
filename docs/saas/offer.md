# The offer proposed

**A proposal, not a sale.** The limits below are those of `backend/printos_cloud/plans.json`; the prices are written here only, and exist in no Stripe account. Nobody can be charged ([how payment works](billing.md)).

| | Découverte | Pro | Entreprise |
|---|---|---|---|
| Price, before tax | free, without end | **€15 a month** or €150 a year | **€39 a month** or €390 a year |
| Printers per workspace | 3 | 15 | 50 |
| Workspaces | 1 | 1 | 3 |
| Members | 2 | 5 | 25 |
| Bridges per workspace | 1 | 2 | 5 |
| Files per workspace | 1 GB | 20 GB | 100 GB |
| Messages to the assistant a month | 100 | 2,000 | 10,000 |
| Functions | all | all | all |

Beyond: a plan of its own, in the same file.

## Why these

- **Every function in every plan.** What is paid for is the size of the workshop. The desktop application stays free and complete.
- **Printers first**, the clearest measure of what the service is worth to someone; then what costs money (files).
- **Nothing unlimited.** The former file gave Entreprise any number of workspaces of 200 GB each for one price.
- **One free organisation besides one's own**, checked by the server: otherwise ten organisations would be ten times the free plan.
- **The assistant uses the workspace's own key**, or a model in the workshop: it costs the service nothing, and the limit only protects it.

## The market, read on 28 December 2026

| | Free | Paid |
|---|---|---|
| [SimplyPrint](https://simplyprint.io/features/comparison.md) | 2 printers, 1 user, 1 GB | [Print Farm](https://simplyprint.io/pricing/print-farm.md): $39.99 a month (€39.99 on the same page), 10 printers, 2 users, 25 GB each; $3 to $4 per printer more |
| [Obico](https://www.obico.io/docs/user-guides/upgrade-to-pro) | 1 printer | $8.99 a month, $6.99 by the year, 1 printer; about $2 per printer more |
| [OctoEverywhere](https://octoeverywhere.com/pricing) | 3 printers | $3.99 a month, 5 printers; $1 per printer more |
| [Printago](https://www.printago.io/pricing) | 1 job at a time, any number of printers | per simultaneous job; the amount is not on the page |

Pro is therefore about €1 per printer when full, under the tools for print farms and near those that only watch. A new service without references cannot ask for more.

## What it costs

| | Assumption | Pro, full | Entreprise, full |
|---|---|---|---|
| Server | €40 a month for 300 printers at work, the figure of the [load test](operations.md#how-much-one-server-holds). Deliberately high: the server chosen for the start costs €8.49 before tax (OVHcloud VPS-2, public catalogue of 30 December 2026), and has not been measured | €2.00 | €20.00 |
| Files and their backup | €0.009 per GB and month, twice ([Bitdoze](https://www.bitdoze.com/hetzner-cloud-cost-optimized-plans/), to be checked with the host) | €0.36 | €5.40 |
| Payment | 2.8% + €0.25 of the price with 20% VAT, the dearer European card ([Stripe](https://stripe.com/fr/pricing)); subscription tools not included | €0.75 | €1.56 |
| **Left, before tax and work** | | **€11.89** | **€12.04** |

A free workspace at full use costs about €0.42 a month and brings nothing: that is the figure to watch. Cameras are not counted: their cost is the bandwidth of the host, and no measure of it exists yet.

## To whom

**Professionals first.** Selling to consumers in France asks for two things, which the service now has ([how](billing.md#ending-a-contract)):

- [ending a subscription in three clicks](https://www.economie.gouv.fr/dgccrf/actualites/resilier-ses-contrats-conclus-sur-internet-est-desormais-plus-facile), found without looking for it, signed in or not;
- since 19 June 2026, [withdrawing online](https://www.vogel-vogel.com/wp-content/uploads/2026/01/20260219-Article-VV-Droit-de-retractation.pdf) during the legal period, with an acknowledgement.

The free plan is open to everybody. Both functions, the price with tax and the terms of sale are to be read by a lawyer before a consumer pays.

## Before the first euro

1. Three to five workshops on the free plan for a month, with their real printers.
2. Their opinion on the price, then the final figures.
3. The accountant's opinion on VAT and electronic invoices; the [legal texts](../legal/README.md) read by a lawyer.
4. The products made in Stripe, `PRINTOS_CLOUD_STRIPE_PRICES`, and an explicit decision to charge.
