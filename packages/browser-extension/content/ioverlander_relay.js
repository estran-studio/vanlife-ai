// iOverlander relay script (ISOLATED world, document_start).
// Listens for custom events from the MAIN world interceptor and forwards to background.

window.addEventListener('__vanlife_spots__', (event) => {
  const spots = event.detail;
  if (!Array.isArray(spots) || spots.length === 0) return;
  chrome.runtime.sendMessage({ type: 'SPOTS_CAPTURED', spots });
});
