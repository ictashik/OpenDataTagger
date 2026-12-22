// Fails when the built app would fetch anything from another origin (DESIGN §3: no CDN).
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../dist/", import.meta.url));

const PATTERNS = [
  [/\.html$/, /\b(?:src|href)\s*=\s*["']?(?:[a-z]+:)?\/\//gi],
  [/\.css$/, /url\(\s*["']?(?:[a-z]+:)?\/\//gi],
  [/\.css$/, /@import\s+(?:url\()?\s*["']?(?:[a-z]+:)?\/\//gi],
  [/\.(?:js|css|html)$/, /fonts\.(?:googleapis|gstatic)\.com|jsdelivr\.net|unpkg\.com|cdnjs\./gi],
];

const files = readdirSync(dist, { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile())
  .map((entry) => join(entry.parentPath, entry.name));

const problems = [];
for (const file of files) {
  for (const [kind, pattern] of PATTERNS) {
    if (!kind.test(file)) continue;
    for (const match of readFileSync(file, "utf8").matchAll(pattern)) {
      problems.push(`${file}: ${match[0]}`);
    }
  }
}

if (problems.length > 0) {
  console.error(`check-dist: the build refers to other origins:\n${problems.join("\n")}`);
  process.exit(1);
}
console.log(`check-dist: clean, ${files.length} file(s) in dist`);
