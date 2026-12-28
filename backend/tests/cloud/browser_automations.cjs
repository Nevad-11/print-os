// Automations of PRINT OS Cloud in a real browser: a scenario that writes to the members with its report, a refused webhook,
// the personal choice about e-mails, and what someone who may only look sees.
// Run by test_browser.py: URL=http://… LOG=file of the service (its e-mails are written there) node browser_automations.cjs
// (SHOTS=folder keeps screenshots).
const { chromium, devices } = require("playwright");
const fs = require("fs");
const path = require("path");
const { URL: BASE, LOG, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  const expected = new Set();          // refusals this test asks for
  const open = async (name, context) => {
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    page.on("pageerror", (e) => problems.push(`${name} error: ${e.message}`));
    page.on("response", (r) => { const k = `${r.status()} ${r.request().method()} ${r.url().split("?")[0].replace(/.*\/api\/(w\/[^/]+)?/, "")}`; if (r.status() >= 400 && r.status() !== 401 && !expected.has(k)) problems.push(`${name} ${k}`); });
    return page;
  };
  const view = { locale: "fr-FR", viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 };
  const shown = (p) => p.locator(".page-slot:not([hidden])");
  const shot = async (page, name) => { if (SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
  const call = async (context, method, url, data) => {
    const r = await context.request.fetch(BASE + url, { method, headers: HEADERS, data });
    if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
    return r.json();
  };
  const until = async (what, check) => {
    for (let i = 0; i < 100; i++) { if (await check()) { console.log(`ok ${what}`); return; } await new Promise((r) => setTimeout(r, 200)); }
    throw new Error(`did not happen in time: ${what}`);
  };
  const mails = () => fs.readFileSync(LOG, "utf-8");
  const token = async (address, kind) => {
    let m;
    await until(`e-mail for ${address}`, () => (m = [...mails().matchAll(new RegExp(`To: ${address}\\n[^]*?#/${kind}\\?token=([\\w-]+)`, "g"))].pop()));
    return m[1];
  };
  try {
    const context = await browser.newContext(view);
    await call(context, "POST", "/api/auth/signup", { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call(context, "GET", "/api/me")).organizations[0].id;
    const ws = "/api/w/" + (await call(context, "POST", "/api/workspaces", { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" })).id;
    await call(context, "POST", `${ws}/materials`, { kind: "filament", name: "PETG noir", brand: "Prusament", quantity: 120, low_stock_threshold: 200 });

    const web = await open("ada", context);
    await web.goto(`${BASE}/#/dashboard`);
    await web.locator(".nav").getByRole("link", { name: "Automatisations" }).click();
    const page = shown(web), modal = web.locator(".page-slot:not([hidden]) .modal");
    await page.getByText("Alerte d'échec d'impression").waitFor();
    must(await page.getByText("Les scénarios s'exécutent même quand cette page est fermée").isVisible(), "says that scenarios run without this page");
    must(await page.getByText("Bridge hors ligne", { exact: true }).count() === 1 && await page.getByText("Sauvegarde quotidienne").count() === 0, "scenarios of the service, not of a computer");
    await shot(web, "automations-list");

    // a scenario that writes, with its report
    await page.getByRole("button", { name: "Nouveau scénario" }).click();
    await modal.getByLabel("Nom", { exact: true }).fill("Commande du lundi");
    await modal.getByLabel(/^Événement/).selectOption("stock.low");
    await modal.locator(".card").first().getByRole("button").click();                     // the notification put there by default
    const add = modal.locator("select", { has: web.locator("option", { hasText: "+ Ajouter une action" }) });
    must(await add.locator("option", { hasText: "Sauvegarde" }).count() === 0, "no action that needs a computer");
    await add.selectOption("report");
    await add.selectOption("email");
    await modal.getByText("ne reçoit rien : adresse à confirmer ou e-mails refusés").waitFor();
    console.log("ok says that Ada cannot be written to yet");
    await modal.getByLabel(/^Objet/).fill("À commander : {name}");
    await modal.getByLabel(/^Message/).fill("Le détail est dans le rapport joint.");
    await modal.getByLabel(/^Ada/).check();
    await shot(web, "automations-form");
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    const line = page.locator(".list-item", { hasText: "Commande du lundi" });
    await line.waitFor();
    const menu = async (item) => { await line.getByRole("button").last().click(); await web.getByRole("menuitem", { name: item }).click(); };
    await menu("Tester maintenant");
    await web.locator(".toast", { hasText: /Le scénario a échoué.*personne à qui écrire/ }).waitFor();
    console.log("ok nobody confirmed an address: said, not hidden");

    await call(context, "POST", "/api/auth/verify", { token: await token("ada@example.org", "verify") });
    await menu("Tester maintenant");
    await until("the message leaves, and the page follows by itself", async () => (await line.locator(".badge").textContent()) === "OK");
    const sent = mails();
    must(sent.includes("Subject: À commander : ") && sent.includes("Le détail est dans le rapport joint.") && sent.includes("« Commande du lundi » de l'espace « Atelier du port »"), "the e-mail says what sent it");
    await menu("Historique");
    await modal.getByText("e-mail à 1 membre(s)").waitFor();
    must((await modal.locator(".list-item").count()) === 2, "history of the scenario");
    await shot(web, "automations-history");
    await web.keyboard.press("Escape");

    // the report, from its notification
    await web.locator(".nav").getByRole("link", { name: "Notifications" }).click();
    const [report] = await Promise.all([context.waitForEvent("page"), shown(web).getByText("Ouvrir le rapport").first().click()]);
    await report.getByText("Prusament PETG noir").or(report.getByText("PETG noir")).first().waitFor();
    must(await report.evaluate(() => getComputedStyle(document.querySelector("table")).borderCollapse) === "collapse", "the report keeps its layout");
    must(await report.evaluate(() => { try { return document.cookie === "" && window.origin === "null"; } catch { return true; } }), "and is kept apart from the service");
    await shot(report, "automations-report");
    await report.close();

    // a webhook towards the network of the service
    await web.locator(".nav").getByRole("link", { name: "Automatisations" }).click();
    await page.getByRole("heading", { name: "Automatisations" }).waitFor();                // the notifications name the scenario too
    await line.click();
    await add.selectOption("webhook");
    await modal.getByLabel(/^URL/).fill("https://169.254.169.254/latest/meta-data");
    expected.add(`400 PATCH /automations/${(await call(context, "GET", `${ws}/automations`)).items.find((x) => x.name === "Commande du lundi").id}`);
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    await web.locator(".toast", { hasText: "un webhook n'appelle que des serveurs joignables depuis Internet" }).waitFor();
    console.log("ok a webhook towards the inside is refused, with the reason");
    await modal.getByLabel(/^URL/).fill("https://hooks.example.com/services/cle-secrete");
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    await modal.waitFor({ state: "detached" });

    // no more of them, from the e-mail alone, in a browser where nobody is signed in
    const [, refusal] = [...sent.matchAll(/\/#\/refuse\?token=([\w-]+)/g)].pop();
    const stranger = await browser.newContext(view), reader = await open("reader", stranger);
    await reader.goto(`${BASE}/api/emails/refuse/${refusal}`);                               // the address given to mailboxes, opened by hand
    await reader.getByRole("heading", { name: "Ne plus recevoir ces e-mails" }).waitFor();
    must((await call(context, "GET", `${ws}/cloud`)).emails === true, "opening the link is not enough");
    await reader.getByRole("button", { name: "Ne plus les recevoir" }).click();
    await reader.getByText("Vous ne recevrez plus les e-mails de « Atelier du port »").waitFor();
    must((await call(context, "GET", `${ws}/cloud`)).emails === false, "refused without signing in");
    await shot(reader, "automations-refused");
    await stranger.close();
    await call(context, "PUT", `${ws}/cloud/emails`, { receive: true });

    // someone who may only look
    await call(context, "POST", `${ws}/cloud/invitations`, { email: "bob@example.org", role: "viewer" });
    const other = await browser.newContext(view);
    await call(other, "POST", "/api/auth/signup", { email: "bob@example.org", password: "une autre phrase à moi", name: "Bob" });
    await call(other, "POST", "/api/invitations/accept", { token: await token("bob@example.org", "invitation") });
    const bob = await open("bob", other);
    await bob.goto(`${BASE}/#/automations`);
    const his = shown(bob).locator(".list-item", { hasText: "Commande du lundi" });
    await his.waitFor();
    must(await shown(bob).getByRole("button", { name: "Nouveau scénario" }).count() === 0 && await his.locator("input").isDisabled(), "Bob can only look");
    await his.click();
    await shown(bob).locator(".modal").getByText("Historique — Commande du lundi").waitFor();
    must(!(await bob.content()).includes("cle-secrete"), "without the key of the webhook");

    // my own choice about e-mails
    await web.goto(`${BASE}/#/settings/space`);
    const choice = shown(web).getByLabel("Recevoir les e-mails des automatisations de cet espace");
    await until("e-mails are received unless refused", () => choice.isChecked());
    await choice.click();
    await web.locator(".toast", { hasText: "Vous ne recevrez plus les e-mails de cet espace" }).waitFor();
    await until("refused", async () => !(await choice.isChecked()));
    await shot(web, "automations-refusal");
    await web.goto(`${BASE}/#/settings/security`);
    await shown(web).getByText("Automatisation modifiée").waitFor();
    must(await shown(web).getByText("https://hooks.example.com/…").first().isVisible(), "the security log says where scenarios write");

    // on a phone
    const phone = await browser.newContext({ ...devices["iPhone 13"], locale: "fr-FR", storageState: await context.storageState() });
    const small = await open("phone", phone);
    await small.goto(`${BASE}/#/automations`);
    await shown(small).getByText("Commande du lundi").click();
    await small.locator(".modal").getByLabel("Objet").waitFor();
    must(await small.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "fits on a phone");
    await shot(small, "automations-phone");
    must(problems.length === 0, `no error in the browser ${problems.join(" | ")}`);
  } catch (e) {
    console.error(String(e), problems.join("\n"));
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `fail-${i}.png`) }).catch(() => {});
    process.exitCode = 1;
  }
  await browser.close();
})();
