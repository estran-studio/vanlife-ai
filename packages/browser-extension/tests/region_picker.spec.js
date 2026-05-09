/**
 * Verifies the region picker at /:
 *   - regions.json loads and contains at least one ready region
 *   - the picker page renders and shows >= 5 regions in the side list
 *   - clicking the ca-qc region navigates to /ca-qc and the map boots
 *   - visiting /ca-on (planned) shows the "not ready" stub
 */
const { test, expect, chromium } = require('@playwright/test');

const APP_URL = 'http://localhost:5173';

test.describe.configure({ timeout: 180_000 });
test.describe('Region picker', () => {
  let browser;

  test.beforeAll(async () => {
    browser = await chromium.launch({ headless: true });
  });
  test.afterAll(async () => {
    await browser.close();
  });

  test('picker lists every region from registry', async () => {
    const page = await browser.newPage();
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.goto(`${APP_URL}/`, { waitUntil: 'networkidle' });
    await page.waitForSelector('aside ul li', { timeout: 30_000 });

    const items = await page.$$eval('aside ul li', (els) =>
      els.map((e) => ({
        text: e.textContent?.trim(),
        disabled: !!e.querySelector('a.disabled'),
        href: e.querySelector('a')?.getAttribute('href'),
      }))
    );

    expect(items.length).toBeGreaterThanOrEqual(5);
    const qc = items.find((i) => i.text?.includes('Québec') || i.text?.includes('Quebec'));
    expect(qc, 'ca-qc must appear in the picker').toBeTruthy();
    expect(qc.disabled, 'ready region link should be enabled').toBe(false);
    expect(qc.href).toBe('/ca-qc');

    const planned = items.filter((i) => i.disabled);
    expect(planned.length, 'should have ≥1 planned region greyed out').toBeGreaterThan(0);

    await page.close();
  });

  test('clicking ca-qc loads the map page', async () => {
    const page = await browser.newPage();
    await page.setViewportSize({ width: 1400, height: 900 });
    page.on('pageerror', (e) => console.log('  [pageerror]', e.message));
    await page.goto(`${APP_URL}/`, { waitUntil: 'networkidle' });
    await page.waitForSelector('aside ul li', { timeout: 30_000 });

    await page.click('aside ul li a[href="/ca-qc"]');
    await page.waitForURL(`${APP_URL}/ca-qc`, { timeout: 30_000 });
    await page.waitForSelector('.stats', { timeout: 120_000 });
    const status = await page.textContent('.status-line');
    expect(status?.toLowerCase()).toMatch(/(chargées|loaded)/);

    // Confirm the map exists and has data layers.
    await page.waitForFunction(
      () => window.__map && window.__map.getStyle()?.layers?.some((l) => /^(tde-|stf-wms-|zec-wms-)/.test(l.id)),
      { timeout: 30_000 }
    );

    await page.close();
  });

  test('planned region shows the not-ready stub', async () => {
    const page = await browser.newPage();
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.goto(`${APP_URL}/ca-on`, { waitUntil: 'networkidle' });
    await page.waitForSelector('.not-ready', { timeout: 30_000 });
    const heading = await page.textContent('.not-ready h1');
    expect(heading, 'should announce planned status').toBeTruthy();
    const back = await page.$('.not-ready a[href="/"]');
    expect(back, 'should link back to picker').toBeTruthy();
    await page.close();
  });
});
