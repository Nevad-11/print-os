// Library, 3D viewer and photos of PRINT OS Cloud in a real browser. Started by test_browser.py, or by hand:
//   URL=http://127.0.0.1:8790 FILES=/tmp/files node tests/cloud/browser_library.cjs      SHOTS=folder keeps screenshots.
const { chromium, devices } = require("playwright");
const fs = require("fs");
const path = require("path");

const URL_ = process.env.URL, FILES = process.env.FILES, SHOTS = process.env.SHOTS;
const must = (ok, what) => { if (!ok) throw new Error(what); console.log("ok", what); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

/** A box, as a binary STL; `open`: without its lid. */
function box(x, y, z, open) {
  const v = [[0, 0, 0], [x, 0, 0], [x, y, 0], [0, y, 0], [0, 0, z], [x, 0, z], [x, y, z], [0, y, z]];
  const f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]].filter((_, i) => !open || (i !== 2 && i !== 3));
  const b = Buffer.alloc(84 + 50 * f.length);
  b.writeUInt32LE(f.length, 80);
  f.forEach((t, i) => t.forEach((k, j) => v[k].forEach((c, n) => b.writeFloatLE(c, 84 + 50 * i + 12 + 12 * j + 4 * n))));
  return b;
}

(async () => {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ locale: "fr-FR", viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const problems = [];
    const watch = (p, who) => {
      p.on("pageerror", (e) => problems.push(`${who} error: ${e.message}`));
      p.on("console", (m) => { if (m.type() === "error" && !/401/.test(m.text())) problems.push(`${who} console: ${m.text()}`); });
      p.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${who} ${r.status()} ${r.request().method()} ${r.url()}`); });
    };
    watch(page, "owner");
    const shot = async (name, p = page) => { if (SHOTS) { await p.waitForTimeout(350); await p.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
    const shown = (p) => p.locator(".page-slot:not([hidden])");
    const call = async (c, method, url, data) => {
      const r = await c.request.fetch(`${URL_}/api${url}`, { method, headers: HEADERS, data });
      if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
      return r.json();
    };

    await call(context, "POST", "/auth/signup", { email: "ada@example.org", password: "correct horse battery", name: "Ada" });
    const org = (await call(context, "GET", "/me")).organizations[0].id;
    const ws = (await call(context, "POST", "/workspaces", { organization_id: org, name: "Atelier du port" })).id;
    const w = `/w/${ws}`;
    const print = await call(context, "POST", `${w}/prints`, { name: "Support d'étagère", status: "success", duration_s: 7200 });
    await call(context, "POST", `${w}/printers`, { name: "Neptune 4", kind: "fdm", build_x: 225, build_y: 225, build_z: 265 });

    // the library: a file goes in, its picture is drawn here
    await page.goto(`${URL_}/#/library`);
    await page.getByText("Seuls les membres de cet espace y ont accès").waitFor();
    fs.writeFileSync(path.join(FILES, "équerre.stl"), box(40, 20, 30));
    fs.writeFileSync(path.join(FILES, "cale.stl"), box(10, 10, 5));
    const input = shown(page).locator('input[type="file"]');
    await input.setInputFiles(path.join(FILES, "équerre.stl"));
    const card = page.locator(".model-card", { hasText: "équerre" });
    await card.waitFor();
    await page.waitForFunction(() => { const i = document.querySelector(".model-card img"); return i && i.naturalWidth > 0; });
    const cut = await page.locator(".model-card img").evaluate((i) => {       // the part touches no side of its picture
      const c = document.createElement("canvas"); c.width = i.naturalWidth; c.height = i.naturalHeight;
      const g = c.getContext("2d"); g.drawImage(i, 0, 0);
      const at = (x, y) => g.getImageData(x, y, 1, 1).data.join();
      const back = at(0, 0), n = 60;
      const sides = Array.from({ length: n }, (_, k) => k / (n - 1)).flatMap((t) => [at(Math.floor(t * (c.width - 1)), 0), at(Math.floor(t * (c.width - 1)), c.height - 1),
        at(0, Math.floor(t * (c.height - 1))), at(c.width - 1, Math.floor(t * (c.height - 1)))]);
      return sides.some((p) => p !== back) || at(c.width >> 1, c.height >> 1) === back;
    });
    must(!cut, "a model sent to the library, with its whole picture");
    // sent without a picture (by a program, a Bridge…): drawn here, by the next member who opens the library
    const bare = await (await context.request.post(`${URL_}/api${w}/models`, { headers: HEADERS, multipart: { file: { name: "sans image.stl", mimeType: "model/stl", buffer: box(20, 20, 40) } } })).json();
    must(!bare.thumbnail_path, "a model may come without a picture");
    await page.reload();
    await page.waitForFunction((name) => { const i = [...document.querySelectorAll(".model-card")].find((c) => c.textContent.includes(name))?.querySelector("img"); return i && i.naturalWidth > 0; }, bare.name);
    must((await call(context, "GET", `${w}/models/${bare.id}`)).thumbnail_path, "its picture is drawn and kept");
    await call(context, "DELETE", `${w}/models/${bare.id}`);
    await page.locator(".model-card", { hasText: bare.name }).waitFor({ state: "detached" });
    const huge = path.join(FILES, "énorme.stl");
    fs.closeSync(fs.openSync(huge, "w"));
    fs.truncateSync(huge, 257 * 1024 * 1024);
    let sent = 0;
    page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/models")) sent++; });
    await input.setInputFiles(huge);
    await page.getByText("la limite est de 256 Mo par fichier").waitFor();
    must(sent === 0, "a file over the limit is said so, and not sent");
    await shot("l1-bibliotheque");

    await card.click();
    const modal = shown(page).locator(".modal");
    must(await modal.getByRole("button", { name: "Trancher" }).count() === 1, "slicing starts from here");
    await modal.getByLabel("Catégorie").fill("Pièces techniques");
    await shot("l2-fiche");
    const [download] = await Promise.all([page.waitForEvent("download"), modal.getByRole("link", { name: "Télécharger" }).click()]);
    must(fs.readFileSync(await download.path()).equals(box(40, 20, 30)) && download.suggestedFilename() === "équerre.stl", "downloaded as it was sent, with its name");
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    await modal.waitFor({ state: "detached" });
    await page.locator(".model-card", { hasText: "Pièces techniques" }).waitFor();

    // the viewer
    await card.click();
    await modal.getByRole("button", { name: "Ouvrir dans 3D Studio" }).click();
    const studio = shown(page).locator(".studio");
    await studio.locator(".hud", { hasText: "40 × 20 × 30 mm" }).waitFor();
    const simulation = studio.locator("section", { hasText: "Simulation mécanique" }).last();
    await simulation.getByRole("button", { name: "Configurer" }).click();
    await simulation.getByText(/Aucun ordinateur de l'atelier ne calcule pour cet espace/).waitFor();
    must(await simulation.getByRole("button", { name: "Lancer la simulation" }).count() === 0, "what a simulation needs is said, nothing to press without it");
    await studio.locator("select").selectOption({ label: "Neptune 4 (225×225×265)" });
    await studio.getByText("Le modèle sélectionné tient dans le volume").waitFor();
    const colours = await studio.locator("canvas").first().evaluate((c) => new Promise((done) => requestAnimationFrame(() => {
      const d = document.createElement("canvas"); d.width = 60; d.height = 40;
      const g = d.getContext("2d"); g.drawImage(c, 0, 0, 60, 40);
      done(new Set(Array.from({ length: 2400 }, (_, i) => g.getImageData(i % 60, Math.floor(i / 60), 1, 1).data.slice(0, 3).join())).size);
    })));
    must(colours > 3, `the part is drawn (${colours} colours)`);
    await studio.locator('input[type="file"]').setInputFiles(path.join(FILES, "cale.stl"));
    await studio.locator(".hud", { hasText: "10 × 10 × 5 mm" }).waitFor();
    await studio.getByRole("button", { name: "Ajouter à la bibliothèque" }).click();
    await page.getByText("Ajouté à la bibliothèque").first().waitFor();
    await studio.getByRole("button", { name: "Ajouter à la bibliothèque" }).waitFor({ state: "detached" });
    must((await call(context, "GET", `${w}/models`)).total === 2, "a file opened from the computer can be added to the library");
    await shot("l3-visionneuse");

    // analysis and repair, computed by the service
    await studio.locator('input[type="file"]').setInputFiles({ name: "caisse.stl", mimeType: "model/stl", buffer: box(30, 30, 20, true) });
    await studio.locator(".hud", { hasText: "30 × 30 × 20 mm" }).waitFor();
    await studio.getByRole("button", { name: "Analyser" }).click();
    await studio.getByText("À corriger").waitFor({ timeout: 40000 });
    await studio.getByText("Arêtes ouvertes").first().waitFor();
    await shot("l3-analyse");
    const [paper] = await Promise.all([context.waitForEvent("page"), studio.getByRole("button", { name: "Rapport" }).click()]);
    await paper.getByRole("heading", { name: /Analyse 3D — caisse/ }).waitFor();
    await paper.close();
    await studio.getByRole("button", { name: "Réparer le maillage…" }).click();
    const repair = shown(page).locator(".modal");
    await repair.getByRole("button", { name: "Réparer", exact: true }).click();
    await repair.getByText("prêt pour le trancheur").waitFor({ timeout: 40000 });
    await shot("l3-reparation");
    await repair.getByRole("button", { name: "Ouvrir le modèle réparé" }).click();
    await studio.getByText("Imprimable").waitFor();
    must((await call(context, "GET", `${w}/models`)).total === 4, "a model is analysed, then repaired as a new one");
    await page.goto(`${URL_}/#/automations`);
    await page.getByRole("button", { name: "Rapports" }).click();
    await modal.getByRole("button", { name: "Stock" }).click();
    await modal.getByRole("link", { name: /^Stock/ }).waitFor();
    must(await modal.getByRole("link").count() === 2, "reports are listed and asked for");
    await shot("l3-rapports");
    await modal.getByRole("button", { name: /Supprimer le rapport/ }).first().click();
    await modal.getByRole("link", { name: /^Stock/ }).waitFor({ state: "detached" });
    await modal.getByRole("button", { name: "Fermer" }).click();
    for (const m of (await call(context, "GET", `${w}/models`)).items.filter((x) => /caisse/.test(x.name))) await call(context, "DELETE", `${w}/models/${m.id}`);

    // a photo: smaller, and without what the phone wrote in it
    const plain = Buffer.from(await page.evaluate(() => { const c = document.createElement("canvas"); c.width = 4000; c.height = 3000;
      const g = c.getContext("2d"); g.fillStyle = "#c33"; g.fillRect(0, 0, 4000, 3000); g.fillStyle = "#36c"; g.fillRect(500, 500, 1500, 2000); return c.toDataURL("image/jpeg").split(",")[1]; }), "base64");
    const note = Buffer.from("Exif\0\0GPS 43.2965 N 5.3698 E");
    const photo = Buffer.concat([plain.subarray(0, 2), Buffer.from([0xff, 0xe1, 0, note.length + 2]), note, plain.subarray(2)]);
    await page.goto(`${URL_}/#/prints/${print.id}`);
    await modal.getByText("Le lieu et l'appareil inscrits dans la photo sont retirés").waitFor();
    await modal.locator('input[type="file"]').setInputFiles({ name: "IMG_2031.JPG", mimeType: "image/jpeg", buffer: photo });
    await page.waitForFunction(() => { const i = document.querySelector(".photo-grid img"); return i && i.naturalWidth > 0; });
    const kept = (await call(context, "GET", `${w}/prints/${print.id}`)).photos[0];
    const bytes = await (await context.request.get(`${URL_}/api${w}/photos/${kept.id}`)).body();
    must(photo.includes("GPS 43") && !bytes.includes("GPS") && !bytes.includes("Exif"), "the place written in a photo does not leave the browser");
    must(await page.evaluate(() => document.querySelector(".photo-grid img").naturalWidth) === 2560, "a large photo is reduced");
    await shot("l4-photo");

    // storage and export
    await page.goto(`${URL_}/#/settings/space`);
    const meter = page.locator(".meter", { hasText: "Fichiers de cet espace" });
    await meter.waitFor();
    must(/ Ko \/ 1 Go$/.test((await meter.innerText()).replace(/\s+/g, " ").trim()), `storage used is shown: ${(await meter.innerText()).replace(/\s+/g, " ")}`);
    await shot("l5-stockage");
    const [zip] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Exporter les fichiers" }).click()]);
    const content = fs.readFileSync(await zip.path());
    must(content.subarray(0, 2).toString() === "PK" && content.includes("équerre.stl") && zip.suggestedFilename() === "Atelier du port.zip", "the files can be taken away");

    // someone who may only look
    const link = (await call(context, "POST", `${w}/cloud/invitations`, { email: "bob@example.org", role: "viewer" })).link;
    const other = await browser.newContext({ locale: "fr-FR", viewport: { width: 1280, height: 800 } });
    await call(other, "POST", "/auth/signup", { email: "bob@example.org", password: "a sentence of my own", name: "Bob" });
    await call(other, "POST", "/invitations/accept", { token: link.split("token=")[1] });
    const bob = await other.newPage();
    bob.setDefaultTimeout(15000);
    watch(bob, "viewer");
    await bob.goto(`${URL_}/#/library`);
    await bob.locator(".model-card", { hasText: "équerre" }).click();
    for (const name of ["Importer", "Supprimer", "Enregistrer"]) must(await bob.getByRole("button", { name, exact: true }).count() === 0, `a viewer is not offered: ${name}`);
    await bob.getByRole("button", { name: "Ouvrir dans 3D Studio" }).click();
    await shown(bob).locator(".hud", { hasText: "40 × 20 × 30 mm" }).waitFor();
    await bob.goto(`${URL_}/#/prints/${print.id}`);
    await bob.locator(".photo-grid img").waitFor();
    must(await bob.locator(".modal").getByRole("button", { name: /^(Ajouter|Supprimer la photo)$/ }).count() === 0, "a viewer sees the photos without changing them");
    await other.close();

    const phone = await browser.newContext({ ...devices["iPhone 14"], locale: "fr-FR", storageState: await context.storageState() });
    const small = await phone.newPage();
    watch(small, "phone");
    for (const p of ["library", "studio?model=1"]) {
      await small.goto(`${URL_}/#/${p}`);
      await shown(small).locator(p === "library" ? ".model-card" : ".hud").first().waitFor();
      const over = await small.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      must(over <= 0, `fits on a phone: ${p}`);
      await shot(`l-tel-${p.replace(/\W+/g, "-")}`, small);
    }

    // removed for good
    await page.goto(`${URL_}/#/library`);
    await page.locator(".model-card", { hasText: "cale" }).waitFor();         // added from the studio while this page was hidden
    await modal.getByRole("button", { name: "Fermer" }).click();              // a page is found as it was left
    await page.locator(".model-card", { hasText: "cale" }).click();
    await modal.getByRole("button", { name: "Supprimer" }).click();
    await shown(page).locator(".modal").last().getByRole("button", { name: "Supprimer" }).click();
    await page.locator(".model-card", { hasText: "cale" }).waitFor({ state: "detached" });
    must((await call(context, "GET", `${w}/models`)).total === 1, "a model is deleted after confirmation");
    if (problems.length) throw new Error("problems on the pages:\n" + [...new Set(problems)].join("\n"));
    must(true, "no error in the browser console, no refused request");
  } catch (e) {
    if (SHOTS) for (const [n, c] of browser.contexts().entries()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${n}-${i}.png`) }).catch(() => {});
    console.error(String(e.stack || e));
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
