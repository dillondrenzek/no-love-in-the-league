#!/usr/bin/env bash
#
# GitHub Actions only: install what scripts/update.sh needs, from repo secrets.
#   CLI_REPO_TOKEN        reads the private espn-fantasy-cli repo (the ESPN client)
#   ESPN_S2, ESPN_SWID    your ESPN cookies (optional: the tests don't need them)

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

auth="url.https://x-access-token:${CLI_REPO_TOKEN}@github.com/.insteadOf"
git config --global "$auth" "https://github.com/"
pip install -r requirements.txt -r requirements-dev.txt
git config --global --unset-all "$auth"

if [[ -n "${ESPN_S2:-}" ]]; then
  printf "ESPN_S2='%s'\nESPN_SWID='%s'\n" "$ESPN_S2" "$ESPN_SWID" > .espn-cookies
fi
