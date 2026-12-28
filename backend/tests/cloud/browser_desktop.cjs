// The desktop application associated from its own settings page, with the cloud in another window.
// Run by test_browser.py: CLOUD=http://… DESKTOP=http://…/?token=… node browser_desktop.cjs   (SHOTS=folder keeps screenshots)
const { chromium } = require("playwright");
const { CLOUD, DESKTOP, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  const open = async (name) => {
    const page = await (await browser.newContext({ locale: "fr-FR", viewport: { width: 1280, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 })).newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`${name}: ${e.message}`));
    page.on("response", (r) => { if (r.status() >= 500) problems.push(`${name}: ${r.status()} ${r.url().split("?")[0]}`); });
    return page;
  };
  const shot = async (page, name) => { if (SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: `${SHOTS}/${name}.png` }); } };
  const [web, app] = [await open("cloud"), await open("desktop")];
  try {
    await web.goto(CLOUD);
    await web.getByRole("link", { name: "Créer un compte" }).first().click();
    await web.getByLabel("Nom").fill("Ada Martin");
    await web.getByLabel("Adresse e-mail").fill("ada@example.org");
    await web.getByLabel("Choisissez un mot de passe").fill("une phrase bien à moi");
    await web.getByRole("button", { name: "Créer mon compte" }).click();
    await web.getByLabel("Nom de l'espace").fill("Atelier du port");
    await web.getByRole("button", { name: "Créer l'espace" }).click();
    await web.getByRole("button", { name: "Associer", exact: true }).click();
    await web.getByRole("button", { name: "Associer un Bridge" }).first().click();
    const code = (await web.locator(".pair-code").innerText()).trim();
    await shot(web, "d1-code");

    await app.goto(DESKTOP);
    await app.locator("h1").first().waitFor();
    await app.goto(DESKTOP.replace(/\?.*/, "") + "#/settings/general");
    const card = app.locator(".card", { has: app.getByRole("heading", { name: "PRINT OS Cloud" }) });
    await card.scrollIntoViewIfNeeded();
    await shot(app, "d2-carte");
    await card.getByLabel("Adresse du service").fill(CLOUD);
    await card.getByLabel("Code d'association").fill("AAAAA-AAAAA");
    await card.getByRole("button", { name: "Continuer" }).click();
    await app.getByText("Code inconnu").first().waitFor();
    must(await app.locator(".modal").count() === 0, "a wrong code goes no further");
    await card.getByLabel("Code d'association").fill(code.toLowerCase());
    await card.getByRole("button", { name: "Continuer" }).click();
    await app.locator(".modal").getByText("« Atelier du port » de « Ada Martin »").waitFor();
    await app.locator(".modal").getByLabel("Nom de cet ordinateur").fill("PC de l'atelier");
    await shot(app, "d3-accord");
    await app.locator(".modal").getByRole("button", { name: "Associer", exact: true }).click();
    const here = (await card.locator(".callout .fingerprint").innerText()).trim();
    const there = (await web.locator(".callout .fingerprint").innerText()).trim();
    must(here === there && /^[A-Z2-7]{5}(-[A-Z2-7]{5}){3}$/.test(here), "same fingerprint in the application and in the browser");
    await shot(app, "d4-empreinte");
    await web.getByRole("button", { name: "Elle est identique, approuver" }).click();
    await card.getByText("connecté", { exact: true }).waitFor();
    must(true, "approval seen in the application without reloading");
    await web.goto(`${CLOUD}/#/dashboard`);
    await web.locator(".list-item", { hasText: "Neptune 4" }).first().waitFor();
    must(true, "the application's printer is on the cloud's dashboard");

    const control = card.getByLabel("mettre en pause, reprendre et arrêter une impression");
    must(!(await control.isChecked()), "remote commands are off");
    await control.click();
    await app.locator(".modal").getByRole("button", { name: "Annuler" }).click();
    must(!(await control.isChecked()), "cancelled: still off");
    await control.click();
    await shot(app, "d5-commandes");
    await app.locator(".modal").getByRole("button", { name: "Autoriser" }).click();
    await app.waitForFunction((el) => el.checked, await control.elementHandle());
    await shot(app, "d6-connecte");
    await web.goto(`${CLOUD}/#/printers/1`);
    await web.getByRole("button", { name: "Pause" }).waitFor();
    must(true, "allowed in the application: the command appears in the cloud");

    // the rest of the workshop, in a file the person carries from one window to the other
    const download = app.waitForEvent("download");
    await card.getByRole("link", { name: "Préparer un fichier d'import" }).click();
    const file = await (await download).path();
    must((await download).suggestedFilename().startsWith("printos-atelier-"), "file prepared by the application");
    await web.goto(`${CLOUD}/#/settings`);
    const choose = async (what) => {
      const chooser = web.waitForEvent("filechooser");
      await web.locator(".modal").getByRole("button", { name: /Choisir le fichier|Autre fichier/ }).click();
      await (await chooser).setFiles(what);
    };
    await web.getByRole("button", { name: "Importer depuis l'application…" }).click();
    const dialog = web.locator(".modal");
    await shot(web, "d7-importer");
    await choose({ name: "photo.gz", mimeType: "application/gzip", buffer: Buffer.from("pas une archive") });
    await web.getByText("Ce fichier n'est pas un fichier préparé par PRINT OS").waitFor();
    await choose(file);
    await dialog.getByText("Déjà ici grâce à un Bridge").waitFor();
    const report = await dialog.innerText();
    for (const line of ["Résines et filaments\n1", "Impressions\n2", "Tâches d'entretien\n1", "Impressions en cours\n1"]) must(report.replace(/\s*\n\s*/g, "\n").includes(line), `announced: ${line.replace("\n", " ")}`);
    await shot(web, "d8-rapport");
    await dialog.getByRole("button", { name: "Importer", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    await web.goto(`${CLOUD}/#/inventory`);
    await web.locator(".page-slot:not([hidden])").getByText("PLA Noir").first().waitFor();
    must(true, "the stock of the workshop is in the cloud");
    await web.goto(`${CLOUD}/#/printers`);
    const cards = web.locator(".page-slot:not([hidden])").getByText("Neptune 4", { exact: true });
    await cards.first().waitFor();
    must(await cards.count() === 1, "the printer is not doubled");
    await web.goto(`${CLOUD}/#/settings`);
    await web.getByRole("button", { name: "Importer depuis l'application…" }).click();
    await choose(file);
    await dialog.getByText("ont déjà été importées").waitFor();
    must(await dialog.getByRole("button", { name: "Importer", exact: true }).isDisabled(), "the same workshop is not brought twice");
    await shot(web, "d9-deja");
    await web.setViewportSize({ width: 390, height: 844 });
    must(await web.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the dialog fits on a phone");
    await dialog.getByRole("button", { name: "Annuler" }).click();
    await web.setViewportSize({ width: 1280, height: 900 });

    // its AI models, lent to the assistant of the workspace: explained first, seen on the other side
    const models = card.getByLabel("poser leurs questions aux modèles d'IA de cet ordinateur (Ollama, LM Studio…)");
    must(!(await models.isChecked()), "the AI models are not lent unless asked");
    await models.click();
    await app.locator(".modal").getByText("Vos comptes Anthropic et OpenAI ne servent jamais à cela.").waitFor();
    await shot(app, "d9-modeles");
    await app.locator(".modal").getByRole("button", { name: "Autoriser" }).click();
    await app.waitForFunction((el) => el.checked, await models.elementHandle());
    await models.click();
    await app.waitForFunction((el) => !el.checked, await models.elementHandle());
    console.log("ok the AI models are lent after a confirmation, and taken back in one click");

    // then its library, copied by the Bridge itself: allowed on the computer, asked from the workspace
    const copy = web.getByRole("button", { name: "Copier la bibliothèque…" });
    await copy.click();
    await dialog.getByText("« PC de l'atelier » est connecté, mais n'autorise pas cette copie.").waitFor();
    must(await dialog.getByRole("button", { name: "Copier", exact: true }).count() === 0, "nothing to press before it is allowed there");
    await shot(web, "d10-pas-permis");
    await dialog.getByText("Fermer", { exact: true }).click();
    const library = card.getByLabel("copier dans l'espace les modèles 3D, les photos et les notes de l'assistant");
    await library.click();
    await shot(app, "d11-bibliotheque");
    await app.locator(".modal").getByRole("button", { name: "Autoriser" }).click();
    await app.waitForFunction((el) => el.checked, await library.elementHandle());
    await card.getByText("La bibliothèque est copiée quand l'espace le demande").waitFor();
    await copy.click();
    await dialog.getByText("Depuis « PC de l'atelier » :").waitFor();
    must(!(await dialog.getByLabel("Notes de l'assistant").isChecked()), "notes are left out unless asked");
    await dialog.getByLabel("Notes de l'assistant").check();
    await shot(web, "d12-copier");
    await web.setViewportSize({ width: 390, height: 844 });
    must(await web.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "this dialog fits on a phone");
    await web.setViewportSize({ width: 1280, height: 900 });
    await dialog.getByRole("button", { name: "Copier", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    for (const line of ["Modèles 3D : 1 en plus", "Photos des impressions : 1 en plus", "Notes de l'assistant : 1 en plus"]) await web.getByText(line, { exact: true }).waitFor();
    must(true, "one of each arrived, and it is said");
    await shot(web, "d13-copie");
    await web.goto(`${CLOUD}/#/library`);
    await web.locator(".page-slot:not([hidden])").getByText("Crochet mural").first().waitFor();
    must(true, "the model of the computer is in the cloud's library");
    await shot(web, "d14-modeles");
    await web.goto(`${CLOUD}/#/settings`);
    await copy.click();
    await dialog.getByRole("button", { name: "Copier", exact: true }).click();
    await web.getByText("Modèles 3D : 1 déjà ici", { exact: true }).waitFor();
    must(true, "asked again: nothing is doubled");

    await web.goto(`${CLOUD}/#/printers/1`);
    await web.getByRole("button", { name: "Pause" }).waitFor();

    await app.setViewportSize({ width: 390, height: 844 });
    must(await app.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "fits in a narrow window");
    await app.setViewportSize({ width: 1280, height: 900 });
    await card.getByRole("button", { name: "Dissocier" }).click();
    await app.locator(".modal").getByRole("button", { name: "Dissocier" }).click();
    await card.getByRole("button", { name: "Continuer" }).waitFor();
    await web.locator(".page-slot:not([hidden])").getByText("Bridge hors ligne").first().waitFor();
    must(true, "dissociated: offline in the cloud");
    must(!problems.length, `no error ${problems.join(" | ")}`);
  } catch (e) {
    if (SHOTS) for (const [n, p] of [["web", web], ["app", app]]) await p.screenshot({ path: `${SHOTS}/failed-${n}.png` });
    console.error(e.message, problems.join(" | "));
    process.exitCode = 1;
  }
  await browser.close();
})();
