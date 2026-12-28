// The pictures of the welcome page of PRINT OS Cloud, taken from a sample workshop, in the language it was filled in:
//   in backend/:  python -m tests.cloud.demo --lang en      then, in frontend/:  node scripts/welcome-pictures.cjs en
// Playwright and its Chromium must be installed (they are not dependencies of the project).
const fs = require("fs"), path = require("path");
const { chromium } = require("playwright");
const lang = process.argv[2] || "fr", URL_ = process.argv[3] || "http://127.0.0.1:8790";
const OUT = path.join(__dirname, "..", "src", "cloud", "welcome");
const LOCALE = { fr: "fr-FR", en: "en-GB", es: "es-ES" }[lang];

(async () => {
  const browser = await chromium.launch();
  const blank = await browser.newPage();
  const shoot = async (name, viewport, phone, open) => {
    const context = await browser.newContext({ viewport, deviceScaleFactor: 1.5, isMobile: phone, hasTouch: phone, locale: LOCALE, timezoneId: "Europe/Paris", colorScheme: "dark" });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    await page.goto(`${URL_}/#/login`);
    await page.fill("input[type=email]", "demo@example.org");
    await page.fill("input[type=password]", "une phrase pour essayer");
    await page.keyboard.press("Enter");
    await page.locator(".app").waitFor();
    await open(page, context);
    const png = (await page.screenshot()).toString("base64");
    const webp = await blank.evaluate(async (data) => {
      const image = new Image();
      image.src = "data:image/png;base64," + data;
      await image.decode();
      const c = Object.assign(document.createElement("canvas"), { width: image.width, height: image.height });
      c.getContext("2d").drawImage(image, 0, 0);
      return c.toDataURL("image/webp", 0.82).split(",")[1];
    }, png);
    fs.mkdirSync(OUT, { recursive: true });
    fs.writeFileSync(path.join(OUT, `${name}-${lang}.webp`), Buffer.from(webp, "base64"));
    await context.close();
  };
  await shoot("computer", { width: 1280, height: 800 }, false, async (page) => { await page.locator(".progress").nth(1).waitFor(); await page.waitForTimeout(1200); });
  await shoot("phone", { width: 390, height: 860 }, true, async (page) => {
    await page.goto(`${URL_}/#/printers`);
    await page.getByText("Neptune 4 Max").filter({ visible: true }).first().click();
    await page.locator(".camera-box button").first().click();
    await page.locator(".camera-box img").waitFor();
    await page.waitForTimeout(1500);
  });
  await browser.close();
})();
