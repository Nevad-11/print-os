# Plans, payment and licences

**No price is set and no payment code is active.** This page lists what exists, what is proposed, and what must be decided.

## In place

- Each organisation has a subscription row (`cloud.subscriptions`): plan and status.
- `backend/printos_cloud/plans.json` describes the plans: limits (workspaces, members, Bridges, printers, megabytes of files per workspace, sliced files of the queue included, messages to the assistant per month) and modules. Another file can be given with `PRINTOS_CLOUD_PLANS_FILE`, so changing an offer needs no code.
- Limits are checked by the server, in the transaction that adds something. An ended subscription falls back to the default plan: **nothing is deleted or locked, only additions are refused**.
- The names and figures in the file (Découverte 3 printers and 1 GB, Pro 20 and 20 GB, Entreprise unlimited printers and 200 GB) are **placeholders** to exercise the mechanism.

## Stripe: proposed integration (not built)

- **Checkout** to subscribe and the **customer portal** for cards, invoices and cancellation: no card number ever reaches PRINT OS, and the account pages already exist.
- Our plans stay the source of truth for rights; a Stripe price is linked to a plan by configuration. Stripe's *Entitlements* would do the same job outside our transactions, and would tie the limits to one supplier.
- **Webhooks** decide, not the page the customer returns to: signature verified, each event identifier recorded so it counts once, state read again from Stripe rather than trusted from the order of arrival. Events needed: `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `customer.subscription.updated`, `customer.subscription.deleted`.
- Keys in environment variables. The service must **refuse a live key** unless a separate setting allows it, so that a test environment cannot charge anyone.
- Tests: signature refused, same event twice, events in the wrong order, failed payment then recovery, downgrade below current use.

References: [subscriptions](https://docs.stripe.com/billing/subscriptions/build-subscriptions), [customer portal](https://docs.stripe.com/customer-management/integrate-customer-portal), [entitlements](https://docs.stripe.com/billing/entitlements).

**Tax and invoices.** VAT on digital services depends on the customer's country and status (consumer or business). In France, [electronic invoicing between businesses](https://www.economie.gouv.fr/tout-savoir-sur-la-facturation-electronique-pour-les-entreprises) applies: receiving since 1 September 2026, issuing from 1 September 2027 for small businesses, through an approved platform. An accountant should confirm how this combines with Stripe's invoices before the first sale.

## To decide

1. What is limited: printers is the clearest measure of value; storage and AI use cost real money. Storage has its limit; AI has one too, in messages per month: each workspace pays its own provider, so this one protects the service rather than a bill.
2. Whether a free plan exists, and whether it is permanent or a trial.
3. Prices, currency, monthly/yearly, tax included or not.
4. Whether the AI uses the customer's key (no cost for the service) or an included quota.

## Licences

A summary for the decision, not legal advice.

- PRINT OS is **GPL-3.0-or-later**. Selling it, or access to it, is allowed.
- **Running it as a service is not distributing it**: the GPL does not require giving the server's source to its users ([GNU FAQ](https://www.gnu.org/licenses/gpl-faq.html)). The AGPL would; PRINT OS is not under the AGPL.
- **What is delivered is distributed**: the desktop application, the Bridge, and the web interface's JavaScript sent to browsers. Their recipients have the rights of the GPL, source included. As these share the engine with the service, the simplest and most honest position is to keep the whole repository public, as today, and to sell hosting, support and convenience.
- **Closing part of the code** would need the agreement of every contributor, a clean separation, and no GPL component inside: gmsh and FFmpeg are GPL. Nothing in the present work depends on this.
- The service installs neither gmsh, nor FFmpeg, nor CalculiX, nor OrcaSlicer (`requirements-cloud.txt`). It adds `psycopg` (LGPL-3.0), compatible with the GPL.
- **OrcaSlicer is AGPL-3.0**: used as a separate program installed by the person. Offering it on our servers, modified, would oblige us to offer its modified source to users; another reason to leave slicing on the Bridge.
- The name and logo are not covered by the GPL: registering the trademark is the usual protection of an open-source service.
