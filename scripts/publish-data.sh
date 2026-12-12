#!/usr/bin/env bash
# Upload what the web app reads from apps/web/static/data/** (PMTiles archives,
# JSON) to the R2 bucket that apps/web/functions/data/[[path]].js serves at /data/*.
# Keys mirror the local paths (data/<region>/<file>); existing keys are overwritten,
# keys whose local file was removed are left in place.
set -euo pipefail

BUCKET=vanlife-web
WRANGLER=${WRANGLER:-npx --yes wrangler@4.169.0}

# Absolute --file paths: npx runs wrangler from the nearest package root (apps/web), not this subdirectory.
static=$(cd "$(dirname "$0")/../apps/web/static" && pwd)
cd "$static"
find data -type f \( -name '*.pmtiles' -o -name '*.json' \) | sort | while read -r file; do
	case $file in
		*.pmtiles) type=application/vnd.pmtiles ;;
		*.json) type=application/json ;;
	esac
	echo "→ $file"
	$WRANGLER r2 object put "$BUCKET/$file" --remote --file "$static/$file" --content-type "$type"
done
