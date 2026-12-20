# State: what the site shows, and when

Every game, week and season is in exactly one state. `scripts/lib/state.py` is the
only code that decides it, and every page follows from it. Each build prints where
things stand, e.g. `State: 2026: playoffs, Week 15 in_progress (2 of 5 games final)`.

## The rules

**Game**, from its row in the season file:

| State | In the file |
|---|---|
| future | `played: false`, no scores |
| live | scores, `final: false` |
| final | scores, no flag |

**Week**, from its games:

| State | When |
|---|---|
| `future` | no game has a score |
| `in_progress` | at least one score, not every game final |
| `complete` | every game ESPN lists for the week is final |

**Season**, in order. It only ever moves forward:

| State | When | Set by |
|---|---|---|
| `preseason` | the league exists for the new year | import |
| `pre_draft` | ESPN has a draft order | import |
| `drafting` | keepers are locked, the draft hasn't run | **you** (ESPN doesn't say) |
| `season` | the draft has run | import |
| `playoffs` | every regular-season week is complete | import |
| `complete` | the last playoff week (regular season + 3) is complete | import |

From `season` on, the state comes from the weeks and nothing else. ESPN lists each
playoff round only once it's set, so "the last week on file is final" does **not**
mean the season is over; only the third playoff week does.

The season's state is stored as `state:` in `data/seasons/<year>.yml` and the site
renders off that. To pin it, add `state_locked: true`.

## What each state shows

| Week | Scoreboard | Also on the page |
|---|---|---|
| `future` | matchups, projections | preview, what to root for (the current week only) |
| `in_progress` | live scores, Live badge | same |
| `complete` | finals with winners | highlights, recap, preview |

Season stats (standings, records, head-to-head) count a week only once it's
`complete`. Power rankings show as soon as their file exists. A playoff week gets
its page when the week before it is complete.

| Season | Season page | Counts toward |
|---|---|---|
| `preseason` | the page, no draft order | nothing |
| `pre_draft`, `drafting` | + draft order | nothing |
| `season` | + standings, weeks, trades, forecast | owner pages, single-game records |
| `playoffs` | + bracket; the forecast ends | + playoff berths |
| `complete` | final standings, settled bracket | everything: titles, Sackos, all-time standings |

A `complete` season is history: imports leave it alone unless you pass `--patch`.

## Which week is it?

Two questions, each answered once, in `docs/_data/now.yml`:

- **`week`**: the first week that isn't complete, so the one being played or up
  next. It's bold in the week row.
- **`latest_week`**: the newest week with scores. "Current Week" on the home page
  and `/current-week/` go here, so they stay on a finished week, and its recap,
  until the next one kicks off.

## Which season gets updated?

The unfinished one, until it's `complete`. That matters in January, when the finals
are still being played but the calendar has moved on. After that, the next season
starts in July.
