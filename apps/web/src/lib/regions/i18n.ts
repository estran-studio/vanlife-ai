/**
 * Tiny i18n: a Svelte store for the current language and a `t()` lookup.
 *
 * Labels live per-region under /regions/<id>/labels.{fr,en}.json. The
 * `+layout.ts` for `[region]/` calls `setLabels()` after fetching them.
 *
 * `t(key, params?)` does naive `{var}` interpolation so a label like
 * "max {free_max_days}j" can be reused across regions with different rules.
 */
import { derived, writable, get } from 'svelte/store';
import { browser } from '$app/environment';

export type Lang = 'fr' | 'en';

const LANG_KEY_PREFIX = 'vanlife.lang.';

function readStoredLang(regionId: string | null): Lang | null {
	if (!browser || !regionId) return null;
	const v = localStorage.getItem(LANG_KEY_PREFIX + regionId);
	return v === 'fr' || v === 'en' ? v : null;
}

export const currentRegion = writable<string | null>(null);
export const currentLang = writable<Lang>('fr');

export const labelsByLang = writable<{ fr: Record<string, string>; en: Record<string, string> }>({
	fr: {},
	en: {}
});

export function setLabels(fr: Record<string, string>, en: Record<string, string>) {
	labelsByLang.set({ fr, en });
}

export function setRegion(regionId: string, defaultLang: Lang) {
	currentRegion.set(regionId);
	const stored = readStoredLang(regionId);
	currentLang.set(stored ?? defaultLang);
}

export function setLang(lang: Lang) {
	currentLang.set(lang);
	if (browser) {
		const region = get(currentRegion);
		if (region) localStorage.setItem(LANG_KEY_PREFIX + region, lang);
	}
}

export function t(key: string, params?: Record<string, string | number>): string {
	const all = get(labelsByLang);
	const lang = get(currentLang);
	const raw = all[lang]?.[key] ?? all['fr']?.[key] ?? key;
	if (!params) return raw;
	return raw.replace(/\{(\w+)\}/g, (_, k) => String(params[k] ?? `{${k}}`));
}

/** Reactive label: subscribe to lang changes so labels live-update. */
export const tStore = derived([labelsByLang, currentLang], ([$all, $lang]) => {
	return (key: string, params?: Record<string, string | number>) => {
		const raw = $all[$lang]?.[key] ?? $all['fr']?.[key] ?? key;
		if (!params) return raw;
		return raw.replace(/\{(\w+)\}/g, (_, k) => String(params[k] ?? `{${k}}`));
	};
});
