// Shared normalization utilities - must be self-contained (no imports).

const DIFFICULTY_MAP = {
  1: 'easy',
  2: 'easy',
  3: 'moderate',
  4: 'moderate',
  5: 'hard',
  6: 'hard',
  7: 'expert',
};

function normalizeAllTrailsTrail(raw) {
  return {
    id: `alltrails_${raw.id || raw.slug || Date.now()}`,
    name: raw.name || 'Unknown Trail',
    coords: [Number(raw.latitude), Number(raw.longitude)],
    type: 'trail',
    source: 'alltrails',
    amenities: [],
    rating: raw.avg_rating ?? raw.rating ?? null,
    difficulty: DIFFICULTY_MAP[raw.difficulty_rating] ?? null,
    metadata: {
      length_km: raw.length != null ? raw.length / 1000 : null,
      elevation_gain_m: raw.elevation_gain ?? null,
      route_type: raw.route_type ?? null,
      description: (raw.description ?? '').substring(0, 500),
      url: raw.url ?? null,
    },
  };
}

function normalizeAllTrailsFromJsonLd(raw, pageUrl) {
  const geo = raw.geo ?? {};
  return {
    id: `alltrails_${pageUrl.split('/').filter(Boolean).pop()}`,
    name: raw.name || 'Unknown Trail',
    coords: [Number(geo.latitude), Number(geo.longitude)],
    type: 'trail',
    source: 'alltrails',
    amenities: [],
    rating: raw.aggregateRating?.ratingValue ?? null,
    difficulty: null,
    metadata: {
      length_km: null,
      elevation_gain_m: null,
      route_type: null,
      description: (raw.description ?? '').substring(0, 500),
      url: pageUrl,
    },
  };
}

// iOverlander places have varied field names depending on API version.
function normalizeIOverlanderPlace(raw) {
  const lat = Number(raw.latitude ?? raw.lat ?? 0);
  const lon = Number(raw.longitude ?? raw.lng ?? raw.lon ?? 0);
  return {
    id: `ioverlander_${raw.id}`,
    name: raw.name ?? raw.title ?? 'Unknown Spot',
    coords: [lat, lon],
    type: raw.category ?? raw.place_type ?? raw.type ?? 'unknown',
    source: 'ioverlander',
    amenities: raw.amenities ?? [],
    rating: raw.average_rating ?? raw.rating ?? null,
    metadata: {
      description: (raw.description ?? '').substring(0, 500),
      last_visited: raw.date_last_visited ?? raw.last_visited ?? null,
      total_visits: raw.total_visits ?? null,
    },
  };
}

function buildExportManifest(spots) {
  return {
    schema_version: '1.0',
    source: 'vanlife_ai_exporter',
    export_date: new Date().toISOString(),
    count: spots.length,
    spots,
  };
}
