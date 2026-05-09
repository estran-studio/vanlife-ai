// AllTrails relay (ISOLATED world) — forwards spots from MAIN world to background.
window.addEventListener('__vanlife_spots__', (event) => {
  const spots = event.detail;
  if (!Array.isArray(spots) || spots.length === 0) return;
  chrome.runtime.sendMessage({ type: 'SPOTS_CAPTURED', spots });
});
