// AllTrails Laurentides scraper using the authenticated Brave session.
// POST /api/alltrails/explore/v1/search with a grid of bounding boxes.
//
// Run: node scripts/scrape_alltrails.js

const { chromium } = require('playwright');
const https = require('https');
const fs = require('fs');
const path = require('path');

const OUTPUT_DIR = path.resolve(__dirname, '../../../data-pipeline/output');
const SEARCH_URL = 'https://www.alltrails.com/api/alltrails/explore/v1/search?nls=false';
const AT_KEY = '3p0t5s6b5g4g0e8k3c1j3w7y5c3m4t8i';

// Laurentides bounding box (large region, Quebec)
const REGION = { north: 47.2, south: 45.4, west: -76.2, east: -73.4 };
// Cell size in degrees — small enough to get detailed results
const CELL = 0.35;

const DIFFICULTY_MAP = { '1': 'easy', '2': 'easy', '3': 'moderate', '4': 'moderate', '5': 'hard', '6': 'hard', '7': 'expert' };

function normalizeTrail(raw) {
  const geo = raw._geoloc ?? {};
  return {
    id: `alltrails_${raw.ID ?? raw.objectID?.replace('trail-', '')}`,
    name: raw.name,
    coords: [Number(geo.lat), Number(geo.lng)],
    type: 'trail',
    source: 'alltrails',
    amenities: [],
    rating: raw.avg_rating ?? null,
    difficulty: DIFFICULTY_MAP[String(raw.difficulty_rating)] ?? null,
    metadata: {
      length_km: raw.length != null ? Math.round((raw.length / 1000) * 10) / 10 : null,
      elevation_gain_m: raw.elevation_gain ?? null,
      route_type: raw.route_type ?? null,
      description: String(raw.description ?? '').substring(0, 500),
      url: raw.slug ? `https://www.alltrails.com/${raw.slug}` : null,
      num_reviews: raw.num_reviews ?? null,
      city: raw.location_label ?? null,
      duration_min: raw.duration_minutes_hiking ?? raw.duration_minutes ?? null,
    },
  };
}

function post(url, body, headers) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(body);
    const u = new URL(url);
    const opts = {
      hostname: u.hostname,
      path: u.pathname + u.search,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(data),
        'X-AT-KEY': AT_KEY,
        'X-AT-CALLER': 'Mugen',
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
        'Origin': 'https://www.alltrails.com',
        'Referer': 'https://www.alltrails.com/explore',
        ...headers,
      },
    };
    const req = https.request(opts, (res) => {
      let raw = '';
      res.on('data', (c) => (raw += c));
      res.on('end', () => {
        try { resolve({ status: res.statusCode, body: JSON.parse(raw) }); }
        catch (e) { resolve({ status: res.statusCode, body: raw }); }
      });
    });
    req.on('error', reject);
    req.write(data);
    req.end();
  });
}

function buildCells(region, cellSize) {
  const cells = [];
  for (let lat = region.south; lat < region.north; lat += cellSize) {
    for (let lng = region.west; lng < region.east; lng += cellSize) {
      const s = lat, n = Math.min(lat + cellSize, region.north);
      const w = lng, e = Math.min(lng + cellSize, region.east);
      cells.push({
        topLeft: { lat: n, lng: w },
        topRight: { lat: n, lng: e },
        bottomLeft: { lat: s, lng: w },
        bottomRight: { lat: s, lng: e },
      });
    }
  }
  return cells;
}

async function getSessionCookies() {
  console.log('Connecting to Brave to get session cookies...');
  let browser;
  try {
    browser = await chromium.connectOverCDP('http://localhost:9222');
    const context = browser.contexts()[0];
    const cookies = await context.cookies('https://www.alltrails.com');
    await browser.close();
    return cookies.map((c) => `${c.name}=${c.value}`).join('; ');
  } catch (e) {
    if (browser) await browser.close().catch(() => {});
    console.log('  Could not connect to Brave, proceeding without session cookies.');
    return null;
  }
}

async function run() {
  const cookieStr = await getSessionCookies();
  const extraHeaders = cookieStr ? { Cookie: cookieStr } : {};

  const cells = buildCells(REGION, CELL);
  console.log(`Grid: ${cells.length} cells (${CELL}° × ${CELL}°) covering Laurentides`);

  const trailsById = new Map();
  let errorCount = 0;

  for (let i = 0; i < cells.length; i++) {
    const cell = cells[i];
    const body = {
      filters: { hasTrails: true },
      location: { mapRotation: 0, ...cell },
      recordTypeLimits: { area: 0 },
      recordTypesToReturn: ['trail'],
    };

    try {
      const res = await post(SEARCH_URL, body, extraHeaders);
      if (res.status !== 200) {
        errorCount++;
        if (errorCount > 5) { console.error('\nToo many errors, stopping.'); break; }
        process.stdout.write(`\r  [${i+1}/${cells.length}] HTTP ${res.status} — skipping  `);
        await new Promise((r) => setTimeout(r, 500));
        continue;
      }
      errorCount = 0;
      const trails = (res.body.searchResults ?? []).filter((r) => r.type === 'trail');
      trails.forEach((t) => {
        const id = String(t.ID ?? t.objectID);
        if (!trailsById.has(id)) trailsById.set(id, t);
      });
      process.stdout.write(`\r  [${i+1}/${cells.length}] ${trails.length} trails this cell | total: ${trailsById.size}   `);
    } catch (e) {
      process.stdout.write(`\r  [${i+1}/${cells.length}] Error: ${e.message.substring(0,40)}  `);
    }

    // Polite delay
    await new Promise((r) => setTimeout(r, 200));
  }

  console.log(`\n\nTotal unique trails: ${trailsById.size}`);

  if (trailsById.size === 0) {
    console.error('No trails. Make sure Brave is open and logged in to AllTrails.');
    process.exit(1);
  }

  const spots = Array.from(trailsById.values()).map(normalizeTrail);
  const manifest = {
    schema_version: '1.0',
    source: 'alltrails_scraper',
    region: 'Laurentides, Quebec, Canada',
    export_date: new Date().toISOString(),
    count: spots.length,
    spots,
  };

  fs.mkdirSync(OUTPUT_DIR, { recursive: true });
  const outFile = path.join(OUTPUT_DIR, 'alltrails_laurentides.json');
  fs.writeFileSync(outFile, JSON.stringify(manifest, null, 2), 'utf-8');
  console.log(`\nSaved to: ${outFile}`);
  console.log('\nSample trails:');
  spots.slice(0, 10).forEach((s) => {
    console.log(`  • ${s.name} — ${s.difficulty ?? '?'}, ${s.metadata.length_km ?? '?'}km, ★${s.rating ?? '?'} (${s.metadata.city ?? ''})`);
  });
}

run().catch((e) => { console.error('Fatal:', e.message); process.exit(1); });
