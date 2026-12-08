#!/usr/bin/env bash
# Rebuild every figure on the site from official sources.
#   ./build.sh [DATA_DIR] [SITE_DIR]
# Needs Python 3.11+, unzip, about 15 GB of free disk and, for reasonable speed, a free
# OpenFEC key in FEC_API_KEY (https://api.data.gov/signup/).
set -euo pipefail
DATA="${1:-data}"
SITE="${2:-site}"
PARALLEL="${PARALLEL:-4}"
P="$(cd "$(dirname "$0")" && pwd)/pipeline"
mkdir -p "$DATA/parsed" "$DATA/logs"

echo "1/6  Listing ActBlue's current reports for the cycle"
python "$P/list_filings.py" "$DATA/filings.txt"

echo "2/6  Parsing ActBlue's original filings (largest step; about 30-60 minutes)"
# Each filing is skipped if it was already parsed completely.
xargs -P "$PARALLEL" -I{} sh -c '
  [ -s "'"$DATA"'/parsed/{}.totals.json" ] && exit 0
  python "'"$P"'/parse_actblue_filing.py" {} "'"$DATA"'/parsed" > "'"$DATA"'/logs/{}.log" 2>&1 \
    || { echo "filing {} failed, see '"$DATA"'/logs/{}.log"; exit 255; }' < "$DATA/filings.txt"

echo "3/6  Loading FEC bulk files (candidates, committees, campaign receipts)"
python "$P/load_fec_bulk.py" "$DATA"

echo "4/6  Reconciling"
python "$P/reconcile.py" "$DATA"

echo "5/6  Verifying against the OpenFEC API"
python "$P/verify.py" "$DATA"

echo "6/6  Writing site data"
python "$P/irs990.py" "$DATA/irs990.json" > /dev/null || echo "IRS Form 990 context unavailable; continuing without it"
python "$P/export_site.py" "$DATA" "$SITE"
echo "Done. Open $SITE/index.html through a web server, for example: python -m http.server -d $SITE"
