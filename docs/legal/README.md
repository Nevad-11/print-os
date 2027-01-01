# Legal texts: drafts

**In French, to be read by whoever runs the service, and by a lawyer before anything is sold.** They describe what PRINT OS Cloud does today; whoever runs the service is the only one who can publish them, under their own name.

| | For |
|---|---|
| [mentions-legales.md](mentions-legales.md) | Who publishes the site and who hosts it |
| [conditions.md](conditions.md) | Terms of use of the free trial, and of sale once it is opened ([to whom](../saas/offer.md#to-whom)) |
| [confidentialite.md](confidentialite.md) | Privacy notice (GDPR, articles 13 and 14) |
| [sous-traitance.md](sous-traitance.md) | Data-processing agreement for the workspaces (GDPR, article 28) |

What is between `[[ ]]` is filled in from `deploy/cloud/operator.toml` when the [public site](../saas/operations.md#a-first-server) is written, and what concerns a company, a sale or consumers appears only when that file says so. The site is refused while an answer is missing or `relus` is false.

When the code changes what is kept, sent or erased, these texts change with it. Their figures come from [operations.md](../saas/operations.md#what-is-kept-and-for-how-long), `deploy/cloud/backup.sh` and `backend/printos_cloud/plans.json`. The [CNIL](https://www.cnil.fr/fr/passer-laction/rgpd-exemples-de-mentions-dinformation) publishes examples of notices.
