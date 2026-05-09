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

export async function loadParquet(url: string, tableName: string) {
	const duck = await getDuckDB();
	const conn = await duck.connect();
	
	// Utilisation de registerFileURL pour charger le fichier parquet distant
	await duck.registerFileURL(tableName + '.parquet', url, duckdb.DuckDBDataProtocol.HTTP, false);
	await conn.query(`CREATE OR REPLACE VIEW ${tableName} AS SELECT * FROM read_parquet('${tableName}.parquet')`);
	
	await conn.close();
}

