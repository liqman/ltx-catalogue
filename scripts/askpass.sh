#!/usr/bin/env bash
# Non-interactive GitHub credential helper for the scheduled job.
#
# The token lives in a file OUTSIDE the repository (mode 600) and is only ever
# written to stdout when git asks for it.  It never appears in the remote URL,
# in .git/config, or in any tracked file.
#
#   export GITHUB_TOKEN_FILE=/root/.config/ltx-dataset/github_token
#   export GIT_ASKPASS=/root/.config/ltx-dataset/askpass.sh
#   export GIT_TERMINAL_PROMPT=0
set -u
if [ -z "${GITHUB_TOKEN_FILE:-}" ]; then
  echo "GITHUB_TOKEN_FILE is not set" >&2
  exit 1
fi
if [ ! -r "$GITHUB_TOKEN_FILE" ]; then
  echo "token file not readable: $GITHUB_TOKEN_FILE" >&2
  exit 1
fi
cat "$GITHUB_TOKEN_FILE"
