<script lang="ts">
	import { onMount } from 'svelte';
	import maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import { getDuckDB, loadParquet } from '$lib/duckdb/client';

	let mapContainer: HTMLElement;
	let map: maplibregl.Map;
	let loading = true;
	let status = 'Initialisation...';
	let fileInput: HTMLInputElement;
	let spotsLoaded = false;
	let spotCount = 0;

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

	// ── Map layers (territory + roads) ───────────────────────────────────────
	// `id` may be a single layer or an array (paired fill+outline toggled together).
	// `category` groups legend entries by camping eligibility:
	//   'free' = camping rustique gratuit autorisé (max 7j, terres publiques hors zones contrôlées)
	//   'paid' = accès payant ou camping interdit / réservation obligatoire
	type LegendEntry = {
		id: string | string[];
		label: string;
		dot: string;
		visible: boolean;
		category: 'free' | 'paid';
	};
	let layers: Record<string, LegendEntry> = {
		// ✅ Camping autorisé / gratuit
		stf:        { id: 'stf-wms-layer',                     label: 'Forêt publique provinciale (STF)',  dot: 'stf',     visible: true, category: 'free' },
		tdeBg:      { id: ['tde-bg-fill', 'tde-bg-outline'],   label: 'Terres publiques (PATP)',           dot: 'tde-bg',  visible: true, category: 'free' },
		roads:      { id: 'discovery-roads-layer',             label: "Routes d'accès aux ressources",     dot: 'road',    visible: true, category: 'free' },

		// 💰 Payant ou contrôlé / camping non gratuit
		zec:        { id: 'zec-wms-layer',                     label: "ZEC (Zone d'exploitation contrôlée)", dot: 'zec',        visible: true, category: 'paid' },
		reserve:    { id: 'reserve-wms-layer',                 label: 'Réserve faunique (SÉPAQ)',            dot: 'reserve',    visible: true, category: 'paid' },
		pourvoirie: { id: 'pourvoirie-wms-layer',              label: 'Pourvoirie à droits exclusifs',       dot: 'pourvoirie', visible: true, category: 'paid' },
		parcQc:     { id: 'parc-qc-wms-layer',                 label: 'Parc national du Québec (SÉPAQ)',     dot: 'parc-qc',    visible: true, category: 'paid' },
		parcCa:     { id: 'parc-ca-wms-layer',                 label: 'Parc national du Canada',             dot: 'parc-ca',    visible: true, category: 'paid' },
		tdeZec:     { id: ['tde-zec-fill', 'tde-zec-outline'], label: 'Zones nommées PATP (cumul)',          dot: 'tde-zec',    visible: true, category: 'paid' },
	};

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

			// Individual points — one layer per category for independent toggling
			const categoryDefs = [
				{ key: 'spots-camping',    cat: 'camping',    color: '#4ade80', label: 'Campings & bivouacs',     dot: 'spot-camping'    },
				{ key: 'spots-trail',      cat: 'trail',      color: '#fb923c', label: 'Sentiers (AllTrails)',     dot: 'spot-trail'      },
				{ key: 'spots-service',    cat: 'service',    color: '#fbbf24', label: 'Services (eau, dump…)',    dot: 'spot-service'    },
				{ key: 'spots-prohibited', cat: 'prohibited', color: '#f87171', label: 'Camping interdit',         dot: 'spot-prohibited' },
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
				// Spots imported by user — "free" by default; they're personal markers, not gov boundaries.
				const spotCategory: 'free' | 'paid' = def.cat === 'prohibited' ? 'paid' : 'free';
				layers = { ...layers, [def.key]: { id: def.key, label: def.label, dot: def.dot, visible: true, category: spotCategory } };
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
			status = 'Chargement de DuckDB...';
			const db = await getDuckDB();

			status = 'Chargement des données...';
			await loadParquet('/data/quebec_tde_refined.parquet', 'tde');
			await loadParquet('/data/discovery_zones.parquet', 'roads');

			status = 'Extraction des géométries...';
			const conn = await db.connect();

			const NAMED_ZONES = [
				"Zone d''exploitation contrôlée", "Zec",
				"Réserve faunique", "Pourvoirie avec droits exclusifs",
			];
			const zoneList = NAMED_ZONES.map(z => `'${z}'`).join(', ');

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
					const zecColor: any = ['match', ['get', 'zone'],
						"Zone d'exploitation contrôlée", '#4ecca3', 'Zec', '#4ecca3',
						'Réserve faunique', '#f97316', 'Pourvoirie avec droits exclusifs', '#a855f7', '#4ecca3',
					];
					map.addLayer({ id: 'tde-zec-fill',    type: 'fill', source: 'tde-zec', paint: { 'fill-color': zecColor, 'fill-opacity': 0.45 } });
					map.addLayer({ id: 'tde-zec-outline', type: 'line', source: 'tde-zec', paint: { 'line-color': zecColor, 'line-width': 2, 'line-opacity': 1 } });

					// Exclusion overlay — paints every paid/restricted zone in red, even when
					// their individual WMS/PATP layer is hidden. Off by default; toggled by
					// the "Mode focus libres" switch above the legend.
					// Source = paid_zones.geojson (PATP ZEC/Réserve/Pourvoirie + parcs nationaux
					// Qc/Canada + réserves écologiques/biodiversité/aquatiques + refuges fauniques).
					try {
						const paidResp = await fetch('/data/paid_zones.geojson');
						if (paidResp.ok) {
							const paidGeojson = await paidResp.json();
							if (map.getSource('paid-zones')) map.removeSource('paid-zones');
							map.addSource('paid-zones', { type: 'geojson', data: paidGeojson });
							map.addLayer({ id: 'exclusion-fill', type: 'fill', source: 'paid-zones',
								paint: { 'fill-color': '#dc2626', 'fill-opacity': 0.30 },
								layout: { visibility: 'none' } });
							map.addLayer({ id: 'exclusion-outline', type: 'line', source: 'paid-zones',
								paint: { 'line-color': '#dc2626', 'line-width': 1.5, 'line-opacity': 0.85, 'line-dasharray': [3, 2] },
								layout: { visibility: 'none' } });
						}
					} catch (e) {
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
			status = 'Erreur : ' + e.message;
		}
	}

	// ── Map init ─────────────────────────────────────────────────────────────
	onMount(() => {
		map = new maplibregl.Map({
			container: mapContainer,
			style: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
			center: [-73.5673, 46.5],
			zoom: 7,
		});

		map.on('load', () => {
			const stfLayers = ['Forêt publique provinciale 1/1 000 000', 'Forêt publique provinciale 1/20 000']
				.map(encodeURIComponent).join('%2C');
			const stfBase = 'https://servicescarto.mffp.gouv.qc.ca/pes/services/Forets/STF_WMS/MapServer/WMSServer';
			map.addSource('stf-wms', { type: 'raster', tileSize: 256, attribution: '© MFFP Québec – STF',
				tiles: [`${stfBase}?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&FORMAT=image%2Fpng&TRANSPARENT=true&LAYERS=${stfLayers}&STYLES=default%2Cdefault&CRS=EPSG%3A3857&WIDTH=256&HEIGHT=256&BBOX={bbox-epsg-3857}`] });
			map.addLayer({ id: 'stf-wms-layer', type: 'raster', source: 'stf-wms', paint: { 'raster-opacity': 0.55 } });

			const govWms = 'https://geoegl.msp.gouv.qc.ca/apis/wss/complet.fcgi';
			const wmsP = 'SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&FORMAT=image%2Fpng&TRANSPARENT=true&STYLES=&CRS=EPSG%3A3857&WIDTH=256&HEIGHT=256&BBOX={bbox-epsg-3857}';
			for (const [id, layer] of [
				['zec-wms',        'WMS_MERN_ZEC'],
				['reserve-wms',    'WMS_MERN_RESERVE_FAUNIQUE'],
				['pourvoirie-wms', 'WMS_MERN_POURVOIRIE'],
				['parc-qc-wms',    'WMS_MERN_PARC_NATIONAL_QUEBEC'],
				['parc-ca-wms',    'WMS_MERN_PARC_NATIONAL_CANADA'],
			] as [string, string][]) {
				map.addSource(id, { type: 'raster', tileSize: 256, attribution: '© MERN Québec', tiles: [`${govWms}?${wmsP}&LAYERS=${layer}`] });
				map.addLayer({ id: `${id}-layer`, type: 'raster', source: id, minzoom: 7, paint: { 'raster-opacity': 0.8 } });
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

<div class="app-container">
	<div bind:this={mapContainer} class="map-container" />

	<div class="overlay">
		<div class="header">
			<h1>VanLife Discovery AI</h1>
			<span class="badge">MVP v1</span>
		</div>

		{#if loading}
			<div class="loader">
				<div class="spinner"></div>
				<p>{status}</p>
			</div>
		{:else}
			<div class="stats">
				<p class="status-line">🟢 Données chargées</p>

				<label class="exclusion-toggle" class:active={exclusionMode}>
					<input type="checkbox" checked={exclusionMode} on:change={toggleExclusionMode} />
					<span class="exclusion-label">
						<span class="exclusion-icon">🚫</span>
						<span>Marquer les zones payantes (overlay rouge)</span>
					</span>
				</label>
				<p class="exclusion-hint">Quand activé, toutes les zones payantes ou contrôlées sont surlignées en rouge — ZEC, Réserves fauniques, Pourvoiries, parcs nationaux Qc + Canada, réserves écologiques/biodiversité/aquatiques, refuges fauniques.</p>

				<div class="legend">
					<div class="legend-group legend-free">
						<button class="legend-header legend-toggle" type="button" on:click={() => toggleCategory('free')} title="Tout afficher / masquer">
							<span class="legend-icon">✅</span>
							<span class="legend-title">Camping autorisé · gratuit (max 7j)</span>
							<span class="legend-action">{categoryAllVisible('free') ? 'tout masquer' : 'tout afficher'}</span>
						</button>
						{#each Object.entries(layers).filter(([_, l]) => l.category === 'free') as [key, layer]}
							<label class="legend-row" class:muted={!layer.visible}>
								<input type="checkbox" checked={layer.visible} on:change={() => toggleLayer(key)} />
								<span class="dot {layer.dot}"></span>
								<span>{layer.label}</span>
							</label>
						{/each}
					</div>

					<div class="legend-group legend-paid">
						<button class="legend-header legend-toggle" type="button" on:click={() => toggleCategory('paid')} title="Tout afficher / masquer">
							<span class="legend-icon">💰</span>
							<span class="legend-title">Payant ou contrôlé</span>
							<span class="legend-action">{categoryAllVisible('paid') ? 'tout masquer' : 'tout afficher'}</span>
						</button>
						{#each Object.entries(layers).filter(([_, l]) => l.category === 'paid') as [key, layer]}
							<label class="legend-row" class:muted={!layer.visible}>
								<input type="checkbox" checked={layer.visible} on:change={() => toggleLayer(key)} />
								<span class="dot {layer.dot}"></span>
								<span>{layer.label}</span>
							</label>
						{/each}
					</div>
				</div>

				<div class="import-section">
					{#if spotsLoaded}
						<p class="import-status">📍 {spotCount} lieux importés</p>
					{/if}
					<button class="import-btn" on:click={() => fileInput.click()}>
						{spotsLoaded ? '↺ Réimporter les lieux' : '＋ Importer les lieux (JSON)'}
					</button>
					<input bind:this={fileInput} type="file" accept=".json" style="display:none" on:change={loadSpotsFile} />
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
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

	.loader { display: flex; flex-direction: column; align-items: center; padding: 20px 0; }
	.spinner { width: 30px; height: 30px; border: 3px solid rgba(255,255,255,0.1); border-top-color: #ff5500; border-radius: 50%; animation: spin 1s linear infinite; margin-bottom: 10px; }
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
