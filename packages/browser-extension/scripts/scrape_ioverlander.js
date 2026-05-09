// iOverlander Laurentides scraper via /api/maps/places.json?searchboxmin=lng,lat&searchboxmax=lng,lat
// Requests are made from inside Brave to carry session cookies (avoids 401/500).
// Run: node scripts/scrape_ioverlander.js

const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const OUTPUT_DIR = path.resolve(__dirname, '../../../data-pipeline/output');
const BASE_URL = 'https://ioverlander.com/api/maps/places.json';

// Laurentides bounding box
const REGION = { north: 47.2, south: 45.4, west: -76.2, east: -73.4 };
// iOverlander uses 1°×1° tiles natively — match that
const CELL = 1.0;

function normalizePlace(raw) {
  return {
    id: `ioverlander_${raw.id}`,
    name: raw.name ?? 'Unknown',
    coords: [Number(raw.latitude), Number(raw.longitude)],
    type: raw.category_name ?? raw.category ?? 'unknown',
    source: 'ioverlander',
    amenities: [],
    rating: raw.average_rating != null ? Number(raw.average_rating) : null,
    metadata: {
      description: String(raw.description ?? '').substring(0, 500),
      last_visited: raw.last_visited ?? null,
      num_checkins: raw.check_ins_count ?? null,
      url: `https://ioverlander.com/places/${raw.id}`,
    },
  };
}

function buildCells(region, cell) {
  const cells = [];
  for (let lat = Math.floor(region.south); lat < region.north; lat += cell) {
    for (let lng = Math.floor(region.west); lng < region.east; lng += cell) {
      cells.push({
        minLng: lng, minLat: lat,
        maxLng: lng + cell, maxLat: lat + cell,
      });
    }
  }
  return cells;
}

async function run() {
  console.log('Connecting to Brave...');
  const browser = await chromium.connectOverCDP('http://localhost:9222');
  const context = browser.contexts()[0];

  let page = context.pages().find((p) => p.url().includes('ioverlander.com') && !p.url().includes('blob:'));
  if (!page) {
    page = await context.newPage();
    await page.goto('https://ioverlander.com/explore', { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(2000);
  }
  console.log('Tab:', page.url());

  // Quick test to verify endpoint works
  const test = await page.evaluate(async (url) => {
    const r = await fetch(url);
    const t = await r.text();
    return { status: r.status, sample: t.substring(0, 200) };
  }, `${BASE_URL}?searchboxmin=-75,45&searchboxmax=-74,46`);

  console.log(`\nEndpoint test: HTTP ${test.status}`);
  console.log('Sample:', test.sample);

  if (test.status !== 200) {
    console.error('Endpoint not working. Make sure you are on ioverlander.com in Brave.');
    await browser.close();
    process.exit(1);
  }

  const cells = buildCells(REGION, CELL);
  console.log(`\nGrid: ${cells.length} cells (${CELL}°×${CELL}°) covering Laurentides`);

  const placesById = new Map();
  let errorCount = 0;

  for (let i = 0; i < cells.length; i++) {
    const { minLng, minLat, maxLng, maxLat } = cells[i];
    const url = `${BASE_URL}?searchboxmin=${minLng},${minLat}&searchboxmax=${maxLng},${maxLat}`;

    try {
      const result = await page.evaluate(async (fetchUrl) => {
        const r = await fetch(fetchUrl, { headers: { 'Accept': 'application/json' } });
        return { status: r.status, data: r.status === 200 ? await r.json() : null };
      }, url);

      if (result.status !== 200) {
        errorCount++;
        if (errorCount > 5) { console.error('\nToo many errors, stopping.'); break; }
        process.stdout.write(`\r  [${i+1}/${cells.length}] HTTP ${result.status}   `);
        await page.waitForTimeout(500);
        continue;
      }
      errorCount = 0;

      const places = Array.isArray(result.data) ? result.data : (result.data?.places ?? []);
      places.forEach((p) => {
        if (p.id) placesById.set(String(p.id), p);
      });
      process.stdout.write(`\r  [${i+1}/${cells.length}] +${places.length} | total: ${placesById.size}   `);
    } catch (e) {
      process.stdout.write(`\r  [${i+1}/${cells.length}] Err: ${e.message.substring(0, 40)}  `);
    }

    await page.waitForTimeout(100);
  }

  console.log(`\n\nTotal unique places: ${placesById.size}`);
  await browser.close();

  if (placesById.size === 0) {
    console.error('No places captured.');
    process.exit(1);
  }

  // Show sample fields from first raw place
  const firstRaw = placesById.values().next().value;
  console.log('\nRaw place fields:', Object.keys(firstRaw).join(', '));

  const spots = Array.from(placesById.values()).map(normalizePlace);

  // Stats
  const byType = {};
  spots.forEach((s) => { byType[s.type] = (byType[s.type] ?? 0) + 1; });
  console.log('\nPlace types:', Object.entries(byType).sort((a,b) => b[1]-a[1]).slice(0,10).map(([k,v]) => `${k}: ${v}`).join(', '));

  const manifest = {
    schema_version: '1.0',
    source: 'ioverlander_scraper',
    region: 'Laurentides, Quebec, Canada',
    export_date: new Date().toISOString(),
    count: spots.length,
    spots,
  };

  fs.mkdirSync(OUTPUT_DIR, { recursive: true });
  const outFile = path.join(OUTPUT_DIR, 'ioverlander_laurentides.json');
  fs.writeFileSync(outFile, JSON.stringify(manifest, null, 2), 'utf-8');
  console.log(`\nSaved to: ${outFile}`);
  console.log('\nSample spots:');
  spots.slice(0, 8).forEach((s) => {
    console.log(`  • ${s.name} (${s.type}, ★${s.rating ?? '?'})`);
  });
}

run().catch((e) => { console.error('Fatal:', e.message); process.exit(1); });
