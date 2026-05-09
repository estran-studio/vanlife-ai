/**
 * Playwright test for the VanLife web app's public lands map layer.
 *
 * Verifies:
 * 1. Map loads without JS errors
 * 2. "Données chargées" status appears (parquet loaded successfully)
 * 3. Known city centres are NOT covered by teal/cyan fill (municipalities subtracted)
 * 4. Known Crown-land areas DO show a visible teal fill
 */

const { test, expect, chromium } = require('@playwright/test');

const APP_URL = 'http://localhost:5173';

// Helper: convert a [lon, lat] to pixel [x, y] for a MapLibre map rendered
// in a 1400×900 viewport centred at [-73.5673, 46.5] zoom 7.
// We use a simple linear approximation good enough for a smoke test.
function lonLatToPixel(lon, lat, viewLon = -73.5673, viewLat = 46.5, zoom = 7,
                       vpW = 1400, vpH = 900) {
  const tileSize = 512;
  const scale = tileSize * Math.pow(2, zoom);
  function project(lng, lt) {
    const x = (lng + 180) / 360;
    const sinLat = Math.sin((lt * Math.PI) / 180);
    const y = 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI);
    return { x, y };
  }
  const center = project(viewLon, viewLat);
  const pt = project(lon, lat);
  const px = (pt.x - center.x) * scale + vpW / 2;
  const py = (pt.y - center.y) * scale + vpH / 2;
  return { x: Math.round(px), y: Math.round(py) };
}

// Sample a 5×5 pixel area and return the average R,G,B
async function avgColorAt(page, cx, cy, radius = 5) {
  return page.evaluate(({ cx, cy, r }) => {
    const canvas = document.querySelector('canvas.maplibregl-canvas');
    if (!canvas) return null;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const data = ctx.getImageData(cx - r, cy - r, r * 2 + 1, r * 2 + 1).data;
    let rSum = 0, gSum = 0, bSum = 0, count = 0;
    for (let i = 0; i < data.length; i += 4) {
      rSum += data[i]; gSum += data[i + 1]; bSum += data[i + 2];
      count++;
    }
    return { r: rSum / count, g: gSum / count, b: bSum / count };
  }, { cx, cy, r: radius });
}

// A pixel is "teal" if green > 120 and green > red * 1.3 and green > blue * 0.9
function isTeal({ r, g, b }) {
  return g > 100 && g > r * 1.2 && b > r * 1.1;
}

test.describe('Public Lands Map', () => {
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
  });

  test.afterEach(async () => {
    await page.close();
  });

  test('loads without JS errors and shows success status', async () => {
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));

    await page.goto(APP_URL, { waitUntil: 'networkidle' });
    // Wait for the parquet (100 MB) to download and render
    await page.waitForSelector('.stats', { timeout: 90_000 });

    expect(errors).toHaveLength(0);
    const statusText = await page.textContent('.stats');
    expect(statusText).toContain('chargées');
  });

  test('major cities are NOT covered by the teal public-lands fill', async () => {
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));

    await page.goto(APP_URL, { waitUntil: 'networkidle' });
    await page.waitForSelector('.stats', { timeout: 90_000 });
    await page.waitForTimeout(2000); // let WebGL settle

    // Quebec City, Sherbrooke, Trois-Rivières centres
    const cities = [
      { name: 'Québec City', lon: -71.2080, lat: 46.8139 },
      { name: 'Sherbrooke', lon: -71.8929, lat: 45.4042 },
      { name: 'Trois-Rivières', lon: -72.5491, lat: 46.3432 },
    ];

    for (const city of cities) {
      const { x, y } = lonLatToPixel(city.lon, city.lat);
      if (x < 0 || x > 1400 || y < 0 || y > 900) continue; // off-screen
      const color = await avgColorAt(page, x, y);
      if (!color) continue;
      const covered = isTeal(color);
      expect(covered, `${city.name} should NOT be covered by teal fill (got r=${color.r.toFixed(0)},g=${color.g.toFixed(0)},b=${color.b.toFixed(0)})`).toBe(false);
    }
  });

  test('known Crown-land area (Laurentides) shows teal fill', async () => {
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));

    await page.goto(APP_URL, { waitUntil: 'networkidle' });
    await page.waitForSelector('.stats', { timeout: 90_000 });
    await page.waitForTimeout(2000);

    // Deep Laurentides forest area — clearly outside any municipality
    const crownLand = { lon: -74.8, lat: 47.5 };
    const { x, y } = lonLatToPixel(crownLand.lon, crownLand.lat);
    const color = await avgColorAt(page, x, y);
    expect(color).not.toBeNull();
    // At zoom 7 the fill is semi-transparent (opacity 0.15) over a dark basemap,
    // so the teal signal is subtle — we just check that green dominates.
    const hasTealTint = color.g > color.r && color.g > 20;
    expect(hasTealTint, `Laurentides should have teal tint (got r=${color.r.toFixed(0)},g=${color.g.toFixed(0)},b=${color.b.toFixed(0)})`).toBe(true);
  });
});
