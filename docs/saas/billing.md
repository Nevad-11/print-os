# Plans, payment and licences

**No price is set and nobody can be charged.** Subscriptions work with the test mode of Stripe, once whoever runs the service gives it a test key; without one, nothing is offered. A live key is refused. This page says how it works, how to try it, and what must be decided.

## In place

- Each organisation has a subscription row (`cloud.subscriptions`): plan and status.
- `backend/printos_cloud/plans.json` describes the plans: limits (workspaces, members, Bridges, printers, megabytes of files per workspace, sliced files of the queue included, messages to the assistant per month) and modules. Another file can be given with `PRINTOS_CLOUD_PLANS_FILE`, so changing an offer needs no code.
- Limits are checked by the server, in the transaction that adds something. An ended subscription falls back to the default plan: **nothing is deleted or locked, only additions are refused**.
- The names and limits in the file are those of the [offer proposed](offer.md).

## Subscriptions through Stripe

`backend/printos_cloud/billing.py`; page: Settings › Subscription, for the people of the organisation who may manage it (owner, or the role `billing`).

- **Checkout** to subscribe and the **customer portal** for the card, the invoices and a change of plan: no card number ever reaches PRINT OS.
- **Our plans stay the source of truth** for rights. A Stripe price is worth a plan because the configuration says so (`PRINTOS_CLOUD_STRIPE_PRICES`), and amounts are read from Stripe: they are written nowhere here.
- **What an organisation has is only ever read from Stripe.** Neither the page a customer comes back to nor the content of an event is believed: both mean "look again". So events may arrive twice, late or in the wrong order. If one never arrives, an hourly check finds it (each customer at least every six hours).
- An event must be signed (`Stripe-Signature`, five minutes at most), and belong to the mode of the key. Its number is written down once it has been dealt with; if Stripe or the database did not answer, the service says so and Stripe sends it again.
- **One subscription per organisation**: Stripe is asked before a payment page opens, an older payment page still open is closed, and a plan granted by hand (`cloud.subscriptions`, no provider) is not sold a second time.
- Stripe learns an identifier of the organisation, neither its name nor an address: the person types what the invoice needs there.
- Deleting an account ends the subscriptions of the organisations that go with it, before anything is deleted; if Stripe does not answer, the account stays. There is no automatic refund, and the page says so (a withdrawal asked for before is refunded first). The customer record stays at Stripe, with the invoices the law asks to keep.

| Stripe says | The organisation has |
|---|---|
| `active`, `trialing` | its plan |
| `past_due` | its plan, and a notice on every page for those who can pay: Stripe is still trying |
| `unpaid`, `paused` | the default plan; to be settled on the portal, no second subscription |
| `canceled`, `incomplete`, `incomplete_expired` | the default plan |
| cancelled at the end of the period | its plan until then |

Going down never deletes nor locks anything: only additions are refused.

### Ending a contract

French law asks those who sell to consumers online for two functions. They are the pages `#/contract-end` and `#/contract-withdrawal` (`contracts.py`, `Contract.tsx`), linked from Settings › Subscription, the sign-in page and the foot of the welcome page, when the service sells.

| | Termination, "Résilier votre contrat" | Withdrawal, "Renoncer au contrat ici" |
|---|---|---|
| For | every organisation with a subscription, businesses included | organisations declared personal, during the 14 days |
| Steps | name, contract, e-mail; summary that can be changed; "Notifier la résiliation" | the same; "Confirmer la rétractation" |
| At Stripe | ends with the period paid; at once if nothing is paid any more | ends at once; every invoice refunded in full by a credit note |
| Then | acknowledgement on the page and by e-mail: content, date and time, number, end and effects | the same |

- **Who may**: the owner or the role `billing`, signed in. Whoever lost the password or the telephone asks for a link, sent to the address of the account only, valid one hour: it can show and end the contracts, nothing else. The answer is the same whether there is a contract or not.
- **What is asked counts from that moment.** It is written down (`cloud.contract_ends`) before Stripe is told. If Stripe does not answer, the page says so, and it is tried again every hour; so is an acknowledgement that did not leave. A refund whose answer is lost is not made twice: Stripe refuses to credit more than was paid.
- **18 days are accepted, not 14**: the period starts the day after, and is prolonged when it ends on a Sunday or a holiday. Nothing is kept for the days used.
- **A yearly renewal is announced** by e-mail about two months before, once, with the way to refuse it.
- An account that is deleted settles first what was asked.

**To be confirmed by a lawyer.** The official texts (Légifrance, economie.gouv.fr) refused to be read from where this was written. The rules come from pages about them: termination, decree 2023-417 ([INC](https://www.inc-conso.fr/content/vous-pouvez-resilier-votre-contrat-dabonnement-en-quelques-clics), [Seban](https://www.seban-associes.avocat.fr/?p=116650)); withdrawal, decree 2026-3 ([CCI Paris](https://www.entreprises.cci-paris-idf.fr/actualites/e-commerce-et-droit-de-retractation-une-nouvelle-obligation-pour-les-professionnels), [Avignon bar](https://consultation.avocat.fr/barreau-avignon/blog/capucine-david-pastre/article/2981684-e-commerce-le-bouton-de-retractation-devient-obligatoire-a-compter-du-19-juin-2026.html), [hlc.com](https://hlc.com/fr/publications/transposition-under-french-law-of-the-eu-mandatory-withdrawal-button-for-online-sales)). To ask: whether the step by e-mail is acceptable for someone signed out; the wording of the order button on Stripe's page; who counts as a business; the 18 days.

### Trying it

1. In a [sandbox](https://docs.stripe.com/sandboxes) of a Stripe account, create one product per plan with a recurring price, and set up the [customer portal](https://docs.stripe.com/customer-management/integrate-customer-portal) (which plans one may change to, cancellation at the end of the period).
2. Add a [webhook endpoint](https://docs.stripe.com/webhooks) towards `https://…/api/billing/webhook`, API version `2026-12-16.endive`, with `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `customer.deleted` and `customer.subscription.created`, `.updated`, `.deleted`, `.paused`, `.resumed`. On one's own computer: `stripe listen --forward-to 127.0.0.1:8790/api/billing/webhook`.
3. Fill in the three `PRINTOS_CLOUD_STRIPE_…` variables of [`.env`](../../deploy/cloud/.env.example). A restricted key is enough: write on customers, Checkout sessions, subscriptions and their schedules, invoices, credit notes and the portal, read on prices.
4. `python -m printos_cloud billing` shows the prices as Stripe gives them, and says whether the key charges anyone.

**Tried** against a stand-in that answers as the documentation of Stripe describes (`tests/cloud/fake_stripe.py`): `test_billing.py`, `test_contracts.py`, `test_subscription_in_a_browser`. **And with the real Stripe, in a sandbox** (`test_stripe_sandbox.py`, run by hand): prices read, payment page opened with the same amount, subscription active, change of plan paid on the portal, cancellation at the end of the period, end of the subscription, each real event taken in, then a contract ended and a withdrawal refunded from our own pages.

**Not tried yet**: a card typed on the payment page to the end (that test pays with Stripe's test card for servers), events sent by Stripe itself and signed with its own secret (the test fetches them and signs them), a payment that fails for real.

The payment page asks for the name, the address and the VAT number of a company, for the invoice, and charges in the currency shown here (Stripe would otherwise convert it for visitors from elsewhere).

**Real payments** need a live key **and** `PRINTOS_CLOUD_STRIPE_LIVE=true`, after the decisions below. Subscriptions made in test mode then end by themselves.

**Tax and invoices.** VAT on digital services depends on the customer's country and status (consumer or business). In France, [electronic invoicing between businesses](https://www.economie.gouv.fr/tout-savoir-sur-la-facturation-electronique-pour-les-entreprises) applies: receiving since 1 September 2026, issuing from 1 September 2027 for small businesses, through an approved platform. An accountant should confirm how this combines with Stripe's invoices before the first sale.

Nothing here computes a tax: [Stripe Tax](https://docs.stripe.com/tax) or a price that includes it is part of the decision, as are the seller's details and the numbering of the invoices, set in Stripe.

## To decide

The [offer proposed](offer.md) answers the first four; they stay to be confirmed.

1. What is limited: printers is the clearest measure of value; storage and AI use cost real money. Storage has its limit; AI has one too, in messages per month: each workspace pays its own provider, so this one protects the service rather than a bill.
2. Whether a free plan exists, and whether it is permanent or a trial.
3. Prices, currency, monthly/yearly, tax included or not.
4. Whether the AI uses the customer's key (no cost for the service) or an included quota.
5. How long Stripe insists after a failed payment, and whether it then cancels or leaves the subscription unpaid (Stripe's settings); whether a cancellation after the 14 days is refunded (today: no).

## Licences

A summary for the decision, not legal advice.

- PRINT OS is **GPL-3.0-or-later**. Selling it, or access to it, is allowed.
- **Running it as a service is not distributing it**: the GPL does not require giving the server's source to its users ([GNU FAQ](https://www.gnu.org/licenses/gpl-faq.html)). The AGPL would; PRINT OS is not under the AGPL.
- **What is delivered is distributed**: the desktop application, the Bridge, and the web interface's JavaScript sent to browsers. Their recipients have the rights of the GPL, source included. As these share the engine with the service, the simplest and most honest position is to keep the whole repository public, as today, and to sell hosting, support and convenience.
- **Closing part of the code** would need the agreement of every contributor, a clean separation, and no GPL component inside: gmsh and FFmpeg are GPL. Nothing in the present work depends on this.
- The service installs neither gmsh, nor FFmpeg, nor CalculiX, nor OrcaSlicer (`requirements-cloud.txt`). It adds `psycopg` (LGPL-3.0), compatible with the GPL.
- **OrcaSlicer is AGPL-3.0**: used as a separate program installed by the person. Offering it on our servers, modified, would oblige us to offer its modified source to users; another reason to leave slicing on the Bridge.
- The name and logo are not covered by the GPL: registering the trademark is the usual protection of an open-source service. **PRINTOS is registered by HP in the United States (5286911)**, for printing: choose another name before registering or selling anything.
