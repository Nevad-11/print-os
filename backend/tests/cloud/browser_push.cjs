// Notifications on a device, the page closed or elsewhere, in a real browser: asked for in the page, sent by the service,
// shown by the worker that stays awake, and what a click opens. One thing is replaced: the push service of the browser's
// maker, which a test must not call. This script plays it: it gives the address, receives what PRINT OS Cloud sends there,
// opens it with the browser's key as RFC 8291 says, and hands it to the worker the way the browser does.
// Run by test_browser.py: CLOUD=http://… node browser_push.cjs (SHOTS=folder keeps screenshots).
const { chromium, devices } = require("playwright");
const crypto = require("crypto");
const http = require("http");
const path = require("path");
const { CLOUD, SHOTS } = process.env;
const must = (ok, what) => { if (!ok) throw new Error(`not as expected: ${what}`); console.log(`ok ${what}`); };
const HEADERS = { "X-PrintOS-Request": "1", "X-PrintOS-Lang": "fr" };

const mine = crypto.createECDH("prime256v1"); mine.generateKeys();
const auth = crypto.randomBytes(16);
const hkdf = (salt, key, info, n) => Buffer.from(crypto.hkdfSync("sha256", key, salt, info, n));
function opened(body) {
  const salt = body.subarray(0, 16), theirs = body.subarray(21, 86), text = body.subarray(86);
  const secret = hkdf(auth, mine.computeSecret(theirs), Buffer.concat([Buffer.from("WebPush: info\0"), mine.getPublicKey(), theirs]), 32);
  const d = crypto.createDecipheriv("aes-128-gcm", hkdf(salt, secret, "Content-Encoding: aes128gcm\0", 16), hkdf(salt, secret, "Content-Encoding: nonce\0", 12));
  d.setAuthTag(text.subarray(-16));
  return Buffer.concat([d.update(text.subarray(0, -16)), d.final()]).subarray(0, -1).toString();
}

(async () => {
  const got = [];
  const maker = http.createServer((req, res) => { const parts = []; req.on("data", (x) => parts.push(x)); req.on("end", () => { got.push({ url: req.url, text: opened(Buffer.concat(parts)) }); res.writeHead(201).end(); }); });
  await new Promise((r) => maker.listen(0, "127.0.0.1", r));
  const PUSH = `http://127.0.0.1:${maker.address().port}`;
  const browser = await chromium.launch({ channel: "chromium" });       // the whole browser: the "headless shell" has no notifications
  const problems = [];
  const open = async (name, context) => {
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    page.on("pageerror", (e) => problems.push(`${name} error: ${e.message}`));
    page.on("response", (r) => { if (r.status() >= 400 && r.status() !== 401) problems.push(`${name} ${r.status()} ${r.request().method()} ${r.url()}`); });
    return page;
  };
  const view = { locale: "fr-FR", viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 };
  const shown = (p) => p.locator(".page-slot:not([hidden])");
  const shot = async (page, name) => { if (SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } };
  const call = async (context, method, url, data) => {
    const r = await context.request.fetch(CLOUD + url, { method, headers: HEADERS, data });
    if (!r.ok()) throw new Error(`${method} ${url}: ${r.status()} ${await r.text()}`);
    return r.json();
  };
  const until = async (what, check) => {
    for (let i = 0; i < 100; i++) { if (await check()) { console.log(`ok ${what}`); return; } await new Promise((r) => setTimeout(r, 150)); }
    throw new Error(`did not happen in time: ${what}`);
  };
  /** What a browser of this machine cannot do without its maker: get an address. The rest is its own. */
  const subscribing = (context) => context.addInitScript(([url, p256dh, secret]) => {
    let now = null;
    const address = () => `${url}/device-${localStorage.getItem("test.address") || 1}`;
    const make = (key) => ({ endpoint: address(), options: { applicationServerKey: key.buffer }, toJSON() { return { endpoint: this.endpoint, keys: { p256dh, auth: secret } }; }, unsubscribe: async () => { now = null; return true; } });
    PushManager.prototype.getSubscription = async () => now;
    PushManager.prototype.subscribe = async ({ applicationServerKey, userVisibleOnly }) => { if (!userVisibleOnly || applicationServerKey.length !== 65) throw new Error("refused"); return (now = make(applicationServerKey)); };
  }, [PUSH, mine.getPublicKey().toString("base64url"), auth.toString("base64url")]);
  const button = (p) => shown(p).getByRole("button", { name: /Prévenir cet appareil|Cet appareil est prévenu/ });

  try {
    const context = await browser.newContext(view);
    await context.grantPermissions(["notifications"], { origin: CLOUD });
    await subscribing(context);
    await call(context, "POST", "/api/auth/signup", { email: "ada@example.org", password: "une phrase bien à moi", name: "Ada" });
    const org = (await call(context, "GET", "/api/me")).organizations[0].id;
    const space = async (name) => (await call(context, "POST", "/api/workspaces", { organization_id: org, name, timezone: "Europe/Paris" })).id;
    const port = await space("Atelier du port");
    const web = await open("ada", context);
    await web.goto(`${CLOUD}/#/notifications`);
    await button(web).click();
    const modal = web.locator(".page-slot:not([hidden]) .modal");
    await modal.getByText("Ce qui se passe dans « Atelier du port » s'affiche sur cet appareil").waitFor();
    await shot(web, "push-ask");
    await modal.getByRole("button", { name: "Activer" }).click();
    await modal.waitFor({ state: "detached" });
    await until("asked for in the page", async () => (await button(web).textContent()) === "Cet appareil est prévenu");        // the page reads its state again
    await until("the first message says that it works", () => got.length === 1 && got[0].text.includes("Notifications activées"));

    // the worker that stays awake shows it
    const worker = context.serviceWorkers()[0] || await context.waitForEvent("serviceworker");
    must(new URL(worker.url()).pathname === "/sw.js", "one worker, for the whole site");
    const cdp = await context.newCDPSession(web);
    let registrationId;
    cdp.on("ServiceWorker.workerRegistrationUpdated", ({ registrations }) => { registrationId = registrations[0]?.registrationId ?? registrationId; });
    await cdp.send("ServiceWorker.enable");
    await until("known to the browser", () => registrationId !== undefined);
    const deliver = (text) => cdp.send("ServiceWorker.deliverPushMessage", { origin: CLOUD, registrationId, data: text });
    const visible = () => worker.evaluate(async () => (await self.registration.getNotifications()).map((n) => ({ title: n.title, body: n.body, page: n.data.page })));
    await deliver(got[0].text);
    await until("shown on the device", async () => (await visible()).length === 1);
    must(JSON.stringify((await visible())[0]) === JSON.stringify({ title: "Notifications activées", body: "Cet appareil sera prévenu pour « Atelier du port ».", page: `open/${port}` }), "as it was written");

    // something happens there while the person looks at another workspace
    const quay = await space("Atelier du quai");
    await call(context, "POST", `/api/w/${port}/postprocess/timers`, { steps: [{ step: "wash", duration_s: 1 }] });
    await until("the end of a wash is pushed", () => got.length === 2);
    const told = JSON.parse(got[1].text);
    must(told.name === "Atelier du port" && told.space === port && told.id > 0, "with the name of the workspace, now that there are two");
    await web.evaluate((id) => localStorage.setItem("printos.cloud.workspace", id), quay);
    await web.goto(`${CLOUD}/#/dashboard`);
    await web.reload();
    await web.locator(".space-pick").getByText("Atelier du quai").waitFor();
    await deliver(got[1].text); await deliver(got[1].text);
    await until("sent twice, shown once", async () => (await visible()).filter((n) => n.title === told.title).length === 1);
    const click = () => worker.evaluate(async (title) => {
      const n = (await self.registration.getNotifications()).find((x) => x.title === title);
      self.dispatchEvent(new NotificationEvent("notificationclick", { notification: n }));
    }, told.title);
    await click();
    await web.locator(".space-pick").getByText("Atelier du port").waitFor();
    await until("a click opens its workspace, then its page", () => web.url().endsWith("/#/postprocess"));
    await until("and it is read", async () => (await call(context, "GET", `/api/w/${port}/notifications`)).items.find((n) => n.id === told.id).read);
    must(!(await visible()).some((n) => n.title === told.title), "and gone from the device");
    // the page was closed: the browser opens that address (which only a real click may do)
    await web.goto("about:blank");
    await web.goto(`${CLOUD}/#/open/${port}/${told.id}`);
    await until("the same, from a closed page", () => web.url().endsWith("/#/postprocess"));
    await web.goto("about:blank");
    await web.goto(`${CLOUD}/#/open/00000000-0000-0000-0000-000000000000/1`);
    await until("a workspace that is no longer theirs: the list, no loop", () => web.url().endsWith("/#/notifications"));

    // fewer of them, and an address that the browser changed
    await button(web).click();
    await modal.getByRole("button", { name: "Alertes et erreurs seulement" }).click();
    await modal.getByRole("button", { name: "Enregistrer" }).click();
    await modal.waitFor({ state: "detached" });
    const state = () => call(context, "GET", `/api/w/${port}/cloud/push`);
    must((await state()).alerts_only === true && got.length === 2, "alerts only, without another welcome");
    await web.evaluate(() => localStorage.setItem("test.address", "2"));
    await web.reload();
    await until("a new address is told when the page opens", async () => (await state()).endpoint === `${PUSH}/device-2`);
    must((await state()).alerts_only === true, "and the choice is kept");
    await call(context, "POST", `/api/w/${port}/postprocess/timers`, { steps: [{ step: "wash", duration_s: 1 }] });
    await call(context, "POST", `/api/w/${port}/materials`, { kind: "resin", name: "Grise", quantity: 100, low_stock_threshold: 200 });
    await until("the wash ended", async () => (await call(context, "GET", `/api/w/${port}/notifications`)).items.length >= 2);
    must(!got.slice(2).some((x) => x.text.includes(told.title)), "nothing for what is not an alert");

    // no longer
    await button(web).click();
    await shot(web, "push-on");
    await modal.getByRole("button", { name: "Ne plus prévenir" }).click();
    await modal.waitFor({ state: "detached" });
    await until("turned off", async () => (await state()).endpoint === null && (await button(web).textContent()) === "Prévenir cet appareil");

    // a person who says no to the browser's question
    const strict = await browser.newContext(view);
    await strict.addInitScript(() => {
      let now = "default";
      Object.defineProperty(Notification, "permission", { get: () => now });
      Notification.requestPermission = async () => (now = "denied");
    });
    await call(strict, "POST", "/api/auth/login", { email: "ada@example.org", password: "une phrase bien à moi" });
    const no = await open("refused", strict);
    await no.goto(`${CLOUD}/#/notifications`);
    await button(no).click();
    await shown(no).locator(".modal").getByRole("button", { name: "Activer" }).click();
    await shown(no).locator(".modal").getByText("Ce navigateur refuse les notifications de ce site").waitFor();
    must(await shown(no).locator(".modal").getByRole("button", { name: "Activer" }).count() === 0, "says how to allow them, and offers nothing that cannot work");
    await strict.close();

    // a telephone of Apple, in Safari: the home screen first
    const apple = await browser.newContext({ ...devices["iPhone 15"], locale: "fr-FR" });
    await apple.addInitScript(() => { delete window.PushManager; });
    await call(apple, "POST", "/api/auth/login", { email: "ada@example.org", password: "une phrase bien à moi" });
    const phone = await open("iPhone", apple);
    await phone.goto(`${CLOUD}/#/notifications`);
    await button(phone).click();
    await shown(phone).locator(".modal").getByText("ajoutez d'abord PRINT OS à l'écran d'accueil").waitFor();
    must(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "fits a telephone");
    await shot(phone, "push-iphone");
    const manifest = await phone.evaluate(async () => (await fetch(document.querySelector('link[rel="manifest"]').href)).json());
    must(manifest.display === "standalone" && (await Promise.all(manifest.icons.map((i) => phone.evaluate(async (u) => (await fetch(u)).ok, i.src)))).every(Boolean), "can be put on the home screen");
    must(problems.length === 0, `no error in the pages ${problems.join(" | ")}`);
  } finally {
    await browser.close();
    maker.close();
  }
})().catch((e) => { console.error(e.message); process.exit(1); });
