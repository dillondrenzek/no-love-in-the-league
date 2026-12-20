"""What state every game, week and season is in. This is the only place that
decides; everything else asks here.

    game    final | live | future         from the row in the season file
    week    complete | in_progress | future   from its games
    season  preseason → pre_draft → drafting → season → playoffs → complete

The rules, in full:

  - A week is `complete` when every game ESPN lists for it is final,
    `in_progress` once any of them has a score, and `future` before that.
  - Before the draft, a season's state comes from ESPN (draft order set, draft
    run), plus `drafting`, which is set by hand.
  - After the draft it comes from the weeks alone: `season` until every
    regular-season week is complete, `playoffs` until the last playoff round is
    complete, then `complete`.

The season's state is stored in its file (`state:`) and the site renders off the
stored value. `next_state` is the only thing that computes it, and it only moves
forward. See design/season-state.md for what each state shows.

Pure: takes plain season dicts, imports nothing.
"""

STATE_ORDER = ["preseason", "pre_draft", "drafting", "season", "playoffs", "complete"]
_INDEX = {s: i for i, s in enumerate(STATE_ORDER)}

# Every season on record has played three playoff weeks. ESPN lists each round
# only once it's set, so the last week on file is not necessarily the last week.
PLAYOFF_ROUNDS = 3


# --- Games -------------------------------------------------------------------

def game_has_score(matchup):
    """A game with a score to show: final or live. A future one has none."""
    return matchup.get("home_score") is not None


def game_final(matchup):
    """A game with a final result. The importer marks the others: `played: false`
    (future, no scores) or `final: false` (live, scores still moving)."""
    return (matchup.get("played", True) is not False
            and matchup.get("final", True) is not False)


# --- Weeks -------------------------------------------------------------------

def regular_weeks(season):
    """How many regular-season weeks the season has (14 since 2021)."""
    return season.get("weeks_in_regular_season") or 14


def last_week(season):
    """The season's final week: the Shiva and the Sacko."""
    return regular_weeks(season) + PLAYOFF_ROUNDS


def _by_week(season):
    weeks = {}
    for m in season.get("matchups") or []:
        weeks.setdefault(m.get("week"), []).append(m)
    return weeks


def _state_of_games(games):
    if games and all(game_final(g) and game_has_score(g) for g in games):
        return "complete"
    if any(game_has_score(g) for g in games):
        return "in_progress"
    return "future"


def week_state(season, week):
    """'future' | 'in_progress' | 'complete' for one week."""
    return _state_of_games(_by_week(season).get(week) or [])


def complete_weeks(season):
    """Weeks whose every game is final. Season stats count a week only then: a
    live week shows on its own page but never touches the standings."""
    return {w for w, games in _by_week(season).items()
            if _state_of_games(games) == "complete"}


def complete_through(season):
    """The last week of the unbroken run of complete weeks from Week 1 (0 if
    none). Everything up to here is settled."""
    done, week = complete_weeks(season), 0
    while week + 1 in done:
        week += 1
    return week


def season_weeks(season):
    """The weeks that have a page: every regular-season week, then each playoff
    week once the week before it is complete (that's when its games are known)."""
    reg = season.get("weeks_in_regular_season") or 0
    through = complete_through(season)
    return [w for w in range(1, last_week(season) + 1) if w <= max(reg, through + 1)] if reg else []


def current_week(season):
    """The week being played, or next up: the first one that isn't complete. None
    once the season is over."""
    return next((w for w in season_weeks(season) if week_state(season, w) != "complete"), None)


def latest_week(season):
    """The newest week with scores to look at, live or complete. Stays on a
    finished week until the next one kicks off. None before Week 1."""
    started = [w for w in season_weeks(season) if week_state(season, w) != "future"]
    return started[-1] if started else None


# --- Seasons -----------------------------------------------------------------

def state_of(season):
    """The season's stored state. A file without a valid one is history from
    before states existed, so it's complete."""
    s = (season.get("state") or "").strip()
    return s if s in _INDEX else "complete"


def state_at_least(season, threshold):
    """True when a season has reached `threshold` or gone past it."""
    return _INDEX[state_of(season)] >= _INDEX[threshold]


def is_in_progress(season):
    """Anything not yet `complete`. Kept out of all-time stats until it is."""
    return state_of(season) != "complete"


def played_state(season):
    """The state of a season whose draft has run, from its weeks."""
    through = complete_through(season)
    if through >= last_week(season):
        return "complete"
    return "playoffs" if through >= regular_weeks(season) else "season"


def next_state(season, draft_order_set=False, draft_run=False):
    """The state to store, given the season file and what ESPN says about its
    draft. Never moves backward, so a `drafting` set by hand holds until the draft
    runs. `state_locked: true` in the file pins it."""
    stored = season.get("state") if season.get("state") in _INDEX else "preseason"
    if season.get("state_locked"):
        return stored
    if draft_run or _INDEX[stored] >= _INDEX["season"]:
        found = played_state(season)
    else:
        found = "pre_draft" if draft_order_set else "preseason"
    return max(stored, found, key=_INDEX.get)


def current_season(seasons):
    """The season the site is on: the newest one on file."""
    return max(seasons, key=lambda s: s["season"], default=None)


def season_to_update(seasons, today):
    """The year a data pull should fetch. An unfinished season stays the one until
    it's complete, even past New Year's (the finals run into January). Once it is,
    the next one starts in July."""
    newest = current_season(seasons)
    if newest and is_in_progress(newest):
        return newest["season"]
    started = today.year if today.month >= 7 else today.year - 1
    return max(started, newest["season"]) if newest else started


def describe(season):
    """One line on where the season stands, printed by every build."""
    line = f"{season['season']}: {state_of(season)}"
    week = current_week(season)
    if week and state_at_least(season, "season"):
        games = _by_week(season).get(week) or []
        line += f", Week {week} {week_state(season, week)}"
        if games:
            line += f" ({sum(map(game_final, games))} of {len(games)} games final)"
    return line
