#!/usr/bin/env bash
# Upload pipeline outputs (apps/web/static/data/**) to the R2 bucket that the
# Pages Function apps/web/functions/[[path]].js serves at /data/*.
# Keys mirror the local paths (data/<region>/<file>); existing keys are overwritten,
# keys whose local file was removed are left in place.
set -euo pipefail

BUCKET=vanlife-web
WRANGLER=${WRANGLER:-npx --yes wrangler@4.169.0}

# Absolute --file paths: npx runs wrangler from the nearest package root (apps/web), not this subdirectory.
static=$(cd "$(dirname "$0")/../apps/web/static" && pwd)
cd "$static"
find data -type f \( -name '*.parquet' -o -name '*.geojson' -o -name '*.json' \) | sort | while read -r file; do
	case $file in
		*.parquet) type=application/vnd.apache.parquet ;;
		*.geojson) type=application/geo+json ;;
		*.json) type=application/json ;;
	esac
	echo "→ $file"
	$WRANGLER r2 object put "$BUCKET/$file" --remote --file "$static/$file" --content-type "$type"
done
