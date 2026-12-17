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
  # Nothing new to commit — but a previous run may have committed and then
  # failed to push (an egress that blocks port 22 looks exactly like that).
  AHEAD=$(git rev-list --count HEAD --not --remotes 2>/dev/null || echo 1)
  if [ "${AHEAD:-0}" = "0" ]; then
    log "data unchanged (sha256 $NEW) — nothing to commit"
    exit 0
  fi
  log "data unchanged but $AHEAD local commit(s) not yet on the remote — pushing"
else
  git commit -q -m "data: update catalogue ($(date -u +%F)) [${NEW:0:12}]" \
    || die "commit failed"
fi

# ---- push ---------------------------------------------------------------
# GitHub's SSH port 22 is blocked on some egress networks (the connection is
# simply closed).  ssh.github.com:443 is GitHub's documented fallback, so try
# the configured remote first and fall back to the 443 endpoint.
push_ok=0
for attempt in 1 2 3; do
  log "pushing to $REPO_URL ($BRANCH) attempt $attempt"
  if git push -q origin "HEAD:$BRANCH"; then push_ok=1; break; fi
  sleep 5
done
if [ "$push_ok" -ne 1 ]; then
  for attempt in 1 2 3; do
    log "retrying push over ssh.github.com:443 attempt $attempt"
    if git -c "url.ssh://git@ssh.github.com:443/.insteadOf=git@github.com:" \
         push -q origin "HEAD:$BRANCH"; then push_ok=1; break; fi
    sleep 5
  done
fi
[ "$push_ok" -eq 1 ] || die "push failed"

log "published $NEW"
