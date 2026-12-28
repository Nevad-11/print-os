// The AI assistant of a workspace in a real browser: its settings, a question with a file, an action to confirm, an answer that
// comes while another page is open, and what the other members see of it.
// Run by test_browser.py: URL=http://… LOG=file of the service MODEL=http://…/v1 (a fake model whose answers are ready)
// node browser_assistant.cjs (SHOTS=folder keeps screenshots).
const { chromium, devices } = require("playwright");
const fs = require("fs");
const path = require("path");
const { URL: BASE, LOG, MODEL, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };
const KEY = "sk-cle-tres-secrete-4242";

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
  const token = async (address, kind) => {
    let m;
    await until(`e-mail for ${address}`, () => (m = [...fs.readFileSync(LOG, "utf-8").matchAll(new RegExp(`To: ${address}\\n[^]*?#/${kind}\\?token=([\\w-]+)`, "g"))].pop()));
    return m[1];
  };
  try {
    const context = await browser.newContext(view);
    await call(context, "POST", "/api/auth/signup", { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call(context, "GET", "/api/me")).organizations[0].id;
    const ws = "/api/w/" + (await call(context, "POST", "/api/workspaces", { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" })).id;
    const petg = await call(context, "POST", `${ws}/materials`, { kind: "filament", name: "PETG noir", brand: "Prusament", quantity: 120, low_stock_threshold: 200 });

    // nothing is ready: said, with the way to the settings
    const web = await open("ada", context);
    await web.goto(`${BASE}/#/dashboard`);
    await web.locator(".nav").getByRole("link", { name: "Assistant IA" }).click();
    const page = shown(web);
    await page.getByText("Aucun fournisseur d'IA n'est prêt").waitFor();
    await page.getByRole("link", { name: "Configurer" }).click();
    await page.getByText("L'assistant utilise le compte de l'espace chez le fournisseur choisi, à ses frais.").waitFor();
    must(!/trousseau|Ollama|localhost/.test(await page.innerText()), "no word about a computer's keychain or a local server");

    // a server of our own, and its key
    await page.getByRole("button", { name: "Ajouter un fournisseur" }).click();
    const card = page.locator(".card", { has: web.getByLabel("Clé API") }).last();
    must(await page.getByLabel(/^URL de base/).count() === 1, "an address only for a server of our own");
    await card.getByLabel("Nom affiché").fill("Serveur de l'atelier");
    await card.getByLabel(/^URL de base/).fill("https://ada:motdepasse@ai.example.org/v1");
    await card.getByLabel(/^Clé API/).fill(KEY);
    expected.add("400 PUT /settings/ai");
    await card.getByRole("button", { name: "Enregistrer" }).click();
    await web.locator(".toast", { hasText: "Adresse du serveur refusée" }).waitFor();
    console.log("ok an address with a password in it is refused, with the reason");
    await card.getByLabel(/^URL de base/).fill(MODEL);
    await card.getByRole("button", { name: "Enregistrer" }).click();
    await card.getByText("Une clé est enregistrée.").waitFor();
    must(!(await web.content()).includes(KEY) && await card.getByLabel(/^Clé API/).inputValue() === "", "the key is not kept on the page");
    await card.getByRole("button", { name: "Lister" }).click();
    await web.locator(".toast", { hasText: "1 modèle disponible" }).waitFor();
    await card.getByLabel(/^Modèle/).fill("small");
    await page.getByLabel("Fournisseur par défaut").selectOption({ label: "Serveur de l'atelier" });
    await page.getByLabel(/^Plafond de jetons par mois/).fill("200000");
    await card.getByRole("button", { name: "Tester la connexion" }).click();
    await card.getByText(/^OK — small/).waitFor();
    await shot(web, "assistant-reglages");

    // or the models of a computer of the workshop: no address nor key to give, and it says who has to allow it
    await page.getByRole("button", { name: "Ajouter un fournisseur" }).click();
    const own = page.locator(".card", { has: web.getByLabel("Nom affiché") }).last();
    await own.getByLabel("Nom affiché").fill("Ordinateur du garage");
    await own.getByLabel("Type").selectOption({ label: "Modèles d'un ordinateur de l'atelier" });
    must(await own.getByLabel(/^Clé API/).count() === 0 && await own.getByLabel(/^URL de base/).count() === 0, "neither address nor key for the computers of the workshop");
    await own.getByText("et à aucun fournisseur").waitFor();
    await own.getByLabel(/^Modèle/).fill("small");
    await own.getByRole("button", { name: "Tester la connexion" }).click();
    await own.getByText("Aucun ordinateur de l'atelier ne prête ses modèles d'IA").waitFor();
    await own.scrollIntoViewIfNeeded();
    await shot(web, "assistant-atelier");
    await own.locator(".btn.ghost").click();
    await page.getByRole("button", { name: "Enregistrer la configuration" }).click();
    await web.locator(".toast", { hasText: "Configuration IA enregistrée" }).waitFor();

    // a question with a file, a tool that reads, an action to confirm
    await web.locator(".nav").getByRole("link", { name: "Assistant IA" }).click();
    await page.getByRole("button", { name: "Nouvelle", exact: true }).click();
    await page.getByText("Vos conversations ne sont visibles que par vous.").waitFor();
    await page.getByText("Aucun fournisseur d'IA n'est prêt").waitFor({ state: "detached" });
    must(await page.getByLabel("Fournisseur IA").evaluate((x) => x.selectedOptions[0].textContent) === "Serveur de l'atelier — small", "the page knows what was set meanwhile");
    await page.locator("input[type=file]").setInputFiles({ name: "bon-de-livraison.txt", mimeType: "text/plain", buffer: Buffer.from("PETG noir : 1 bobine de 1 kg") });
    await page.locator(".composer .chip", { hasText: "bon-de-livraison.txt" }).waitFor();
    await page.getByRole("textbox").last().fill("J'ai reçu cette livraison, mets le stock à jour");
    await page.getByRole("button", { name: "Envoyer" }).click();
    const confirm = page.locator(".confirm-card");
    await confirm.getByText("Confirmation requise").waitFor();
    must(await page.locator(".msg.tool", { hasText: "Lecture de l'inventaire" }).count() === 1, "the page follows each step");
    must((await call(context, "GET", `${ws}/materials/${petg.id}`)).quantity === 120, "nothing done before the confirmation");
    must(await page.getByRole("textbox").last().isDisabled(), "no other message before the decision");
    await shot(web, "assistant-confirmation");
    await confirm.getByRole("button", { name: "Valider la sélection" }).click();
    await page.locator(".msg.assistant", { hasText: "Le stock est à jour" }).waitFor();
    must((await call(context, "GET", `${ws}/materials/${petg.id}`)).quantity === 1120, "done once confirmed");
    await page.locator(".chat-list .item", { hasText: "J'ai reçu cette livraison" }).waitFor();
    await shot(web, "assistant-conversation");

    // an answer that takes its time: it goes on without this page
    await page.getByRole("textbox").last().fill("Que me conseilles-tu ? lentement");
    await page.getByRole("button", { name: "Envoyer" }).click();
    await page.getByText("L'assistant travaille…").waitFor();
    const at = web.url();
    await web.goto("about:blank");
    await web.goto(at);
    await page.getByText("L'assistant travaille…").waitFor();
    must(await page.getByText("La réponse a été interrompue").count() === 0, "still under way, not interrupted");
    await page.locator(".msg.assistant", { hasText: "Commandez du PLA" }).waitFor();
    console.log("ok the answer arrives by itself on a page opened meanwhile");

    // an operator uses it, without the settings nor the conversations of Ada; someone who may only look does not have it
    await call(context, "POST", `${ws}/cloud/invitations`, { email: "bob@example.org", role: "operator" });
    const other = await browser.newContext(view);
    await call(other, "POST", "/api/auth/signup", { email: "bob@example.org", password: "une autre phrase à moi", name: "Bob" });
    await call(other, "POST", "/api/invitations/accept", { token: await token("bob@example.org", "invitation") });
    const bob = await open("bob", other);
    expected.add(`404 GET /assistant/conversations/${at.split("/").pop()}`);
    await bob.goto(at);
    await shown(bob).getByText("Aucune conversation.").waitFor();
    must(!(await bob.content()).includes("livraison"), "Bob does not see the conversation of Ada");
    await bob.goto(`${BASE}/#/settings/space`);
    await shown(bob).getByRole("tab", { name: "Coûts" }).waitFor();
    must(await shown(bob).getByRole("tab", { name: "Intelligence artificielle" }).count() === 0, "nor the settings of the assistant");
    await call(context, "PATCH", `${ws}/cloud/members/${(await call(other, "GET", "/api/me")).user.id}`, { role: "viewer" });
    await bob.goto("about:blank");
    await bob.goto(at);
    await bob.locator(".nav").getByRole("link", { name: "Imprimantes" }).waitFor();
    must(await bob.locator(".nav").getByRole("link", { name: "Assistant IA" }).count() === 0 && await bob.locator(".chat").count() === 0, "no assistant for someone who may only look");

    // what it cost, by person, without what was said
    await web.goto(`${BASE}/#/settings/ai`);
    const month = page.locator(".card", { hasText: "Ce mois-ci" });
    await month.getByRole("cell", { name: "Ada" }).waitFor();
    must(/2 \/ /.test(await month.innerText()), "two messages this month");
    await shot(web, "assistant-usage");
    await web.goto(`${BASE}/#/settings/security`);
    await page.getByText("Clé d'IA enregistrée").first().waitFor();

    // on a phone: the list, then the conversation
    const phone = await open("phone", await browser.newContext({ ...devices["Pixel 7"], locale: "fr-FR", storageState: await context.storageState() }));
    await phone.goto(`${BASE}/#/assistant`);
    await shown(phone).locator(".chat-list .item").first().click();
    await shown(phone).locator(".msg.assistant", { hasText: "Commandez du PLA" }).waitFor();
    must(await shown(phone).locator(".chat-list").isHidden() && await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "one thing at a time on a phone");
    await shot(phone, "assistant-telephone");
    await shown(phone).getByRole("button", { name: "Conversations" }).click();
    await shown(phone).locator(".chat-list .item").first().waitFor();
    await shot(phone, "assistant-telephone-liste");

    // deleted, with its file
    expected.add(`404 GET /assistant/conversations/${at.split("/").pop()}`);
    await web.goto(at);
    await page.getByRole("button", { name: "Supprimer" }).click();
    await web.locator(".modal").getByRole("button", { name: "Supprimer" }).click();
    await page.getByText("Aucune conversation.").waitFor();
    must((await call(context, "GET", `${ws}/assistant/conversations`)).length === 0, "deleted");
    await shown(phone).getByText("Aucune conversation.").waitFor();
    console.log("ok and the phone follows");
    must(problems.length === 0, `no error on the pages${problems.length ? ": " + problems.join(" | ") : ""}`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${i}-${Date.now()}.png`) }).catch(() => undefined);
    console.error(e.message, problems.join(" | "));
    process.exitCode = 1;
  } finally { await browser.close(); }
})();
