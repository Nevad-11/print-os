// Lists the interface texts passed to tr("...") and checks that every one has an English and a
// Spanish translation (and that the dictionaries hold no unused entries).
//   node scripts/i18n-check.cjs            -> report, exit code 1 if something is missing
//   node scripts/i18n-check.cjs --keys     -> print all keys as JSON
const ts = require("typescript");
const fs = require("fs");
const path = require("path");

const SRC = path.join(__dirname, "..", "src");
const files = [];
(function walk(d) {
  for (const f of fs.readdirSync(d)) {
    const p = path.join(d, f);
    if (fs.statSync(p).isDirectory()) walk(p);
    else if (/\.(tsx?|jsx?)$/.test(f)) files.push(p);
  }
})(SRC);

const keys = new Map();   // key -> first location
const dynamic = [];
for (const file of files) {
  const src = fs.readFileSync(file, "utf8");
  const sf = ts.createSourceFile(file, src, ts.ScriptTarget.Latest, true, file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  (function visit(n) {
    const fn = ts.isCallExpression(n) && ts.isIdentifier(n.expression) ? n.expression.text : "";
    if ((fn === "tr" && n.arguments.length) || (fn === "trn" && n.arguments.length >= 2)) {
      // tr(text) ; trn(singular, plural, n): both forms are keys
      for (const a of fn === "trn" ? n.arguments.slice(0, 2) : [n.arguments[0]]) {
        if (ts.isStringLiteral(a) || ts.isNoSubstitutionTemplateLiteral(a)) {
          if (!keys.has(a.text)) keys.set(a.text, `${path.relative(SRC, file)}:${sf.getLineAndCharacterOfPosition(a.getStart()).line + 1}`);
        } else if (!file.endsWith(path.join("lib", "i18n.ts"))) {
          dynamic.push(`${path.relative(SRC, file)}:${sf.getLineAndCharacterOfPosition(a.getStart()).line + 1}`);
        }
      }
    }
    ts.forEachChild(n, visit);
  })(sf);
}

if (process.argv.includes("--keys")) {
  console.log(JSON.stringify([...keys.keys()].sort(), null, 1));
  process.exit(0);
}

let bad = 0;
for (const lang of ["en", "es"]) {
  const dict = JSON.parse(fs.readFileSync(path.join(SRC, "i18n", `${lang}.json`), "utf8"));
  const missing = [...keys.keys()].filter((k) => !dict[k]);
  const unused = Object.keys(dict).filter((k) => !keys.has(k));
  const placeholders = [...keys.keys()].filter((k) => dict[k] && [...k.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join() !== [...dict[k].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join());
  console.log(`${lang}: ${keys.size - missing.length}/${keys.size} translated, ${unused.length} unused, ${placeholders.length} placeholder mismatches`);
  for (const k of missing.slice(0, 20)) console.log(`  missing: ${JSON.stringify(k)}  (${keys.get(k)})`);
  for (const k of placeholders.slice(0, 20)) console.log(`  placeholders differ: ${JSON.stringify(k)}`);
  for (const k of unused.slice(0, 10)) console.log(`  unused: ${JSON.stringify(k)}`);
  bad += missing.length + placeholders.length;
}
if (dynamic.length) console.log(`note: ${dynamic.length} tr() calls with a non-literal key (${dynamic.slice(0, 5).join(", ")})`);
process.exit(bad ? 1 : 0);
