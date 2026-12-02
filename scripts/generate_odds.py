#!/usr/bin/env python3
"""Season forecast for the live season's page: each team's odds to win the Shiva,
finish top 3, make the playoffs, land in the Sacko bracket, or take the Sacko.

Writes docs/_data/odds.yml, keyed by year. Only the season in its regular season
gets a forecast. Team ratings come from the weeks that are complete; a week in
progress is played out from its live scores (lib.odds.live_week: live score plus
the projected points of starters still to play), so the odds move as each import
brings new scores. The model and its constants live in lib/odds; tune them with
scripts/backtest_odds.py.

Each year's record: {as_of_week, live_week, now_week, updated_at, sims, rows}
(`now_week`: the live week the table's record, PF, seeds and ✓ / ✕ count as if
it finished at its live projected finals — or at current scores when it can't be
projected, `now_projected` false) plus, during
a live week, `settled_rows` — the forecast from completed weeks only, which is
what the weekly recap's facts file quotes. `bracket` is the playoff bracket as
the table's seeds stand (lib.playoffs.projected_bracket), in the last few weeks.
`rooting` is the What to Root For
guide, and `paths` the season page's Run to the Playoffs tabs (lib.paths),
scored against this same simulation so each tab's chance is the table's number.
"""

from pathlib import Path

import yaml

import sys

from lib.data import (load_franchises, load_seasons, load_week_rosters, load_nfl_schedule,
                      load_playoff_paths)
from lib.nfl_schedule import parse_kickoff
from lib.odds import (Params, as_projected, complete_through, forecast, forecast_rows,
                      live_week, rooting_guide, truncate)
from lib.paths import Finishes, season_paths
from lib.playoffs import projected_bracket
from lib.state import state_of
from lib.weeks import _fmt_updated as fmt_updated

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "docs" / "_data" / "odds.yml"
SIMS = 10000
# Show the projected bracket once this few regular-season weeks (or fewer) remain.
BRACKET_WEEKS_LEFT = 3


def main():
    franchises = load_franchises()
    paths_by_year = load_playoff_paths()
    out = {}
    for season in load_seasons(include_in_progress=True):
        if state_of(season) != "season" or len(season.get("teams") or {}) != 12:
            continue
        year = season["season"]
        week = complete_through(season)
        if week >= (season.get("weeks_in_regular_season") or 14):
            continue
        updated = season.get("updated_at")
        now = parse_kickoff(updated) if updated else None
        live = live_week(season, load_week_rosters(year, week + 1, franchises),
                         load_nfl_schedule(year), now)
        # Fixed seed per (season, week): same inputs -> same numbers on every build.
        seed = year * 100 + week
        settled = forecast(season, Params(), n=SIMS, seed=seed)
        # Last week's forecast, re-run from the season as it stood then (same seed
        # it had), for the trend arrows. None before any week is final.
        before = None
        if week >= 1:
            before = forecast(truncate(season, week - 1), Params(), n=SIMS,
                              seed=seed - 1)
        # The table's standings columns read "if this week finishes as projected"
        # (or, without the data to project it, "if it ended right now").
        now_season, now_week = as_projected(season, live)
        entry = {"as_of_week": week, "live_week": live["week"] if live else None,
                 "now_week": now_week, "now_projected": bool(live),
                 "updated_at": fmt_updated(updated), "sims": SIMS}
        if live:
            # Mid-week, the arrows show how far the live scores have moved each
            # team since the week began (the settled forecast).
            strength, result = forecast(season, Params(), n=SIMS, seed=seed, live=live)
            entry["rows"] = forecast_rows(season, franchises, strength, result, settled,
                                          now=now_season)
            entry["settled_rows"] = forecast_rows(season, franchises, *settled, before)
        else:
            entry["rows"] = forecast_rows(season, franchises, *settled, before,
                                          now=now_season)
        # What each team should root for this week: the same simulation (same
        # seed, same inputs), so its odds match the table's. Rows in seed order.
        sim_strength = strength if live else settled[0]
        guide = rooting_guide(season, sim_strength, Params(), franchises, n=SIMS,
                              seed=seed, live=live, now=now_season)
        if guide:
            order = {r["fid"]: i for i, r in enumerate(entry["rows"])}
            guide["rows"].sort(key=lambda r: order.get(r["fid"], 99))
            entry["rooting"] = guide
        # The bracket as it would be seeded from the table's seeds (the standings
        # today, or as the live week is projected to finish), late in the season.
        reg = season.get("weeks_in_regular_season") or 14
        if reg - week <= BRACKET_WEEKS_LEFT:
            entry["bracket"] = projected_bracket(
                season, franchises, {r["fid"]: r["seed"] for r in entry["rows"]})
        # Run to the Playoffs: the hand-written routes, checked against the scores
        # and scored against the same simulated seasons as the table (same
        # strength, seed and run count), so a tab's chance is the table's number.
        if paths_by_year.get(year):
            fin = Finishes(season, sim_strength, Params(), n=SIMS, seed=seed, live=live)
            entry["paths"] = season_paths(season, paths_by_year, fin)
            for pth in entry["paths"]:
                if (pth.get("leak") or 0) > 0.005:
                    print(f"  warning: a route on {pth['nav']}'s tab came through "
                          f"without the goal in {pth['leak']:.1%} of simulations",
                          file=sys.stderr)
        out[year] = entry
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True),
                         encoding="utf-8")
    print(f"Wrote {DATA_PATH.relative_to(ROOT)} ({', '.join(map(str, out)) or 'no live season'})")


if __name__ == "__main__":
    main()
