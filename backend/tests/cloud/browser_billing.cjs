// A subscription in a real browser: choose, pay on the page of a stand-in for Stripe, come back, fail a payment, cancel.
// Run by test_browser.py: CLOUD=http://… STRIPE=http://… node browser_billing.cjs (SHOTS=folder keeps screenshots).
const { chromium } = require("playwright");
const path = require("path");
const fs = require("fs");
const { CLOUD, STRIPE, SHOTS, LOG } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  try {
    const context = await browser.newContext({ locale: "fr-FR", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: SHOTS ? 2 : 1 });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`error: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("Failed to load resource") && page.url().startsWith(CLOUD)) problems.push(`console: ${m.text()}`); });
    page.on("response", (r) => { if (r.url().startsWith(CLOUD) && r.status() >= 400 && r.status() !== 401) problems.push(`${r.status()} ${r.request().method()} ${r.url().split("?")[0]}`); });
    const shot = async (name) => { if (SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
    const call = async (method, url, data) => {
      const r = await context.request.fetch(url, { method, headers: HEADERS, data });
      if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
      return r.json();
    };
    await call("POST", `${CLOUD}/api/auth/signup`, { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call("GET", `${CLOUD}/api/me`)).organizations[0].id;
    await call("POST", `${CLOUD}/api/workspaces`, { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" });

    await page.goto(`${CLOUD}/#/settings`);
    await page.getByRole("button", { name: "Changer de formule…" }).click();
    await page.getByText("Mode test : Stripe simule les paiements, personne n'est débité.").waitFor();
    const pro = page.locator(".offers .card", { hasText: "Pro" });
    must((await pro.innerText()).replace(/[\s\u00a0\u202f]+/g, " ").includes("10,00 € par mois, taxes comprises"), "the price is the one of Stripe");
    must(new RegExp(`Imprimantes par espace\\s*${require("../../printos_cloud/plans.json").pro.limits.printers}\\b`).test(await pro.innerText()), "with what it allows");
    await shot("abonnement-choix");

    // the page of Stripe is left without paying: nothing changed
    await pro.getByRole("button", { name: "S'abonner" }).first().click();
    await page.getByText("Fake checkout").waitFor();
    must(page.url().startsWith(STRIPE), "the card is typed at Stripe");
    await page.goBack();
    await page.getByText("Découverte").first().waitFor();

    await page.goto(`${CLOUD}/#/settings/billing`);
    await page.locator(".offers .card", { hasText: "Pro" }).getByRole("button", { name: "S'abonner" }).first().click();
    await page.getByText("Pay nothing").click();
    await page.getByText("Prochaine échéance le").waitFor();
    must(await page.locator(".plan-name").innerText() === "Pro", "active on the way back, without waiting for the event");
    must(await page.locator(".offers").count() === 0 && !page.url().includes("paid"), "no second subscription to buy");
    await shot("abonnement-actif");
    await page.getByRole("tab", { name: "Espace" }).click();
    await page.locator(".card", { hasText: "Formule « Pro »" }).getByText(new RegExp(`/ ${require("../../printos_cloud/plans.json").pro.limits.printers}$`)).waitFor();
    console.log("ok the limits follow");

    // a payment fails: said on every page, to the person who can do something about it
    await call("POST", `${STRIPE}/test/past_due`);
    await page.goto(`${CLOUD}/#/dashboard`);
    await page.reload();
    await page.getByText("Le paiement de l'abonnement de « Ada » a échoué.").waitFor();
    await shot("abonnement-paiement-refuse");
    await page.getByRole("button", { name: "Voir l'abonnement" }).click();
    await page.getByText(/La formule reste active pendant que Stripe réessaie/).waitFor();
    await page.getByRole("button", { name: "Gérer l'abonnement" }).click();
    await page.getByText("Fake portal").waitFor();
    await call("POST", `${STRIPE}/test/active`);
    await call("POST", `${STRIPE}/test/ending`);
    await page.getByText("Back").click();
    await page.getByText(/La formule reste active jusqu'au/).waitFor();
    must(await page.getByText("Résilié").count() === 1, "cancelled, but paid until its end");

    await call("POST", `${STRIPE}/test/canceled`);
    await page.reload();
    await page.locator(".offers").waitFor();
    must(await page.locator(".plan-name").innerText() === "Découverte", "then the free plan again");
    must(await page.getByRole("button", { name: "Voir mes factures" }).count() === 1, "the invoices stay within reach");

    // bought again, then given up during the first days: refunded, by someone signed in
    const buy = async () => {
      await page.goto(`${CLOUD}/#/settings/billing`);
      await page.locator(".offers .card", { hasText: "Pro" }).getByRole("button", { name: "S'abonner" }).first().click();
      await page.getByText("Pay nothing").click();
      await page.getByText("Prochaine échéance le").waitFor();
    };
    must(await page.getByText("Vous avez 14 jours après l'achat pour changer d'avis").count() === 1, "the right to withdraw is said before buying");
    await buy();
    await shot("contrat-abonnement");
    await page.getByRole("link", { name: "Renoncer au contrat ici" }).click();
    must(await page.getByLabel("Nom").inputValue() === "Ada" && await page.getByLabel("E-mail pour l'accusé de réception").inputValue() === "ada@example.org", "what is known is filled in");
    await page.getByLabel("Nom").fill("Ada Lovelace");
    await page.getByRole("button", { name: "Continuer" }).click();
    await page.getByText("Votre rétractation").waitFor();
    await page.getByRole("button", { name: "Modifier" }).click();
    must(await page.getByLabel("Nom").inputValue() === "Ada Lovelace", "the summary can be changed");
    await page.getByRole("button", { name: "Continuer" }).click();
    await shot("contrat-retractation");
    await page.getByRole("button", { name: "Confirmer la rétractation" }).click();
    await page.getByText("Rétractation enregistrée").waitFor();
    must((await page.locator(".contract").innerText()).includes("10,00"), "refunded, and said so");
    await shot("contrat-recu");

    // bought once more, then ended by someone who lost the password
    await buy();
    await page.goto("about:blank");              // away first: a page left open reloads by itself when its session ends
    await context.clearCookies();
    await page.goto(`${CLOUD}/#/welcome`);
    await page.locator("footer").getByRole("link", { name: "Résilier votre contrat" }).click();
    await page.getByLabel("Adresse e-mail").fill("ada@example.org");
    await shot("contrat-lien");
    await page.getByRole("button", { name: "Recevoir le lien" }).click();
    await page.getByText("Si un contrat est en cours avec cette adresse").waitFor();
    let link;
    for (const end = Date.now() + 10000; !link && Date.now() < end; await page.waitForTimeout(200)) link = /#\/contract-end\?token=[\w-]+/.exec(fs.readFileSync(LOG, "utf8"))?.[0];
    await page.goto(`${CLOUD}/${link}`);
    await page.getByRole("button", { name: "Continuer" }).click();
    await page.getByRole("button", { name: "Notifier la résiliation" }).click();
    await page.getByText("Résiliation enregistrée").waitFor();
    console.log("ok ended without the password");
    await page.goto(`${CLOUD}/#/contract-end?login=1`);
    await page.getByLabel("Adresse e-mail").fill("ada@example.org");
    await page.getByLabel("Mot de passe", { exact: true }).fill("une phrase bien à moi");
    await page.getByRole("button", { name: "Se connecter" }).click();
    await page.getByText("Ce contrat est déjà résilié").waitFor();
    await page.getByRole("button", { name: "Retour à l'abonnement" }).click();
    await page.getByText(/La formule reste active jusqu'au/).waitFor();
    must(await page.getByRole("link", { name: "Résilier votre contrat" }).count() === 0, "ended once, not offered again");

    await page.setViewportSize({ width: 390, height: 844 });
    must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "fits a phone");
    await shot("abonnement-telephone");
    await page.getByRole("link", { name: "Renoncer au contrat ici" }).click();
    await page.getByRole("button", { name: "Continuer" }).waitFor();
    must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "so does the end of a contract");
    await shot("contrat-telephone");
    must(problems.length === 0, `no error in the page ${problems.join(" | ")}`);
  } finally { await browser.close(); }
})().catch((e) => { console.error(e.message); process.exit(1); });
