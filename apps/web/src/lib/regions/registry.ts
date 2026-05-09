/**
 * Region registry — fetched once from /regions.json (built by
 * packages/data-pipeline/scripts/build_registry.py from regions/registry.yaml).
 */

export type RegionStatus = 'ready' | 'partial' | 'planned';

export type RegionSummary = {
	id: string;
	name: { fr: string; en: string };
	country: string;
	status: RegionStatus;
	data_path?: string;
	bbox?: [number, number, number, number];
	center?: [number, number];
	default_zoom?: number;
	default_lang?: 'fr' | 'en';
	camping_rules?: { free_max_days?: number; legal_basis?: string; rules_url?: string };
};

export type RegionConfig = {
	id: string;
	name: { fr: string; en: string };
	country: string;
	bbox: [number, number, number, number];
	center: [number, number];
	default_zoom: number;
	default_lang: 'fr' | 'en';
	camping_rules?: { free_max_days?: number; legal_basis?: string; rules_url?: string };
	attribution?: { fr: string; en: string };
};

let cached: RegionSummary[] | null = null;

export async function listRegions(): Promise<RegionSummary[]> {
	if (cached) return cached;
	const r = await fetch('/regions.json');
	if (!r.ok) throw new Error(`Failed to load /regions.json: ${r.status}`);
	const body = await r.json();
	cached = body.regions as RegionSummary[];
	return cached;
}

export async function getRegion(id: string): Promise<RegionSummary | null> {
	const all = await listRegions();
	return all.find((r) => r.id === id) ?? null;
}

export async function loadRegionConfig(id: string): Promise<RegionConfig> {
	const r = await fetch(`/regions/${id}/region.json`);
	if (!r.ok) throw new Error(`Region config not found for ${id}: ${r.status}`);
	return r.json();
}

export async function loadLayersConfig(id: string): Promise<any> {
	const r = await fetch(`/regions/${id}/layers.json`);
	if (!r.ok) throw new Error(`Layers config not found for ${id}: ${r.status}`);
	return r.json();
}

export async function loadTaxonomy(id: string): Promise<any> {
	const r = await fetch(`/regions/${id}/taxonomy.json`);
	if (!r.ok) throw new Error(`Taxonomy not found for ${id}: ${r.status}`);
	return r.json();
}

export async function loadLabels(id: string, lang: 'fr' | 'en'): Promise<Record<string, string>> {
	const r = await fetch(`/regions/${id}/labels.${lang}.json`);
	if (!r.ok) throw new Error(`Labels not found for ${id}/${lang}: ${r.status}`);
	return r.json();
}
