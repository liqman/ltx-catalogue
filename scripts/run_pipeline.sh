#!/usr/bin/env bash
# Rebuild the published dataset from the upstream full catalogue.
#
# Stages
#   1. merge     : the upstream site dump is merged into the previous
#                   published full CSV (append-only: old rows are kept)
#   2. fill      : normalise formats and fill empty cells from javdb
#   3. subset    : keep only the published column letters, with redaction
#   4. readme    : regenerate the overview from the published CSV
#   5. validate  : format + coverage checks, non-zero exit on failure
#
# Every stage is idempotent and safe to re-run.  The script never prompts and
# never blocks: a missing cookie or a rate-limited upstream makes it log and
# exit non-zero instead of waiting.
#
# Usage
#   bash scripts/run_pipeline.sh [--base <full.csv>] [--site <raw_items.json>]
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

WORK="${LTX_WORK:?LTX_WORK must point at the harvest workspace}"
BASE_CSV="${LTX_BASE_CSV:-$WORK/ltx_updated.csv}"
SITE_JSON="${LTX_SITE_JSON:-$WORK/raw_items.json}"
JAVDB_CACHE="${LTX_JAVDB_CACHE:-$WORK/javdb_detail_final.json}"
OUT_CSV="$ROOT/data/ltx_catalogue.csv"
README="$ROOT/README.md"
LOG_DIR="${LTX_LOG_DIR:-$ROOT/logs}"

mkdir -p "$ROOT/data" "$ROOT/cache" "$LOG_DIR"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
die() { log "ERROR: $*"; exit 1; }

# ---- 1. merge ------------------------------------------------------------
if [ ! -f "$SITE_JSON" ]; then
  die "site dump missing: $SITE_JSON (run the site harvester first)"
fi

# NOTE: the merge already ran in refresh_daily.sh (it needs the work dir as
# cwd).  When this pipeline is run on its own, run it here too.
log "merging site dump into base"
( cd "$WORK" && BASE_CSV="$BASE_CSV" OUT_CSV="$BASE_CSV" \
    python3 "$WORK/update_from_site.py" ) || die "merge failed"

# ---- 2. fill -------------------------------------------------------------
log "normalising + filling fields"
python3 "$HERE/fill_fields.py" \
  --src "$BASE_CSV" \
  --out "$ROOT/data/_filled.csv" \
  --javdb-detail "$JAVDB_CACHE" \
  --javdb-gap "$ROOT/cache/javdb_gap.json" \
  --report "$ROOT/data/fill_report.json" || die "fill failed"

# ---- 3. subset -----------------------------------------------------------
log "subsetting to the published columns"
python3 "$HERE/subset_columns.py" \
  --src "$ROOT/data/_filled.csv" \
  --out "$ROOT/data/_subset.csv" \
  --report "$ROOT/data/coverage.json" || die "subset failed"
rm -f "$ROOT/data/_filled.csv"

# ---- 4. dedupe by magnet / ed2k file identity ---------------------------
# The catalogue carries the same work under several 番号 spellings; they are
# merged into one row because they point at the same file.
log "de-duplicating by file identity"
python3 "$HERE/dedupe_by_magnet.py" \
  --src "$ROOT/data/_subset.csv" \
  --out "$OUT_CSV" \
  --report "$ROOT/data/dedupe_report.json" || die "dedupe failed"
rm -f "$ROOT/data/_subset.csv"

# ---- 5. fill the remaining gaps from the web -----------------------------
# The upstream catalogue is incomplete for freshly indexed works: the date,
# studio, cast, director, cover or URL may still be missing.  Those cells are
# filled from the public javdb detail page.  Only empty cells are written.
log "filling the remaining gaps from the web"
python3 "$HERE/fill_missing_web.py" \
  --csv "$OUT_CSV" \
  --out "$ROOT/data/_webfilled.csv" \
  --cache "$ROOT/cache/javdb_gap.json" \
  --gap "${LTX_WEB_GAP:-1.1}" \
  --budget "${LTX_WEB_BUDGET:-900}" \
  --report "$ROOT/data/web_fill_report.json" || die "web fill failed"
mv "$ROOT/data/_webfilled.csv" "$OUT_CSV"

# ---- 5b. make sure title_zh is Chinese ----------------------------------
# The upstream only publishes a Chinese title for part of the catalogue, and
# the web fill copies javdb's Japanese title into title_zh for the rest.
# This step drops any Japanese value and fills the empty ones with a real
# Chinese translation.
log "ensuring title_zh is Chinese"
python3 "$HERE/ensure_chinese_titles.py" \
  --csv "$OUT_CSV" \
  --cache "$ROOT/cache/mt_zh.json" \
  --mt-cache "${LTX_MT_CACHE:-$WORK/mt_cache.json}" \
  --mt-work "${LTX_MT_WORK:-$WORK}" || die "chinese title step failed"

# ---- 6. readme -----------------------------------------------------------
log "generating README"
python3 "$HERE/gen_readme.py" --csv "$OUT_CSV" --out "$README" || die "readme failed"

# ---- 7. validate ---------------------------------------------------------
log "validating"
python3 "$HERE/validate_dataset.py" --csv "$OUT_CSV" || die "validation failed"

log "done: $OUT_CSV"
sha256sum "$OUT_CSV"
