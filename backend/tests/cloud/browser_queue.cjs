// From the queue of PRINT OS Cloud to a machine of the workshop, through the desktop application, in a real browser.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… PRINTER=http://… FILES=folder node browser_queue.cjs
// (SHOTS=folder keeps screenshots). The simulated printer takes a few seconds to receive a file.
const { chromium, devices } = require("playwright");
const fs = require("fs");
const path = require("path");
const { CLOUD, DESKTOP, PRINTER, FILES, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  const open = async (name, context) => {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`${name} error: ${e.message}`));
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
    for (let i = 0; i < 100; i++) { if (await check()) { console.log(`ok ${what}`); return; } await new Promise((r) => setTimeout(r, 200)); }
    throw new Error(`did not happen in time: ${what}`);
  };
  try {
    // an account seen from Montréal, for a workshop in Paris; its computer is associated and its printer followed
    const context = await browser.newContext({ ...view, timezoneId: "America/Montreal" });
    const local = await browser.newContext(view);
    const engine = new URL(DESKTOP).origin + "/api";
    await call(context, "POST", `${CLOUD}/api/auth/signup`, { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call(context, "GET", `${CLOUD}/api/me`)).organizations[0].id;
    const w = `${CLOUD}/api/w/` + (await call(context, "POST", `${CLOUD}/api/workspaces`, { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" })).id;
    const code = (await call(context, "POST", `${w}/cloud/bridges/codes`)).code;
    await call(local, "POST", `${engine}/bridge/pair`, { cloud: CLOUD, code, name: "PC de l'atelier" });
    await call(context, "POST", `${w}/cloud/bridges/${(await call(context, "GET", `${w}/cloud/bridges`))[0].id}/approve`);
    await until("the printer of the workshop is followed", async () => (await call(context, "GET", `${w}/printers`))[0]?.live?.state === "idle");
    const queue = () => call(context, "GET", `${w}/queue`);
    const orders = async () => (await (await context.request.get(`${PRINTER}/test/orders`)).json()).result;

    // a part and its sliced file
    const web = await open("cloud", context);
    await web.goto(`${CLOUD}/#/queue`);
    await web.getByText("File d'attente vide").waitFor();
    await shown(web).locator(".page-head").getByRole("button", { name: "Ajouter" }).click();
    const modal = shown(web).locator(".modal");
    await modal.getByLabel("Pièce", { exact: true }).fill("Support d'étagère");
    await modal.getByLabel("Exemplaires").fill("3");
    const huge = path.join(FILES, "énorme.gcode"), gcode = path.join(FILES, "support étagère.gcode");
    fs.closeSync(fs.openSync(huge, "w"));
    fs.truncateSync(huge, 1025 * 1024 * 1024);
    fs.writeFileSync(gcode, "; estimated printing time (normal mode) = 1h 30m 0s\nG28\n" + "G1 X10 Y10 E1\n".repeat(200000));
    await modal.locator('input[type="file"]').setInputFiles(huge);
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    await web.getByText("la limite est de 1 Go par fichier").waitFor();
    must((await queue()).length === 0, "a file over the limit is said so before anything is created");
    await modal.locator('input[type="file"]').setInputFiles(gcode);
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    await modal.waitFor({ state: "detached" });
    const row = shown(web).locator(".qrow", { hasText: "Support d'étagère" });
    await row.getByText("support étagère.gcode").waitFor();
    await row.getByText("1 h 30").waitFor();
    must(true, "the part waits with its file, and the duration read in it");

    // the workshop decides: nothing leaves until it is allowed on its computer
    await row.getByRole("button", { name: "Lancer" }).click();
    await modal.getByText("à activer dans l'atelier, sur cet ordinateur").waitFor();
    must(await modal.getByText("Envoyer le fichier puis lancer").count() === 0, "not allowed on the computer of the workshop: sending is not offered");
    await shot(web, "q1-non-autorise");
    await modal.getByRole("button", { name: "Annuler" }).click();
    const app = await open("desktop", local);
    await app.goto(DESKTOP);
    await app.locator("h1").first().waitFor();
    await app.goto(DESKTOP.replace(/\?.*/, "") + "#/settings/general");
    const allow = app.getByLabel("envoyer un fichier tranché à une imprimante et lancer l'impression");
    must(!(await allow.isChecked()), "remote prints are off");
    await allow.click();
    await app.locator(".modal").getByText("PRINT OS ne voit pas si le plateau est vide").waitFor();
    await shot(app, "q2-autoriser");
    await app.locator(".modal").getByRole("button", { name: "Autoriser" }).click();
    await app.waitForFunction((el) => el.checked, await allow.elementHandle());
    await web.goto(`${CLOUD}/#/bridges`);
    await shown(web).locator("dt", { hasText: "Impressions à distance" }).locator("xpath=following-sibling::dd[1]").getByText("autorisées sur le Bridge", { exact: true }).waitFor();
    must(true, "the permission is shown in the cloud");

    // sent, followed, started; the window does not have to stay open
    await web.goto(`${CLOUD}/#/queue`);
    await row.getByRole("button", { name: "Lancer" }).click();
    await modal.getByText("Envoyer le fichier puis lancer").waitFor();
    const go = modal.locator(".modal-foot").getByRole("button", { name: "Lancer" });
    must(await go.isDisabled(), "no start before the machine is said to be ready");
    await modal.getByText("Machine prête.").click();
    await shot(web, "q3-lancer");
    await go.click();
    await modal.getByText("Vous pouvez fermer cette fenêtre").waitFor();
    await modal.getByText("Envoi vers l'imprimante…").waitFor();
    await shot(web, "q4-envoi");
    await modal.getByRole("button", { name: "Fermer" }).last().click();
    await modal.waitFor({ state: "detached" });
    await row.getByText("Envoi en cours · Neptune 4").waitFor();
    await row.getByText("Envoi vers l'imprimante…").waitFor();
    must((await orders()).length === 0, "window closed: the transfer goes on, and is shown in the queue");
    await shot(web, "q5-file");
    await web.locator(".toast", { hasText: "Impression lancée" }).waitFor();
    await row.getByText("En cours · Neptune 4").waitFor();
    must((await orders()).join() === "start support étagère.gcode", "started once, and said so");
    await web.goto(`${CLOUD}/#/dashboard`);
    await shown(web).locator(".card", { hasText: "File d'attente (1)" }).getByText("En cours · Neptune 4").waitFor();
    await shot(web, "q6-tableau");

    await until("the print is followed", async () => (await call(context, "GET", `${w}/prints`)).items[0].status === "printing");
    // stopped on the machine, launched again, then cancelled while the file is on its way
    await context.request.post(`${PRINTER}/printer/print/cancel`);
    await web.goto(`${CLOUD}/#/queue`);
    await row.getByText("Dernière tentative : ").waitFor();
    const start = async () => {
      await row.getByRole("button", { name: "Lancer" }).click();
      await modal.getByText("Envoyer le fichier puis lancer").click();
      await modal.getByText("Machine prête.").click();
      await modal.locator(".modal-foot").getByRole("button", { name: "Lancer" }).click();
      await modal.getByText("Envoi vers l'imprimante…").waitFor();
      await modal.getByRole("button", { name: "Fermer" }).last().click();
    };
    await start();
    await row.getByRole("button", { name: "Annuler le lancement" }).click();
    await row.getByRole("button", { name: "Lancer" }).waitFor();
    await web.waitForTimeout(6000);                              // longer than the machine takes to receive the file
    must((await orders()).join() === "start support étagère.gcode,cancel", "cancelled during the transfer: the machine does not start");
    must(await web.locator(".toast", { hasText: "Impression lancée" }).count() === 0, "and nothing says it did");

    // the plan
    await call(context, "POST", `${w}/queue`, { name: "Boîtier", kind: "fdm", quantity: 1, duration_estimate_s: 10800 });
    await web.goto(`${CLOUD}/#/plan`);
    await shown(web).getByText("Toutes les heures sont celles de l'atelier (Europe/Paris)").waitFor();
    await shown(web).getByRole("button", { name: "Tous les jours 8 h–22 h" }).click();
    await shot(web, "q7-horaires");
    await shown(web).getByRole("button", { name: "Enregistrer" }).click();
    const block = shown(web).getByTitle(/^Boîtier\n/);
    await block.waitFor();
    must(await shown(web).getByText("Rien n'est lancé automatiquement.").count() === 1 && await shown(web).getByText("Lancement", { exact: true }).count() === 0,
      "no automatic start is offered from the cloud");
    // one clock on the page: the times written by the service and those written by the browser
    const [, from, to] = (await block.getAttribute("title")).match(/Lancer .*?(\d\d:\d\d) · fin .*?(\d\d:\d\d)/);
    const step = shown(web).locator(".list-item", { hasText: "lancer « Boîtier »" });
    must((await step.innerText()).includes(`fin vers`) && (await step.innerText()).includes(to), `the plan has one clock: ${from} to ${to}`);
    const paris = new Date((await call(context, "GET", `${w}/planner/plan`)).jobs.find((j) => j.name === "Boîtier").end * 1000)
      .toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Paris" });
    must(to === paris, "and it is the clock of the workshop");
    const box = await block.boundingBox();
    await web.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await web.mouse.down();
    await web.mouse.move(box.x + box.width / 2 + 60, box.y + box.height / 2, { steps: 6 });
    await web.mouse.up();
    await shown(web).locator(".card", { hasText: "Placées à la main" }).getByText("Boîtier").waitFor();
    must((await call(context, "GET", `${w}/planner/plan`)).pins.length === 1, "a print moved with the mouse stays where it was put");
    await shown(web).locator(".card", { hasText: "Calendrier" }).first().scrollIntoViewIfNeeded();
    await shot(web, "q8-plan");
    await shown(web).getByRole("button", { name: "Appliquer à la file" }).click();
    await shown(web).locator(".modal").getByRole("button", { name: "Appliquer" }).click();
    await shown(web).locator(".modal").waitFor({ state: "detached" });

    // someone who may only look
    const link = (await call(context, "POST", `${w}/cloud/invitations`, { email: "bob@example.org", role: "viewer" })).link;
    const other = await browser.newContext(view);
    await call(other, "POST", `${CLOUD}/api/auth/signup`, { email: "bob@example.org", password: "a sentence of my own", name: "Bob" });
    await call(other, "POST", `${CLOUD}/api/invitations/accept`, { token: link.split("token=")[1] });
    const bob = await open("viewer", other);
    await bob.goto(`${CLOUD}/#/queue`);
    await shown(bob).locator(".qrow", { hasText: "Boîtier" }).waitFor();
    must(await shown(bob).locator(".qrow button, .page-head .btn.primary, [draggable=true]").count() === 0, "a viewer sees the queue without changing it");
    await bob.goto(`${CLOUD}/#/plan`);
    await shown(bob).getByTitle(/^Boîtier\n/).waitFor();
    must(await shown(bob).getByRole("button", { name: /Horaires et réglages|Appliquer|Libérer|Lancer/ }).count() === 0, "a viewer sees the plan without changing it");
    await shot(bob, "q9-lecteur");

    const phone = await browser.newContext({ ...devices["iPhone 14"], locale: "fr-FR", storageState: await context.storageState() });
    const small = await open("phone", phone);
    for (const p of ["queue", "plan"]) {
      await small.goto(`${CLOUD}/#/${p}`);
      await shown(small).getByText("Boîtier").first().waitFor();
      must(await small.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `fits on a phone: ${p}`);
      await shot(small, `q-tel-${p}`);
    }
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
