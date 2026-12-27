// A timelapse asked from PRINT OS Cloud in a real browser, filmed by the desktop application of a workshop, then kept in the workspace.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… node browser_timelapses.cjs (SHOTS=folder keeps screenshots).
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

    // not shared: said so, without a button that leads nowhere
    const web = await open("cloud", context);
    await web.goto(`${CLOUD}/#/printers/${id}`);
    await shown(web).getByText("Caméra & timelapses", { exact: true }).click();
    const card = shown(web).locator(".card", { hasText: "Timelapses" }).last();
    await card.getByText("Les timelapses ne sont pas partagés par ce Bridge.").waitFor();
    must(await shown(web).getByRole("button", { name: "Timelapse", exact: true }).count() === 0, "not shared by the workshop: nothing to press");
    must(await shown(web).getByRole("button", { name: "Enregistrer les réglages" }).count() === 0, "nor to set");
    await shot(web, "timelapse-non-partage");

    // decided on the computer of the workshop, knowing that films are kept
    const desk = await open("desktop", local);
    await desk.goto(`${DESKTOP}#/settings/cloud`);
    const link = shown(desk).locator(".card", { hasText: "PRINT OS Cloud" });
    await link.getByLabel("lancer des timelapses, les régler et garder les films terminés").click();
    await desk.getByText("contrairement au direct, un film est conservé").waitFor();
    await shot(desk, "timelapse-autorisation");
    await desk.locator(".modal").getByRole("button", { name: "Partager" }).click();
    await link.getByText("Les timelapses terminés sont envoyés et gardés dans l'espace.").waitFor();
    must(!(await link.getByLabel("voir en direct les caméras des imprimantes").isChecked()), "allowing films does not allow watching live");

    // asked here, filmed there
    const page = shown(web);
    await page.getByText("Enregistrer automatiquement chaque impression").waitFor();
    must(await page.getByText("Surveiller chaque impression").count() === 0 && await page.getByText("Source vidéo").count() === 0, "only what is shared can be set");
    await page.getByLabel("Images / s de la vidéo").fill("12");
    await page.getByRole("button", { name: "Enregistrer les réglages" }).click();
    await until("the workshop has the new setting", async () => { const s = (await call(local, "GET", `${engine}/printers/1/camera`)).settings.timelapse; return s.fps === 12 && s.interval_s === 1; });
    await page.getByRole("button", { name: "Timelapse", exact: true }).click();
    await page.getByText("Enregistrement", { exact: true }).waitFor();
    const inside = async () => (await call(local, "GET", `${engine}/timelapses`))[0];
    await until("the workshop films", async () => (await inside()).frames >= 4);
    must((await page.getByRole("button", { name: "Arrêter le timelapse" }).count()) === 1, "it can be stopped from here");
    await shot(web, "timelapse-en-cours");
    await page.getByRole("button", { name: "Arrêter le timelapse" }).click();
    await page.getByText("Prêt", { exact: true }).waitFor({ timeout: 30000 });
    const img = page.locator(".thumb img");
    await until("its cover is there", () => img.evaluate((e) => e.naturalWidth === 960 && e.naturalHeight === 540));
    const [film] = await call(context, "GET", `${w}/timelapses`), local_film = await inside();
    const bytes = async (ctx, url, headers) => Buffer.from(await (await ctx.request.get(url, { headers })).body());
    must((await bytes(context, `${w}/timelapses/${film.id}/video`)).equals(await bytes(local, `${engine}/timelapses/${local_film.id}/video`, { Authorization: "Bearer t" })), "the film kept here is the one of the workshop");
    await shot(web, "timelapse-pret");
    await page.locator(".thumb").click();
    const video = web.locator(".modal video");
    must((await video.getAttribute("src")).endsWith(`/timelapses/${film.id}/video`), "played from the workspace");
    // this browser may come without the codec of the film: what is checked then is that it was received
    await until("the player gets it", () => video.evaluate((v) => v.readyState >= 1 || (v.error && v.error.code === 4 && !v.canPlayType('video/mp4; codecs="avc1.42E01E"'))));
    await shot(web, "timelapse-lecture");
    await web.keyboard.press("Escape");
    const [down] = await Promise.all([web.waitForEvent("download"), page.getByRole("link", { name: "MP4" }).click()]);
    must(/\.mp4$/.test(down.suggestedFilename()), "and downloaded under its name");

    // with its print
    await page.getByRole("link", { name: "impression", exact: true }).click();
    await shown(web).locator(".thumb img").first().waitFor();
    must(web.url().includes("/prints/"), "shown on the page of its print");
    await shot(web, "timelapse-impression");

    // where a film is when it is not here (answers of the service replaced, to see each state)
    await context.route(/\/timelapses\?printer_id=/, (r) => r.fulfill({ json: ["awaited", "full", "kept"].map((s, i) => ({ ...film, id: 900 + i, film: s, video_path: null, poster_path: null, error: s === "kept" ? "Le film n'a pas pu être envoyé : il reste dans l'atelier." : null })) }));
    await web.goto(`${CLOUD}/#/queue`);
    await web.goto(`${CLOUD}/#/printers/${id}`);
    await web.reload();
    await shown(web).getByText("Caméra & timelapses", { exact: true }).click();
    for (const text of ["En route", "En attente", "Dans l'atelier"]) await shown(web).getByText(text, { exact: true }).waitFor();
    must(await shown(web).getByRole("link", { name: "MP4" }).count() === 0 && await shown(web).locator(".play-overlay").count() === 0, "a film that is not here is not offered");
    await shot(web, "timelapse-etats");
    await context.unroute(/\/timelapses\?printer_id=/);
    await web.reload();
    await shown(web).getByText("Caméra & timelapses", { exact: true }).click();

    // deleted here, not there
    await shown(web).getByRole("button", { name: "Supprimer", exact: true }).click();
    await web.getByText("Le film de l'atelier reste sur son ordinateur.").waitFor();
    await web.locator(".modal").getByRole("button", { name: "Supprimer" }).click();
    await shown(web).getByText("Aucun timelapse", { exact: true }).waitFor();
    must((await inside()).status === "done" && (await call(context, "GET", `${w}/cloud`)).usage.storage_mb === 0, "deleted here, kept in the workshop, and the space is given back");
    await web.goto(`${CLOUD}/#/bridges`);
    await shown(web).getByText("partagés par le Bridge", { exact: true }).waitFor();
    must(problems.length === 0, `no error (${problems.join(" | ")})`);
  } catch (e) {
    if (SHOTS) for (const c of browser.contexts()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${browser.contexts().indexOf(c)}-${i}.png`) });
    throw new Error(`${e.message}\n${problems.join("\n")}`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
