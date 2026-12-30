// The protection of an account in a real browser: second factor (its QR code read as a telephone does), recovery code,
// change of address, and the way back for whoever lost the account.
// Run by test_browser.py: CLOUD=http://… LOG=file node browser_account.cjs (SHOTS=folder keeps screenshots).
const { chromium } = require("playwright");
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const { CLOUD, LOG, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };
const PASSWORD = "une phrase bien à moi";

/** What an authenticator application shows (RFC 6238), written apart from the service. */
function code(secret) {
  let bits = "";
  for (const c of secret) bits += "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const at = Buffer.alloc(8); at.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = crypto.createHmac("sha1", key).update(at).digest(), o = h[19] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, "0");
}
const link = (page) => {
  const all = [...fs.readFileSync(LOG, "utf8").matchAll(new RegExp(`/#/${page}\\?token=([\\w-]+)`, "g"))];
  if (!all.length) throw new Error(`no ${page} link in the e-mails`);
  return `${CLOUD}/#/${page}?token=${all.at(-1)[1]}`;
};

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  let expected = 0;                                     // refusals that the test causes
  try {
    const context = await browser.newContext({ locale: "fr-FR", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: SHOTS ? 2 : 1, acceptDownloads: true });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", (e) => problems.push(`error: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("Failed to load resource")) problems.push(`console: ${m.text()}`); });
    page.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401 && !(r.status() === 403 && expected-- > 0)) problems.push(`${r.status()} ${r.request().method()} ${r.url()}`); });
    const shot = async (name) => { if (SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
    const call = async (method, url, data) => {
      const r = await context.request.fetch(`${CLOUD}${url}`, { method, headers: HEADERS, data });
      if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
      return r.json();
    };
    const account = async () => { await page.goto(`${CLOUD}/#/settings/account`); await page.getByRole("heading", { name: "Double authentification" }).waitFor(); };
    const dialog = page.getByRole("dialog");
    // away first: a page left open reloads by itself when its session ends, and two reloads at once abort each other
    const signOut = async () => { await page.goto("about:blank"); await call("POST", "/api/auth/logout"); await page.goto(`${CLOUD}/#/login`); await page.getByRole("heading", { name: "Connexion" }).waitFor(); };
    const signIn = async (email, password) => {
      await page.getByLabel("Adresse e-mail").fill(email);
      await page.getByLabel("Mot de passe").fill(password);
      await page.getByRole("button", { name: "Se connecter" }).click();
    };

    await call("POST", "/api/auth/signup", { email: "ada@example.org", password: PASSWORD, name: "Ada" });
    const org = (await call("GET", "/api/me")).organizations[0].id;
    await call("POST", "/api/workspaces", { organization_id: org, name: "Atelier du port", timezone: "Europe/Paris" });
    await page.goto(link("verify"));
    await page.getByRole("heading", { name: "Adresse confirmée" }).waitFor();

    await account();
    await page.getByRole("button", { name: "Activer…" }).click();
    await dialog.getByLabel("Mot de passe actuel").fill(PASSWORD);
    await dialog.getByRole("button", { name: "Continuer" }).click();
    const secret = (await dialog.locator(".secret").innerText()).replace(/\s/g, "");
    must(/^[A-Z2-7]{32}$/.test(secret), "the key, to copy by hand");
    must(await dialog.getByRole("img", { name: "QR code" }).evaluate((e) => e.querySelector("path").getAttribute("d").length > 1000), "and its QR code");
    await shot("compte-activation");
    await dialog.getByLabel("Entrez le code affiché").fill(code(secret));
    await dialog.getByRole("button", { name: "Activer", exact: true }).click();
    await page.getByRole("dialog", { name: "Vos codes de secours" }).waitFor();
    const codes = await dialog.locator(".recovery li").allInnerTexts();
    must(codes.length === 10, "ten recovery codes");
    await shot("compte-codes");
    await page.keyboard.press("Escape");
    must(await dialog.isVisible(), "not lost by a key pressed by mistake");
    const file = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "Télécharger" }).click();
    must(fs.readFileSync(await (await file).path(), "utf8") === codes.join("\n") + "\n", "saved in a file");
    await dialog.getByRole("button", { name: "Je les ai gardés" }).click();
    await page.getByText("Un code de votre téléphone est demandé à chaque connexion.").waitFor();
    await shot("compte-active");

    await signOut();
    await signIn("ada@example.org", PASSWORD);
    await page.getByLabel("Code à 6 chiffres").fill("nope");
    await shot("compte-connexion");
    await page.getByRole("button", { name: "Se connecter" }).click();
    await page.getByText("Code incorrect, expiré ou déjà utilisé.").waitFor();
    must(await page.getByRole("heading", { name: "Double authentification" }).isVisible(), "a wrong code does not open, and can be corrected");
    await page.getByLabel("Code à 6 chiffres").fill(codes[0]);
    await page.getByRole("button", { name: "Se connecter" }).click();
    await page.locator(".space-pick").waitFor();
    console.log("ok a recovery code opens");

    // asked of everybody: whoever has none is stopped at the door, even with the page open, and enters again with one
    const invited = await call("POST", `/api/w/${(await call("GET", "/api/me")).workspaces[0].id}/cloud/invitations`, { email: "bob@example.org", role: "operator" });
    const other = await browser.newContext({ locale: "fr-FR", viewport: { width: 390, height: 844 }, deviceScaleFactor: SHOTS ? 2 : 1 });
    const bob = await other.newPage();
    bob.setDefaultTimeout(15000);
    bob.on("pageerror", (e) => problems.push(`error: ${e.message}`));
    await bob.goto(CLOUD + invited.link.slice(invited.link.indexOf("/#/")));
    await bob.getByRole("button", { name: "Créer un compte" }).click();
    await bob.getByLabel("Nom").fill("Bob");
    await bob.getByLabel("Choisissez un mot de passe").fill(PASSWORD);
    await bob.getByRole("button", { name: "Créer mon compte" }).click();
    await bob.locator(".topbar").waitFor();
    await page.goto(`${CLOUD}/#/members`);
    await page.getByText("Sans double authentification").waitFor();
    await page.getByRole("button", { name: "L'exiger…" }).click();
    await dialog.getByLabel("Mot de passe actuel").fill(PASSWORD);
    await dialog.getByLabel("Code à 6 chiffres ou code de secours").fill(codes[4]);
    await shot("membres-exiger");
    await dialog.getByRole("button", { name: "L'exiger" }).click();
    await page.getByText("Accès fermé : sans double authentification").waitFor();
    await shot("membres-exige");
    await bob.goto(`${CLOUD}/#/queue`);
    await bob.getByRole("heading", { name: "Un code en plus du mot de passe" }).waitFor();
    must(await bob.locator(".topbar").count() === 0, "an open page closes");
    if (SHOTS) await bob.screenshot({ path: path.join(SHOTS, "membre-porte.png") });
    await bob.getByRole("button", { name: "Activer…" }).click();
    await bob.getByLabel("Mot de passe actuel").fill(PASSWORD);
    await bob.getByRole("button", { name: "Continuer" }).click();
    const key = (await bob.locator(".secret").innerText()).replace(/\s/g, "");
    await bob.getByLabel("Entrez le code affiché").fill(code(key));
    await bob.getByRole("button", { name: "Activer", exact: true }).click();
    await bob.getByRole("button", { name: "Je les ai gardés" }).click();
    await bob.locator(".topbar").waitFor();
    console.log("ok opened again, with the second factor");
    await other.close();
    await page.reload();
    await page.getByText("Double authentification obligatoire").waitFor();
    must(await page.getByText("Accès fermé").count() === 0, "and the list says so");

    // a second owner, under another name
    await page.getByRole("button", { name: "Renommer…" }).click();
    await dialog.getByLabel("Nom").fill("Impressions du port");
    await dialog.getByRole("button", { name: "Enregistrer" }).click();
    await page.getByText("Organisation « Impressions du port »").waitFor();
    must(await page.getByLabel("Rôle de Ada dans l'organisation").count() === 0, "the only owner cannot leave the place empty");
    await shot("organisation");
    await page.getByLabel("Rôle de Bob dans l'organisation").selectOption({ label: "Propriétaire" });
    await dialog.getByText("Peut aussi vous retirer.").waitFor();
    await dialog.getByLabel("Mot de passe actuel").fill(PASSWORD);
    await dialog.getByLabel("Code à 6 chiffres ou code de secours").fill(codes[5]);
    await shot("organisation-proprietaire");
    await dialog.getByRole("button", { name: "Changer le rôle" }).click();
    await page.getByLabel("Rôle de Ada dans l'organisation").waitFor();
    must(await page.getByLabel("Rôle de Bob dans l'organisation").inputValue() === "owner", "two owners, and either may now leave");

    // the address
    await account();
    await page.getByRole("button", { name: "Changer…" }).click();
    await dialog.getByLabel("Nouvelle adresse").fill("ada@new.example");
    await dialog.getByLabel("Mot de passe actuel").fill(PASSWORD);
    await dialog.getByLabel("Code à 6 chiffres ou code de secours").fill(codes[0]);
    await shot("compte-adresse");
    expected = 1;
    await dialog.getByRole("button", { name: "Envoyer le lien" }).click();
    await page.getByText("Code incorrect, expiré ou déjà utilisé.").first().waitFor();
    await dialog.getByLabel("Code à 6 chiffres ou code de secours").fill(codes[1]);
    await dialog.getByRole("button", { name: "Envoyer le lien" }).click();
    await dialog.waitFor({ state: "detached" });
    await page.goto(link("email"));
    await page.getByRole("heading", { name: "Adresse confirmée" }).waitFor();
    await page.getByRole("button", { name: "Continuer" }).click();
    await account();
    await page.getByText("ada@new.example").first().waitFor();
    console.log("ok the new address, once its link is opened");

    // it was not her: the message received at the former address
    await page.goto(link("restore"));
    await page.getByRole("heading", { name: "Récupérer mon compte" }).waitFor();
    await shot("compte-recuperation");
    await page.getByRole("button", { name: "Récupérer mon compte" }).click();
    await page.getByRole("heading", { name: "Nouveau mot de passe" }).waitFor();
    await page.getByLabel("Choisissez un mot de passe").fill("une tout autre phrase");
    await page.getByRole("button", { name: "Enregistrer" }).click();
    await page.getByRole("heading", { name: "Connexion" }).waitFor();
    await signIn("ada@example.org", "une tout autre phrase");
    await page.getByLabel("Code à 6 chiffres").fill(codes[2]);
    await page.getByRole("button", { name: "Se connecter" }).click();
    await page.locator(".space-pick").waitFor();
    console.log("ok the account is back, with its first address");

    await account();
    await page.setViewportSize({ width: 390, height: 844 });
    await shot("compte-telephone");
    must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "fits a telephone");
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByRole("button", { name: "Désactiver…" }).click();
    await dialog.getByText("ses espaces vous seront fermés").waitFor();
    await dialog.getByLabel("Mot de passe actuel").fill("une tout autre phrase");
    await dialog.getByLabel("Code à 6 chiffres ou code de secours").fill(codes[3]);
    await dialog.getByRole("button", { name: "Désactiver", exact: true }).click();
    await page.getByRole("heading", { name: "Un code en plus du mot de passe" }).waitFor();
    console.log("ok turned off, and stopped at the same door");
    if (problems.length) throw new Error(problems.join("\n"));
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
