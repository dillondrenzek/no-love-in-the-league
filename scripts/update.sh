#!/usr/bin/env bash
#
# Update the site: pull from ESPN, then rebuild every page's data. With nothing
# after it, this updates everything for the current season. GitHub runs exactly
# this, on a schedule.
#
#   scripts/update.sh                    everything, current season
#
# To pull less, say what. To pull another season, add its year.
#
#   scripts/update.sh scores             games, standings, team names (fastest)
#   scripts/update.sh rosters            this week's lineups and projections
#   scripts/update.sh moves              draft, trades, adds and drops (slowest)
#   scripts/update.sh schedule           NFL kickoff times
#   scripts/update.sh rules              scoring and lineup settings
#   scripts/update.sh scores rosters     any mix of them
#
# Occasional:
#
#   scripts/update.sh projections                      save this week's pre-game line
#   scripts/update.sh trades --cookies ~/jack 2023 2024   one manager's trade details
#   scripts/update.sh 2025 --patch                     redo a finished season
#   scripts/update.sh --every-season --patch           redo all of them
#
# Changed only a file in data/ by hand? Run scripts/build.py instead: no ESPN.
#
# Then review with `git diff`, commit and push.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PY=".venv/bin/python"
[[ -x "$PY" ]] || PY="python3"

# These only print, so there's nothing to rebuild.
case " $* " in
  *" --help "* | *" -h "* | *" --stdout "*) exec "$PY" scripts/import_espn.py "$@" ;;
esac

# GitHub commits fresh data every few hours. Pulling on top of an old copy is how
# two versions of the same roster end up merged together.
if [[ -z "${CI:-}" ]] && git fetch --quiet origin main 2>/dev/null \
   && ! git diff --quiet HEAD...origin/main -- data; then
  echo "NOTE: GitHub has newer data than this copy. Bring in origin/main before" >&2
  echo "      committing what this pulls, or the two will conflict." >&2
fi

"$PY" scripts/import_espn.py "$@"
"$PY" scripts/build.py
