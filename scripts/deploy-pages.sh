#!/usr/bin/env bash
# Deploy the built web app (apps/web/build) to Cloudflare Pages project vanlife-ai.
# Files over the Pages 25 MiB/file limit are served from R2 by apps/web/functions/[[path]].js:
#   - DuckDB-Wasm builds (content-hashed) are uploaded here and removed from the Pages upload;
#   - data/** is never deployed with the app; it is published separately (make publish-data).
# Run after `npm run web:build`. Used by .github/workflows/pages.yml.
set -euo pipefail

BUCKET=vanlife-web
WRANGLER=${WRANGLER:-npx --yes wrangler@4.169.0}

cd "$(dirname "$0")/../apps/web"
rm -rf build/data

for file in build/_app/immutable/assets/*.wasm; do
	key=${file#build/}
	echo "→ R2 $key"
	$WRANGLER r2 object put "$BUCKET/$key" --remote --file "$file" --content-type application/wasm
	rm -f "$file"
done

$WRANGLER pages deploy build --project-name vanlife-ai --branch main
