/**
 * Audits the legend vs. the actual MapLibre layer set.
 *
 * Reports:
 *   - layers registered on the map
 *   - legend rows
 *   - layers whose visibility cannot be toggled by the legend
 *   - layers still visible after every legend checkbox is unchecked
 */

const { test, expect, chromium } = require('@playwright/test');

const APP_URL = 'http://localhost:5173/ca-qc';

test.describe.configure({ timeout: 180_000 });
test.describe('Legend coverage', () => {
  let browser;
  let page;

  test.beforeAll(async () => {
    browser = await chromium.launch({ headless: true });
  });

  test.afterAll(async () => {
    await browser.close();
  });

  test.beforeEach(async () => {
    page = await browser.newPage();
    await page.setViewportSize({ width: 1400, height: 900 });
    page.on('pageerror', (e) => console.log('  [pageerror]', e.message));
    page.on('console', (m) => {
      if (m.type() === 'error') console.log('  [console.error]', m.text());
    });
  });

  test.afterEach(async () => {
    await page.close();
  });

  test('every map layer is reachable from the legend', async () => {
    await page.goto(APP_URL, { waitUntil: 'networkidle' });
    await page.waitForSelector('.stats', { timeout: 120_000 });
    await page.waitForFunction(
      () => window.__map && window.__map.isStyleLoaded && window.__map.getStyle()?.layers?.length > 5,
      { timeout: 30_000 }
    );
    await page.waitForTimeout(1500);

    // 1. Inventory map layers (id + type, skip background tile-only)
    const mapLayers = await page.evaluate(() => {
      const m = window.__map;
      return m.getStyle().layers.map((l) => ({
        id: l.id,
        type: l.type,
        visibility: m.getLayoutProperty(l.id, 'visibility') || 'visible',
      }));
    });

    // 2. Inventory legend rows (label + initial checked state)
    const legendRows = await page.$$eval('.legend-row', (rows) =>
      rows.map((r) => {
        const cb = r.querySelector('input[type="checkbox"]');
        const text = r.querySelector('span:last-child')?.textContent?.trim() ?? '';
        return { label: text, checked: cb?.checked ?? null };
      })
    );

    console.log('\n=== Map layers ===');
    mapLayers.forEach((l) => console.log(`  ${l.id.padEnd(28)} type=${l.type.padEnd(8)} vis=${l.visibility}`));
    console.log('\n=== Legend rows ===');
    legendRows.forEach((r) => console.log(`  [${r.checked ? 'x' : ' '}] ${r.label}`));

    // 3. Toggle every legend checkbox OFF
    console.log('\n=== Toggling all legend checkboxes OFF ===');
    const checkboxCount = await page.$$eval('.legend-row input[type="checkbox"]', (els) => els.length);
    for (let i = 0; i < checkboxCount; i++) {
      const checkbox = page.locator('.legend-row input[type="checkbox"]').nth(i);
      if (await checkbox.isChecked()) await checkbox.click();
    }
    await page.waitForTimeout(800);

    // 4. After toggle: list layers still 'visible'
    const stillVisible = await page.evaluate(() => {
      const m = window.__map;
      return m
        .getStyle()
        .layers
        .filter((l) => (m.getLayoutProperty(l.id, 'visibility') || 'visible') === 'visible')
        .map((l) => ({ id: l.id, type: l.type }));
    });

    console.log('\n=== Layers STILL VISIBLE after legend all-off ===');
    if (stillVisible.length === 0) {
      console.log('  (none — legend covers everything ✓)');
    } else {
      stillVisible.forEach((l) => console.log(`  ${l.id.padEnd(28)} type=${l.type}`));
    }

    // 5. Sample canvas centre to see if any colored fill remains
    const centerColor = await page.evaluate(() => {
      const canvas = document.querySelector('canvas.maplibregl-canvas');
      const w = canvas.width, h = canvas.height;
      // sample a 21×21 patch in the centre
      const ctx = canvas.getContext('webgl2') || canvas.getContext('webgl');
      // WebGL canvases need readPixels — fall back to drawImage trick
      const tmp = document.createElement('canvas');
      tmp.width = 21; tmp.height = 21;
      const tctx = tmp.getContext('2d');
      tctx.drawImage(canvas, w / 2 - 10, h / 2 - 10, 21, 21, 0, 0, 21, 21);
      const px = tctx.getImageData(0, 0, 21, 21).data;
      let rs = 0, gs = 0, bs = 0, n = 0;
      for (let i = 0; i < px.length; i += 4) { rs += px[i]; gs += px[i+1]; bs += px[i+2]; n++; }
      return { r: Math.round(rs/n), g: Math.round(gs/n), b: Math.round(bs/n) };
    });
    console.log(`\nCenter pixel (21x21 avg) after all-off: r=${centerColor.r} g=${centerColor.g} b=${centerColor.b}`);

    // Save a screenshot for visual inspection
    await page.screenshot({ path: 'test-results/legend_all_off.png', fullPage: false });
    console.log('  → screenshot saved to test-results/legend_all_off.png');

    // The assertion: nothing should still be visible (or only a basemap-style layer).
    // Vector data layers (tde-bg-fill, tde-zec-fill, etc.) and WMS layers should all be hidden.
    const dataLayerStillOn = stillVisible.filter((l) =>
      /^(tde-|discovery-|stf-|zec-|reserve-|pourvoirie-|parc-(qc|ca)-|spots-|road-)/.test(l.id)
    );
    expect(dataLayerStillOn, 'these data layers stay visible despite legend all-off').toEqual([]);
  });

  test('category bulk-toggle hides/shows all rows in that group', async () => {
    await page.goto(APP_URL, { waitUntil: 'networkidle' });
    await page.waitForSelector('.stats', { timeout: 120_000 });
    await page.waitForFunction(
      () => window.__map && window.__map.getStyle()?.layers?.some((l) => /^(tde-|stf-wms-|zec-wms-|parc-)/.test(l.id)),
      { timeout: 30_000 }
    );

    // Initial: all checkboxes in free group should be checked
    const freeGroup = page.locator('.legend-group.legend-free');
    const freeCheckboxes = freeGroup.locator('input[type="checkbox"]');
    const initialCount = await freeCheckboxes.count();
    expect(initialCount).toBeGreaterThan(0);

    // Click "tout masquer" on free group
    await freeGroup.locator('.legend-toggle').click();
    await page.waitForTimeout(300);
    const checkedAfterMask = await freeCheckboxes.evaluateAll((els) => els.filter((e) => e.checked).length);
    expect(checkedAfterMask, 'all free-group checkboxes should be unchecked').toBe(0);

    // Verify the action label flipped
    const actionTextHidden = await freeGroup.locator('.legend-action').textContent();
    expect(actionTextHidden?.trim()).toBe('tout afficher');

    // Click again → restore
    await freeGroup.locator('.legend-toggle').click();
    await page.waitForTimeout(300);
    const checkedAfterShow = await freeCheckboxes.evaluateAll((els) => els.filter((e) => e.checked).length);
    expect(checkedAfterShow, 'all free-group checkboxes should be re-checked').toBe(initialCount);

    const actionTextShown = await freeGroup.locator('.legend-action').textContent();
    expect(actionTextShown?.trim()).toBe('tout masquer');
  });
});
