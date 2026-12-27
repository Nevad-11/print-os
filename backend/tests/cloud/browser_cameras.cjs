// The camera of a workshop, seen from PRINT OS Cloud in a real browser, through the desktop application.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… node browser_cameras.cjs (SHOTS=folder keeps screenshots).
const { chromium } = require("playwright");
const path = require("path");
const { CLOUD, DESKTOP, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

(async () => {
  const browser = await chromium.launch();
  const problems = [], asked = [];
  const open = async (name, context) => {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`${name} error: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("Failed to load resource")) problems.push(`${name} console: ${m.text()}`); });
    page.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${name} ${r.status()} ${r.request().method()} ${r.url().split("?")[0]}`); });
    page.on("request", (r) => { if (name === "cloud" && r.url().includes("/camera")) asked.push(r.url().split("?")[0].split("/camera")[1]); });
    return page;
  };
  const view = { locale: "fr-FR", viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 };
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
    const stream = async () => (await call(context, "GET", `${w}/printers/${id}/camera`)).stream;

    // not shared: said so, without a button that leads nowhere
    const web = await open("cloud", context);
    await web.goto(`${CLOUD}/#/printers/${id}`);
    const card = shown(web).locator(".card", { hasText: "Caméra en direct" });
    await card.getByText("Les caméras ne sont pas partagées par ce Bridge.").waitFor();
    must(await card.getByRole("button").count() === 0, "not shared by the workshop: nothing to press");
    await shot(web, "camera-non-partagee");

    // decided on the computer of the workshop
    const desk = await open("desktop", local);
    await desk.goto(`${DESKTOP}#/settings/cloud`);
    const link = shown(desk).locator(".card", { hasText: "PRINT OS Cloud" });
    await link.getByText("Aucune image de caméra n'est envoyée.").waitFor();
    await link.getByLabel("voir en direct les caméras des imprimantes").click();
    await desk.getByText("Prévenez les personnes qui passent devant ces caméras.").waitFor();
    await shot(desk, "camera-autorisation");
    await desk.locator(".modal").getByRole("button", { name: "Partager" }).click();
    await link.getByText("Les images des caméras partent seulement pendant que quelqu'un les regarde.").waitFor();
    must(await link.getByText("Caméra regardée en ce moment").count() === 0, "shared, and nobody watches yet");

    // opening the page does not switch the camera on
    await card.getByRole("button", { name: "Voir en direct" }).waitFor();
    await web.waitForTimeout(500);
    must(!asked.includes("/stream"), "the page alone asks for no picture");
    await card.getByRole("button", { name: "Voir en direct" }).click();
    const img = card.locator("img");
    await until("the picture arrives", () => img.evaluate((e) => e.naturalWidth === 960 && e.naturalHeight === 540, null, { timeout: 1000 }).catch(() => false));
    const colours = () => img.evaluate((e) => { const c = document.createElement("canvas"); c.width = 96; c.height = 54; const x = c.getContext("2d"); x.drawImage(e, 0, 0, 96, 54); return Array.from(x.getImageData(0, 0, 96, 54).data); });
    const before = await colours();
    must(before[0] > 150 && before[1] < 80, "it is the camera's picture (red in its corner)");
    await until("and it moves", async () => { const now = await colours(); return now.some((v, i) => Math.abs(v - before[i]) > 60); });
    await link.getByText("Caméra regardée en ce moment depuis le cloud : Neptune 4").waitFor();
    must(true, "the workshop sees that its camera is being watched");
    await shot(web, "camera-en-direct");
    await shot(desk, "camera-regardee");

    // added to the print on purpose
    await card.getByRole("button", { name: "Ajouter à l'impression" }).click();
    await web.getByText("Photo ajoutée à l'impression en cours").waitFor();
    const print = (await call(context, "GET", `${w}/prints`)).items[0];
    must((await call(context, "GET", `${w}/prints/${print.id}`)).photos.length === 1, "a photo stays only when it is added to a print");

    // another page, then back: closed, then open again
    await web.goto(`${CLOUD}/#/queue`);
    await until("elsewhere in the interface, nothing is asked any more", async () => (await stream()).running === false);
    await until("and the workshop sees it", async () => (await link.getByText("Caméra regardée en ce moment").count()) === 0);
    await web.goto(`${CLOUD}/#/printers/${id}`);
    await until("back on the page, the picture returns", async () => (await stream()).viewers === 1);
    // a tab in the background
    const hide = (v) => web.evaluate((h) => { Object.defineProperty(document, "hidden", { value: h, configurable: true }); document.dispatchEvent(new Event("visibilitychange")); }, v);
    await hide(true);
    await until("a tab in the background asks for nothing", async () => (await stream()).running === false);
    await hide(false);
    await until("and shows it again when it is back", async () => (await stream()).viewers === 1);

    // withdrawn on the computer: the picture disappears instead of staying frozen
    must(problems.length === 0, `no error until there (${problems.join(" | ")})`);
    await link.getByLabel("voir en direct les caméras des imprimantes").click();
    await card.getByText("Les caméras ne sont pas partagées par ce Bridge.").waitFor();
    must(await card.locator("img").count() === 0, "no longer shared: no picture left on the screen");
    await web.goto(`${CLOUD}/#/bridges`);
    await shown(web).getByText("non partagées par le Bridge").waitFor();
    // the moment it is cut, one refused request is expected at most
    const real = problems.filter((x) => !/cloud 409 GET .*\/camera\/stream/.test(x));
    must(real.length === 0, `no error (${real.join(" | ")})`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${browser.contexts().indexOf(c)}-${i}.png`) });
    throw new Error(`${e.message}\n${problems.join("\n")}\nasked: ${asked.join(" ")}`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
