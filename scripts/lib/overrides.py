"""League overrides that adjust or augment the ESPN-imported data.

Loaded from data/overrides.yml (which the importer never touches), so these
survive re-imports. Two overrides today:

  - co-champions: a tied championship game ruled a shared title.
  - meaningless games: final-week consolation games between 5th-8th place teams
    in our 6-team double-elimination seasons, which don't count for anything.
"""

import yaml

from .data import DATA_DIR
from .playoff_order import FIRST_RULE_SEASON
from .state import last_week

OVERRIDES_PATH = DATA_DIR / "overrides.yml"

# The four consolation places whose final-week games don't matter.
_MID_PLACES = {5, 6, 7, 8}


def load_overrides(path=OVERRIDES_PATH):
    if path.exists():
        return yaml.safe_load(path.read_text()) or {}
    return {}


def co_champions(year, overrides):
    """List of franchise ids ruled co-champions for `year` (empty if none)."""
    return (overrides.get("co_champions") or {}).get(year, [])


def finish_map(season):
    """franchise id -> final placement (1-based) from the season's final_standings."""
    return {fid: i + 1 for i, fid in enumerate(season.get("final_standings") or [])}


def meaningless_keys(season):
    """Set of matchup keys (week, frozenset(ids)) that don't count this season.

    From 2024 on, the 5th- and 7th-place games are played in the second playoff
    week, so a final-week game between two teams that finished 5th-8th settles
    nothing. Before that, the final week decided every place.
    """
    if season["season"] < FIRST_RULE_SEASON:
        return set()
    final_week = last_week(season)
    fm = finish_map(season)
    keys = set()
    for m in season.get("matchups", []):
        if m.get("playoff") and m["week"] == final_week:
            if fm.get(m["home"]) in _MID_PLACES and fm.get(m["away"]) in _MID_PLACES:
                keys.add((m["week"], frozenset((m["home"], m["away"]))))
    return keys


def matchup_key(m):
    return (m["week"], frozenset((m["home"], m["away"])))
