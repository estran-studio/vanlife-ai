<script lang="ts">
	import { onMount } from 'svelte';
	import maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import { getDuckDB, loadParquet, fetchWithProgress } from '$lib/duckdb/client';
	import { tStore, currentLang } from '$lib/regions/i18n';
	import LangSwitcher from '$lib/components/LangSwitcher.svelte';

	export let data: any;

	$: region = data.region;
	$: config = data.config;
	$: layersConfig = data.layers;
	$: taxonomy = data.taxonomy;
	$: ready = data.ready;
	$: t = $tStore;
	$: lang = $currentLang;

	// Data files for this region live under /data/<region.id>/.
	$: dataPath = region?.data_path ?? `/data/${region?.id}`;
	$: freeMaxDays = config?.camping_rules?.free_max_days ?? 7;

	let mapContainer: HTMLElement;
	let map: maplibregl.Map;
	let loading = true;
	let status = 'Initialisation...';
	// Progress for the current sub-step (download bytes). null = no bar shown.
	let progress: { loaded: number; total: number } | null = null;

	function fmtMB(bytes: number) {
		return (bytes / 1024 / 1024).toFixed(1);
	}
	function makeProgressFor(label: string) {
		return (loaded: number, total: number) => {
			progress = { loaded, total };
			if (total > 0) {
				const pct = Math.round((loaded / total) * 100);
				status = `${label} · ${pct}% (${fmtMB(loaded)} / ${fmtMB(total)} MB)`;
			} else {
				status = `${label} · ${fmtMB(loaded)} MB`;
			}
		};
	}
	let fileInput: HTMLInputElement;
	let spotsLoaded = false;
	let spotCount = 0;

	// Build the list of paid public-lands NOM_ZONE values from taxonomy at runtime.
	$: paidNamedZones = (taxonomy?.public_lands?.paid_categories ?? [])
		.flatMap((e: any) => e.values ?? []);
	// Build a runtime maplibre 'match' expression for tde-zec fill color
	// from taxonomy public_lands.paid_categories[].color.
	$: paidColorMatch = (() => {
		const cats = (taxonomy?.public_lands?.paid_categories ?? []) as any[];
		if (cats.length === 0) return '#4ecca3';
		const expr: any[] = ['match', ['get', 'zone']];
		for (const cat of cats) {
			const color = cat.color ?? '#4ecca3';
			for (const v of cat.values ?? []) {
				expr.push(v, color);
			}
		}
		expr.push('#4ecca3'); // default
		return expr;
	})();

	// ── Spot categorisation ──────────────────────────────────────────────────
	const CAMPING_TYPES = new Set([
		'Wild Camping', 'Informal Campsite', 'Established Campground',
		'Farm & Vineyard Camping', 'Hotel',
	]);
	const SERVICE_TYPES = new Set([
		'Sanitation Dump Station', 'Water', 'Propane', 'Showers', 'Laundromat',
		'Wifi', 'Short-term Parking', 'Fuel Station', 'Mechanic and Parts',
		'Restaurant', 'Pet Services', 'Tourist Attraction', 'Eco-Friendly',
	]);

	function spotCategory(type: string): string {
		if (type === 'trail') return 'trail';
		if (type === 'Overnight Prohibited') return 'prohibited';
		if (CAMPING_TYPES.has(type)) return 'camping';
		if (SERVICE_TYPES.has(type)) return 'service';
		return 'service';
	}

	// ── Map layers (built dynamically from layers.json + taxonomy) ───────────
	// `id` may be a single layer or an array (paired fill+outline toggled together).
	// `category` ('free' | 'paid') drives the legend group; comes from layers.yaml.
	type LegendEntry = {
		id: string | string[];
		label_key: string;
		dot: string;
		visible: boolean;
		category: 'free' | 'paid';
	};

	function buildInitialLayers(layersCfg: any): Record<string, LegendEntry> {
		const out: Record<string, LegendEntry> = {};
		// WMS rasters
		for (const w of layersCfg?.wms ?? []) {
			out[w.id] = {
				id: `${w.id}-layer`,
				label_key: w.label_key,
				dot: w.dot ?? w.id,
				visible: true,
				category: w.category ?? 'paid'
			};
		}
		// Vector data layers — `tde-bg` and `tde-zec` use a fill+outline pair.
		for (const dl of layersCfg?.data_layers ?? []) {
			const ids = dl.id === 'tde-bg' || dl.id === 'tde-zec'
				? [`${dl.id}-fill`, `${dl.id}-outline`]
				: dl.id;
			out[dl.id] = {
				id: ids,
				label_key: dl.label_key,
				dot: dl.dot ?? dl.id,
				visible: true,
				category: dl.category ?? 'free'
			};
		}
		return out;
	}

	let layers: Record<string, LegendEntry> = {};
	$: if (layersConfig && Object.keys(layers).length === 0) {
		layers = buildInitialLayers(layersConfig);
	}

	function setLayerVisibility(layer: LegendEntry, visible: boolean) {
		layer.visible = visible;
		if (!map) return;
		const ids = Array.isArray(layer.id) ? layer.id : [layer.id];
		for (const id of ids) {
			if (map.getLayer(id)) {
				map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
			}
		}
	}

	function toggleLayer(key: string) {
		const layer = layers[key];
		setLayerVisibility(layer, !layer.visible);
		layers = { ...layers, [key]: layer };
	}

	function toggleCategory(category: 'free' | 'paid') {
		// If anything in the category is visible, hide all; otherwise show all.
		const entries = Object.values(layers).filter((l) => l.category === category);
		const anyVisible = entries.some((l) => l.visible);
		const target = !anyVisible;
		for (const l of entries) setLayerVisibility(l, target);
		layers = { ...layers };
	}

	$: categoryAllVisible = (cat: 'free' | 'paid') =>
		Object.values(layers).filter((l) => l.category === cat).every((l) => l.visible);

	// ── Mode focus libres : overlay rouge sur zones payantes ────────────────
	let exclusionMode = false;
	function toggleExclusionMode() {
		exclusionMode = !exclusionMode;
		if (!map) return;
		const vis = exclusionMode ? 'visible' : 'none';
		for (const id of ['exclusion-fill', 'exclusion-outline']) {
			if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', vis);
		}
	}

	// ── Spot import ──────────────────────────────────────────────────────────
	function loadSpotsFile(e: Event) {
		const file = (e.target as HTMLInputElement).files?.[0];
		if (!file) return;
		const reader = new FileReader();
		reader.onload = (ev) => {
			try {
				const data = JSON.parse(ev.target?.result as string);
				addSpotsToMap(data.spots ?? []);
			} catch (err) {
				console.error('Failed to parse spots file', err);
			}
		};
		reader.readAsText(file);
	}

	function addSpotsToMap(spots: any[]) {
		const features = spots.map(s => ({
			type: 'Feature' as const,
			geometry: { type: 'Point' as const, coordinates: [s.coords[1], s.coords[0]] },
			properties: {
				name:        s.name ?? '',
				type:        s.type ?? '',
				source:      s.source ?? '',
				category:    spotCategory(s.type ?? ''),
				description: (s.metadata?.description ?? '').slice(0, 300),
				url:         s.metadata?.url ?? '',
				rating:      s.rating ?? null,
				difficulty:  s.difficulty ?? null,
				amenities:   (s.amenities ?? []).join(', '),
			},
		}));

		const geojson: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features };

		if (map.getSource('spots')) {
			(map.getSource('spots') as maplibregl.GeoJSONSource).setData(geojson);
		} else {
			map.addSource('spots', {
				type: 'geojson',
				data: geojson,
				cluster: true,
				clusterMaxZoom: 11,
				clusterRadius: 45,
			});

			// Cluster bubbles
			map.addLayer({ id: 'spots-clusters', type: 'circle', source: 'spots',
				filter: ['has', 'point_count'],
				paint: {
					'circle-color': '#ff5500',
					'circle-radius': ['step', ['get', 'point_count'], 14, 20, 18, 100, 22],
					'circle-opacity': 0.85,
					'circle-stroke-width': 2,
					'circle-stroke-color': 'rgba(255,85,0,0.3)',
				},
			});
			map.addLayer({ id: 'spots-cluster-count', type: 'symbol', source: 'spots',
				filter: ['has', 'point_count'],
				layout: {
					'text-field': '{point_count_abbreviated}',
					'text-size': 11,
					'text-font': ['Noto Sans Regular'],
				},
				paint: { 'text-color': '#fff' },
			});

			// Individual points — one layer per category for independent toggling.
			// Labels resolved at render time via t(label_key).
			const categoryDefs = [
				{ key: 'spots-camping',    cat: 'camping',    color: '#4ade80', label_key: 'spots_camping',    dot: 'spot-camping'    },
				{ key: 'spots-trail',      cat: 'trail',      color: '#fb923c', label_key: 'spots_trail',      dot: 'spot-trail'      },
				{ key: 'spots-service',    cat: 'service',    color: '#fbbf24', label_key: 'spots_service',    dot: 'spot-service'    },
				{ key: 'spots-prohibited', cat: 'prohibited', color: '#f87171', label_key: 'spots_prohibited', dot: 'spot-prohibited' },
			];

			for (const def of categoryDefs) {
				map.addLayer({ id: def.key, type: 'circle', source: 'spots',
					filter: ['all', ['!', ['has', 'point_count']], ['==', ['get', 'category'], def.cat]],
					paint: {
						'circle-color': def.color,
						'circle-radius': 6,
						'circle-stroke-width': 1.5,
						'circle-stroke-color': 'rgba(0,0,0,0.5)',
						'circle-opacity': 0.9,
					},
				});
				// Imported spots: own markers, not gov boundaries — "free" by default.
				const spotCategory: 'free' | 'paid' = def.cat === 'prohibited' ? 'paid' : 'free';
				layers = { ...layers, [def.key]: { id: def.key, label_key: def.label_key, dot: def.dot, visible: true, category: spotCategory } };
			}

			// Expand cluster on click
			map.on('click', 'spots-clusters', (e) => {
				const feature = e.features?.[0];
				if (!feature) return;
				const clusterId = feature.properties?.cluster_id;
				(map.getSource('spots') as maplibregl.GeoJSONSource)
					.getClusterExpansionZoom(clusterId, (err: any, zoom: number) => {
						if (err) return;
						map.easeTo({ center: (feature.geometry as any).coordinates, zoom });
					});
			});
			map.on('mouseenter', 'spots-clusters', () => { map.getCanvas().style.cursor = 'pointer'; });
			map.on('mouseleave', 'spots-clusters', () => { map.getCanvas().style.cursor = ''; });
		}

		spotsLoaded = true;
		spotCount = spots.length;
	}

	// ── DuckDB / parquet data ────────────────────────────────────────────────
	async function initData() {
		try {
			status = t('loading_duckdb');
			const db = await getDuckDB();

			status = t('loading_data');
			// Find tde + roads sources from layers config (source.path is region-relative).
			const tdeLayer = (layersConfig?.data_layers ?? []).find((l: any) => l.source?.duck_table === 'tde');
			const roadLayer = (layersConfig?.data_layers ?? []).find((l: any) => l.source?.duck_table === 'roads');
			if (tdeLayer) {
				await loadParquet(`${dataPath}/${tdeLayer.source.path}`, 'tde',
					makeProgressFor(t('loading_lands')));
			}
			if (roadLayer) {
				await loadParquet(`${dataPath}/${roadLayer.source.path}`, 'roads',
					makeProgressFor(t('loading_roads')));
			}
			progress = null;

			status = t('extracting_geometries');
			const conn = await db.connect();

			// Named-zone values come from taxonomy.public_lands.paid_categories (per-region).
			// SQL needs single-quote escaping for the apostrophes that show up in
			// some PATP names (e.g. "Zone d'exploitation contrôlée").
			const NAMED_ZONES: string[] = paidNamedZones;
			const zoneList = NAMED_ZONES.map(z => `'${z.replace(/'/g, "''")}'`).join(', ');

			try {
				const bgResult = await conn.query(`
					SELECT geometry_json, NOM_ZONE, VOCATION FROM tde
					WHERE NOM_ZONE NOT IN (${zoneList})
				`);
				const bgFeatures = bgResult.toArray().map(row => ({
					type: 'Feature', geometry: JSON.parse(row.geometry_json),
					properties: { zone: row.NOM_ZONE, vocation: row.VOCATION },
				}));

				const zecResult = await conn.query(`
					SELECT geometry_json, NOM_ZONE, VOCATION FROM tde
					WHERE NOM_ZONE IN (${zoneList})
				`);
				const zecFeatures = zecResult.toArray().map(row => ({
					type: 'Feature', geometry: JSON.parse(row.geometry_json),
					properties: { zone: row.NOM_ZONE, vocation: row.VOCATION },
				}));

				// `map.isStyleLoaded()` returns false while WMS tiles are still loading
				// (known MapLibre quirk) — gating data layers on it would silently skip them.
				if (map) {
					if (map.getSource('tde-bg')) map.removeSource('tde-bg');
					map.addSource('tde-bg', { type: 'geojson', data: { type: 'FeatureCollection', features: bgFeatures } });
					map.addLayer({ id: 'tde-bg-fill',    type: 'fill', source: 'tde-bg', paint: { 'fill-color': '#00ffff', 'fill-opacity': 0.05 } });
					map.addLayer({ id: 'tde-bg-outline', type: 'line', source: 'tde-bg', paint: { 'line-color': '#00ffff', 'line-width': 0.5, 'line-opacity': 0.25 } });

					if (map.getSource('tde-zec')) map.removeSource('tde-zec');
					map.addSource('tde-zec', { type: 'geojson', data: { type: 'FeatureCollection', features: zecFeatures } });
					// Color expression built from taxonomy.public_lands.paid_categories[].color.
					map.addLayer({ id: 'tde-zec-fill',    type: 'fill', source: 'tde-zec', paint: { 'fill-color': paidColorMatch as any, 'fill-opacity': 0.45 } });
					map.addLayer({ id: 'tde-zec-outline', type: 'line', source: 'tde-zec', paint: { 'line-color': paidColorMatch as any, 'line-width': 2, 'line-opacity': 1 } });

					// Exclusion overlay — paints every paid/restricted zone in red, even when
					// their individual WMS/PATP layer is hidden. Off by default; toggled by
					// the "Mode focus libres" switch above the legend.
					// Source = paid_zones.geojson (PATP ZEC/Réserve/Pourvoirie + parcs nationaux
					// Qc/Canada + réserves écologiques/biodiversité/aquatiques + refuges fauniques).
					try {
						const paidPath = layersConfig?.exclusion_overlay?.source ?? 'paid_zones.geojson';
						status = t('loading_paid_overlay');
						const paidBytes = await fetchWithProgress(
							`${dataPath}/${paidPath}`,
							makeProgressFor(t('loading_paid_overlay'))
						);
						progress = null;
						const paidGeojson = JSON.parse(new TextDecoder().decode(paidBytes));
						if (map.getSource('paid-zones')) map.removeSource('paid-zones');
						map.addSource('paid-zones', { type: 'geojson', data: paidGeojson });
						map.addLayer({ id: 'exclusion-fill', type: 'fill', source: 'paid-zones',
							paint: { 'fill-color': '#dc2626', 'fill-opacity': 0.30 },
							layout: { visibility: 'none' } });
						map.addLayer({ id: 'exclusion-outline', type: 'line', source: 'paid-zones',
							paint: { 'line-color': '#dc2626', 'line-width': 1.5, 'line-opacity': 0.85, 'line-dasharray': [3, 2] },
							layout: { visibility: 'none' } });
					} catch (e) {
						progress = null;
						console.warn('paid_zones.geojson unavailable — exclusion mode disabled', e);
					}

					const roadsResult = await conn.query(`SELECT geometry_json FROM roads WHERE geometry_json IS NOT NULL`);
					const roadFeatures = roadsResult.toArray().map(row => ({
						type: 'Feature', geometry: JSON.parse(row.geometry_json), properties: {},
					}));
					if (map.getSource('discovery-roads')) map.removeSource('discovery-roads');
					map.addSource('discovery-roads', { type: 'geojson', data: { type: 'FeatureCollection', features: roadFeatures } });
					map.addLayer({ id: 'discovery-roads-layer', type: 'line', source: 'discovery-roads',
						minzoom: 8, paint: { 'line-color': '#facc15', 'line-width': 1, 'line-opacity': 0.7 } });
				}
			} finally {
				await conn.close();
			}

			loading = false;
		} catch (e: any) {
			console.error(e);
			status = t('error', { message: e.message });
		}
	}

	// Build WMS GetMap tile URL for one entry of layers.yaml.wms[].
	function wmsTileUrl(endpoint: string, layerNames: string[], extra = ''): string {
		const layerParam = layerNames.map(encodeURIComponent).join('%2C');
		const base = `${endpoint}?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&FORMAT=image%2Fpng&TRANSPARENT=true&CRS=EPSG%3A3857&WIDTH=256&HEIGHT=256&BBOX={bbox-epsg-3857}&LAYERS=${layerParam}`;
		return extra ? `${base}&${extra}` : base;
	}

	// ── Map init ─────────────────────────────────────────────────────────────
	onMount(() => {
		if (!ready) return;  // 'planned' regions render the stub block below

		map = new maplibregl.Map({
			container: mapContainer,
			style: layersConfig?.basemap?.url ?? 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
			center: (config?.center ?? [0, 0]) as [number, number],
			zoom: config?.default_zoom ?? 5,
		});

		map.on('load', () => {
			// Add every WMS raster layer described in layers.yaml.wms.
			for (const w of (layersConfig?.wms ?? [])) {
				const sourceId = w.id;
				const extra = (w.id === 'stf-wms') ? 'STYLES=default%2Cdefault' : 'STYLES=';
				map.addSource(sourceId, {
					type: 'raster',
					tileSize: 256,
					attribution: w.attribution ?? '',
					tiles: [wmsTileUrl(w.endpoint, w.layers, extra)],
				});
				const layerOpts: any = {
					id: `${sourceId}-layer`,
					type: 'raster',
					source: sourceId,
					paint: { 'raster-opacity': w.opacity ?? 0.7 },
				};
				if (typeof w.minzoom === 'number') layerOpts.minzoom = w.minzoom;
				map.addLayer(layerOpts);
			}

			initData();
		});

		map.on('contextmenu', (e) => {
			const { lng, lat } = e.lngLat;
			window.open(`https://www.google.com/maps?q=${lat.toFixed(6)},${lng.toFixed(6)}`, '_blank');
		});

		const popup = new maplibregl.Popup({ closeButton: true, closeOnClick: false, className: 'zone-popup' });

		// Click on spot points
		map.on('click', 'spots-camping spots-trail spots-service spots-prohibited'.split(' '), (e) => {
			const f = e.features?.[0];
			if (!f) return;
			const p = f.properties ?? {};
			const desc = p.description ? `<p class="popup-desc">${p.description}${p.description.length >= 300 ? '…' : ''}</p>` : '';
			const amenities = p.amenities ? `<p class="popup-tags">${p.amenities}</p>` : '';
			const link = p.url ? `<a class="popup-link" href="${p.url}" target="_blank">Ouvrir ↗</a>` : '';
			const rating = p.rating ? `<span class="popup-rating">★ ${p.rating}</span>` : '';
			const diff = p.difficulty ? `<span class="popup-badge">${p.difficulty}</span>` : '';
			popup.setLngLat((f.geometry as any).coordinates)
				.setHTML(`<div class="popup-inner">
					<div class="popup-header"><strong>${p.name}</strong>${rating}${diff}</div>
					<span class="popup-type">${p.type} · ${p.source}</span>
					${desc}${amenities}${link}
				</div>`)
				.addTo(map);
		});

		// Click on PATP zones
		map.on('click', (e) => {
			const spotHit = map.queryRenderedFeatures(e.point, { layers: ['spots-camping','spots-trail','spots-service','spots-prohibited'] });
			if (spotHit.length) return; // handled above
			const features = map.queryRenderedFeatures(e.point, { layers: ['tde-zec-fill', 'tde-bg-fill'] });
			if (!features.length) { popup.remove(); return; }
			const f = features[0];
			popup.setLngLat(e.lngLat)
				.setHTML(`<div class="popup-inner"><strong>${f.properties?.zone ?? '—'}</strong><span>${f.properties?.vocation ?? '—'}</span></div>`)
				.addTo(map);
		});

		map.on('mouseenter', 'spots-camping spots-trail spots-service spots-prohibited'.split(' '), () => { map.getCanvas().style.cursor = 'pointer'; });
		map.on('mouseleave', 'spots-camping spots-trail spots-service spots-prohibited'.split(' '), () => { map.getCanvas().style.cursor = ''; });

		(window as any).__map = map;
		return () => map.remove();
	});
</script>

{#if !ready}
	<div class="not-ready">
		<h1>{t('region_not_ready_title')}</h1>
		<p>{t('region_not_ready_body', { name: region?.name?.[lang] ?? region?.id })}</p>
		<a href="/">{t('back_to_picker')}</a>
	</div>
{:else}
<div class="app-container">
	<div bind:this={mapContainer} class="map-container" />

	<div class="overlay">
		<div class="header">
			<h1>{t('app_name')}</h1>
			<div class="header-right">
				<span class="region-tag">{region?.name?.[lang]}</span>
				<LangSwitcher />
				<span class="badge">{t('badge')}</span>
			</div>
		</div>

		{#if loading}
			<div class="loader">
				<div class="spinner"></div>
				<p class="loader-status">{status}</p>
				{#if progress}
					<div class="progress-bar">
						<div
							class="progress-fill"
							class:indeterminate={!progress.total}
							style:width={progress.total ? `${(progress.loaded / progress.total) * 100}%` : '40%'}
						></div>
					</div>
				{/if}
			</div>
		{:else}
			<div class="stats">
				<p class="status-line">{t('data_loaded')}</p>

				<label class="exclusion-toggle" class:active={exclusionMode}>
					<input type="checkbox" checked={exclusionMode} on:change={toggleExclusionMode} />
					<span class="exclusion-label">
						<span class="exclusion-icon">🚫</span>
						<span>{t('exclusion_toggle')}</span>
					</span>
				</label>
				<p class="exclusion-hint">{t('exclusion_hint')}</p>

				<div class="legend">
					<div class="legend-group legend-free">
						<button class="legend-header legend-toggle" type="button" on:click={() => toggleCategory('free')} title={t('show_all') + ' / ' + t('hide_all')}>
							<span class="legend-icon">✅</span>
							<span class="legend-title">{t('free_camping_header', { free_max_days: freeMaxDays })}</span>
							<span class="legend-action">{categoryAllVisible('free') ? t('hide_all') : t('show_all')}</span>
						</button>
						{#each Object.entries(layers).filter(([_, l]) => l.category === 'free') as [key, layer]}
							<label class="legend-row" class:muted={!layer.visible}>
								<input type="checkbox" checked={layer.visible} on:change={() => toggleLayer(key)} />
								<span class="dot {layer.dot}"></span>
								<span>{t(layer.label_key)}</span>
							</label>
						{/each}
					</div>

					<div class="legend-group legend-paid">
						<button class="legend-header legend-toggle" type="button" on:click={() => toggleCategory('paid')} title={t('show_all') + ' / ' + t('hide_all')}>
							<span class="legend-icon">💰</span>
							<span class="legend-title">{t('paid_camping_header')}</span>
							<span class="legend-action">{categoryAllVisible('paid') ? t('hide_all') : t('show_all')}</span>
						</button>
						{#each Object.entries(layers).filter(([_, l]) => l.category === 'paid') as [key, layer]}
							<label class="legend-row" class:muted={!layer.visible}>
								<input type="checkbox" checked={layer.visible} on:change={() => toggleLayer(key)} />
								<span class="dot {layer.dot}"></span>
								<span>{t(layer.label_key)}</span>
							</label>
						{/each}
					</div>
				</div>

				<div class="import-section">
					{#if spotsLoaded}
						<p class="import-status">{t('spots_imported', { count: spotCount })}</p>
					{/if}
					<button class="import-btn" on:click={() => fileInput.click()}>
						{spotsLoaded ? t('reimport_spots') : t('import_spots')}
					</button>
					<input bind:this={fileInput} type="file" accept=".json" style="display:none" on:change={loadSpotsFile} />
				</div>
			</div>
		{/if}
	</div>
</div>
{/if}

<style>
	.not-ready {
		display: flex; flex-direction: column; align-items: center; justify-content: center;
		height: 100vh; padding: 2rem; text-align: center;
		background: #1a1a2e; color: #e0e0e0;
		font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
	}
	.not-ready h1 { font-size: 1.4rem; margin: 0 0 1rem; color: #facc15; }
	.not-ready p  { font-size: 0.95rem; max-width: 560px; line-height: 1.5; color: #aaa; }
	.not-ready a  { margin-top: 1.5rem; color: #4ecca3; text-decoration: none; font-size: 0.9rem; }
	.not-ready a:hover { text-decoration: underline; }
	.header-right { display: flex; align-items: center; gap: 8px; }
	.region-tag {
		font-size: 0.7rem; font-weight: 600; padding: 2px 6px; border-radius: 4px;
		background: rgba(78, 204, 163, 0.15); color: #4ecca3; border: 1px solid rgba(78, 204, 163, 0.35);
	}
	:global(body, html) {
		margin: 0; padding: 0;
		width: 100%; height: 100%;
		overflow: hidden; background: #111;
	}

	.app-container { position: relative; width: 100vw; height: 100vh; }
	.map-container { width: 100%; height: 100%; }

	.overlay {
		position: absolute;
		top: 20px; left: 20px;
		background: rgba(15, 15, 15, 0.85);
		color: white;
		padding: 20px;
		border-radius: 12px;
		box-shadow: 0 8px 32px rgba(0,0,0,0.5);
		backdrop-filter: blur(8px);
		border: 1px solid rgba(255,255,255,0.1);
		width: 300px;
		pointer-events: auto;
		font-family: 'Inter', -apple-system, sans-serif;
		max-height: calc(100vh - 60px);
		overflow-y: auto;
	}

	.header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px; }
	h1 { margin: 0; font-size: 1.1rem; font-weight: 600; letter-spacing: -0.02em; }

	.badge { background: #ff5500; padding: 2px 8px; border-radius: 4px; font-size: 0.7rem; font-weight: bold; text-transform: uppercase; }

	.loader { display: flex; flex-direction: column; align-items: center; padding: 20px 0; gap: 10px; width: 100%; }
	.spinner { width: 30px; height: 30px; border: 3px solid rgba(255,255,255,0.1); border-top-color: #ff5500; border-radius: 50%; animation: spin 1s linear infinite; }
	.loader-status { margin: 0; font-size: 0.78rem; text-align: center; line-height: 1.4; color: #d4d4d4; word-break: break-word; }
	.progress-bar {
		width: 100%; height: 6px;
		background: rgba(255,255,255,0.08);
		border-radius: 3px; overflow: hidden;
	}
	.progress-fill {
		height: 100%;
		background: linear-gradient(90deg, #ff5500 0%, #ff7733 100%);
		transition: width 0.15s linear;
		border-radius: 3px;
	}
	.progress-fill.indeterminate { animation: indeterminate 1.4s ease-in-out infinite; }
	@keyframes indeterminate {
		0%   { margin-left: -40%; }
		100% { margin-left: 100%; }
	}
	@keyframes spin { to { transform: rotate(360deg); } }

	.stats { font-size: 0.85rem; }
	.status-line { margin: 0 0 10px; }

	.exclusion-toggle {
		display: flex; align-items: center; gap: 8px;
		padding: 8px 10px; margin-bottom: 6px;
		background: rgba(220, 38, 38, 0.08);
		border: 1px solid rgba(220, 38, 38, 0.25);
		border-radius: 8px;
		cursor: pointer; user-select: none;
		font-size: 0.82rem; font-weight: 500;
		transition: background 0.15s, border-color 0.15s;
	}
	.exclusion-toggle:hover { background: rgba(220, 38, 38, 0.14); }
	.exclusion-toggle.active { background: rgba(220, 38, 38, 0.20); border-color: rgba(220, 38, 38, 0.55); }
	.exclusion-toggle input[type="checkbox"] { accent-color: #dc2626; width: 14px; height: 14px; cursor: pointer; flex-shrink: 0; }
	.exclusion-label { display: flex; align-items: center; gap: 6px; }
	.exclusion-icon { font-size: 0.95rem; }
	.exclusion-hint { font-size: 0.7rem; color: #888; margin: 0 0 12px; line-height: 1.35; padding: 0 2px; }

	.legend { display: flex; flex-direction: column; gap: 14px; }
	.legend-group { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.06); }
	.legend-group.legend-free { background: rgba(74, 222, 128, 0.06); border-color: rgba(74, 222, 128, 0.18); }
	.legend-group.legend-paid { background: rgba(248, 113, 113, 0.06); border-color: rgba(248, 113, 113, 0.18); }
	.legend-header { display: flex; align-items: center; gap: 6px; font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; color: #d4d4d4; margin-bottom: 2px; }
	.legend-icon { font-size: 0.85rem; }
	.legend-toggle {
		all: unset;
		display: flex; align-items: center; gap: 6px;
		width: 100%; cursor: pointer;
		font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em;
		color: #d4d4d4; margin-bottom: 4px;
		padding: 2px 0;
		border-radius: 4px;
		transition: color 0.15s;
	}
	.legend-toggle:hover { color: #ffffff; }
	.legend-toggle:focus-visible { outline: 2px solid #ff5500; outline-offset: 2px; }
	.legend-title { flex: 1; }
	.legend-action {
		font-size: 0.65rem; text-transform: none; letter-spacing: 0;
		color: #888; font-weight: 500;
		padding: 1px 6px; border-radius: 4px;
		background: rgba(255,255,255,0.04);
	}
	.legend-toggle:hover .legend-action { color: #ff5500; background: rgba(255,85,0,0.1); }
	.legend-row { display: flex; align-items: center; gap: 8px; font-size: 0.82rem; cursor: pointer; user-select: none; transition: opacity 0.2s; }
	.legend-row.muted { opacity: 0.4; }
	.legend-row input[type="checkbox"] { accent-color: #ff5500; width: 14px; height: 14px; cursor: pointer; flex-shrink: 0; }

	.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
	.dot.zec        { background: #6b7c4e; }
	.dot.reserve    { background: #f5b942; }
	.dot.pourvoirie { background: #8a9080; }
	.dot.parc-qc    { background: #2563eb; }
	.dot.parc-ca    { background: #dc2626; }
	.dot.stf        { background: #22c55e; opacity: 0.7; }
	.dot.road       { background: #facc15; }
	.dot.tde-bg     { background: #00ffff; opacity: 0.55; }
	.dot.tde-zec    { background: linear-gradient(90deg, #4ecca3 33%, #f97316 33% 66%, #a855f7 66%); }
	.dot.spot-camping    { background: #4ade80; }
	.dot.spot-trail      { background: #fb923c; }
	.dot.spot-service    { background: #fbbf24; }
	.dot.spot-prohibited { background: #f87171; }

	.import-section { margin-top: 14px; border-top: 1px solid rgba(255,255,255,0.1); padding-top: 12px; }
	.import-status { margin: 0 0 8px; font-size: 0.8rem; color: #aaa; }
	.import-btn {
		width: 100%; padding: 8px 12px;
		background: rgba(255,85,0,0.15);
		border: 1px solid rgba(255,85,0,0.4);
		color: #ff5500; border-radius: 6px;
		font-size: 0.82rem; font-weight: 600;
		cursor: pointer; transition: background 0.2s;
	}
	.import-btn:hover { background: rgba(255,85,0,0.25); }

	/* Popups */
	:global(.zone-popup .maplibregl-popup-content) {
		background: rgba(15,15,15,0.95); color: white;
		border: 1px solid rgba(255,255,255,0.15);
		border-radius: 10px; padding: 12px 14px;
		font-family: 'Inter', -apple-system, sans-serif;
		box-shadow: 0 4px 20px rgba(0,0,0,0.6);
		max-width: 280px;
	}
	:global(.zone-popup .maplibregl-popup-tip)          { border-top-color: rgba(15,15,15,0.95); }
	:global(.zone-popup .maplibregl-popup-close-button) { color: #aaa; font-size: 1rem; padding: 4px 8px; }
	:global(.popup-inner)  { display: flex; flex-direction: column; gap: 4px; }
	:global(.popup-header) { display: flex; align-items: center; gap: 8px; }
	:global(.popup-inner strong) { font-size: 0.9rem; font-weight: 600; flex: 1; }
	:global(.popup-type)   { font-size: 0.74rem; color: #888; }
	:global(.popup-desc)   { font-size: 0.78rem; color: #bbb; margin: 4px 0 0; line-height: 1.4; }
	:global(.popup-tags)   { font-size: 0.72rem; color: #666; margin: 2px 0 0; }
	:global(.popup-rating) { font-size: 0.78rem; color: #fbbf24; white-space: nowrap; }
	:global(.popup-badge)  { font-size: 0.72rem; background: rgba(255,255,255,0.1); padding: 1px 6px; border-radius: 4px; }
	:global(.popup-link)   { display: inline-block; margin-top: 6px; font-size: 0.78rem; color: #ff5500; text-decoration: none; }
	:global(.popup-link:hover) { text-decoration: underline; }
</style>
