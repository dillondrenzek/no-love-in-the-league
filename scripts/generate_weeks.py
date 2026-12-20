#!/usr/bin/env python3
"""Emit docs/_data/weeks.yml and scaffold the weekly pages at
/seasons/<year>/week-<n>/.

Weekly pages are a 2026-and-beyond feature: once a season is live (state >=
season), each of its weeks (lib.state.season_weeks) gets a page and a data entry
keyed "<year>-<week>": the week's state (future / in_progress / complete), its
scoreboard and, once complete, the computed highlights. The preview and recap are
written into the page by hand; everything else is refreshed every build.

A playoff week joins in when the week before it is complete. Its games come from
the league's own bracket (lib.playoffs), grouped by bracket with the byes.

Also writes docs/_data/now.yml: where the league is right now (season, state,
week), which the home page and /current-week/ read.

    .venv/bin/python scripts/generate_weeks.py
"""

from pathlib import Path

import yaml

from lib.data import (load_franchises, load_seasons, load_projections,
                      load_week_rosters, power_generated)
from lib.pages import scaffold_page, season_no
from lib.power import week_power_rankings
from lib.state import (current_season, current_week, describe, latest_week,
                       season_weeks, state_at_least, state_of)
from lib.weeks import week_summary, _records_before, _rec_str

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "docs" / "_data" / "weeks.yml"
NOW_PATH = ROOT / "docs" / "_data" / "now.yml"
FIRST_WEEKLY_YEAR = 2026


def now_data(season):
    """Where the league is right now. `week` is the one being played or next up;
    `latest_week` the newest with scores to look at; `url` the page for it (the
    season's own page until Week 1 kicks off)."""
    year, latest = season["season"], latest_week(season)
    url = f"/seasons/{year}/"
    if latest and year >= FIRST_WEEKLY_YEAR:
        url += f"week-{latest}/"
    return {"season": year, "season_no": season_no(year), "state": state_of(season),
            "week": current_week(season), "latest_week": latest, "url": url}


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
        for wk in season_weeks(season):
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
    season = current_season(seasons)
    NOW_PATH.write_text(yaml.safe_dump(now_data(season), sort_keys=False), encoding="utf-8")
    print(f"Wrote {DATA_PATH.relative_to(ROOT)} ({len(detail)} week(s)), now.yml; "
          f"scaffolded {created} new week page(s)")
    print(f"State: {describe(season)}")


if __name__ == "__main__":
    main()
