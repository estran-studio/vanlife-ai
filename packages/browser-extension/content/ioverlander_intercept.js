// iOverlander MAIN world interceptor (document_start).
// Captures places from GET /api/maps/places.json?searchboxmin=lat,lng&searchboxmax=lat,lng
// which fires automatically as the user pans/zooms the map.

(function () {
  function normalizePlace(raw) {
    const loc = raw.location ?? {};
    const amenities = raw.amenities && typeof raw.amenities === 'object'
      ? Object.entries(raw.amenities)
          .filter(([, v]) => v && v !== 'No' && v !== 'Unknown' && v !== 'false')
          .map(([k]) => k)
      : [];
    return {
      id: `ioverlander_${raw.guid ?? raw.id}`,
      name: raw.name ?? 'Unknown',
      coords: [Number(loc.latitude ?? raw.latitude ?? 0), Number(loc.longitude ?? raw.longitude ?? 0)],
      type: raw.category ?? 'unknown',
      source: 'ioverlander',
      amenities,
      rating: null,
      metadata: {
        description: String(raw.description ?? '').substring(0, 500),
        date_verified: raw.date_verified ?? null,
        open: raw.open ?? null,
        country: raw.country ?? null,
        url: `https://ioverlander.com/places/${raw.guid ?? raw.id}`,
      },
    };
  }

  function dispatch(spots) {
    if (!spots.length) return;
    window.dispatchEvent(new CustomEvent('__vanlife_spots__', { detail: spots }));
  }

  function processBody(url, body) {
    if (!url.includes('/api/maps/places')) return;
    try {
      const data = JSON.parse(body);
      const raw = Array.isArray(data) ? data : (data.places ?? data.spots ?? []);
      const spots = raw.filter((p) => p.guid ?? p.id).map(normalizePlace);
      dispatch(spots);
    } catch (_) {}
  }

  // --- Intercept fetch ---
  const originalFetch = window.fetch;
  window.fetch = async function (...args) {
    const response = await originalFetch.apply(this, args);
    const url = typeof args[0] === 'string' ? args[0] : (args[0]?.url ?? '');
    if (url.includes('/api/maps/places')) {
      response.clone().text().then((body) => processBody(url, body));
    }
    return response;
  };

  // --- Intercept XHR ---
  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;

  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__vanlife_url = String(url);
    return origOpen.call(this, method, url, ...rest);
  };

  XMLHttpRequest.prototype.send = function (...args) {
    if (this.__vanlife_url?.includes('/api/maps/places')) {
      const url = this.__vanlife_url;
      this.addEventListener('load', function () {
        processBody(url, this.responseText);
      });
    }
    return origSend.apply(this, args);
  };
})();
