(function () {
  const totalEl    = document.getElementById('total-count');
  const atCount    = document.getElementById('count-alltrails');
  const ioCount    = document.getElementById('count-ioverlander');
  const atChip     = document.getElementById('chip-alltrails');
  const ioChip     = document.getElementById('chip-ioverlander');
  const instructions = document.getElementById('instructions');
  const lastRow    = document.getElementById('last-captured');
  const lastName   = document.getElementById('last-name');
  const btnExport  = document.getElementById('btn-export');
  const btnClear   = document.getElementById('btn-clear');

  let currentSpots = [];

  function render(spots) {
    currentSpots = spots;
    const at = spots.filter((s) => s.source === 'alltrails').length;
    const io = spots.filter((s) => s.source === 'ioverlander').length;

    totalEl.textContent = spots.length;
    atCount.textContent = at;
    ioCount.textContent = io;
    atChip.classList.toggle('has-data', at > 0);
    ioChip.classList.toggle('has-data', io > 0);

    instructions.style.display = spots.length === 0 ? 'block' : 'none';
    btnExport.disabled = spots.length === 0;
    btnClear.disabled  = spots.length === 0;
  }

  function showLastCaptured(spots) {
    if (!spots.length) return;
    const last = spots[spots.length - 1];
    lastRow.style.display = 'flex';
    lastName.textContent = last.name;
    // Hide after 4s
    clearTimeout(lastRow._timer);
    lastRow._timer = setTimeout(() => { lastRow.style.display = 'none'; }, 4000);
  }

  function load() {
    chrome.runtime.sendMessage({ type: 'GET_SPOTS' }, (res) => render(res?.spots ?? []));
  }

  // Live updates while popup is open
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local' || !changes.spots) return;
    const newSpots = changes.spots.newValue ?? [];
    const added = newSpots.filter((s) => !currentSpots.find((c) => c.id === s.id));
    render(newSpots);
    if (added.length) showLastCaptured(added);
  });

  btnExport.addEventListener('click', () => {
    const manifest = {
      schema_version: '1.0',
      source: 'vanlife_ai_exporter',
      export_date: new Date().toISOString(),
      count: currentSpots.length,
      spots: currentSpots,
    };
    const blob = new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' });
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a');
    a.href     = url;
    a.download = `vanlife_export_${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });

  btnClear.addEventListener('click', () => {
    if (!confirm(`Clear all ${currentSpots.length} captured spots?`)) return;
    chrome.runtime.sendMessage({ type: 'CLEAR_SPOTS' }, () => render([]));
  });

  load();
})();
