// Serves files that cannot be Pages assets (25 MiB/file limit) from the R2 bucket
// bound as WEB (see apps/web/wrangler.jsonc). _routes.json limits this Function to
// /data/* and /_app/immutable/assets/*; anything else falls through to static assets.
//   data/**                         pipeline outputs, uploaded by `make publish-data`
//   _app/immutable/assets/*.wasm    DuckDB-Wasm builds, uploaded by scripts/deploy-pages.sh
const DATA_KEY = /^data\/(?:[A-Za-z0-9][A-Za-z0-9._-]*\/)*[A-Za-z0-9][A-Za-z0-9._-]*$/;
const WASM_KEY = /^_app\/immutable\/assets\/[A-Za-z0-9._-]+\.wasm$/;

const notFound = () => new Response('Not found', { status: 404, headers: { 'Cache-Control': 'no-store' } });

export async function onRequest({ request, env }) {
	const key = new URL(request.url).pathname.slice(1);
	const wasm = WASM_KEY.test(key);
	if (!wasm && !key.startsWith('data/')) return env.ASSETS.fetch(request);
	if (!wasm && !DATA_KEY.test(key)) return notFound();
	if (request.method !== 'GET' && request.method !== 'HEAD') {
		return new Response(null, { status: 405, headers: { Allow: 'GET, HEAD' } });
	}

	const object =
		request.method === 'HEAD' ? await env.WEB.head(key) : await env.WEB.get(key, { onlyIf: request.headers });
	if (!object) return notFound();

	const headers = new Headers();
	object.writeHttpMetadata(headers);
	headers.set('ETag', object.httpEtag);
	// WASM names are content-hashed; data keys are overwritten on each publish, so revalidate via ETag.
	headers.set('Cache-Control', wasm ? 'public, max-age=31536000, immutable' : 'public, no-cache');

	if (request.method === 'HEAD') {
		headers.set('Content-Length', String(object.size));
		return new Response(null, { headers });
	}
	// get() with onlyIf returns the object without a body when If-None-Match matched.
	if (!('body' in object)) return new Response(null, { status: 304, headers });
	headers.set('Content-Length', String(object.size));
	return new Response(object.body, { headers });
}
