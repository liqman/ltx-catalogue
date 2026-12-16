#!/usr/bin/env bash
# Commit and push the published dataset, but only when it actually changed.
#
# A daily job that commits unconditionally fills the history with empty
# commits and makes "when did the data last change?" unanswerable, so the
# commit is gated on the CSV hash.
#
# Authentication uses an SSH deploy key.  The private key lives OUTSIDE the
# repository (mode 600) and is referenced through GIT_SSH_COMMAND, so no
# credential ever enters .git/config, the remote URL, or any tracked file.
#
# Usage
#   bash scripts/publish.sh <repo-url> [branch]
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

REPO_URL="${1:-${LTX_REPO_URL:-git@github.com:liqman/ltx-catalogue.git}}"
BRANCH="${2:-${LTX_BRANCH:-main}}"
CSV="$ROOT/data/ltx_catalogue.csv"
README="$ROOT/README.md"

SSH_KEY="${LTX_SSH_KEY:-}"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
die() { log "ERROR: $*"; exit 1; }

[ -n "$REPO_URL" ] || die "no repo url given"
[ -f "$CSV" ] || die "missing $CSV"
[ -n "$SSH_KEY" ] && [ -r "$SSH_KEY" ] || die "ssh key not readable: $SSH_KEY"

export GIT_SSH_COMMAND="ssh -i $SSH_KEY -o StrictHostKeyChecking=no -o IdentitiesOnly=yes"
export GIT_TERMINAL_PROMPT=0
export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-ltx-dataset-bot}"
export GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-ltx-dataset-bot@users.noreply.github.com}"
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME"
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"

cd "$ROOT" || die "cannot enter $ROOT"

# ---- remote (clean URL, no credentials) ---------------------------------
if git remote get-url origin >/dev/null 2>&1; then
  git remote set-url origin "$REPO_URL"
else
  git remote add origin "$REPO_URL"
fi

# ---- idempotence: only commit when the artifact changed ------------------
# NOTE: the path handed to `git show` must be repo-relative.  An absolute
# path is not a valid tree path and the lookup silently fails, which would
# make the script think the data always changed.
NEW=$(sha256sum "$CSV" | cut -d' ' -f1)
OLD=$(git show "HEAD:data/ltx_catalogue.csv" 2>/dev/null | sha256sum | cut -d' ' -f1 || true)
[ -z "$OLD" ] && OLD="none"

# The scripts are part of the published repository too, so a change to them
# must be published as well — otherwise the repo would keep running an older
# pipeline than the one on disk.
git add -- "$CSV" "$README" "$HERE"

if [ "$NEW" = "$OLD" ] && git diff --quiet -- README.md 2>/dev/null \
   && git diff --quiet --cached 2>/dev/null; then
  log "data unchanged (sha256 $NEW) — nothing to commit"
  exit 0
fi

git commit -q -m "data: update catalogue ($(date -u +%F)) [${NEW:0:12}]" \
  || die "commit failed"

log "pushing to $REPO_URL ($BRANCH)"
git push -q origin "HEAD:$BRANCH" || die "push failed"

log "published $NEW"
