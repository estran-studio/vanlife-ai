<script lang="ts">
	import { onMount } from 'svelte';

	type TileResult = {
		lat: number;
		lon: number;
		score: number;
		tile_x: number;
		tile_y: number;
		zoom: number;
		provider: string;
		tile_url: string;
	};

	type AllResults = {
		provider: string;
		attribution: string;
		zoom: number;
		results: TileResult[];
	};

	let data: AllResults | null = null;
	let error = '';
	let minScore = 0;
	let sortBy: 'score' | 'lat' | 'lon' = 'score';

	$: filtered = data
		? data.results
			.filter(r => r.score >= minScore)
			.slice()
			.sort((a, b) => sortBy === 'score' ? b.score - a.score : a[sortBy] - b[sortBy])
		: [];

	$: scoreMin  = data ? Math.min(...data.results.map(r => r.score)) : 0;
	$: scoreMax  = data ? Math.max(...data.results.map(r => r.score)) : 1;
	$: scoreMean = data ? data.results.reduce((s, r) => s + r.score, 0) / data.results.length : 0;

	function scoreColor(score: number): string {
		if (score >= 0.50) return '#34d399';
		if (score >= 0.35) return '#f97316';
		return '#fbbf24';
	}

	function mapsUrl(lat: number, lon: number): string {
		return `https://www.google.com/maps?q=${lat.toFixed(6)},${lon.toFixed(6)}`;
	}

	onMount(async () => {
		try {
			const resp = await fetch('/data/vision_all.json');
			if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
			data = await resp.json();
		} catch (e: any) {
			error = e.message;
		}
	});
</script>

<div class="page">
	<header>
		<div class="header-left">
			<a href="/" class="back">← Carte</a>
			<h1>Vision-Lite — Review des tuiles</h1>
		</div>
		{#if data}
			<div class="meta">
				{data.provider} · zoom {data.zoom} · {data.results.length} tuiles
			</div>
		{/if}
	</header>

	{#if error}
		<div class="empty">
			<p>Fichier non trouvé : <code>vision_all.json</code></p>
			<p>Lance d'abord :</p>
			<pre>venv/bin/python packages/data-pipeline/scripts/vision_lite.py</pre>
		</div>
	{:else if !data}
		<div class="empty"><p>Chargement…</p></div>
	{:else}
		<div class="controls">
			<div class="stats">
				<span>min <strong>{scoreMin.toFixed(3)}</strong></span>
				<span>moy <strong>{scoreMean.toFixed(3)}</strong></span>
				<span>max <strong>{scoreMax.toFixed(3)}</strong></span>
				<span class="sep">|</span>
				<span>{filtered.length} affichées</span>
			</div>

			<div class="filters">
				<label>
					Score min
					<input type="range" min="0" max="1" step="0.01" bind:value={minScore} />
					<strong>{minScore.toFixed(2)}</strong>
				</label>
				<label>
					Trier par
					<select bind:value={sortBy}>
						<option value="score">Score ↓</option>
						<option value="lat">Latitude</option>
						<option value="lon">Longitude</option>
					</select>
				</label>
			</div>
		</div>

		<div class="grid">
			{#each filtered as tile (tile.tile_x + '_' + tile.tile_y)}
				<div class="card">
					<div class="img-wrap">
						<img
							src={tile.tile_url}
							alt="Tile {tile.tile_x},{tile.tile_y}@{tile.zoom}"
							loading="lazy"
							width="256"
							height="256"
						/>
						<div class="score-badge" style="background:{scoreColor(tile.score)}">
							{(tile.score * 100).toFixed(0)}%
						</div>
					</div>
					<div class="card-footer">
						<span class="coords">{tile.lat.toFixed(4)}, {tile.lon.toFixed(4)}</span>
						<a href={mapsUrl(tile.lat, tile.lon)} target="_blank" rel="noreferrer" class="maps-link">
							Maps ↗
						</a>
					</div>
				</div>
			{/each}
		</div>

		{#if data}
			<footer class="attribution">{data.attribution}</footer>
		{/if}
	{/if}
</div>

<style>
	:global(body, html) {
		margin: 0; padding: 0;
		background: #0f0f0f;
		color: #e5e5e5;
		font-family: 'Inter', -apple-system, sans-serif;
	}

	.page {
		min-height: 100vh;
		display: flex;
		flex-direction: column;
	}

	header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 14px 24px;
		background: rgba(15,15,15,0.95);
		border-bottom: 1px solid rgba(255,255,255,0.08);
		position: sticky;
		top: 0;
		z-index: 10;
	}

	.header-left { display: flex; align-items: center; gap: 16px; }

	.back {
		color: #ff5500;
		text-decoration: none;
		font-size: 0.85rem;
		font-weight: 600;
		white-space: nowrap;
	}
	.back:hover { text-decoration: underline; }

	h1 { margin: 0; font-size: 1rem; font-weight: 600; }

	.meta { font-size: 0.78rem; color: #666; }

	.controls {
		display: flex;
		align-items: center;
		justify-content: space-between;
		flex-wrap: wrap;
		gap: 12px;
		padding: 12px 24px;
		background: rgba(20,20,20,0.9);
		border-bottom: 1px solid rgba(255,255,255,0.06);
	}

	.stats { display: flex; gap: 16px; font-size: 0.82rem; color: #888; }
	.stats strong { color: #e5e5e5; }
	.sep { color: #333; }

	.filters { display: flex; gap: 20px; align-items: center; flex-wrap: wrap; }
	.filters label { display: flex; align-items: center; gap: 8px; font-size: 0.82rem; color: #aaa; }
	.filters input[type="range"] { width: 120px; accent-color: #ff5500; }
	.filters select {
		background: #1a1a1a; color: #e5e5e5;
		border: 1px solid #333; border-radius: 6px;
		padding: 3px 8px; font-size: 0.82rem; cursor: pointer;
	}

	.empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; color: #555; }
	.empty pre { background: #1a1a1a; padding: 10px 16px; border-radius: 8px; color: #f97316; font-size: 0.85rem; }
	.empty code { background: #1a1a1a; padding: 2px 6px; border-radius: 4px; color: #aaa; }

	.grid {
		flex: 1;
		display: grid;
		grid-template-columns: repeat(auto-fill, 256px);
		gap: 12px;
		padding: 20px 24px;
		justify-content: center;
	}

	.card {
		background: #1a1a1a;
		border-radius: 8px;
		overflow: hidden;
		border: 1px solid rgba(255,255,255,0.06);
		transition: border-color 0.15s;
	}
	.card:hover { border-color: rgba(255,255,255,0.18); }

	.img-wrap {
		position: relative;
		width: 256px;
		height: 256px;
		background: #111;
	}
	.img-wrap img {
		display: block;
		width: 256px;
		height: 256px;
		object-fit: cover;
	}

	.score-badge {
		position: absolute;
		top: 8px;
		right: 8px;
		padding: 3px 8px;
		border-radius: 20px;
		font-size: 0.78rem;
		font-weight: 700;
		color: #000;
		box-shadow: 0 2px 6px rgba(0,0,0,0.5);
	}

	.card-footer {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 8px 10px;
	}

	.coords { font-size: 0.72rem; color: #666; }

	.maps-link {
		font-size: 0.72rem;
		color: #ff5500;
		text-decoration: none;
	}
	.maps-link:hover { text-decoration: underline; }

	footer.attribution {
		text-align: center;
		padding: 12px;
		font-size: 0.7rem;
		color: #444;
	}
</style>
