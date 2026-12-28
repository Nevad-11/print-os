// A machine handled from PRINT OS Cloud in a real browser: its commands, its files, and what the workshop must allow first.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… node browser_machines.cjs (SHOTS=folder keeps screenshots).
const { chromium } = require("playwright");
const path = require("path");
const { CLOUD, DESKTOP, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  const open = async (name, context) => {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`${name} error: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("Failed to load resource")) problems.push(`${name} console: ${m.text()}`); });
    page.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${name} ${r.status()} ${r.request().method()} ${r.url().split("?")[0]}`); });
    return page;
  };
  const view = { locale: "fr-FR", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: SHOTS ? 2 : 1 };
  const shown = (p) => p.locator(".page-slot:not([hidden])");
  const shot = async (page, name) => { if (SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
  const call = async (context, method, url, data) => {
    const r = await context.request.fetch(url, { method, headers: url.startsWith(CLOUD) ? HEADERS : { Authorization: "Bearer t" }, data });
    if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
    return r.json();
  };
  const until = async (what, check) => {
    for (const end = Date.now() + 20000; Date.now() < end;) { if (await check()) { console.log(`ok ${what}`); return; } await new Promise((r) => setTimeout(r, 200)); }
    throw new Error(`did not happen in time: ${what}`);
  };
  try {
    const context = await browser.newContext(view), local = await browser.newContext(view);
    const engine = new URL(DESKTOP).origin + "/api";
    await call(context, "POST", `${CLOUD}/api/auth/signup`, { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call(context, "GET", `${CLOUD}/api/me`)).organizations[0].id;
    const w = `${CLOUD}/api/w/` + (await call(context, "POST", `${CLOUD}/api/workspaces`, { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" })).id;
    const code = (await call(context, "POST", `${w}/cloud/bridges/codes`)).code;
    await call(local, "POST", `${engine}/bridge/pair`, { cloud: CLOUD, code, name: "PC de l'atelier" });
    await call(context, "POST", `${w}/cloud/bridges/${(await call(context, "GET", `${w}/cloud/bridges`))[0].id}/approve`);
    await until("the printer is known", async () => (await call(context, "GET", `${w}/printers`))[0]?.live?.state === "idle");
    const id = (await call(context, "GET", `${w}/printers`))[0].id;

    // not allowed: said so on both pages
    const web = await open("cloud", context), page = shown(web);
    await web.goto(`${CLOUD}/#/printers/${id}`);
    await page.getByText("Commandes machine", { exact: true }).click();
    await page.getByText(/Les commandes de la machine ne sont pas autorisées par « PC de l'atelier »/).waitFor();
    await page.getByText("Fichiers", { exact: true }).click();
    await page.getByText(/Les fichiers des imprimantes ne sont pas partagés par « PC de l'atelier »/).waitFor();

    // decided on the computer of the workshop, with what it means
    const desk = await open("desktop", local);
    await desk.goto(`${DESKTOP}#/settings/cloud`);
    const link = shown(desk).locator(".card", { hasText: "PRINT OS Cloud" });
    for (const [label, warning, button, name] of [["déplacer, chauffer et calibrer une machine, lancer ses macros", "Une machine peut bouger ou chauffer sans que personne", "Autoriser", "machines-autorisation"],
      ["voir et supprimer les fichiers gardés dans les imprimantes", "Leur contenu reste ici", "Partager", "fichiers-autorisation"],
      ["envoyer un fichier tranché à une imprimante et lancer l'impression", "PRINT OS ne voit pas si le plateau est vide", "Autoriser", "impressions-autorisation"]]) {
      await link.getByLabel(label).click();
      await desk.locator(".modal").getByText(warning).waitFor();
      await shot(desk, name);
      await desk.locator(".modal").getByRole("button", { name: button }).click();
      await until(`allowed: ${label}`, () => link.getByLabel(label).isChecked());
    }

    // nothing moves before the person said that nobody is working on it
    await page.getByText("Commandes machine", { exact: true }).click();
    const home = page.getByRole("button", { name: "Homing", exact: true });
    await home.waitFor();
    must(await home.isDisabled() && await page.getByRole("button", { name: "PARK" }).isDisabled(), "nothing to press before the check");
    must(await page.getByRole("button", { name: "Arrêt d'urgence" }).isEnabled(), "except the emergency stop");
    must(await page.getByText("Console G-code").count() === 0, "no G-code console");
    await page.getByLabel(/Vous n'êtes pas devant la machine/).check();
    must(await page.getByRole("button", { name: "X+" }).isDisabled(), "no move before the homing");
    await home.click();
    await web.getByText("Homing de tous les axes").first().waitFor();
    await until("homed", async () => page.getByRole("button", { name: "X+" }).isEnabled());
    await page.getByRole("button", { name: "X+" }).click();
    await page.getByRole("button", { name: "PARK" }).click();
    await web.locator(".modal").getByText(/Exécuter cette macro sur « Neptune 4 »/).waitFor();
    await web.locator(".modal").getByRole("button", { name: "Exécuter" }).click();
    await web.getByText("Macro PARK").first().waitFor();
    const nozzle = page.locator(".card", { hasText: "Températures" }).last();
    await nozzle.getByPlaceholder("cible").first().fill("200");
    await nozzle.getByRole("button", { name: "Chauffer" }).first().click();
    await nozzle.getByText("coupé dans 30 min").waitFor();
    await shot(web, "commandes-machine");

    // its files: one deleted, one printed
    await page.getByText("Fichiers", { exact: true }).click();
    await page.getByText("vieux.gcode").first().waitFor();
    must(await page.getByRole("button", { name: "Envoyer un fichier" }).count() === 0, "a new file goes through the queue");
    await shot(web, "fichiers-machine");
    await page.locator(".list-item", { hasText: "vieux.gcode" }).getByRole("button", { name: "Supprimer" }).click();
    await web.locator(".modal").getByRole("button", { name: "Supprimer" }).click();
    await page.getByText("vieux.gcode").first().waitFor({ state: "detached" });
    await page.locator(".list-item", { hasText: "boite.gcode" }).getByRole("button", { name: "Imprimer" }).click();
    const start = web.locator(".modal").getByRole("button", { name: "Lancer l'impression" });
    must(await start.isDisabled(), "a start is confirmed: machine ready");
    await web.locator(".modal").getByLabel(/Machine prête/).check();
    await start.click();
    await web.getByText("Impression lancée").waitFor();
    await page.getByText("Commandes machine", { exact: true }).click();
    await page.getByText(/déplacements, homing, calibrations, macros et console sont bloqués/).waitFor({ timeout: 20000 });
    await web.goto(`${CLOUD}/#/control`);
    await shown(web).getByRole("button", { name: "Commandes machine" }).waitFor();
    must(await shown(web).getByRole("button", { name: "Tout mettre en pause (0)" }).isDisabled(), "no pause for all: the workshop does not allow it");
    await shot(web, "controle");
    // in the workshop, one line for each
    const log = (await call(local, "GET", `${engine}/audit`)).filter((e) => e.action.startsWith("bridge.")).map((e) => `${e.actor} ${e.action} ${e.details.args?.action || ""}`.trim());
    must(["machine.control home", "machine.control jog", "machine.control macro", "machine.control set_temp", "files.delete", "files.start"].every((x) => log.includes(`cloud:Ada bridge.${x}`)), "written in the workshop's audit log");

    // withdrawn there
    await link.getByLabel("déplacer, chauffer et calibrer une machine, lancer ses macros").click();
    await web.goto(`${CLOUD}/#/bridges`);
    await shown(web).locator("dt", { hasText: "Commandes machine" }).locator("+ dd", { hasText: "non autorisées" }).waitFor();
    await shot(web, "bridge-autorisations");
    must(problems.length === 0, `no error (${problems.join(" | ")})`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${browser.contexts().indexOf(c)}-${i}.png`) });
    throw new Error(`${e.message}\n${problems.join("\n")}`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
