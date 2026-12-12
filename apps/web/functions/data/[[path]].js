// Serves /data/* from the R2 bucket bound as WEB (see apps/web/wrangler.jsonc).
// Pipeline outputs are not in git and exceed the Pages 25 MiB/file limit;
// `make publish-data` uploads them under the same `data/...` keys.
// PMTiles archives are read with HTTP Range requests, one tile at a time.
const KEY = /^data\/(?:[A-Za-z0-9][A-Za-z0-9._-]*\/)*[A-Za-z0-9][A-Za-z0-9._-]*$/;

const notFound = () => new Response('Not found', { status: 404, headers: { 'Cache-Control': 'no-store' } });

export async function onRequest({ request, env }) {
	if (request.method !== 'GET' && request.method !== 'HEAD') {
		return new Response(null, { status: 405, headers: { Allow: 'GET, HEAD' } });
	}
	const key = new URL(request.url).pathname.slice(1);
	if (!KEY.test(key)) return notFound();

	const object =
		request.method === 'HEAD'
			? await env.WEB.head(key)
			: await env.WEB.get(key, { onlyIf: request.headers, range: request.headers });
	if (!object) return notFound();

	const headers = new Headers();
	object.writeHttpMetadata(headers);
	headers.set('ETag', object.httpEtag);
	headers.set('Accept-Ranges', 'bytes');
	// Keys are stable names overwritten on each publish: always revalidate, rely on ETag for 304s.
	headers.set('Cache-Control', 'public, no-cache');

	if (request.method === 'HEAD') {
		headers.set('Content-Length', String(object.size));
		return new Response(null, { headers });
	}
	// get() with onlyIf returns the object without a body when If-None-Match matched.
	if (!('body' in object)) return new Response(null, { status: 304, headers });

	if (!request.headers.has('Range') || !object.range) {
		headers.set('Content-Length', String(object.size));
		return new Response(object.body, { headers });
	}
	const { offset, length, suffix } = object.range;
	const start = suffix !== undefined ? object.size - suffix : offset ?? 0;
	const end = Math.min(object.size - 1, suffix !== undefined || length === undefined ? object.size - 1 : start + length - 1);
	headers.set('Content-Range', `bytes ${start}-${end}/${object.size}`);
	headers.set('Content-Length', String(end - start + 1));
	return new Response(object.body, { status: 206, headers });
}
