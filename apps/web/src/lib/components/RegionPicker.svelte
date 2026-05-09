<script lang="ts">
	import { onMount } from 'svelte';
	import maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import { goto } from '$app/navigation';
	import { listRegions, type RegionSummary } from '$lib/regions/registry';
	import { currentLang } from '$lib/regions/i18n';

	let mapContainer: HTMLDivElement;
	let map: maplibregl.Map;
	let regions: RegionSummary[] = [];
	let loading = true;
	let error: string | null = null;

	const STATUS_COLOR: Record<string, string> = {
		ready: '#22c55e',
		partial: '#facc15',
		planned: '#9ca3af'
	};
	const STATUS_LABEL: Record<string, { fr: string; en: string }> = {
		ready: { fr: 'prêt', en: 'ready' },
		partial: { fr: 'partiel', en: 'partial' },
		planned: { fr: 'planifié', en: 'planned' }
	};

	onMount(async () => {
		try {
			regions = await listRegions();
		} catch (e: any) {
			error = e.message;
			loading = false;
			return;
		}

		map = new maplibregl.Map({
			container: mapContainer,
			style: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
			center: [-95, 50],
			zoom: 3,
			attributionControl: false
		});

		map.on('load', () => {
			for (const r of regions) {
				if (!r.center) continue;
				const el = document.createElement('button');
				el.type = 'button';
				el.className = 'region-marker';
				el.style.setProperty('--color', STATUS_COLOR[r.status] ?? '#888');
				el.title = `${r.name.fr} (${r.status})`;
				el.disabled = r.status === 'planned';
				el.addEventListener('click', () => {
					goto(`/${r.id}`);
				});
				new maplibregl.Marker({ element: el })
					.setLngLat(r.center as [number, number])
					.addTo(map);
			}
			loading = false;
		});

		return () => map.remove();
	});

	$: lang = $currentLang;
</script>

<div class="picker">
	<header>
		<h1>VanLife Discovery AI</h1>
		<p class="subtitle">
			{lang === 'fr' ? 'Choisissez une région' : 'Pick a region'}
		</p>
	</header>

	<div class="map-wrap">
		<div bind:this={mapContainer} class="map" />
		{#if loading}
			<div class="loader">{lang === 'fr' ? 'Chargement…' : 'Loading…'}</div>
		{/if}
		{#if error}
			<div class="error">Error: {error}</div>
		{/if}
	</div>

	<aside>
		<h2>{lang === 'fr' ? 'Régions' : 'Regions'}</h2>
		<ul>
			{#each regions as r}
				<li>
					<a href={r.status === 'planned' ? null : `/${r.id}`} class:disabled={r.status === 'planned'}>
						<span class="dot" style="background: {STATUS_COLOR[r.status]}"></span>
						<span class="name">{r.name[lang]}</span>
						<span class="status">{STATUS_LABEL[r.status]?.[lang] ?? r.status}</span>
					</a>
				</li>
			{/each}
		</ul>
		<p class="hint">
			{lang === 'fr'
				? 'Les régions grises ne sont pas encore intégrées — voir regions/STATUS.md.'
				: 'Greyed regions are not integrated yet — see regions/STATUS.md.'}
		</p>
	</aside>
</div>

<style>
	.picker {
		display: grid;
		grid-template-rows: auto 1fr;
		grid-template-columns: 1fr 320px;
		grid-template-areas: 'header header' 'map aside';
		height: 100vh;
		background: #1a1a2e;
		color: #e0e0e0;
		font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
	}
	header {
		grid-area: header;
		padding: 14px 24px;
		background: #16213e;
		border-bottom: 1px solid #0f3460;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	header h1 {
		margin: 0;
		font-size: 1.05rem;
		font-weight: 600;
		color: #4ecca3;
	}
	header .subtitle {
		margin: 0;
		font-size: 0.8rem;
		color: #888;
	}
	.map-wrap {
		grid-area: map;
		position: relative;
	}
	.map {
		width: 100%;
		height: 100%;
	}
	.loader,
	.error {
		position: absolute;
		top: 50%;
		left: 50%;
		transform: translate(-50%, -50%);
		padding: 12px 16px;
		background: rgba(0, 0, 0, 0.7);
		border-radius: 6px;
	}
	.error {
		color: #f87171;
	}
	aside {
		grid-area: aside;
		padding: 16px;
		background: rgba(15, 15, 15, 0.85);
		border-left: 1px solid rgba(255, 255, 255, 0.08);
		overflow-y: auto;
	}
	aside h2 {
		margin: 0 0 12px;
		font-size: 0.78rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.06em;
		color: #888;
	}
	ul {
		list-style: none;
		padding: 0;
		margin: 0 0 16px;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	li a {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 8px 10px;
		border-radius: 6px;
		text-decoration: none;
		color: #e0e0e0;
		font-size: 0.88rem;
		transition: background 0.15s;
	}
	li a:hover:not(.disabled) {
		background: rgba(255, 255, 255, 0.06);
	}
	li a.disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
	.dot {
		width: 10px;
		height: 10px;
		border-radius: 50%;
		flex-shrink: 0;
	}
	.name {
		flex: 1;
	}
	.status {
		font-size: 0.7rem;
		color: #888;
		text-transform: lowercase;
	}
	.hint {
		font-size: 0.7rem;
		color: #666;
		line-height: 1.45;
	}
	:global(.region-marker) {
		all: unset;
		display: block;
		width: 18px;
		height: 18px;
		border-radius: 50%;
		background: var(--color, #888);
		border: 2px solid rgba(255, 255, 255, 0.6);
		cursor: pointer;
		box-shadow: 0 0 12px var(--color, #888);
		transition: transform 0.15s;
	}
	:global(.region-marker:hover:not(:disabled)) {
		transform: scale(1.3);
	}
	:global(.region-marker:disabled) {
		cursor: not-allowed;
		opacity: 0.6;
	}
</style>
