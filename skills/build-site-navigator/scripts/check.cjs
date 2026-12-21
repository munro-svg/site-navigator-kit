const fs = require("node:fs");
const path = require("node:path");
const [output, config] = process.argv.slice(2);
const rank = require(path.join(output, "rank.js"));
const {cases} = JSON.parse(fs.readFileSync(config, "utf8").replace(/^\uFEFF/, ""));
const source = fs.readFileSync(path.join(output, "catalog.js"), "utf8");
const {pages} = JSON.parse(source.slice("const catalog = ".length, source.lastIndexOf(";")));
let failures = 0;
for (const item of cases) {
  const actual = rank(pages, item.query)[0]?.id ?? null;
  if (actual !== item.first) {
    console.error(JSON.stringify({query: item.query, expected: item.first, actual}));
    failures++;
  }
}
console.log((cases.length - failures) + "/" + cases.length + " passed");
process.exitCode = failures ? 1 : 0;
