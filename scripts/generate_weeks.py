#!/usr/bin/env python3
"""Emit docs/_data/weeks.yml and scaffold the weekly pages at
/seasons/<year>/week-<n>/.

Weekly pages are a 2026-and-beyond feature: once a season is live (state >=
season), every regular-season week gets a page and a data entry keyed
"<year>-<week>", carrying the week's state (future / in_progress / complete), its
scoreboard, and — only for a complete week — the computed highlights. The AI
recap is hand-written into the page markdown; this generator provides the factual
layer, refreshed from imported matchups each build.

A playoff week joins in once its games are set: the first round when the regular
season is over, each later round when the one before it is final. Its games come
from the league's own bracket (lib.playoffs), grouped by bracket with the byes.

    .venv/bin/python scripts/generate_weeks.py
"""

from pathlib import Path

import yaml

from lib.data import (load_franchises, load_seasons, load_projections,
                      load_week_rosters, power_generated)
from lib.power import week_power_rankings
from lib.state import state_at_least
from lib.weeks import (week_summary, current_week, playoff_weeks, _records_before,
                       _rec_str)
from weekly_recap import scaffold_page

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "docs" / "_data" / "weeks.yml"
FIRST_WEEKLY_YEAR = 2026


def main():
    franchises = load_franchises()
    seasons = load_seasons(include_in_progress=True)

    detail = {}
    created = 0
    for season in seasons:
        year = season["season"]
        if year < FIRST_WEEKLY_YEAR or not state_at_least(season, "season"):
            continue
        projections = load_projections(year, franchises)   # {week: {fid: proj}}
        cur = current_week(season)
        reg = season.get("weeks_in_regular_season") or 0
        for wk in [*range(1, reg + 1), *playoff_weeks(season)]:
            summary = week_summary(
                season, wk, franchises, week_proj=projections.get(wk),
                week_rosters=load_week_rosters(year, wk, franchises))
            summary["current"] = wk == cur
            # Records entering the week (before its games), shown inline. Explicit
            # editorial order (if the data file sets one) overrides the computed
            # order, and the prior week's order — computed or editorial — drives
            # the movement arrows.
            # Show the rankings as soon as they've been generated (the week's
            # data/power file exists), whatever the week's state — they publish
            # alongside the preview. weekly_power.py controls *when* that happens.
            if not power_generated(year, wk):
                summary["power"] = []
            else:
                rb = _records_before(season, wk)
                recs = {f: (_rec_str(rb.get(f)) or "0-0")
                        for f in (season.get("teams") or {})}
                summary["power"] = week_power_rankings(
                    season, wk, franchises, records=recs)
            detail[f"{year}-{wk}"] = summary
            _, was_created = scaffold_page(year, wk)
            if was_created:
                created += 1

    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(
        yaml.safe_dump(detail, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"Wrote {DATA_PATH.relative_to(ROOT)} ({len(detail)} week(s)); "
          f"scaffolded {created} new week page(s)")


if __name__ == "__main__":
    main()
