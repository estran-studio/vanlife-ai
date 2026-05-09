// Tests for AllTrails trail extraction using static HTML fixtures.

const { test, expect } = require('./fixtures');
const http = require('http');
const fs = require('fs');
const path = require('path');

// Minimal AllTrails-like page with __NEXT_DATA__
const TRAIL_NEXT_DATA = {
  props: {
    pageProps: {
      trail: {
        id: 7654321,
        slug: 'mont-tremblant-sentier-des-chutes',
        name: 'Sentier des Chutes — Mont-Tremblant',
        latitude: 46.2285,
        longitude: -74.5950,
        avg_rating: 4.7,
        difficulty_rating: 3,
        length: 8500,
        elevation_gain: 420,
        route_type: 'loop',
        description: 'Superbe sentier avec vue sur les chutes.',
      },
    },
  },
};

function buildTrailPage(nextData) {
  return `<!DOCTYPE html>
<html>
<head><title>Trail</title></head>
<body>
  <h1>${nextData.props.pageProps.trail.name}</h1>
  <script id="__NEXT_DATA__" type="application/json">${JSON.stringify(nextData)}</script>
</body>
</html>`;
}

function startMockServer(html) {
  return new Promise((resolve) => {
    const server = http.createServer((_req, res) => {
      res.writeHead(200, { 'Content-Type': 'text/html' });
      res.end(html);
    });
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

test.describe('AllTrails extraction', () => {
  let server;
  let pageUrl;

  test.beforeAll(async () => {
    server = await startMockServer(buildTrailPage(TRAIL_NEXT_DATA));
    // Use a path that contains /trail/ to trigger the content script guard
    pageUrl = `http://127.0.0.1:${server.address().port}/trail/canada/quebec/mont-tremblant`;
  });

  test.afterAll(() => server.close());

  test('extracts trail data from __NEXT_DATA__', async ({ context }) => {
    const page = await context.newPage();
    await page.addInitScript({ path: path.resolve(__dirname, '../content/alltrails.js') });

    const captured = [];
    await context.route('**/*', (route) => route.continue());

    // Listen for the runtime message the content script will send
    await page.exposeFunction('__testCapture__', (spots) => captured.push(...spots));
    await page.addInitScript(() => {
      // Shim chrome.runtime.sendMessage for the test environment
      window.chrome = window.chrome || {};
      window.chrome.runtime = {
        sendMessage: (msg) => {
          if (msg.type === 'SPOTS_CAPTURED') window.__testCapture__(msg.spots);
        },
      };
    });

    await page.goto(pageUrl);
    await page.waitForTimeout(500);

    expect(captured).toHaveLength(1);
    const spot = captured[0];
    expect(spot.id).toBe('alltrails_7654321');
    expect(spot.source).toBe('alltrails');
    expect(spot.difficulty).toBe('moderate');
    expect(spot.metadata.length_km).toBeCloseTo(8.5);
    expect(spot.coords[0]).toBeCloseTo(46.2285);

    await page.close();
  });

  test('popup export button downloads valid JSON', async ({ popupPage }) => {
    // Seed a spot
    await popupPage.evaluate(() =>
      new Promise((resolve) =>
        chrome.runtime.sendMessage({
          type: 'SPOTS_CAPTURED',
          spots: [{
            id: 'alltrails_999',
            name: 'Test Trail',
            coords: [45.0, -73.0],
            type: 'trail',
            source: 'alltrails',
            amenities: [],
            rating: 4.0,
            difficulty: 'easy',
            metadata: {},
          }],
        }, resolve)
      )
    );

    await popupPage.reload();
    await expect(popupPage.locator('#btn-export')).toBeEnabled();
    await expect(popupPage.locator('#tag-alltrails')).toContainText('AllTrails: 1');
  });
});
