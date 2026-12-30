// A subscription with the real Stripe, in a sandbox: price, change of plan, cancellation, end. Run by test_stripe_sandbox.py only.
const { chromium } = require("playwright");
const path = require("path");
const { CLOUD, PRICES, STRIPE_KEY, SHOTS, HTTPS_PROXY } = process.env;
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };
(async () => {
  const browser = await chromium.launch(HTTPS_PROXY ? { proxy: { server: HTTPS_PROXY, bypass: "127.0.0.1,localhost" } } : {});
  const page = await (await browser.newContext({ locale: "fr-FR", viewport: { width: 1280, height: 1100 } })).newPage();
  page.setDefaultTimeout(25000);
  const shot = (n) => SHOTS && page.screenshot({ path: path.join(SHOTS, `${n}.png`) });
  page.on("response", async (r) => { if (r.status() >= 400 && r.url().includes("stripe.com")) console.log("HTTP", r.status(), r.url().split("?")[0], (await r.text().catch(() => "")).replace(/\s+/g, " ").slice(0, 900)); });
  try {
    const call = async (m, u, data) => { const r = await page.context().request.fetch(CLOUD + u, { method: m, headers: HEADERS, data }); if (!r.ok()) throw new Error(`${u} ${r.status()} ${await r.text()}`); return r.json(); };
    await call("POST", "/api/auth/signup", { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call("GET", "/api/me")).organizations[0].id;
    await call("POST", "/api/workspaces", { organization_id: org, name: "Atelier", timezone: "Europe/Paris" });
    await page.goto(`${CLOUD}/#/settings/billing`);
    await page.locator(".offers .card").first().waitFor();
    console.log((await page.locator(".offers").innerText()).replace(/\s+/g, " "));
    await shot("1-offers");
    await page.locator(".offers .card", { hasText: "Pro" }).getByRole("button", { name: "S'abonner" }).first().click();
    await page.waitForURL(/checkout\.stripe\.com/);
    // the form is in a frame of Stripe, whose name changes
    let form;
    for (const end = Date.now() + 25000; !form && Date.now() < end; await page.waitForTimeout(300))
      for (const f of page.frames()) if (await f.locator("#linkAuthentication-emailInput, [name=linkAuthentication-emailInput]").count().catch(() => 0)) form = f;
    const field = (n) => form.locator(`[name="${n}"], [id="${n}"]`).first();
    const names = () => form.evaluate(() => [...document.querySelectorAll("input,select")].map((x) => (x.id || "") + "/" + (x.name || "") + "/" + (x.placeholder || "")).join(" "));
    await field("linkAuthentication-emailInput").fill("ada@example.org");
    await field("billingAddress-nameInput").fill("Ada Essai");
    await field("billingAddress-countryInput").selectOption("FR");
    await form.getByText("Carte bancaire").first().click();
    await form.getByText(/J.achète en tant qu.entreprise/).waitFor();
    await field("billingAddress-addressLine1Input").waitFor();
    const text = (await page.innerText("body")).replace(/\s+/g, " ");
    if (!text.includes("15,00 €")) throw new Error(`not the price shown: ${text}`);
    console.log("ok same price at Stripe, name, address and VAT number asked");
    await shot("2-checkout");

    // Paid with the test card meant for servers: where the network adds the secret key to what the browser sends too, Stripe refuses a typed one.
    const stripe = async (m, u, form) => { const r = await page.context().request.fetch(`https://api.stripe.com/v1${u}`, { method: m, headers: { Authorization: `Bearer ${STRIPE_KEY}` }, form }); const d = await r.json(); if (!r.ok()) throw new Error(`${u} ${JSON.stringify(d.error)}`); return d; };
    const customer = (await stripe("GET", "/customers?limit=5")).data.find((c) => c.metadata.organization_id === org).id;
    const card = (await stripe("POST", "/payment_methods/pm_card_visa/attach", { customer })).id;
    const sub = await stripe("POST", "/subscriptions", { customer, default_payment_method: card, "items[0][price]": PRICES.split(",")[0].split("=")[1], "metadata[organization_id]": org });
    console.log("ok subscription at Stripe", sub.status);
    await page.goto(`${CLOUD}/#/settings/billing?paid=1`);
    await page.reload();
    await page.getByText("Prochaine échéance le").waitFor();
    console.log("PAID", await page.locator(".plan-name").innerText());
    await shot("3-active");
    await page.getByRole("button", { name: "Gérer l'abonnement" }).click();
    await page.waitForURL(/billing\.stripe\.com/);
    const portal = async (...steps) => {
      await page.locator("a, button", { hasText: "PRINT OS Cloud" }).or(page.getByText(/PRINT OS Cloud (Pro|Entreprise)/)).first().click();
      for (const s of steps) await page.getByRole("button", { name: s }).or(page.getByRole("link", { name: s })).first().click();
      await page.waitForTimeout(4000);
    };
    const see = (n) => shot(n).then(async () => console.log("PAGE", n, (await page.innerText("body")).replace(/\s+/g, " ").slice(140, 900)));

    // another plan, on the page of Stripe
    await portal(/^Modifier l.offre$/, /Sélectionner/);
    await see("4-change");
    await page.getByRole("button", { name: /Confirmer/ }).first().click();
    await page.waitForTimeout(6000);
    await see("5-changed");
    await page.goto(`${CLOUD}/#/settings/billing?back=1`);
    await page.locator(".plan-name", { hasText: "Entreprise" }).waitFor();
    console.log("ok changed for Entreprise");
    await shot("6-entreprise");

    // cancelled at the end of the period: kept until then
    await page.getByRole("button", { name: "Gérer l'abonnement" }).click();
    await page.waitForURL(/billing\.stripe\.com/);
    await portal(/^Résilier l.offre$/);
    await see("7-cancel");
    await page.getByRole("button", { name: /Résilier l.offre/ }).last().click();
    await page.waitForTimeout(5000);
    await see("8-cancelled");
    await page.goto(`${CLOUD}/#/settings/billing?back=1`);
    await page.getByText(/La formule reste active jusqu'au/).waitFor();
    console.log("ok cancelled, but paid until its end");
    await shot("9-ending");

    // ended: the free plan again, told by the event alone
    await stripe("DELETE", `/subscriptions/${sub.id}`);
    for (const end = Date.now() + 15000; (await call("GET", `/api/organizations/${org}/billing`)).managed;) { if (Date.now() > end) throw new Error("the end was not taken in"); await page.waitForTimeout(500); }
    console.log("ok ended, told by Stripe's own event");

    // a new one, ended from our own page this time, then given up: refunded
    await stripe("POST", "/subscriptions", { customer, default_payment_method: card, "items[0][price]": PRICES.split(",")[1].split("=")[1], "metadata[organization_id]": org });
    await call("POST", `/api/organizations/${org}/billing/refresh`);
    const end = async (from, to, button, done) => {
      await page.goto(`${CLOUD}/#/settings/billing`);
      await page.reload();
      await page.getByRole("link", { name: from }).click();
      await page.getByRole("button", { name: "Continuer" }).click();
      await page.getByRole("button", { name: button }).click();
      await page.getByText(done).waitFor();
      await shot(to);
      return (await page.locator(".contract").innerText()).replace(/\s+/g, " ");
    };
    console.log("ok", await end("Résilier votre contrat", "10-ended-here", "Notifier la résiliation", "Résiliation enregistrée"));
    if (!(await stripe("GET", `/subscriptions?customer=${customer}`)).data[0].cancel_at_period_end) throw new Error("not ended at Stripe");
    console.log("ok", await end("Renoncer au contrat ici", "11-withdrawn-here", "Confirmer la rétractation", "Rétractation enregistrée"));
    const back = (await stripe("GET", `/credit_notes?customer=${customer}`)).data;
    if (back.length !== 1 || !back[0].refunds.length || (await stripe("GET", `/subscriptions?customer=${customer}&status=active`)).data.length) throw new Error(`not refunded: ${JSON.stringify(back)}`);
    console.log("ok refunded at Stripe:", back[0].total, back[0].currency);
  } catch (e) { await shot("failed"); throw e; } finally { await browser.close(); }
})().catch((e) => { console.error(e.message); process.exit(1); });
