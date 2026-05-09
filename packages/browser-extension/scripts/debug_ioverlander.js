// Dig into search-map JS + probe api/maps/places with tile params + fetch .p file
const { chromium } = require('playwright');
const fs = require('fs');

const DUMP_DIR = '/tmp/ioverlander_debug';

async function run() {
  const browser = await chromium.connectOverCDP('http://localhost:9222');
  const context = browser.contexts()[0];
  let page = context.pages().find((p) => p.url().includes('ioverlander.com') && !p.url().includes('blob:'));
  if (!page) { page = await context.newPage(); }

  const result = await page.evaluate(async () => {
    const base = 'https://ioverlander.com';
    const out = {};

    async function tryFetch(url, opts = {}) {
      try {
        const r = await fetch(url, opts);
        const text = await r.text();
        return { status: r.status, body: text.substring(0, 600), ct: r.headers.get('content-type') };
      } catch (e) {
        return { status: 0, body: e.message };
      }
    }

    // Try api/maps/places with various tile/bbox params
    out['places zoom/lat/lng'] = await tryFetch(`${base}/api/maps/places.json?zoom=8&lat=46.1&lng=-74.5`);
    out['places bbox'] = await tryFetch(`${base}/api/maps/places.json?ne_lat=47.5&ne_lng=-73&sw_lat=45&sw_lng=-76.5`);
    out['places tile z/x/y'] = await tryFetch(`${base}/api/maps/places.json?z=8&x=71&y=90`);
    out['places country'] = await tryFetch(`${base}/api/maps/places.json?country_code=CA`);
    out['places country_id'] = await tryFetch(`${base}/api/maps/places.json?country_id=39`); // Canada might be id 39
    out['api/maps/places (bare)'] = await tryFetch(`${base}/api/maps/places.json`);
    out['api/maps/pins'] = await tryFetch(`${base}/api/maps/pins.json?ne_lat=47&ne_lng=-73&sw_lat=45&sw_lng=-76`);
    out['api/maps/markers'] = await tryFetch(`${base}/api/maps/markers.json?ne_lat=47&ne_lng=-73&sw_lat=45&sw_lng=-76`);
    out['api/maps/spots'] = await tryFetch(`${base}/api/maps/spots.json?ne_lat=47&ne_lng=-73&sw_lat=45&sw_lng=-76`);

    // Fetch search-map JS and scan for URL patterns
    const searchMapUrl = Array.from(document.querySelectorAll('script[src]'))
      .map(s => s.src)
      .find(s => s.includes('search-map'));

    if (searchMapUrl) {
      const r = await fetch(searchMapUrl);
      const js = await r.text();
      // Find all string patterns that look like API URLs
      const urlMatches = [...js.matchAll(/["'`](\/[a-zA-Z0-9_\-\/]+(?:\.json)?[^"'`]{0,50})["'`]/g)]
        .map(m => m[1])
        .filter(u => !u.includes('assets') && !u.includes('icons') && u.length > 5)
        .slice(0, 30);
      out['search_map_urls'] = urlMatches;
      out['search_map_size'] = js.length;
      // Also look for fetch( or get( calls
      const fetchCalls = [...js.matchAll(/fetch\(([^)]{5,80})\)/g)].map(m => m[1]).slice(0, 10);
      out['fetch_calls'] = fetchCalls;
    } else {
      out['search_map_urls'] = 'script not found';
    }

    // Try to find and fetch the .p data file
    const pFileUrl = Array.from(document.querySelectorAll('script[src]'))
      .map(s => s.src)
      .find(s => s.endsWith('.p'));
    out['p_file_url'] = pFileUrl ?? 'not in script tags';

    return out;
  });

  const { search_map_urls, fetch_calls, p_file_url, search_map_size, ...endpoints } = result;
  console.log('=== API endpoint probes ===');
  Object.entries(endpoints).forEach(([name, res]) => {
    console.log(`\n${name}: HTTP ${res?.status}`);
    if (res?.body) console.log('  ', res.body.substring(0, 200));
  });

  console.log('\n=== Search-map JS ===');
  console.log('Size:', search_map_size, 'chars');
  console.log('URL patterns found:', search_map_urls);
  console.log('fetch() calls:', fetch_calls);
  console.log('.p file URL:', p_file_url);

  // Try fetching the .p file via CDP to get raw bytes
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');

  // Reload to catch the .p file being loaded
  const pCapture = [];
  cdp.on('Network.responseReceived', async (params) => {
    if (params.request?.url?.endsWith('.p') || params.response?.url?.endsWith('.p')) {
      pCapture.push({ url: params.response.url, mime: params.response.mimeType });
    }
  });
  cdp.on('Network.requestWillBeSent', (params) => {
    if (params.request.url.endsWith('.p')) {
      pCapture.push({ url: params.request.url, type: 'request' });
    }
  });

  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(4000);
  console.log('\n.p file requests captured:', pCapture);

  await browser.close();
}

run().catch((e) => { console.error(e.message); process.exit(1); });
