// AllTrails MAIN world interceptor (document_start).
// Captures trail data from:
//   - POST /api/alltrails/explore/v1/search  (explore map, fires as user pans)
//   - __NEXT_DATA__ on /trail/* pages         (individual trail pages)
// Communicates via CustomEvent → alltrails_relay.js

(function () {
  const DIFFICULTY = { '1': 'easy', '2': 'easy', '3': 'moderate', '4': 'moderate', '5': 'hard', '6': 'hard', '7': 'expert' };

  function normalizeTrail(raw) {
    const geo = raw._geoloc ?? {};
    return {
      id: `alltrails_${raw.ID ?? raw.id ?? raw.slug}`,
      name: raw.name,
      coords: [Number(geo.lat ?? raw.latitude), Number(geo.lng ?? raw.longitude)],
      type: 'trail',
      source: 'alltrails',
      amenities: [],
      rating: raw.avg_rating ?? null,
      difficulty: DIFFICULTY[String(raw.difficulty_rating)] ?? null,
      metadata: {
        length_km: raw.length != null ? Math.round((raw.length / 1000) * 10) / 10 : null,
        elevation_gain_m: raw.elevation_gain ?? null,
        route_type: raw.route_type ?? null,
        description: String(raw.description ?? '').substring(0, 500),
        url: raw.slug ? `https://www.alltrails.com/${raw.slug}` : (raw.url ? `https://www.alltrails.com${raw.url}` : null),
        num_reviews: raw.num_reviews ?? null,
        city: raw.location_label ?? raw.city_name ?? null,
      },
    };
  }

  function dispatch(spots) {
    if (!spots.length) return;
    window.dispatchEvent(new CustomEvent('__vanlife_spots__', { detail: spots }));
  }

  // --- Intercept fetch (covers the explore/v1/search POST and any future API calls) ---
  const originalFetch = window.fetch;
  window.fetch = async function (...args) {
    const response = await originalFetch.apply(this, args);
    const url = typeof args[0] === 'string' ? args[0] : (args[0]?.url ?? '');

    if (url.includes('/explore/v1/search') || url.includes('/api/alltrails/explore')) {
      response.clone().json().then((data) => {
        const trails = (data.searchResults ?? []).filter((r) => r.type === 'trail');
        if (trails.length) dispatch(trails.map(normalizeTrail));
      }).catch(() => {});
    }

    return response;
  };

  // --- Extract from __NEXT_DATA__ on trail detail pages ---
  // Runs after DOM is ready (document_start schedules a listener)
  function tryExtractNextData() {
    if (!window.location.pathname.includes('/trail/')) return;
    const el = document.getElementById('__NEXT_DATA__');
    if (!el) return;
    try {
      const data = JSON.parse(el.textContent);
      const props = data?.props?.pageProps;
      const trail = props?.trail ?? props?.trailDetails?.trail;
      if (trail?.latitude != null) dispatch([normalizeTrail(trail)]);
    } catch (_) {}
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', tryExtractNextData, { once: true });
  } else {
    tryExtractNextData();
  }
})();
