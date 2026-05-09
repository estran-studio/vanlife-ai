// Use CDP Network domain to capture full request details including headers and body
const { chromium } = require('playwright');
const fs = require('fs');

const DUMP_DIR = '/tmp/alltrails_debug';
fs.mkdirSync(DUMP_DIR, { recursive: true });

async function run() {
  const browser = await chromium.connectOverCDP('http://localhost:9222');
  const context = browser.contexts()[0];
  let page = context.pages().find((p) => p.url().includes('alltrails.com') && !p.url().includes('ada.support'));
  if (!page) { page = await context.newPage(); }

  // Use CDP directly to capture requests
  const cdpSession = await page.context().newCDPSession(page);
  await cdpSession.send('Network.enable');

  const capturedRequests = {};
  const capturedResponses = [];

  cdpSession.on('Network.requestWillBeSent', (params) => {
    if (params.request.url.includes('alltrails.com') || params.request.url.includes('explore')) {
      capturedRequests[params.requestId] = {
        url: params.request.url,
        method: params.request.method,
        headers: params.request.headers,
        postData: params.request.postData,
      };
    }
  });

  cdpSession.on('Network.responseReceived', async (params) => {
    const req = capturedRequests[params.requestId];
    if (!req) return;
    if (!params.response.mimeType.includes('json')) return;

    try {
      const body = await cdpSession.send('Network.getResponseBody', { requestId: params.requestId });
      capturedResponses.push({
        url: req.url,
        method: req.method,
        requestHeaders: req.headers,
        postData: req.postData,
        responseBody: body.body,
      });
    } catch (_) {}
  });

  console.log('Navigating to explore page...');
  await page.goto('https://www.alltrails.com/explore?lat=46.1&lng=-74.5&z=9', {
    waitUntil: 'domcontentloaded', timeout: 30_000,
  });
  // Wait for API calls to complete
  await page.waitForTimeout(6000);

  fs.writeFileSync(`${DUMP_DIR}/cdp_responses.json`, JSON.stringify(capturedResponses, null, 2));

  const searchEntries = capturedResponses.filter((r) => r.url.includes('search'));
  console.log(`\nSearch requests captured: ${searchEntries.length}`);
  searchEntries.forEach((e) => {
    console.log(`\n${e.method} ${e.url}`);
    if (e.postData) console.log('PostData:', e.postData.substring(0, 400));
    const authH = Object.fromEntries(
      Object.entries(e.requestHeaders).filter(([k]) =>
        k.match(/auth|key|token|cookie|x-at|x-api/i)
      )
    );
    console.log('Auth headers:', JSON.stringify(authH, null, 2).substring(0, 300));
    try {
      const body = JSON.parse(e.responseBody);
      console.log('Response summary:', JSON.stringify(body.summary));
      console.log('Trail count:', body.searchResults?.filter((r) => r.type === 'trail').length);
    } catch (_) {}
  });

  await browser.close();
}

run().catch((e) => { console.error(e.message); process.exit(1); });
