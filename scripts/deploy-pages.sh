#!/usr/bin/env bash
# Deploy the built web app (apps/web/build) to Cloudflare Pages project vanlife-ai.
# data/** is never deployed with the app: it lives in R2 (make publish-data) and is
# served by apps/web/functions/data/[[path]].js. Run after `npm run web:build`.
# Used by .github/workflows/pages.yml.
set -euo pipefail

WRANGLER=${WRANGLER:-npx --yes wrangler@4.169.0}

cd "$(dirname "$0")/../apps/web"
rm -rf build/data
$WRANGLER pages deploy build --project-name vanlife-ai --branch main
