// Entry point so that `node --test web-tests/` works on every Node version: newer Node treats a directory
// argument as a module path (resolved through package.json "main"), older Node expands it. Each test file
// registers its tests on import; keep this list in sync (a test checks it).
import { readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));
for (const name of readdirSync(here).filter((n) => n.endsWith('.test.mjs')).sort()) {
  await import(`./${name}`);
}
