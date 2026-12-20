#!/usr/bin/env bash
#
# GitHub Actions only: commit whatever scripts/update.sh changed and push it to
# main, which redeploys the site. Does nothing when nothing changed.
#   scripts/ci_publish.sh "Daily update"

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

rm -f .espn-cookies
git config user.name "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"
git add data docs
if git diff --cached --quiet; then
  echo "No changes to publish."
  exit 0
fi
git commit -m "$1: $(date -u +%Y-%m-%d)"
git pull --rebase --autostash origin main     # in case someone pushed while this ran
git push
