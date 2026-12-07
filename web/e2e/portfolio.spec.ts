import { expect, test, type Page } from '@playwright/test';

/**
 * The browser pass. These are the four claims the design makes that only a real browser
 * can settle: the themes are both complete, the tables are drivable from the keyboard,
 * the role switch changes the navigation, and nothing throws while doing it.
 */

const ROUTES = [
  '/segments',
  '/customers',
  '/audiences',
  '/simulate',
  '/watchlist',
  '/executive',
  '/health',
  '/admin',
];

async function setTheme(page: Page, theme: 'light' | 'dark') {
  await page.addInitScript((value) => {
    try {
      window.localStorage.setItem('ledger.theme', value);
    } catch {
      // storage can be blocked; the attribute is what the provider reads first
    }
    // The init script can run before the document element exists, so wait for it.
    const apply = () => document.documentElement?.setAttribute('data-theme', value);
    apply();
    document.addEventListener('readystatechange', apply, { once: true });
  }, theme);
}

test('every screen renders in both themes without a console error', async ({ page }) => {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(`${message.text()} @ ${page.url()}`);
  });
  page.on('pageerror', (error) => errors.push(`${error.message} @ ${page.url()}`));

  for (const theme of ['dark', 'light'] as const) {
    await setTheme(page, theme);
    for (const route of ROUTES) {
      await page.goto(route);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('[data-testid="rail"]')).toBeVisible();
      const applied = await page.evaluate(() => document.documentElement.dataset.theme);
      expect(applied, `${route} in ${theme}`).toBe(theme);
    }
  }
  expect(errors, errors.join('\n')).toEqual([]);
});

test('the segment table is drivable from the keyboard', async ({ page }) => {
  await page.goto('/segments');
  const grid = page.getByTestId('segment-table');
  await expect(grid).toBeVisible();

  const rows = grid.locator('tr[data-row]');
  await expect(rows).toHaveCount(10);
  await rows.first().focus();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('End');
  await expect(rows.last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(rows.first()).toBeFocused();

  // Enter opens the customer list for that segment.
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/customers\?segment=/);
  await expect(page.getByTestId('customer-table')).toBeVisible();
});

test('role switch changes the shape of the navigation', async ({ page }) => {
  await page.goto('/segments');
  await expect(page.getByTestId('nav-budget')).toHaveCount(0);

  await page.getByTestId('role-switch').selectOption('executive');
  await expect(page.getByTestId('nav-budget')).toBeVisible();
  await expect(page.getByTestId('nav-simulation')).toHaveCount(0);
  await expect(page.getByTestId('nav-health')).toBeVisible();
});

test('a filtered customer list survives a reload', async ({ page }) => {
  await page.goto('/customers?segment=champions&min=5000');
  const first = page.locator('[data-testid^="customer-row-"]').first();
  await expect(first).toBeVisible();
  const before = await page.getByTestId('customer-table').locator('tr[data-row]').count();

  await page.reload();
  await expect(page.getByTestId('customer-search')).toHaveValue('');
  await expect(page.getByTestId('customer-min')).toHaveValue('5000');
  await expect(page.getByTestId('customer-table').locator('tr[data-row]')).toHaveCount(before);
});
