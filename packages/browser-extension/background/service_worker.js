// Receives captured spots from content scripts, deduplicates, persists, and updates badge.

function updateBadge(count) {
  const text = count > 0 ? (count >= 1000 ? `${Math.floor(count / 1000)}k` : String(count)) : '';
  chrome.action.setBadgeText({ text });
  chrome.action.setBadgeBackgroundColor({ color: '#4ecca3' });
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message.type === 'SPOTS_CAPTURED') {
    chrome.storage.local.get(['spots'], (result) => {
      const existing = result.spots || [];
      const existingIds = new Set(existing.map((s) => s.id));
      const incoming = message.spots.filter((s) => !existingIds.has(s.id));
      const merged = [...existing, ...incoming];
      chrome.storage.local.set({ spots: merged }, () => {
        updateBadge(merged.length);
        sendResponse({ total: merged.length, added: incoming.length });
      });
    });
    return true;
  }

  if (message.type === 'GET_SPOTS') {
    chrome.storage.local.get(['spots'], (result) => {
      sendResponse({ spots: result.spots || [] });
    });
    return true;
  }

  if (message.type === 'CLEAR_SPOTS') {
    chrome.storage.local.set({ spots: [] }, () => {
      updateBadge(0);
      sendResponse({ success: true });
    });
    return true;
  }
});

// Restore badge on browser restart
chrome.runtime.onStartup.addListener(() => {
  chrome.storage.local.get(['spots'], (result) => {
    updateBadge((result.spots || []).length);
  });
});
