<script lang="ts">
	import { onMount } from 'svelte';
	import maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import { Protocol } from 'pmtiles';
	import { replaceState } from '$app/navigation';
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
	let loadError = '';
	let fileInput: HTMLInputElement;
	let spotsLoaded = false;
	let spotCount = 0;

	// ── Sidebar / drawer ─────────────────────────────────────────────────────
	// Docked and collapsible on wide screens; an overlay drawer on narrow ones.
	type Category = 'free' | 'paid' | 'roads' | 'spots';
	type Section = 'areas' | Category;
	const NARROW_PX = 900;
	let sidebarOpen = true;
	let openSections: Record<Section, boolean> = { areas: true, roads: true, free: true, paid: false, spots: false };
	const UI_KEY = 'vanlife:ui';

	function saveUi() {
		localStorage.setItem(UI_KEY, JSON.stringify({ sidebarOpen, openSections }));
	}
	function setSidebar(open: boolean) {
		sidebarOpen = open;
		saveUi();
	}
	function toggleSection(s: Section) {
		openSections = { ...openSections, [s]: !openSections[s] };
		saveUi();
	}

	// Area plans written by the pipeline (`ski_networks` + `candidates` + `plan`).
	type Area = { name: string; file: string; access?: string; generated: string };
	type AreaSpot = { rank: number; coords: [number, number]; props: Record<string, any> };
	const AREA_PARTS = ['sleep', 'start', 'ski', 'access'] as const;
	type AreaPart = (typeof AREA_PARTS)[number];
	const SPOTS_PAGE = 5;  // sleep spots listed before "show all"
	let areas: Area[] = [];
	let areaShow: Record<string, Record<AreaPart, boolean>> = {};
	let areaCrown: Record<string, boolean> = {};
	let areaLimit: Record<string, number> = {};
	let areaBounds: Record<string, maplibregl.LngLatBounds> = {};
	let areaSpots: Record<string, AreaSpot[]> = {};

	// ── Map view ⇄ URL hash ──────────────────────────────────────────────────
	// `#zoom/lat/lng` (MapLibre/OSM convention) makes any view bookmarkable; the
	// last view is also kept in localStorage so a bare reload lands where you were.
	type View = { center: [number, number]; zoom: number };
	const VIEW = /^#?(\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)$/;

	function parseView(s: string | null): View | null {
		const m = s ? VIEW.exec(s) : null;
		if (!m) return null;
		const [zoom, lat, lng] = m.slice(1).map(Number);
		return Math.abs(lat) <= 90 && Math.abs(lng) <= 180 ? { center: [lng, lat], zoom } : null;
	}

	function formatView(): string {
		const { lng, lat } = map.getCenter();
		return `${map.getZoom().toFixed(2)}/${lat.toFixed(5)}/${lng.toFixed(5)}`;
	}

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
		category: Category;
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

	function toggleCategory(category: Category) {
		// If anything in the category is visible, hide all; otherwise show all.
		const entries = Object.values(layers).filter((l) => l.category === category);
		const anyVisible = entries.some((l) => l.visible);
		const target = !anyVisible;
		for (const l of entries) setLayerVisibility(l, target);
		layers = { ...layers };
	}

	const inCategory = (all: Record<string, LegendEntry>, cat: Category) =>
		Object.entries(all).filter(([, l]) => l.category === cat);

	$: categorySections = [
		{ key: 'roads', icon: '🛣️', title: t('section_roads') },
		{ key: 'free', icon: '✅', title: t('free_camping_header', { free_max_days: freeMaxDays }) },
		{ key: 'paid', icon: '💰', title: t('paid_camping_header') },
		{ key: 'spots', icon: '📍', title: t('section_spots') }
	] as { key: Category; icon: string; title: string }[];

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
				// Imported spots are the user's own markers: their own sidebar section.
				const spotCategory: Category = 'spots';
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

	// ── Vector data (PMTiles) ────────────────────────────────────────────────
	// Each data layer reads one PMTiles archive (built by the pipeline `tiles`
	// step); MapLibre fetches only the tiles in view via HTTP Range requests.
	type TileSource = { path: string; layer: string };

	function addVectorSource(src: TileSource): { source: string; 'source-layer': string } {
		if (!map.getSource(src.path)) {
			const url = new URL(`${dataPath}/${src.path}`, location.href);
			map.addSource(src.path, { type: 'vector', url: `pmtiles://${url}` });
		}
		return { source: src.path, 'source-layer': src.layer };
	}

	function addDataLayers() {
		const sources: Record<string, TileSource> = Object.fromEntries(
			(layersConfig?.data_layers ?? []).map((l: any) => [l.id, l.source])
		);
		// Paid named zones come from taxonomy.public_lands.paid_categories (per-region).
		const named = ['in', ['get', 'zone'], ['literal', paidNamedZones]];

		if (sources['tde-bg']) {
			const src = addVectorSource(sources['tde-bg']);
			map.addLayer({ id: 'tde-bg-fill',    type: 'fill', ...src, filter: ['!', named] as any, paint: { 'fill-color': '#00ffff', 'fill-opacity': 0.05 } });
			map.addLayer({ id: 'tde-bg-outline', type: 'line', ...src, filter: ['!', named] as any, paint: { 'line-color': '#00ffff', 'line-width': 0.5, 'line-opacity': 0.25 } });
		}
		if (sources['tde-zec']) {
			const src = addVectorSource(sources['tde-zec']);
			// Color expression built from taxonomy.public_lands.paid_categories[].color.
			map.addLayer({ id: 'tde-zec-fill',    type: 'fill', ...src, filter: named as any, paint: { 'fill-color': paidColorMatch as any, 'fill-opacity': 0.45 } });
			map.addLayer({ id: 'tde-zec-outline', type: 'line', ...src, filter: named as any, paint: { 'line-color': paidColorMatch as any, 'line-width': 2, 'line-opacity': 1 } });
		}

		// Exclusion overlay — paints every paid/restricted zone in red, even when
		// their individual WMS/PATP layer is hidden. Off by default; toggled by
		// the "Mode focus libres" switch above the legend.
		// Source = paid_zones (PATP ZEC/Réserve/Pourvoirie + parcs nationaux
		// Qc/Canada + réserves écologiques/biodiversité/aquatiques + refuges fauniques).
		const exclusion = layersConfig?.exclusion_overlay;
		if (exclusion) {
			const src = addVectorSource({ path: exclusion.source, layer: exclusion.layer });
			map.addLayer({ id: 'exclusion-fill', type: 'fill', ...src,
				paint: { 'fill-color': '#dc2626', 'fill-opacity': 0.30 },
				layout: { visibility: 'none' } });
			map.addLayer({ id: 'exclusion-outline', type: 'line', ...src,
				paint: { 'line-color': '#dc2626', 'line-width': 1.5, 'line-opacity': 0.85, 'line-dasharray': [3, 2] },
				layout: { visibility: 'none' } });
		}

		if (sources['discovery-roads-layer']) {
			const src = addVectorSource(sources['discovery-roads-layer']);
			map.addLayer({ id: 'discovery-roads-layer', type: 'line', ...src,
				minzoom: 8, paint: { 'line-color': '#facc15', 'line-width': 1, 'line-opacity': 0.7 } });
		}
	}

	// ── Area plans ───────────────────────────────────────────────────────────
	// `areas.json` lists what the pipeline wrote; each `area_<name>.geojson`
	// carries ranked sleep spots, snowy ski starts and ski tracks. No file, no
	// areas — the section simply says so.
	const esc = (s: unknown) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
	const areaLayerId = (name: string, part: AreaPart) => `area-${name}-${part}`;
	const areaPopup = new maplibregl.Popup({ closeButton: true, closeOnClick: true, className: 'zone-popup' });
	const SIGNAL_COLOR: Record<string, string> = { quarry: '#f43f5e', abandoned_rail: '#fb923c', track: '#38bdf8' };

	// Winter-access + discretion lines shared by the popups (HTML-safe).
	function winterLines(p: Record<string, any>): string[] {
		if (!p.winter) return [];
		const road = p.road_name ? `${esc(p.road_name)}${p.road_gestion ? ` (${esc(p.road_gestion)})` : ''} — ` : '';
		const walk = p.walk_in_m != null && p.walk_in_m >= 100 ? ` · ${t('area_walk_in', { km: (p.walk_in_m / 1000).toFixed(1) })}` : '';
		return [`${road}${t('area_winter_' + p.winter)}${walk}`];
	}
	function discretionLine(p: Record<string, any>): string {
		if (p.discretion == null) return '';
		const near = p.nearest_building_m;
		const where = near == null ? '' : near >= 2000 ? ` · ${t('area_no_house')}` : ` · ${t('area_house_near', { m: near })}`;
		return `${t('area_discretion', { pct: Math.round(p.discretion * 100) })}${where}`;
	}

	function sleepPopupHtml(p: Record<string, any>): string {
		const label = p.name ? `${t('area_signal_' + p.signal)} — ${esc(p.name)}` : t('area_signal_' + p.signal);
		const lines = [
			t('area_tenure_' + p.tenure),
			p.road_distance_m != null ? t('area_road', { m: Math.round(p.road_distance_m) }) : '',
			p.area_m2 ? t('area_surface', { m2: p.area_m2 }) : '',
			...winterLines(p),
			discretionLine(p),
			p.ski_id
				? t('area_ski', {
					km: p.ski_network_km ?? '?', away: p.ski_km_away,
					snow: p.ski_snow_cm == null ? '?' : Math.round(p.ski_snow_cm)
				})
				: t('area_no_ski')
		].filter(Boolean);
		return `<div class="popup-inner"><strong>#${p.rank} ${label}</strong>${lines.map((l) => `<span>${l}</span>`).join('')}</div>`;
	}

	const sleepFilter = (crownOnly: boolean): any =>
		crownOnly
			? ['all', ['==', ['get', 'kind'], 'sleep'], ['==', ['get', 'tenure'], 'crown']]
			: ['==', ['get', 'kind'], 'sleep'];

	async function addAreaLayers() {
		let manifest: { areas: Area[] };
		try {
			const res = await fetch(`${dataPath}/areas.json`);
			if (!res.ok) return;
			manifest = await res.json();
		} catch {
			return;
		}
		const loaded: Area[] = [];
		for (const area of manifest.areas) {
			const res = await fetch(`${dataPath}/${area.file}`);
			if (!res.ok) continue;
			const fc = await res.json();
			const src = `area-${area.name}`;
			const kind = (k: string) => ['==', ['get', 'kind'], k] as any;
			map.addSource(src, { type: 'geojson', data: fc });
			if (area.access) {
				const roads = await fetch(`${dataPath}/${area.access}`);
				if (roads.ok) {
					map.addSource(`${src}-roads`, { type: 'geojson', data: await roads.json() });
					// Winter class of each road: green plowed, light green likely,
					// orange (dashed) uncertain, red unlikely.
					map.addLayer({ id: areaLayerId(area.name, 'access'), type: 'line', source: `${src}-roads`, minzoom: 7,
						layout: { 'line-cap': 'round' },
						paint: {
							'line-color': ['match', ['get', 'w'], 'plowed', '#22c55e', 'likely', '#86efac', 'uncertain', '#f59e0b', '#ef4444'],
							'line-width': ['interpolate', ['linear'], ['zoom'], 7, 1, 12, 3],
							'line-opacity': 0.85
						} });
				}
			}
			map.addLayer({ id: areaLayerId(area.name, 'ski'), type: 'line', source: src, filter: kind('ski_network'),
				paint: { 'line-color': '#c084fc', 'line-width': 3, 'line-opacity': 0.9 } });
			map.addLayer({ id: areaLayerId(area.name, 'start'), type: 'circle', source: src, filter: kind('ski_start'),
				paint: { 'circle-radius': 6, 'circle-color': '#ffffff', 'circle-stroke-color': '#c084fc', 'circle-stroke-width': 3 } });
			// Fill = signal; green ring = public land (CROWN), dark ring = tenure unknown.
			map.addLayer({ id: areaLayerId(area.name, 'sleep'), type: 'circle', source: src, filter: sleepFilter(false),
				paint: {
					'circle-radius': ['case', ['<=', ['get', 'rank'], 5], 10, 7],
					'circle-color': ['match', ['get', 'signal'], 'quarry', SIGNAL_COLOR.quarry, 'abandoned_rail', SIGNAL_COLOR.abandoned_rail, SIGNAL_COLOR.track],
					'circle-stroke-width': ['case', ['==', ['get', 'tenure'], 'crown'], 4, 1.5],
					'circle-stroke-color': ['case', ['==', ['get', 'tenure'], 'crown'], '#22c55e', '#111827']
				} });

			const bounds = new maplibregl.LngLatBounds();
			const spots: AreaSpot[] = [];
			for (const f of fc.features) {
				if (f.geometry.type !== 'Point') continue;
				bounds.extend(f.geometry.coordinates);
				if (f.properties.kind === 'sleep') {
					spots.push({ rank: f.properties.rank, coords: f.geometry.coordinates, props: f.properties });
				}
			}
			spots.sort((a, b) => a.rank - b.rank);
			areaBounds[area.name] = bounds;
			areaSpots[area.name] = spots;
			areaShow[area.name] = { sleep: true, start: true, ski: true, access: !!area.access };
			areaCrown[area.name] = false;
			areaLimit[area.name] = SPOTS_PAGE;

			map.on('click', areaLayerId(area.name, 'sleep'), (e) => {
				const f = e.features?.[0];
				if (!f) return;
				areaPopup.setLngLat((f.geometry as any).coordinates).setHTML(sleepPopupHtml(f.properties ?? {})).addTo(map);
			});
			map.on('click', areaLayerId(area.name, 'start'), (e) => {
				const f = e.features?.[0];
				if (!f) return;
				const p = f.properties ?? {};
				const lines = [
					t('area_ski_start_detail', { km: p.km ?? '?', snow: p.snow_entry_cm ?? '?', high: p.snow_high_cm ?? '?' }),
					...winterLines(p)
				];
				areaPopup.setLngLat((f.geometry as any).coordinates).setHTML(
					`<div class="popup-inner"><strong>${t('area_ski_start')} ${esc(p.id)}</strong>${lines.map((l) => `<span>${l}</span>`).join('')}</div>`
				).addTo(map);
			});
			if (area.access) {
				map.on('click', areaLayerId(area.name, 'access'), (e) => {
					// A spot or ski start under the pointer wins over the road beneath it.
					const hit = map.queryRenderedFeatures(e.point, { layers: [areaLayerId(area.name, 'sleep'), areaLayerId(area.name, 'start')] });
					const f = e.features?.[0];
					if (hit.length || !f) return;
					const p = f.properties ?? {};
					areaPopup.setLngLat(e.lngLat).setHTML(
						`<div class="popup-inner"><strong>${esc(p.n || '—')}</strong>` +
						`<span>${t('area_winter_' + p.w)}</span><span>${esc(p.g)}</span></div>`
					).addTo(map);
				});
			}
			for (const part of ['sleep', 'start'] as const) {
				const id = areaLayerId(area.name, part);
				map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
				map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
			}
			loaded.push(area);
		}
		areas = loaded;
		areaShow = { ...areaShow };
	}

	function setAreaPart(name: string, part: AreaPart, on: boolean) {
		areaShow[name][part] = on;
		const id = areaLayerId(name, part);
		if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
		areaShow = { ...areaShow };
	}

	const anyAreaPart = (show: Record<string, Record<AreaPart, boolean>>, name: string) =>
		AREA_PARTS.some((p) => show[name]?.[p]);

	function toggleArea(name: string) {
		const target = !anyAreaPart(areaShow, name);
		for (const part of AREA_PARTS) setAreaPart(name, part, target);
	}

	function toggleCrownOnly(name: string) {
		areaCrown = { ...areaCrown, [name]: !areaCrown[name] };
		map.setFilter(areaLayerId(name, 'sleep'), sleepFilter(areaCrown[name]));
	}

	function visibleSpots(name: string, limit: number, crownOnly: Record<string, boolean>): AreaSpot[] {
		return matchingSpots(name, crownOnly).slice(0, limit);
	}
	const matchingSpots = (name: string, crownOnly: Record<string, boolean>): AreaSpot[] =>
		(areaSpots[name] ?? []).filter((s) => !crownOnly[name] || s.props.tenure === 'crown');

	function spotTitle(s: AreaSpot, tr: typeof t): string {
		const base = tr('area_signal_' + s.props.signal);
		return s.props.name ? `${base} — ${s.props.name}` : base;
	}
	function spotSub(s: AreaSpot, tr: typeof t): string {
		const parts = [];
		if (s.props.road_distance_m != null) parts.push(tr('area_road', { m: Math.round(s.props.road_distance_m) }));
		if (s.props.winter) parts.push(tr('area_winter_short_' + s.props.winter));
		if (s.props.nearest_building_m != null && s.props.nearest_building_m < 300) {
			parts.push(tr('area_house_near', { m: s.props.nearest_building_m }));
		}
		if (s.props.ski_id) parts.push(tr('area_km_to_ski', { km: s.props.ski_km_away }));
		return parts.join(' · ');
	}

	function flyToSpot(s: AreaSpot) {
		map.flyTo({ center: s.coords, zoom: Math.max(map.getZoom(), 12.5) });
		areaPopup.setLngLat(s.coords).setHTML(sleepPopupHtml(s.props)).addTo(map);
		if (window.innerWidth < NARROW_PX) setSidebar(false);  // let the map show
	}

	function flyToArea(name: string) {
		const b = areaBounds[name];
		if (b && !b.isEmpty()) map.fitBounds(b, { padding: 80, maxZoom: 11 });
		if (window.innerWidth < NARROW_PX) setSidebar(false);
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

		const viewKey = `vanlife:view:${region.id}`;
		const saved = parseView(location.hash) ?? parseView(localStorage.getItem(viewKey));
		const savedUi = JSON.parse(localStorage.getItem(UI_KEY) ?? 'null');
		if (savedUi?.openSections) openSections = { ...openSections, ...savedUi.openSections };
		sidebarOpen = window.innerWidth < NARROW_PX ? false : (savedUi?.sidebarOpen ?? true);

		const protocol = new Protocol();
		maplibregl.addProtocol('pmtiles', protocol.tile);

		map = new maplibregl.Map({
			container: mapContainer,
			style: layersConfig?.basemap?.url ?? 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
			center: saved?.center ?? ((config?.center ?? [0, 0]) as [number, number]),
			zoom: saved?.zoom ?? config?.default_zoom ?? 5,
		});

		// The map lives in a flexible pane: follow the sidebar docking/collapsing.
		const resizeObserver = new ResizeObserver(() => map.resize());
		resizeObserver.observe(mapContainer);

		// Also run on load, so a restored view is in the URL before the first move.
		const saveView = () => {
			const view = formatView();
			localStorage.setItem(viewKey, view);
			replaceState(`#${view}`, {});
		};
		map.on('moveend', saveView);
		// A bookmark or edited hash on the already-open page: no reload, just move.
		const onHashChange = () => {
			const view = parseView(location.hash);
			if (view) map.jumpTo(view);
		};
		window.addEventListener('hashchange', onHashChange);

		map.on('load', () => {
			saveView();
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

			try {
				addDataLayers();
				void addAreaLayers();
				loading = false;
			} catch (e: any) {
				console.error(e);
				loadError = t('error', { message: e.message });
			}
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
		return () => {
			resizeObserver.disconnect();
			window.removeEventListener('hashchange', onHashChange);
			map.remove();
			maplibregl.removeProtocol('pmtiles');
		};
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
	<aside class="sidebar" class:open={sidebarOpen} aria-label={t('drawer_title')}>
		<div class="sb-header">
			<div class="sb-title">
				<h1>{t('app_name')}</h1>
				<button class="icon-btn" type="button" on:click={() => setSidebar(false)} aria-label={t('drawer_close')} title={t('drawer_close')}>‹</button>
			</div>
			<div class="header-right">
				<span class="region-tag">{region?.name?.[lang]}</span>
				<LangSwitcher />
				<span class="badge">{t('badge')}</span>
			</div>
		</div>

		<div class="sb-scroll">
			{#if loading}
				<div class="loader">
					<div class="spinner"></div>
					<p class="loader-status">{loadError || t('loading_data')}</p>
				</div>
			{:else}
				<!-- Sleep + ski areas written by the pipeline -->
				<section class="sec">
					<div class="sec-head">
						<button class="sec-title" type="button" aria-expanded={openSections.areas} on:click={() => toggleSection('areas')}>
							<span class="sec-icon">🛏️</span>
							<span class="sec-name">{t('section_areas')}</span>
							<span class="sec-count">{areas.length}</span>
							<span class="chev" class:open={openSections.areas}>▾</span>
						</button>
					</div>
					{#if openSections.areas}
						<div class="sec-body">
							{#if !areas.length}
								<p class="hint">{t('area_none')}</p>
							{/if}
							{#each areas as area (area.name)}
								<div class="area-card">
									<div class="area-head">
										<label class="area-master">
											<input type="checkbox" checked={anyAreaPart(areaShow, area.name)} on:change={() => toggleArea(area.name)} />
											<strong>{area.name}</strong>
										</label>
										<button class="chip" type="button" on:click={() => flyToArea(area.name)}>{t('area_center')}</button>
									</div>
									<div class="parts">
										{#each AREA_PARTS as part}
											{#if part !== 'access' || area.access}
												<label class="part" class:off={!areaShow[area.name]?.[part]}>
													<input type="checkbox" checked={areaShow[area.name]?.[part]} on:change={() => setAreaPart(area.name, part, !areaShow[area.name][part])} />
													<span class="dot part-{part}"></span>{t('area_layer_' + part)}
												</label>
											{/if}
										{/each}
									</div>
									<label class="crown-only">
										<input type="checkbox" checked={areaCrown[area.name]} on:change={() => toggleCrownOnly(area.name)} />
										<span>{t('area_crown_only')}</span>
									</label>
									<ol class="spot-list">
										{#each visibleSpots(area.name, areaLimit[area.name] ?? SPOTS_PAGE, areaCrown) as s (s.props.id)}
											<li>
												<button class="spot" type="button" on:click={() => flyToSpot(s)}>
													<span class="rank">{s.rank}</span>
													<span class="sig" style="background: {SIGNAL_COLOR[s.props.signal] ?? '#38bdf8'}"></span>
													<span class="spot-main">
														<span class="spot-name">{spotTitle(s, t)}</span>
														<span class="spot-sub">{spotSub(s, t)}</span>
													</span>
													<span class="tenure" title={t('area_tenure_' + s.props.tenure)}>{s.props.tenure === 'crown' ? '🟢' : '⚠️'}</span>
												</button>
											</li>
										{/each}
									</ol>
									{#if matchingSpots(area.name, areaCrown).length > (areaLimit[area.name] ?? SPOTS_PAGE)}
										<button class="chip more" type="button" on:click={() => (areaLimit = { ...areaLimit, [area.name]: 1000 })}>
											{t('area_more', { n: matchingSpots(area.name, areaCrown).length })}
										</button>
									{:else if (areaLimit[area.name] ?? SPOTS_PAGE) > SPOTS_PAGE}
										<button class="chip more" type="button" on:click={() => (areaLimit = { ...areaLimit, [area.name]: SPOTS_PAGE })}>{t('area_less')}</button>
									{/if}
									<p class="key">{t('area_key')}</p>
									{#if area.access}<p class="key">{t('area_access_key')}</p>{/if}
								</div>
							{/each}
						</div>
					{/if}
				</section>

				{#each categorySections as sec (sec.key)}
					{@const entries = inCategory(layers, sec.key)}
					{#if entries.length || sec.key === 'spots'}
						<section class="sec">
							<div class="sec-head">
								<button class="sec-title" type="button" aria-expanded={openSections[sec.key]} on:click={() => toggleSection(sec.key)}>
									<span class="sec-icon">{sec.icon}</span>
									<span class="sec-name">{sec.title}</span>
									{#if entries.length}
										<span class="sec-count">{entries.filter(([, l]) => l.visible).length}/{entries.length}</span>
									{/if}
									<span class="chev" class:open={openSections[sec.key]}>▾</span>
								</button>
								{#if entries.length}
									<button class="chip" type="button" on:click={() => toggleCategory(sec.key)}>
										{entries.every(([, l]) => l.visible) ? t('hide_all') : t('show_all')}
									</button>
								{/if}
							</div>
							{#if openSections[sec.key]}
								<div class="sec-body">
									{#if sec.key === 'paid'}
										<label class="exclusion-toggle" class:active={exclusionMode}>
											<input type="checkbox" checked={exclusionMode} on:change={toggleExclusionMode} />
											<span class="exclusion-label">
												<span class="exclusion-icon">🚫</span>
												<span>{t('exclusion_toggle')}</span>
											</span>
										</label>
										<p class="hint">{t('exclusion_hint')}</p>
									{/if}
									{#each entries as [key, layer] (key)}
										<label class="legend-row" class:muted={!layer.visible}>
											<input type="checkbox" checked={layer.visible} on:change={() => toggleLayer(key)} />
											<span class="dot {layer.dot}"></span>
											<span>{t(layer.label_key)}</span>
										</label>
									{/each}
									{#if sec.key === 'spots'}
										{#if spotsLoaded}
											<p class="hint">{t('spots_imported', { count: spotCount })}</p>
										{/if}
										<button class="import-btn" type="button" on:click={() => fileInput.click()}>
											{spotsLoaded ? t('reimport_spots') : t('import_spots')}
										</button>
										<input bind:this={fileInput} type="file" accept=".json" style="display:none" on:change={loadSpotsFile} />
									{/if}
								</div>
							{/if}
						</section>
					{/if}
				{/each}
			{/if}
		</div>

		{#if !loading}
			<div class="sb-footer">{t('data_loaded')}</div>
		{/if}
	</aside>

	{#if sidebarOpen}
		<button class="backdrop" type="button" aria-label={t('drawer_close')} on:click={() => setSidebar(false)} />
	{/if}

	<div class="map-wrap">
		<div bind:this={mapContainer} class="map-container" />
		{#if !sidebarOpen}
			<button class="drawer-btn" type="button" on:click={() => setSidebar(true)} aria-label={t('drawer_open')}>
				<span>☰</span><span>{t('drawer_open')}</span>
			</button>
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

	.app-container {
		--sb-w: 360px;
		display: flex; position: relative; width: 100vw; height: 100vh; height: 100dvh; overflow: hidden;
		font-family: 'Inter', -apple-system, sans-serif; color: white;
	}
	.map-wrap { position: relative; flex: 1; min-width: 0; }
	.map-container { position: absolute; inset: 0; }

	/* ── Sidebar (docked) ─────────────────────────────────────────────── */
	.sidebar {
		flex: 0 0 var(--sb-w); width: var(--sb-w); box-sizing: border-box;
		display: flex; flex-direction: column; z-index: 20;
		background: rgba(14, 14, 16, 0.97);
		border-right: 1px solid rgba(255,255,255,0.1);
		margin-left: calc(-1 * var(--sb-w)); visibility: hidden;
		transition: margin-left 0.25s ease, visibility 0s 0.25s;
	}
	.sidebar.open { margin-left: 0; visibility: visible; transition: margin-left 0.25s ease; }

	.sb-header { display: flex; flex-direction: column; gap: 10px; padding: 14px 16px 12px; border-bottom: 1px solid rgba(255,255,255,0.08); }
	.sb-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
	h1 { margin: 0; font-size: 1.05rem; font-weight: 600; letter-spacing: -0.02em; }
	.badge { background: #ff5500; padding: 2px 8px; border-radius: 4px; font-size: 0.7rem; font-weight: bold; text-transform: uppercase; }
	.icon-btn { all: unset; cursor: pointer; width: 34px; height: 34px; display: grid; place-items: center; border-radius: 8px; font-size: 1.4rem; line-height: 1; color: #bbb; }
	.icon-btn:hover { background: rgba(255,255,255,0.08); color: #fff; }
	.icon-btn:focus-visible, .sec-title:focus-visible, .chip:focus-visible, .spot:focus-visible, .drawer-btn:focus-visible { outline: 2px solid #ff5500; outline-offset: 2px; }

	.sb-scroll { flex: 1; overflow-y: auto; overscroll-behavior: contain; padding-bottom: 12px; }
	.sb-footer { padding: 8px 16px; font-size: 0.72rem; color: #8a8a8a; border-top: 1px solid rgba(255,255,255,0.08); }

	.loader { display: flex; flex-direction: column; align-items: center; padding: 28px 16px; gap: 10px; }
	.spinner { width: 30px; height: 30px; border: 3px solid rgba(255,255,255,0.1); border-top-color: #ff5500; border-radius: 50%; animation: spin 1s linear infinite; }
	.loader-status { margin: 0; font-size: 0.78rem; text-align: center; line-height: 1.4; color: #d4d4d4; word-break: break-word; }
	@keyframes spin { to { transform: rotate(360deg); } }

	/* ── Sections (accordion) ─────────────────────────────────────────── */
	.sec { border-bottom: 1px solid rgba(255,255,255,0.06); }
	.sec-head { display: flex; align-items: center; gap: 8px; padding-right: 12px; }
	.sec-title {
		all: unset; box-sizing: border-box; flex: 1; min-width: 0;
		display: flex; align-items: center; gap: 10px; padding: 13px 8px 13px 16px; cursor: pointer;
		font-size: 0.78rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; color: #e5e5e5;
	}
	.sec-title:hover { color: #fff; }
	.sec-icon { font-size: 1rem; }
	.sec-name { flex: 1; min-width: 0; }
	.sec-count { font-size: 0.7rem; font-weight: 500; text-transform: none; letter-spacing: 0; color: #9a9a9a; background: rgba(255,255,255,0.07); padding: 1px 7px; border-radius: 10px; }
	.chev { color: #888; transition: transform 0.15s; transform: rotate(-90deg); }
	.chev.open { transform: none; }
	.chip {
		all: unset; cursor: pointer; white-space: nowrap; font-size: 0.7rem; padding: 4px 9px; border-radius: 6px;
		color: #ff8a4c; background: rgba(255,85,0,0.12); border: 1px solid rgba(255,85,0,0.3);
	}
	.chip:hover { background: rgba(255,85,0,0.25); }
	.chip.more { align-self: flex-start; }
	.sec-body { display: flex; flex-direction: column; gap: 8px; padding: 2px 16px 14px; }
	.hint, .key { margin: 0; font-size: 0.72rem; color: #8a8a8a; line-height: 1.4; }

	.legend-row { display: flex; align-items: center; gap: 10px; font-size: 0.84rem; cursor: pointer; user-select: none; padding: 4px 0; transition: opacity 0.2s; }
	.legend-row.muted { opacity: 0.4; }
	input[type="checkbox"] { accent-color: #ff5500; width: 16px; height: 16px; cursor: pointer; flex-shrink: 0; margin: 0; }

	.exclusion-toggle {
		display: flex; align-items: center; gap: 8px; padding: 9px 10px;
		background: rgba(220, 38, 38, 0.08); border: 1px solid rgba(220, 38, 38, 0.25); border-radius: 8px;
		cursor: pointer; user-select: none; font-size: 0.82rem; font-weight: 500;
		transition: background 0.15s, border-color 0.15s;
	}
	.exclusion-toggle:hover { background: rgba(220, 38, 38, 0.14); }
	.exclusion-toggle.active { background: rgba(220, 38, 38, 0.20); border-color: rgba(220, 38, 38, 0.55); }
	.exclusion-toggle input[type="checkbox"] { accent-color: #dc2626; }
	.exclusion-label { display: flex; align-items: center; gap: 6px; }

	/* ── Area cards ───────────────────────────────────────────────────── */
	.area-card { display: flex; flex-direction: column; gap: 9px; padding: 10px 12px; border-radius: 10px; background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); }
	.area-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
	.area-master { display: flex; align-items: center; gap: 8px; cursor: pointer; font-size: 0.9rem; text-transform: capitalize; }
	.parts { display: flex; flex-wrap: wrap; gap: 6px 14px; }
	.part { display: flex; align-items: center; gap: 6px; font-size: 0.78rem; cursor: pointer; user-select: none; }
	.part.off { opacity: 0.4; }
	.crown-only { display: flex; align-items: center; gap: 8px; font-size: 0.8rem; cursor: pointer; user-select: none; }
	.spot-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
	.spot {
		all: unset; box-sizing: border-box; width: 100%; cursor: pointer;
		display: grid; grid-template-columns: 22px 10px 1fr auto; align-items: center; gap: 8px;
		padding: 7px 6px; border-radius: 8px;
	}
	.spot:hover { background: rgba(255,255,255,0.07); }
	.rank { font-size: 0.72rem; font-weight: 700; color: #bbb; text-align: right; }
	.sig { width: 10px; height: 10px; border-radius: 50%; box-shadow: 0 0 0 1.5px rgba(0,0,0,0.5); }
	.spot-main { display: flex; flex-direction: column; min-width: 0; }
	.spot-name { font-size: 0.82rem; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.spot-sub { font-size: 0.7rem; color: #8a8a8a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.tenure { font-size: 0.75rem; }

	.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
	.dot.part-sleep { background: #f43f5e; box-shadow: 0 0 0 2px #22c55e; }
	.dot.part-start { background: #fff; box-shadow: 0 0 0 2px #c084fc; }
	.dot.part-ski { width: 14px; height: 3px; border-radius: 2px; background: #c084fc; }
	.dot.part-access { width: 14px; height: 3px; border-radius: 2px; background: linear-gradient(90deg, #22c55e 33%, #f59e0b 33% 66%, #ef4444 66%); }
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

	.import-btn {
		width: 100%; padding: 9px 12px; background: rgba(255,85,0,0.15); border: 1px solid rgba(255,85,0,0.4);
		color: #ff5500; border-radius: 6px; font-size: 0.82rem; font-weight: 600; cursor: pointer; transition: background 0.2s;
	}
	.import-btn:hover { background: rgba(255,85,0,0.25); }

	/* ── Drawer button + narrow screens ───────────────────────────────── */
	.drawer-btn {
		position: absolute; top: 12px; left: 12px; z-index: 10;
		display: flex; align-items: center; gap: 8px; padding: 10px 14px; cursor: pointer;
		background: rgba(14,14,16,0.92); color: #fff; border: 1px solid rgba(255,255,255,0.15); border-radius: 10px;
		font: 600 0.85rem 'Inter', -apple-system, sans-serif; box-shadow: 0 4px 16px rgba(0,0,0,0.4);
	}
	.drawer-btn:hover { background: rgba(30,30,34,0.95); }
	.backdrop { display: none; }
	@media (max-width: 899px) {
		.sidebar {
			position: absolute; top: 0; bottom: 0; left: 0; z-index: 30;
			flex-basis: auto; width: min(92vw, 380px); margin-left: 0;
			transform: translateX(-100%); box-shadow: 0 0 40px rgba(0,0,0,0.6);
			transition: transform 0.25s ease, visibility 0s 0.25s;
		}
		.sidebar.open { transform: none; transition: transform 0.25s ease; }
		.backdrop { display: block; position: absolute; inset: 0; z-index: 25; border: 0; padding: 0; background: rgba(0,0,0,0.45); }
		.map-wrap { flex: 1 1 100%; }
		.spot { padding: 10px 6px; }
		.legend-row { padding: 7px 0; }
	}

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
