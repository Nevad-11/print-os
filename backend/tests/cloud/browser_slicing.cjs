// A model sliced from PRINT OS Cloud by the OrcaSlicer of a workshop computer, in a real browser: what the computer must
// allow first, the settings, the progress, the layers, then the queue.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… node browser_slicing.cjs (SHOTS=folder keeps screenshots).
const { chromium, devices } = require("playwright");
const path = require("path");
const { CLOUD, DESKTOP, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

function cube(a) {
  const v = [[0, 0, 0], [a, 0, 0], [a, a, 0], [0, a, 0], [0, 0, a], [a, 0, a], [a, a, a], [0, a, a]];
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
    page.on("response", async (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${name} ${r.status()} ${r.request().method()} ${r.url().split("?")[0]} ${r.request().postData() || ""} ${await r.text().catch(() => "")}`); });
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
    await call(context, "POST", `${w}/materials`, { kind: "filament", name: "PLA noir", material_type: "PLA", diameter_mm: 1.75, density_g_cm3: 1.25, price: 25, package_size: 1000, quantity: 1000 });
    const code = (await call(context, "POST", `${w}/cloud/bridges/codes`)).code;
    await call(local, "POST", `${engine}/bridge/pair`, { cloud: CLOUD, code, name: "PC de l'atelier" });
    await call(context, "POST", `${w}/cloud/bridges/${(await call(context, "GET", `${w}/cloud/bridges`))[0].id}/approve`);
    await until("the printer is known", async () => (await call(context, "GET", `${w}/printers`))[0]?.live?.state === "idle");

    // not allowed yet: why, and what to do
    const web = await open("cloud", context), page = shown(web);
    await web.goto(`${CLOUD}/#/slicing`);
    await page.getByText("Le tranchage n'est pas disponible").waitFor();
    await page.getByText(/Aucun ordinateur de l'atelier ne calcule pour cet espace/).waitFor();
    await shot(web, "tranchage-indisponible");

    // decided on the computer that will work, with what it means
    const desk = await open("desktop", local);
    await desk.goto(`${DESKTOP}#/settings/cloud`);
    const link = shown(desk).locator(".card", { hasText: "PRINT OS Cloud" });
    const box = link.getByLabel("faire trancher et simuler des modèles par cet ordinateur (OrcaSlicer, CalculiX)");
    must(!(await box.isChecked()), "off until someone decides it");
    await box.click();
    await desk.locator(".modal").getByText("aucun programme ne peut être lancé depuis le cloud").waitFor();
    await shot(desk, "tranchage-autorisation");
    await desk.locator(".modal").getByRole("button", { name: "Autoriser" }).click();
    await until("allowed", () => box.isChecked());

    // the page follows by itself
    await page.getByText("1. Pièces").waitFor({ timeout: 20000 });
    await page.getByText("OrcaSlicer 2.5.2").waitFor();
    await page.locator('input[type="file"][accept*=".stl"]').last().setInputFiles({ name: "équerre.stl", mimeType: "model/stl", buffer: cube(20) });
    await page.getByText("équerre.stl").first().waitFor();
    // the presets remembered for a printer and a material answer last: none here, and they must not wipe those proposed meanwhile
    await context.route("**/slicing/*/links/**", async (route) => { await new Promise((r) => setTimeout(r, 2500)); await route.continue(); });
    const late = Promise.all(["printer", "material"].map((kind) => context.waitForEvent("response", { predicate: (r) => r.url().includes(`/links/${kind}/`), timeout: 15000 })));
    await page.getByLabel(/^Imprimante/).selectOption({ label: "Acme One" });
    await page.getByLabel(/^Matériau \(filament\)/).selectOption({ label: "PLA noir (PLA)" });
    // presets proposed from the printer and the material, the one of the prints found by OrcaSlicer itself
    await late;
    await new Promise((r) => setTimeout(r, 300));
    await until("presets proposed", async () => /Acme One 0\.4 nozzle[\s\S]*0\.20mm Standard @Acme One[\s\S]*PLA/.test(await page.locator(".slice-panel").innerText()));
    await page.getByText(/densité 1[.,]25/).waitFor();
    await shot(web, "tranchage-reglages");
    await page.getByRole("button", { name: "Trancher", exact: true }).click();
    await page.getByText("En cours", { exact: true }).or(page.getByText("En attente", { exact: true })).first().waitFor();
    await desk.getByText(/Calcul en cours pour l'espace : équerre/).waitFor();
    await shot(web, "tranchage-en-cours");
    await shot(desk, "tranchage-atelier");
    await page.getByText("Résultat", { exact: true }).waitFor({ timeout: 40000 });
    await page.getByText(/Couche \d+ \/ \d+/).waitFor();
    must(await page.getByRole("button", { name: "Envoyer à l'imprimante" }).count() === 0, "a print starts from the queue");
    await shot(web, "tranchage-resultat");
    const back = web.waitForEvent("download");
    await page.getByRole("button", { name: "Télécharger" }).click();
    await web.getByText("G-code", { exact: true }).click();
    must((await back).suggestedFilename().endsWith(".gcode"), "the G-code can be kept");

    // someone who may only look: the result, nothing to press
    const other = await browser.newContext({ ...view, storageState: await context.storageState() });
    const eyes = await open("viewer", other);
    await eyes.route(/\/api\/w\/[^/]+\/cloud$/, async (route) => { const r = await route.fetch(), d = await r.json(); await route.fulfill({ response: r, json: { ...d, permissions: ["workshop.read"] } }); });
    await eyes.goto(web.url());
    await shown(eyes).getByText("Résultat", { exact: true }).waitFor();
    must(await shown(eyes).getByRole("button", { name: /^(Ajouter à la file|Trancher|Trancher à nouveau|Nouveau tranchage)$/ }).count() === 0 && await shown(eyes).getByText("1. Pièces").count() === 0, "a viewer has nothing to press");
    await other.close();

    // the presets of the workspace
    await web.goto(`${CLOUD}/#/settings/slicer`);
    await page.locator("dt", { hasText: "Ordinateur" }).locator("+ dd", { hasText: "PC de l'atelier" }).waitFor();
    must(await page.getByRole("button", { name: "Depuis OrcaSlicer" }).count() === 0 && await page.getByLabel("Chemin du programme OrcaSlicer").count() === 0, "nothing about the files of that computer");
    await shot(web, "tranchage-parametres");

    // to the queue, then ready to be launched
    await web.goto(`${CLOUD}/#/slicing`);
    await page.getByText("Tranchages récents").click();
    const read = web.waitForResponse(/\/resolve$/);          // the settings of that computer, read again: not to be cut below
    await page.locator("tr", { hasText: "équerre" }).click();
    await read;
    await page.getByRole("button", { name: "Ajouter à la file" }).click();
    await web.waitForURL(/#\/queue/);
    await page.getByText("équerre").first().waitFor();
    const it = (await call(context, "GET", `${w}/queue`))[0];
    must(it.has_file && it.duration_estimate_s > 0 && it.material_estimate > 0, "with its file, its duration and its weight");

    // withdrawn in the workshop while someone types: nothing typed is lost, nothing can be launched
    await web.goto(`${CLOUD}/#/slicing`);
    await page.getByLabel("Nom du tranchage").fill("Essai 2");
    await box.click();
    await page.getByText(/Aucun ordinateur de l'atelier ne calcule/).waitFor();
    must(await page.getByLabel("Nom du tranchage").inputValue() === "Essai 2" && await page.getByRole("button", { name: "Trancher", exact: true }).isDisabled(), "what was typed is kept");
    await web.reload();
    await until("withdrawn", async () => !(await call(context, "GET", `${w}/slicing/engines`))[0].compatible);
    await web.goto(`${CLOUD}/#/slicing`);
    await page.getByText("Le tranchage n'est pas disponible").waitFor();
    await page.locator("tr", { hasText: "équerre" }).click();
    await page.getByText("Résultat", { exact: true }).waitFor();
    must(await page.getByText("1. Pièces").count() === 0, "only the result, while no computer slices");
    if (SHOTS) {
      const phone = await browser.newContext({ ...devices["iPhone 13"], locale: "fr-FR", storageState: await context.storageState() });
      const p = await open("phone", phone);
      await p.goto(web.url());
      await shown(p).getByText("Résultat", { exact: true }).waitFor();
      await shot(p, "tranchage-telephone");
      await phone.close();
    }
    // on the computer: what was remembered for a material wins over what is proposed, even when it answers last
    const { id } = await call(local, "POST", `${engine}/materials`, { name: "PLA bleu", kind: "filament", quantity: 500, package_size: 1000 });
    await call(local, "PUT", `${engine}/slicing/orca/links/material/${id}`, { presets: { filament: "system:Generic PETG @System" } });
    await local.route("**/slicing/*/links/**", async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); });
    await desk.goto(`${DESKTOP}#/slicing`);
    await shown(desk).getByLabel(/^Imprimante/).selectOption({ label: "Acme One" });
    await shown(desk).getByLabel(/^Matériau \(filament\)/).selectOption({ value: String(id) });
    await until("the remembered preset wins on the computer", async () => /Acme One 0\.4 nozzle[\s\S]*0\.20mm Standard @Acme One[\s\S]*Generic PETG @System/.test(await shown(desk).locator(".slice-panel").innerText()));
    must(problems.length === 0, `no error (${problems.join(" | ")})`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${browser.contexts().indexOf(c)}-${i}.png`) });
    throw new Error(`${e.message}\n${problems.join("\n")}`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
