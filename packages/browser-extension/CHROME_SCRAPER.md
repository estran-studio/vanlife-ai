# Chrome Extension — VanLife AI Exporter

Captures trail and spot data from AllTrails and iOverlander as the user browses, without any server-side scraping.

## Concept

The extension runs entirely client-side in the user's browser. There is no server, no scraping bot, and no authentication to manage. The user browses a site normally and the extension silently builds a local database of spots. When they're ready, they export a normalized JSON file and import it into the VanLife AI pipeline.

```
User browses map → Extension intercepts API responses → popup badge increments
→ User clicks Export → vanlife_export_*.json → pipeline ingestion
```

## Location

```
packages/browser-extension/
├── manifest.json                  # Manifest V3, Chrome/Brave compatible
├── background/
│   └── service_worker.js          # Deduplication, chrome.storage.local, badge count
├── content/
│   ├── alltrails_intercept.js     # MAIN world — intercepts fetch() on alltrails.com
│   ├── alltrails_relay.js         # ISOLATED world — relays CustomEvent → background
│   ├── ioverlander_intercept.js   # MAIN world — intercepts fetch() on ioverlander.com
│   └── ioverlander_relay.js       # ISOLATED world — relays CustomEvent → background
└── popup/
    ├── popup.html / popup.css / popup.js  # Live count, per-source breakdown, Export/Clear
```

## How Interception Works (MV3 Two-Script Pattern)

Manifest V3 content scripts run in an **isolated world** — they can access `chrome.runtime` but their `window.fetch` override is invisible to the page's actual JavaScript. To intercept real network calls, two scripts are needed per site:

```
┌─────────────────────────────────────────────────────┐
│  Browser tab (Page JS)                              │
│  ┌─────────────────────┐  CustomEvent               │
│  │  *_intercept.js     │ ──────────────────────────►│
│  │  world: MAIN        │  __vanlife_spots__         │
│  │  overrides fetch()  │                            │
│  └─────────────────────┘                            │
│                                                     │
│  ┌─────────────────────┐  chrome.runtime.sendMessage│
│  │  *_relay.js         │ ──────────────────────────►│ background/
│  │  world: ISOLATED    │                            │ service_worker.js
│  │  listens for event  │                            │
│  └─────────────────────┘                            │
└─────────────────────────────────────────────────────┘
```

The MAIN world script dispatches `window.dispatchEvent(new CustomEvent('__vanlife_spots__', { detail: spots }))`. The ISOLATED world relay script picks it up and forwards to the background via `chrome.runtime.sendMessage`.

## Supported Sites

### iOverlander (`ioverlander.com/explore`)

- **API endpoint**: `GET /api/maps/places.json?searchboxmin=LAT,LNG&searchboxmax=LAT,LNG`
- **Note**: Coordinate order is **latitude first**, then longitude (opposite of GeoJSON convention).
- **Trigger**: Fires automatically as the user pans or zooms the Leaflet map.
- **Data**: `guid`, `name`, `category`, `location.latitude/longitude`, `amenities` (key-value object), `description`, `open` status.

### AllTrails (`alltrails.com/explore`)

- **API endpoint**: `POST /api/alltrails/explore/v1/search?nls=false` with JSON body containing a bounding box (`topLeft`, `topRight`, `bottomLeft`, `bottomRight` in decimal degrees).
- **Auth**: Requires `X-AT-KEY: 3p0t5s6b5g4g0e8k3c1j3w7y5c3m4t8i` header (public app key, embedded in the web app JS).
- **Trigger**: Fires on initial page load and on each map pan/zoom on the explore page. Also extracts from `__NEXT_DATA__` on individual `/trail/*` pages.
- **Data**: Trail ID, name, `_geoloc.lat/lng`, `difficulty_rating` (1–7), `avg_rating`, `length` (meters), `elevation_gain`, `route_type`, `slug`.

## Normalized Spot Schema

Both sources are normalized to the same schema for pipeline compatibility:

```json
{
  "id": "alltrails_7654321",
  "name": "Sentier des Chutes",
  "coords": [46.2285, -74.5950],
  "type": "trail",
  "source": "alltrails",
  "amenities": [],
  "rating": 4.7,
  "difficulty": "moderate",
  "metadata": {
    "length_km": 8.5,
    "elevation_gain_m": 420,
    "route_type": "loop",
    "description": "...",
    "url": "https://www.alltrails.com/trail/...",
    "num_reviews": 312,
    "city": "Mont-Tremblant, Quebec"
  }
}
```

```json
{
  "id": "ioverlander_e38ca8e1-...",
  "name": "Val-Morin City Hall",
  "coords": [46.007, -74.188],
  "type": "Established Campground",
  "source": "ioverlander",
  "amenities": ["Big Rig Friendly", "Wifi"],
  "rating": null,
  "metadata": {
    "description": "...",
    "date_verified": "2025-04-30 00:00:00 UTC",
    "open": "open_no",
    "country": "Canada",
    "url": "https://ioverlander.com/places/e38ca8e1-..."
  }
}
```

## Export Format

```json
{
  "schema_version": "1.0",
  "source": "vanlife_ai_exporter",
  "export_date": "2026-04-23T19:55:33.714Z",
  "count": 933,
  "spots": [...]
}
```

## Installation

1. Open `brave://extensions` (or `chrome://extensions`)
2. Enable **Developer mode**
3. Click **Load unpacked** → select `packages/browser-extension/`
4. Pin the extension to the toolbar

## Usage

| Goal | Steps |
|---|---|
| Capture iOverlander spots | Go to `ioverlander.com/explore` → pan/zoom over your region |
| Capture AllTrails trails | Go to `alltrails.com/explore?lat=46&lng=-74&z=9` → pan the map |
| Export | Click extension icon → **Export JSON** |
| Clear and start over | Click extension icon → **Clear all** |

The badge on the extension icon shows the live running total. The popup updates in real time via `chrome.storage.onChanged`.

## Developer Scraper Scripts (Alternative for Bulk Ingestion)

For developers who want to scrape an entire region programmatically without browsing manually, two Node.js scripts use the same APIs via Playwright connected to a running Brave instance:

```bash
# Requires Brave running with: --remote-debugging-port=9222
cd packages/browser-extension
node scripts/scrape_alltrails.js    # → data-pipeline/output/alltrails_laurentides.json
node scripts/scrape_ioverlander.js  # → data-pipeline/output/ioverlander_laurentides.json
```

These scripts make requests from inside the live browser (`page.evaluate()`) to bypass DataDome/Cloudflare fingerprinting. To target a different region, change the `REGION` bounding box constant at the top of each script.

## Known Limitations

- **iOverlander ratings**: The `/api/maps/places.json` endpoint does not return ratings. A per-place detail call to `/places/:guid` would be needed to fetch them.
- **AllTrails auth**: The `X-AT-KEY` is a public client key embedded in their web JS. It may change with app updates.
- **iOverlander coverage**: Each tile covers 1°×1°. Dense urban areas may hit result limits per tile — subdivide to 0.5°×0.5° if needed.
