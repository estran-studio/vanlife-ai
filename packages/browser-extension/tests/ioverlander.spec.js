// Tests for iOverlander spot interception using a local mock server.
// Run with: npx playwright test tests/ioverlander.spec.js

const { test, expect } = require('./fixtures');
const http = require('http');

const MOCK_PLACES = [
  {
    id: 101,
    name: 'Lac Cascapédia — Wild Camp',
    latitude: 48.321,
    longitude: -66.123,
    category: 'Wild Camping',
    average_rating: 4.5,
    description: 'Beautiful spot near the lake.',
    amenities: ['fire_ring'],
    total_visits: 12,
  },
  {
    id: 102,
    name: 'Aire de service route 132',
    latitude: 48.111,
    longitude: -66.555,
    category: 'Parking',
    average_rating: 3.0,
    description: '',
    amenities: [],
    total_visits: 45,
  },
];

// Spin up a tiny mock server so we don't hit real iOverlander
function startMockServer() {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      if (req.url.startsWith('/places.json')) {
        res.writeHead(200, { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' });
        res.end(JSON.stringify(MOCK_PLACES));
      } else {
        res.writeHead(404);
        res.end();
      }
    });
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

test.describe('iOverlander interception', () => {
  let mockServer;
  let mockUrl;

  test.beforeAll(async () => {
    mockServer = await startMockServer();
    mockUrl = `http://127.0.0.1:${mockServer.address().port}`;
  });

  test.afterAll(() => mockServer.close());

  test('captures spots from XHR /places.json response', async ({ context, extensionId }) => {
    // Create a test page that simulates an iOverlander XHR call
    const page = await context.newPage();

    // We inject the intercept script manually into this page for the test
    // (in production it's injected by the content script on ioverlander.com)
    await page.addInitScript({ path: require('path').resolve(__dirname, '../content/ioverlander_intercept.js') });

    await page.goto('about:blank');

    // Simulate the XHR call that iOverlander would make
    const capturedCount = await page.evaluate(async (url) => {
      return new Promise((resolve) => {
        let count = 0;
        window.addEventListener('__vanlife_spots__', (e) => {
          count = e.detail.length;
          resolve(count);
        });
        const xhr = new XMLHttpRequest();
        xhr.open('GET', `${url}/places.json?ne_lat=49&ne_lng=-65&sw_lat=47&sw_lng=-68`);
        xhr.send();
      });
    }, mockUrl);

    expect(capturedCount).toBe(MOCK_PLACES.length);
    await page.close();
  });

  test('captures spots from fetch /places.json response', async ({ context }) => {
    const page = await context.newPage();
    await page.addInitScript({ path: require('path').resolve(__dirname, '../content/ioverlander_intercept.js') });
    await page.goto('about:blank');

    const spots = await page.evaluate(async (url) => {
      return new Promise((resolve) => {
        window.addEventListener('__vanlife_spots__', (e) => resolve(e.detail));
        fetch(`${url}/places.json`);
      });
    }, mockUrl);

    expect(spots).toHaveLength(MOCK_PLACES.length);
    expect(spots[0].id).toBe('ioverlander_101');
    expect(spots[0].source).toBe('ioverlander');
    expect(spots[0].coords).toEqual([48.321, -66.123]);
    await page.close();
  });

  test('popup shows correct count after capture', async ({ context, extensionId, popupPage }) => {
    // Trigger a capture via background message
    const bg = context.serviceWorkers()[0];
    await context.addInitScript(() => {}); // ensure sw is active

    // Directly inject spots into storage via the popup page's chrome.runtime
    await popupPage.evaluate((spots) => {
      return new Promise((resolve) =>
        chrome.runtime.sendMessage({ type: 'SPOTS_CAPTURED', spots }, resolve)
      );
    }, MOCK_PLACES.map((p, i) => ({
      id: `ioverlander_${p.id}`,
      name: p.name,
      coords: [p.latitude, p.longitude],
      type: p.category,
      source: 'ioverlander',
      amenities: [],
      rating: p.average_rating,
      metadata: {},
    })));

    await popupPage.reload();
    await expect(popupPage.locator('#total-count')).toHaveText(String(MOCK_PLACES.length));
    await expect(popupPage.locator('#tag-ioverlander')).toHaveText(`iOverlander: ${MOCK_PLACES.length}`);
  });
});
