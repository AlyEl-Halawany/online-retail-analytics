/**
 * Screenshot pass: every screen, both themes, desktop and narrow.
 *
 * It builds nothing itself; `npm run shots` runs the build first. It serves `dist/` with a
 * small static server so there is no dependency on a dev server staying up, sets the theme
 * before the first paint (the same way the inline script in index.html does), and writes
 * PNGs into docs/screenshots.
 */
import { createServer } from 'node:http';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { extname, join, resolve } from 'node:path';
import { chromium } from '@playwright/test';

const ROOT = resolve(import.meta.dirname, '..');
const DIST = join(ROOT, 'dist');
const OUT = join(ROOT, 'docs', 'screenshots');
const CHROME = process.env.CHROME_PATH ?? '/usr/bin/google-chrome';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.json': 'application/json',
  '.png': 'image/png',
};

if (!existsSync(DIST)) {
  console.error('dist/ is missing. Run `npm run build` first (or `npm run shots`, which does it).');
  process.exit(1);
}

const server = createServer(async (request, response) => {
  const url = new URL(request.url ?? '/', 'http://localhost');
  const candidate = join(DIST, decodeURIComponent(url.pathname));
  const file = existsSync(candidate) && extname(candidate) ? candidate : join(DIST, 'index.html');
  try {
    const body = await readFile(file);
    response.writeHead(200, { 'content-type': MIME[extname(file)] ?? 'application/octet-stream' });
    response.end(body);
  } catch (error) {
    response.writeHead(500);
    response.end(String(error));
  }
});

await new Promise((done) => server.listen(0, '127.0.0.1', done));
const { port } = server.address();
const base = `http://127.0.0.1:${port}`;
await mkdir(OUT, { recursive: true });

const browser = await chromium.launch({
  executablePath: CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--font-render-hinting=none'],
});

const SETTLE = async (page) => {
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => document.fonts.ready);
  // The mock resolves in a microtask, the charts measure in a frame, the shimmer settles
  // in one animation cycle. A screenshot taken before any of that is a screenshot of a
  // skeleton.
  await page.waitForTimeout(650);
};

/** Detail routes need a real id, and the ids are generated, so read them from the list. */
async function discoverIds(context, theme) {
  const page = await context.newPage();
  await page.goto(`${base}/customers`, { waitUntil: 'networkidle' });
  const customerId = await page
    .locator('[data-testid^="customer-row-"]')
    .first()
    .getAttribute('data-testid');
  await page.goto(`${base}/audiences`, { waitUntil: 'networkidle' });
  const audienceId = await page
    .locator('[data-testid^="audience-row-"]')
    .first()
    .getAttribute('data-testid');
  await page.close();
  return {
    customer: (customerId ?? '').replace('customer-row-', ''),
    audience: (audienceId ?? '').replace('audience-row-', ''),
  };
}

const SCREENS = (ids) => [
  ['segments', '/segments'],
  ['customers', '/customers'],
  ['customer-360', `/customers/${ids.customer}`],
  ['audiences', '/audiences'],
  ['audience-detail', `/audiences/${ids.audience}`],
  ['simulation', '/simulate'],
  ['watchlist', '/watchlist'],
  ['executive', '/executive'],
  ['health', '/health'],
  ['admin', '/admin'],
];

const VIEWPORTS = [
  ['1440', { width: 1440, height: 1000 }],
  ['420', { width: 420, height: 900 }],
];

const manifest = [];

for (const theme of ['dark', 'light']) {
  const context = await browser.newContext({
    viewport: VIEWPORTS[0][1],
    deviceScaleFactor: 2,
    colorScheme: theme,
  });
  await context.addInitScript((value) => {
    try {
      window.localStorage.setItem('ledger.theme', value);
    } catch {
      // Storage can be blocked; the attribute below is what the provider reads first.
    }
    document.documentElement.setAttribute('data-theme', value);
  }, theme);

  const ids = await discoverIds(context, theme);
  console.log(`theme ${theme}: customer ${ids.customer}, audience ${ids.audience}`);

  for (const [size, viewport] of VIEWPORTS) {
    for (const [name, path] of SCREENS(ids)) {
      const page = await context.newPage();
      await page.setViewportSize(viewport);
      await page.goto(`${base}${path}`, { waitUntil: 'networkidle' });
      await SETTLE(page);
      const file = join(OUT, `${name}-${theme}-${size}.png`);
      await page.screenshot({ path: file, fullPage: true });
      const applied = await page.evaluate(() => document.documentElement.dataset.theme);
      if (applied !== theme) throw new Error(`${file}: theme is ${applied}, expected ${theme}`);
      manifest.push({ name, theme, size, path, file: `docs/screenshots/${name}-${theme}-${size}.png` });
      console.log(`  ${name} ${theme} ${size}`);
      await page.close();
    }
  }
  await context.close();
}

await browser.close();
await new Promise((done) => server.close(done));

await writeFile(join(OUT, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
console.log(`\n${manifest.length} screenshots written to docs/screenshots/`);
