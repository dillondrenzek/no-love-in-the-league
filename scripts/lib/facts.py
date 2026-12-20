"""What the facts files for the weekly writers (preview, recap, power rankings, and
the halfway report) have in common: loading a season, the week's context, and the
sections every file prints. The scripts add what's particular to each.
"""

import sys

import yaml

from .context import (bye_watch, league_bests, recent_moves, standings_snapshot,
                      week_roster_context)
from .data import (ROOT, load_franchises, load_nfl_schedule, load_seasons,
                   load_week_rosters, short_name_of)
from .nfl_schedule import lineup_by_window, spotlight, week_windows

BUILT_DIR = ROOT / "docs" / "_data"
FACTS_DIR = ROOT / "recaps"


def load_season(year):
    """(season, franchises) for a year, or exit when it has no file."""
    for s in load_seasons(include_in_progress=True):
        if s["season"] == year:
            return s, load_franchises()
    sys.exit(f"No season file for {year} (data/seasons/{year}.yml).")


def built(name):
    """A file the build wrote (docs/_data/<name>.yml), or {} before the first one."""
    path = BUILT_DIR / f"{name}.yml"
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def week_context(season, franchises, week, actual):
    """What both the preview and the recap need to know about a week. `actual`
    picks points scored (recap) over points projected (preview)."""
    year = season["season"]
    rosters = load_week_rosters(year, week, franchises)
    rosters = week_roster_context(rosters, want_actual=actual, week=week) if rosters else None
    windows = week_windows(load_nfl_schedule(year), week)
    by_window = ({fid: lineup_by_window(e["starters"], windows,
                                        value="actual" if actual else "proj")
                  for fid, e in rosters.items()} if windows and rosters else {})
    if not rosters:
        print(f"NOTE: no rosters on file for Week {week}, so the facts leave out players. "
              "Run scripts/update.sh rosters.", file=sys.stderr)
    elif not windows:
        print(f"NOTE: no NFL schedule on file for {year}, so the facts leave out kickoff "
              "times. Run scripts/update.sh schedule.", file=sys.stderr)
    return {
        "rosters": rosters, "windows": windows, "by_window": by_window,
        "spotlight": spotlight(by_window, windows, lambda f: short_name_of(f, franchises)),
        "byes": bye_watch(rosters, franchises),
        "standings": standings_snapshot(season, franchises),
        # Last week plus this one: the freshest material.
        "moves": recent_moves(season, franchises, max(0, week - 1), week),
        "bests": league_bests(built("records").get("records", [])),
    }


def moves_lines(moves):
    if not (moves.get("trades") or moves.get("adds")):
        return []
    return (["", "Recent moves:"]
            + [f"- Trade (Wk {t['week']}): {t['detail']}" for t in moves.get("trades", [])]
            + [f"- {a['owner']} added {a['player']} ({a['kind']}, Wk {a['week']})"
               for a in moves.get("adds", [])])


def standings_lines(standings, when):
    if not standings:
        return []
    pf = lambda r: f", {r['pf']:.1f} PF" if r.get("pf") is not None else ""
    return ["", f"Standings ({when}):"] + [
        f"- {r['rank']}. {r['owner']} ({r['team']}) {r['record']}{pf(r)}" for r in standings]


def bests_lines(bests, extra=""):
    if not bests:
        return []
    yr = lambda b: f", {b['season']}" if b.get("season") else ""
    return ["", f"League bests (all-time, for reference{extra}):"] + [
        f"- {b['category']}: {b['value']} — {b['holder']}{yr(b)}" for b in bests]


def write_facts(name, text):
    """Write recaps/<name>.data.md (git-ignored) and return its path to show."""
    FACTS_DIR.mkdir(parents=True, exist_ok=True)
    path = FACTS_DIR / f"{name}.data.md"
    path.write_text(text, encoding="utf-8")
    return path.relative_to(ROOT)
