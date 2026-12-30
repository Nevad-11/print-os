// The first path of PRINT OS Cloud in a real browser: account, workspace, Bridge, printer, live state, command.
// Started by test_browser.py, or by hand against a running service:
//   URL=http://127.0.0.1:8790 BRIDGE_DIR=/tmp/bridge PYTHON=python node tests/cloud/browser_path.cjs
// The Bridge is the real one, started by its command line. SHOTS=folder keeps screenshots.
const { chromium, devices } = require("playwright");
const { execFileSync, spawn } = require("child_process");
const path = require("path");

const URL_ = process.env.URL, PY = process.env.PYTHON || "python", DIR = process.env.BRIDGE_DIR, SHOTS = process.env.SHOTS;
const env = { ...process.env, PRINTOS_LANG: "fr", PRINTOS_DISABLE_KEYRING: "1" };
const cwd = path.join(__dirname, "..", "..");
const bridge = (...args) => execFileSync(PY, ["-m", "printos.bridge", "--data-dir", DIR, ...args], { cwd, env, encoding: "utf8" });
const must = (ok, what) => { if (!ok) throw new Error(what); console.log("ok", what); };

(async () => {
  const browser = await chromium.launch();
  let running;
  try {
    const context = await browser.newContext({ locale: "fr-FR", viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const problems = [];
    page.on("pageerror", (e) => problems.push(`error: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !/401/.test(m.text())) problems.push(`console: ${m.text()}`); });
    page.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${r.status()} ${r.request().method()} ${r.url()}`); });
    const shot = async (name, p = page) => { if (SHOTS) { await p.waitForTimeout(350); await p.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
    const button = (name, p = page) => p.getByRole("button", { name, exact: true });

    // 1. PRINT OS opens in a browser
    await page.goto(URL_);
    await page.getByRole("heading", { name: /Votre atelier d'impression 3D/ }).waitFor();
    must(await page.locator(".welcome-top img").evaluateAll((all) => all.length === 2 && all.every((i) => i.complete && i.naturalWidth > 0)), "a visitor is told what it is, with its pictures");
    await shot("0-accueil");
    await page.getByRole("link", { name: "Se connecter" }).first().click();
    await page.getByRole("heading", { name: "Connexion" }).waitFor();
    await shot("1-connexion");
    must(true, "opens in a browser");

    // 2. an account
    await button("Créer un compte").click();
    await page.getByLabel("Nom").fill("Ada Martin");
    await page.getByLabel("Adresse e-mail").fill("ada@example.org");
    await page.getByLabel("Choisissez un mot de passe").fill("correct horse battery");
    await shot("2-compte");
    await button("Créer mon compte").click();

    // 3. a workspace
    await page.getByRole("heading", { name: "Créez votre espace" }).waitFor();
    must((await context.cookies()).some((c) => c.httpOnly && c.sameSite === "Lax"), "signed in with a cookie scripts cannot read");
    await page.getByLabel("Nom de l'espace").fill("Atelier du port");
    await shot("3-espace");
    await button("Créer l'espace").click();
    await page.getByRole("heading", { name: "Bienvenue dans PRINT OS" }).waitFor();
    await shot("3-accueil-vide");
    must(true, "workspace created");

    // 4. a Bridge: code, same fingerprint on both sides, approval
    await page.locator(".card").getByRole("button", { name: "Associer", exact: true }).click();
    await page.getByRole("button", { name: "Associer un Bridge" }).first().click();
    const code = (await page.locator(".pair-code").innerText()).trim();
    await shot("4-code");
    const out = bridge("pair", code, "--cloud", URL_, "--name", "PC de l'atelier", "--yes");
    const print = out.match(/[A-Z2-7]{5}(-[A-Z2-7]{5}){3}/)[0];
    await page.locator(".fingerprint").waitFor();
    must((await page.locator(".fingerprint").innerText()).trim() === print, `same fingerprint in the browser and on the Bridge (${print})`);
    await shot("4-empreinte");
    await page.getByRole("button", { name: "Elle est identique, approuver" }).click();

    // 5. it connects by itself, outwards
    running = spawn(PY, ["-m", "printos.bridge", "--data-dir", DIR, "run"], { cwd, env, stdio: "ignore" });
    await page.getByText("En ligne", { exact: true }).waitFor();
    must(true, "Bridge online, seen without reloading the page");

    // 6. the printer is found by the Bridge on its network
    await button("Rechercher des imprimantes").click();
    await page.locator(".modal .list-item").first().waitFor({ timeout: 60000 });
    await shot("6-recherche");
    await page.locator(".modal").getByRole("button", { name: "Ajouter", exact: true }).first().click();
    await page.locator(".modal").getByLabel("Nom").fill("Neptune 4");
    await button("Ajouter cette imprimante").click();
    await page.locator(".model-card", { hasText: "Neptune 4" }).waitFor();
    must(true, "printer found by the Bridge and added");

    // 7. its state, live, on the dashboard
    await page.locator("nav").getByText("Tableau de bord").click();
    const row = page.locator(".list-item", { hasText: "Neptune 4" }).first();
    await row.getByText("Impression", { exact: true }).waitFor();
    await row.getByText(/support_etagere\.gcode/).waitFor();
    const seen = await row.innerText();
    await page.waitForFunction((t) => [...document.querySelectorAll(".list-item")].some((e) => e.innerText.includes("Neptune 4") && e.innerText !== t), seen, { timeout: 30000 });
    must(true, "state moves on the dashboard without reloading");
    await page.locator(".stat", { hasText: "1 en cours" }).waitFor();
    must(true, "the print under way when the printer was added is in the history");
    await shot("7-tableau-de-bord");
    await row.click();
    await page.getByRole("heading", { name: "Neptune 4" }).waitFor();
    await page.getByRole("tab", { name: "Commandes machine" }).click();
    await page.getByText(/Les commandes de la machine ne sont pas autorisées par/).waitFor();
    await page.getByRole("tab", { name: "Vue d'ensemble" }).click();
    must(await page.getByText("ne sont pas autorisés sur ce Bridge").isVisible() && !(await button("Pause").isVisible()), "no command while the Bridge does not allow it");
    await shot("7-imprimante");

    // a command: allowed on the Bridge, confirmed by a person, carried out by the printer
    bridge("allow", "machine_control");
    await button("Pause").click();
    await page.locator(".modal").getByRole("button", { name: "Annuler" }).click();
    must(await button("Pause").isVisible(), "cancelled confirmation: nothing sent");
    await button("Pause").click();
    await shot("8-confirmation");
    await page.locator(".modal").getByRole("button", { name: "Pause", exact: true }).click();
    await page.locator(".page-slot:not([hidden]) .page-head .badge", { hasText: "En pause" }).waitFor();
    must(true, "pause confirmed, and carried out by the printer");
    await button("Reprendre").click();
    await page.locator(".modal").getByRole("button", { name: "Reprendre", exact: true }).click();
    await button("Pause").waitFor();

    // every page opens; none asks the server for something it does not serve
    for (const p of ["prints", "postprocess", "maintenance", "inventory", "inventory/consumables", "inventory/profiles", "costs", "notifications", "bridges",
      "members", "settings/space", "settings/costs", "settings/security", "settings/account", "search?q=neptune", "dashboard"]) {
      await page.goto(`${URL_}/#/${p}`);
      await page.waitForLoadState("networkidle").catch(() => {});      // the event stream may keep it busy
      await page.locator(".page-slot:not([hidden]) h1").first().waitFor();
      await shot(`page-${p.replace(/\W+/g, "-")}`);
    }
    must(true, "every page opens");

    // someone invited to look: their own account, in English and in the dark, and nothing to press that would be refused
    await page.goto(`${URL_}/#/members`);
    await button("Inviter").click();
    await page.locator(".modal").getByLabel("Adresse e-mail").fill("bob@example.org");
    await page.locator(".modal").getByLabel("Rôle").selectOption("viewer");
    await button("Envoyer l'invitation").click();
    const link = await page.locator(".modal .command code").innerText();
    await shot("8-invitation");
    await button("Terminé").click();
    const other = await browser.newContext({ locale: "en-US", colorScheme: "dark", viewport: { width: 1280, height: 800 }, deviceScaleFactor: SHOTS ? 2 : 1 });
    const bob = await other.newPage();
    bob.setDefaultTimeout(15000);
    bob.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`viewer: ${r.status()} ${r.request().method()} ${r.url()}`); });
    await bob.goto(link);
    await bob.getByRole("button", { name: "Create an account" }).click();
    let answer;                                                       // a slow connection: what the invitation says comes late
    await bob.route("**/api/invitations/show", async (r) => { await new Promise((done) => { answer = done; }); await r.continue(); });
    const asked = bob.waitForRequest("**/api/invitations/show");
    await bob.reload();
    await asked;
    const address = bob.getByLabel("E-mail address");
    await bob.getByLabel("Name").fill("Bob");
    must(!(await address.isEditable()) && await bob.getByRole("button", { name: "Create my account" }).isDisabled(), "no account before the invitation is known");
    answer();
    await bob.waitForFunction(() => document.querySelector("input[type=email]").value === "bob@example.org");
    must(!(await address.isEditable()), "the invitation says for whom it is");
    await bob.getByLabel("Choose a password").fill("a sentence of my own");
    await bob.getByRole("button", { name: "Create my account" }).click();
    await bob.getByRole("heading", { name: "Dashboard" }).waitFor();
    await bob.locator(".list-item", { hasText: "Neptune 4" }).first().waitFor();
    await shot("viewer-dashboard", bob);
    const allowed = /^(|Menu|Bob|Atelier du port|All|Resins?|Filaments?|Overview|Prints.*|Profiles.*|Maintenance|Log|Previous|Next|Close|Rechercher.*|Search.*|Command palette|Materials|Consumables|Profiles)$/;
    for (const p of ["printers", "printers/1", "prints", "postprocess", "maintenance", "inventory", "inventory/consumables", "inventory/profiles", "bridges", "members"]) {
      await bob.goto(`${URL_}/#/${p}`);
      const main = bob.locator(".page-slot:not([hidden])");
      await main.locator("h1").first().waitFor();
      await bob.waitForTimeout(250);
      const names = (await main.getByRole("button").all()).map((b) => b.evaluate((e) => (e.getAttribute("aria-label") || e.innerText).trim()));
      const extra = (await Promise.all(names)).filter((n) => !allowed.test(n));
      must(!extra.length || (p === "members" && extra.join() === "Leave the workspace"), `nothing to press for a viewer: ${p} ${extra.length ? JSON.stringify(extra) : ""}`);
    }
    await other.close();

    // the Bridge stops: said on the screen, never shown as "available"
    running.kill("SIGKILL"); running = undefined;
    await page.locator("nav").getByText("Imprimantes").click();
    await page.goto(`${URL_}/#/printers`);
    await page.locator(".page-slot:not([hidden]) .model-card .badge", { hasText: "Bridge hors ligne" }).waitFor({ timeout: 40000 });
    must(true, "Bridge offline said on the screen");
    await shot("9-bridge-hors-ligne");

    // on a phone, with the session of the same person
    const phone = await browser.newContext({ ...devices["iPhone 14"], locale: "fr-FR", storageState: await context.storageState() });
    const small = await phone.newPage();
    for (const p of ["dashboard", "bridges", "settings/account"]) {
      await small.goto(`${URL_}/#/${p}`);
      await small.locator(".page-slot:not([hidden]) h1").first().waitFor();
      await small.waitForTimeout(300);
      const over = await small.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      must(over <= 0, `fits on a phone: ${p}`);
      await shot(`tel-${p.replace(/\W+/g, "-")}`, small);
    }

    // signing out closes it everywhere on this browser
    await page.locator(".topbar").getByRole("button", { name: "ada@example.org" }).click();
    await page.getByRole("menuitem", { name: "Se déconnecter" }).click();
    await page.getByRole("heading", { name: "Connexion" }).waitFor();
    must(true, "signed out");
    if (problems.length) throw new Error("problems on the pages:\n" + [...new Set(problems)].join("\n"));
    must(true, "no error in the browser console, no refused request");
  } catch (e) {
    if (SHOTS) for (const [n, c] of browser.contexts().entries()) for (const [i, p] of c.pages().entries()) await p.screenshot({ path: path.join(SHOTS, `failed-${n}-${i}.png`) }).catch(() => {});
    console.error(String(e.stack || e));
    process.exitCode = 1;
  } finally {
    running?.kill("SIGTERM");
    await browser.close();
  }
})();
