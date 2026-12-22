"""League overrides that adjust or augment the ESPN-imported data.

Loaded from data/overrides.yml (which the importer never touches), so these
survive re-imports. One override today:

  - co-champions: a tied championship game ruled a shared title.

Which playoff games count is a rule, not an override: lib.playoffs.counted_games.
"""

import yaml

from .data import DATA_DIR

OVERRIDES_PATH = DATA_DIR / "overrides.yml"


def load_overrides(path=OVERRIDES_PATH):
    if path.exists():
        return yaml.safe_load(path.read_text()) or {}
    return {}


def co_champions(year, overrides):
    """List of franchise ids ruled co-champions for `year` (empty if none)."""
    return (overrides.get("co_champions") or {}).get(year, [])
