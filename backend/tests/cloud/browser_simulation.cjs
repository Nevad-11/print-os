// The strength of a part, asked from PRINT OS Cloud and computed by a workshop computer (gmsh, CalculiX), in a real browser.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… node browser_simulation.cjs (SHOTS=folder keeps screenshots).
const { chromium, devices } = require("playwright");
const path = require("path");
const { CLOUD, DESKTOP, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

function box(x, y, z) {
  const v = [[0, 0, 0], [x, 0, 0], [x, y, 0], [0, y, 0], [0, 0, z], [x, 0, z], [x, y, z], [0, y, z]];
  const faces = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]];
  return Buffer.from(["solid t", ...faces.flatMap((f) => ["facet normal 0 0 0", "outer loop", ...f.map((i) => `vertex ${v[i].join(" ")}`), "endloop", "endfacet"]), "endsolid t", ""].join("\n"));
}

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  const open = async (name, context) => {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`${name} error: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("Failed to load resource")) problems.push(`${name} console: ${m.text()}`); });
    page.on("response", async (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${name} ${r.status()} ${r.request().method()} ${r.url().split("?")[0]} ${await r.text().catch(() => "")}`); });
    return page;
  };
  const view = { locale: "fr-FR", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: SHOTS ? 2 : 1 };
  const shown = (p) => p.locator(".page-slot:not([hidden])");
  const shot = async (page, name) => { if (SHOTS) { await page.waitForTimeout(500); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
  const call = async (context, method, url, data) => {
    const r = await context.request.fetch(url, { method, headers: url.startsWith(CLOUD) ? HEADERS : { Authorization: "Bearer t" }, data });
    if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
    return r.json();
  };
  const colours = (page) => shown(page).locator(".studio canvas").first().evaluate((c) => new Promise((done) => requestAnimationFrame(() => {
    const d = document.createElement("canvas"); d.width = 90; d.height = 60;
    const g = d.getContext("2d"); g.drawImage(c, 0, 0, 90, 60);
    const px = g.getImageData(0, 0, 90, 60).data;
    let vivid = 0;
    for (let i = 0; i < px.length; i += 4) if (Math.max(px[i], px[i + 1], px[i + 2]) - Math.min(px[i], px[i + 1], px[i + 2]) > 60) vivid++;
    done(vivid);
  })));
  try {
    const context = await browser.newContext(view), local = await browser.newContext(view);
    const engine = new URL(DESKTOP).origin + "/api";
    await call(context, "POST", `${CLOUD}/api/auth/signup`, { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call(context, "GET", `${CLOUD}/api/me`)).organizations[0].id;
    const w = `${CLOUD}/api/w/` + (await call(context, "POST", `${CLOUD}/api/workspaces`, { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" })).id;
    const code = (await call(context, "POST", `${w}/cloud/bridges/codes`)).code;
    await call(local, "POST", `${engine}/bridge/pair`, { cloud: CLOUD, code, name: "PC de l'atelier" });
    await call(context, "POST", `${w}/cloud/bridges/${(await call(context, "GET", `${w}/cloud/bridges`))[0].id}/approve`);

    const web = await open("cloud", context), page = shown(web);
    await web.goto(`${CLOUD}/#/library`);
    await page.locator('input[type="file"]').first().setInputFiles({ name: "poteau.stl", mimeType: "model/stl", buffer: box(10, 10, 40) });
    await page.locator(".model-card", { hasText: "poteau" }).click();
    await page.locator(".modal").getByRole("button", { name: "Ouvrir dans 3D Studio" }).click();
    await page.locator(".hud", { hasText: "10 × 10 × 40 mm" }).waitFor();
    const panel = page.locator("section", { hasText: "Simulation mécanique" }).last();
    await panel.getByRole("button", { name: "Configurer" }).click();
    await panel.getByText(/Aucun ordinateur de l'atelier ne calcule/).waitFor();
    await shot(web, "simulation-indisponible");
    await panel.getByRole("button", { name: "Voir les Bridges" }).click();
    await web.waitForURL(/#\/bridges/);
    await page.getByText("non autorisés sur le Bridge").first().waitFor();

    // allowed on the computer, then the page can be used
    const desk = await open("desktop", local);
    await desk.goto(`${DESKTOP}#/settings/cloud`);
    await shown(desk).getByLabel("faire trancher et simuler des modèles par cet ordinateur (OrcaSlicer, CalculiX)").click();
    await desk.locator(".modal").getByRole("button", { name: "Autoriser" }).click();
    await desk.locator(".modal").waitFor({ state: "detached" });
    await web.goBack();
    await panel.getByText("Calculée par « PC de l'atelier ».").waitFor({ timeout: 20000 });
    const launch = panel.getByRole("button", { name: "Lancer la simulation" });
    must(await launch.isDisabled(), "nothing is invented: the material is asked for");
    await panel.getByLabel(/^Module d'Young/).fill("2000");
    await panel.getByLabel(/^Coef\. de Poisson/).fill("0.35");
    await panel.getByLabel(/^Résistance/).fill("40");
    await panel.getByLabel(/^Taille de maille/).fill("3");
    const before = await colours(web);
    await launch.click();
    await panel.getByText("Von Mises max", { exact: true }).waitFor({ timeout: 40000 });
    const said = await panel.innerText();
    must(/Déplacement max\s*0[.,]0(19|2)/i.test(said), `the displacement of a post under 100 N: ${said.slice(-900)}`);
    await panel.getByText("Simulations déjà faites (1)").waitFor();
    await web.waitForTimeout(300);
    const after = await colours(web);
    must(after > before + 20, `the stresses are drawn on the part (${before} then ${after} vivid points)`);
    await panel.getByRole("button", { name: "Déplacements" }).click();
    await shot(web, "simulation-resultat");
    const report = web.waitForEvent("popup");
    await panel.getByRole("button", { name: "Rapport", exact: true }).click();
    const sheet = await report;
    await sheet.getByText("poteau").first().waitFor();
    await sheet.close();

    // found again later, by someone who may only look
    const other = await browser.newContext({ ...view, storageState: await context.storageState() });
    const eyes = await open("viewer", other);
    await eyes.route(/\/api\/w\/[^/]+\/cloud$/, async (route) => { const r = await route.fetch(), d = await r.json(); await route.fulfill({ response: r, json: { ...d, permissions: ["workshop.read"] } }); });
    await eyes.goto(web.url());
    const theirs = shown(eyes).locator("section", { hasText: "Simulation mécanique" }).last();
    await theirs.locator(".sim-runs button").first().click();
    await theirs.getByText("Von Mises max", { exact: true }).waitFor();
    must(await theirs.getByRole("button", { name: /^(Configurer|Lancer la simulation|Rapport|Supprimer)$/ }).count() === 0, "a viewer opens a result, and can press nothing else");
    await other.close();

    await panel.getByText("Simulations déjà faites (1)").click();
    await panel.getByRole("button", { name: "Supprimer" }).click();
    await page.locator(".modal").getByRole("button", { name: "Supprimer" }).click();
    await panel.getByText("Simulations déjà faites").waitFor({ state: "detached" });
    must(await panel.getByText("Von Mises max", { exact: true }).count() === 0 && (await call(context, "GET", `${w}/simulation/runs`)).length === 0, "deleted once confirmed");
    if (SHOTS) {
      const phone = await browser.newContext({ ...devices["iPhone 13"], locale: "fr-FR", storageState: await context.storageState() });
      const p = await open("phone", phone);
      await p.goto(web.url());
      await shown(p).getByText("Simulation mécanique").first().scrollIntoViewIfNeeded();
      await shot(p, "simulation-telephone");
      await phone.close();
    }
    must(problems.length === 0, `no error (${problems.join(" | ")})`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${browser.contexts().indexOf(c)}-${i}.png`) });
    throw new Error(`${e.message}\n${problems.join("\n")}`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
