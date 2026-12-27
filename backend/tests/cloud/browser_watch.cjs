// The failure watch of a workshop, set from PRINT OS Cloud in a real browser: what it reports, and a false alarm.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… CAMERA=http://… node browser_watch.cjs (SHOTS=folder keeps screenshots).
const { chromium } = require("playwright");
const path = require("path");
const { CLOUD, DESKTOP, CAMERA, SHOTS } = process.env;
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
    await until("the printer and its camera are known", async () => (await call(context, "GET", `${w}/printers`))[0]?.live?.has_camera === true);
    const id = (await call(context, "GET", `${w}/printers`))[0].id;

    // not shared: said so, nothing to press, nothing to set
    const web = await open("cloud", context), page = shown(web);
    const watch = page.locator(".card", { hasText: "Surveillance des échecs" }).last();
    await web.goto(`${CLOUD}/#/printers/${id}`);
    await watch.getByText("La surveillance des échecs n'est pas partagée par ce Bridge.").waitFor();
    must(await watch.getByRole("button").count() === 0, "not shared by the workshop: nothing to press");
    await page.getByText("Caméra & timelapses", { exact: true }).click();
    await page.getByText("Les timelapses ne sont pas partagés par ce Bridge.").waitFor();
    must(await page.getByRole("button", { name: "Enregistrer les réglages" }).count() === 0, "nor to set");

    // decided on the computer of the workshop, knowing that the picture of an alert is kept
    const desk = await open("desktop", local);
    await desk.goto(`${DESKTOP}#/settings/cloud`);
    const link = shown(desk).locator(".card", { hasText: "PRINT OS Cloud" });
    await link.getByLabel("régler la surveillance des échecs et recevoir ses alertes avec leur photo").click();
    await desk.getByText("l'image d'une alerte est conservée").waitFor();
    await shot(desk, "surveillance-autorisation");
    await desk.locator(".modal").getByRole("button", { name: "Partager" }).click();
    await link.getByText("Une alerte de la surveillance part avec sa photo").waitFor();

    // set here: how it watches, not which camera
    await page.getByText("Surveiller chaque impression avec la caméra").waitFor();
    must(await page.getByText("Source vidéo").count() === 0 && await page.getByText("Enregistrer automatiquement chaque impression").count() === 0, "neither the camera nor the timelapses, which are not shared");
    await page.getByLabel("Surveiller chaque impression avec la caméra").check();
    must(await page.getByRole("checkbox", { name: /Avis de l'IA/ }).isDisabled(), "the opinion of an AI is switched on in the workshop");
    await page.getByLabel("Contrôle toutes les N couches").fill("1");
    await page.getByLabel("À partir de la couche").fill("1");
    await page.getByLabel(/Délai après la couche/).fill("0");
    await page.getByLabel(/« Plus de changement » après N contrôles/).fill("50");
    await shot(web, "surveillance-reglages");
    await page.getByRole("button", { name: "Enregistrer les réglages" }).click();
    await until("the workshop has them", async () => { const s = (await call(local, "GET", `${engine}/printers/1/camera`)).settings; return s.watch.enabled && s.watch.every_n_layers === 1 && s.source === "auto" && s.rotate === 90; });

    // it watches there, and says so here
    await page.getByText("Vue d'ensemble", { exact: true }).click();
    await watch.getByText(/active sur l'impression en cours/).waitFor();
    await watch.getByText("OK", { exact: true }).first().waitFor({ timeout: 30000 });
    must(await watch.locator("img").count() === 0, "the pictures of the checks stay in the workshop");
    await watch.getByRole("button", { name: "Tester", exact: true }).click();
    await web.getByText("Contrôle effectué").waitFor();
    must(await watch.getByRole("button", { name: "Tester avec l'IA" }).count() === 0, "the workshop's AI provider is not paid from here");

    // something hides the camera
    await context.request.post(`${CAMERA}/dark`);
    await watch.getByText("Échec possible.").waitFor({ timeout: 30000 });
    const seen = watch.locator("img").first();
    await until("the picture that raised it is here, upright", () => seen.evaluate((e) => e.naturalWidth === 360 && e.naturalHeight === 640));
    must(await watch.getByRole("button", { name: "Pause", exact: true }).count() === 0, "no pause offered: commands are not allowed on this Bridge");
    await shot(web, "surveillance-alerte");
    await web.goto(`${CLOUD}/#/notifications`);
    await shown(web).getByText(/Image noire/).first().waitFor();
    await web.goto(`${CLOUD}/#/printers/${id}`);
    await context.request.post(`${CAMERA}/light`);
    await watch.getByRole("button", { name: "Fausse alerte" }).click();
    await web.getByText("Marquée comme fausse alerte").waitFor();
    await watch.getByText("Échec possible.").waitFor({ state: "detached" });
    must((await call(local, "GET", `${engine}/printers/1/watch?limit=200`)).checks.some((c) => c.alerted && c.dismissed), "a false alarm for the workshop too");

    // withdrawn there
    await link.getByLabel("régler la surveillance des échecs et recevoir ses alertes avec leur photo").click();
    await watch.getByText("La surveillance des échecs n'est pas partagée par ce Bridge.").waitFor();
    must((await call(local, "GET", `${engine}/printers/1/camera`)).settings.watch.enabled, "the workshop goes on watching");
    await web.goto(`${CLOUD}/#/bridges`);
    await shown(web).getByText("non partagée par le Bridge", { exact: true }).waitFor();
    must(problems.length === 0, `no error (${problems.join(" | ")})`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${browser.contexts().indexOf(c)}-${i}.png`) });
    throw new Error(`${e.message}\n${problems.join("\n")}`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
