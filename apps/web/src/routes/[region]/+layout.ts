/**
 * Layout loader for `/[region]/*` routes.
 *
 * - Validates the slug against the registry (404 otherwise).
 * - Fetches region.json, layers.json, taxonomy.json, labels.{fr,en}.json once
 *   and exposes them to children via `data`.
 * - Pushes labels + region into the i18n stores so `t()` works in the page.
 *
 * The page itself remains a CSR — no server-side rendering — because the
 * map and DuckDB-WASM only run client-side. This loader still works in CSR
 * mode (SvelteKit invokes it on every nav).
 */
import { error } from '@sveltejs/kit';
import { listRegions, loadLayersConfig, loadLabels, loadRegionConfig, loadTaxonomy } from '$lib/regions/registry';
import { setLabels, setRegion, type Lang } from '$lib/regions/i18n';

export const ssr = false;

export async function load({ params, fetch }) {
	const id = params.region;
	const all = await listRegions();
	const summary = all.find((r) => r.id === id);
	if (!summary) {
		error(404, `Unknown region: ${id}`);
	}

	if (summary.status === 'planned') {
		// Render a stub page; no need to fetch other config.
		return {
			region: summary,
			ready: false,
			config: null,
			layers: null,
			taxonomy: null
		};
	}

	const [config, layers, taxonomy, fr, en] = await Promise.all([
		loadRegionConfig(id),
		loadLayersConfig(id),
		loadTaxonomy(id),
		loadLabels(id, 'fr'),
		loadLabels(id, 'en')
	]);

	setLabels(fr, en);
	setRegion(id, (config.default_lang ?? 'fr') as Lang);

	return {
		region: summary,
		ready: true,
		config,
		layers,
		taxonomy,
		labels: { fr, en }
	};
}
