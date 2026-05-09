import * as duckdb from '@duckdb/duckdb-wasm';
import duckdb_wasm from '@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm?url';
import mvp_worker from '@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js?url';
import duckdb_wasm_eh from '@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url';
import eh_worker from '@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url';

const MANUAL_BUNDLES: duckdb.DuckDBBundles = {
	mvp: {
		mainModule: duckdb_wasm,
		mainWorker: mvp_worker
	},
	eh: {
		mainModule: duckdb_wasm_eh,
		mainWorker: eh_worker
	}
};

let db: duckdb.AsyncDuckDB | null = null;

export async function getDuckDB() {
	if (db) return db;

	const bundle = await duckdb.selectBundle(MANUAL_BUNDLES);
	const worker = new Worker(bundle.mainWorker!);
	const logger = new duckdb.ConsoleLogger();
	db = new duckdb.AsyncDuckDB(logger, worker);
	await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
	
	const conn = await db.connect();
	await conn.query(`INSTALL spatial; LOAD spatial;`);
	await conn.close();
	
	return db;
}

export type ProgressCb = (loaded: number, total: number) => void;

/** Fetch a binary file while reporting bytes-loaded to a callback.
 *  `total` is 0 if the server omits Content-Length. */
export async function fetchWithProgress(url: string, onProgress?: ProgressCb): Promise<Uint8Array> {
	const resp = await fetch(url);
	if (!resp.ok) throw new Error(`${url} → HTTP ${resp.status}`);
	const total = Number(resp.headers.get('content-length') ?? 0);
	if (!resp.body) {
		const buf = new Uint8Array(await resp.arrayBuffer());
		onProgress?.(buf.byteLength, buf.byteLength);
		return buf;
	}
	const reader = resp.body.getReader();
	const chunks: Uint8Array[] = [];
	let loaded = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		if (value) {
			chunks.push(value);
			loaded += value.byteLength;
			onProgress?.(loaded, total);
		}
	}
	const out = new Uint8Array(loaded);
	let offset = 0;
	for (const c of chunks) {
		out.set(c, offset);
		offset += c.byteLength;
	}
	return out;
}

/** Download a parquet with progress reporting, then register it as a buffer
 *  so DuckDB reads from memory (no second HTTP roundtrip). */
export async function loadParquet(url: string, tableName: string, onProgress?: ProgressCb) {
	const duck = await getDuckDB();
	const buffer = await fetchWithProgress(url, onProgress);
	const fileName = tableName + '.parquet';
	await duck.registerFileBuffer(fileName, buffer);
	const conn = await duck.connect();
	try {
		await conn.query(`CREATE OR REPLACE VIEW ${tableName} AS SELECT * FROM read_parquet('${fileName}')`);
	} finally {
		await conn.close();
	}
}

