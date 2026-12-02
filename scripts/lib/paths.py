"""Run to the Playoffs checklists: for each team, one or more routes to a goal
(a playoff spot, a first-round bye, or staying out of the Sacko bye), each a
list of results that gets it there. Hand-written in data/playoff_paths.yml,
checked against the scores, and scored against the forecast's own simulated
seasons, so a tab's chance is the forecast's number for that goal.

Each condition is one of:

    {"label", "win": fid, "week": n}                  that team wins that week
    {"label", "team": fid, "weeks": [..], "max_wins": n}
                                                      that team wins no more than
                                                      n of those games (tie = half)
    {"label", "team": fid, "weeks": [..], "min_wins": n}
                                                      that team wins at least n
    {"label", "pf_ahead": fid, "of": [fid, ...]}      that team finishes the regular
                                                      season with more points than
                                                      each of these
    {"label", "top_five": fid or [fid, ...]}          that team (each of them)
                                                      finishes in the top five by
                                                      record (points-for breaking
                                                      level records)
    {"label", "sixth_seed": fid}                      that team is the 6th seed: the
                                                      most points of any team
                                                      outside the top five
    {"label", "ahead": fid, "of": fid}                that team finishes ahead of
                                                      the other in the standings
                                                      (wins, then points-for)
    {"label", "any": [condition, ...]}                at least one of these holds
    {"label", "all": [condition, ...]}                every one of these holds
                                                      (no labels needed inside
                                                      either; the two nest)

and comes back with a `status`: "done" (decided in our favor), "dead" (decided
against), or "open" (still to be decided). An open condition also gets a
`lean`: "ahead" if the current scores would check the box, "behind" if they'd
kill it, None otherwise, and a `chance` (see Finishes). Points races carry a
`detail` ("Ahead by 45.3").

An "any" or "all" condition whose parts carry their own `label` also lists
them as `options` ({label, status, detail, chance}) with its `kind`, so the
page can show each part on its own line.
"""

from itertools import product

from .data import game_final
from .odds import (Params, clinched_top, eliminated_top, complete_through,
                   played_games, simulate, strengths, team_scores)
from .playoff_order import _league_seeds

TOP_FIVE = 5
N_PLAYOFF = 6
SACKO_BYE_SEEDS = (11, 12)


def _reg_games(season):
    reg = season.get("weeks_in_regular_season") or 14
    return [m for m in season.get("matchups") or []
            if 1 <= (m.get("week") or 0) <= reg and not m.get("playoff")]


def _games(season, fid, weeks):
    """{week: matchup} for the team's regular-season games in those weeks."""
    return {m["week"]: m for m in _reg_games(season)
            if m["week"] in weeks and fid in (m["home"], m["away"])}


def _scored(m):
    return m.get("home_score") is not None and m.get("away_score") is not None


def _final(m):
    return _scored(m) and game_final(m)


def _result(m, fid):
    """(state, wins) for one game from the team's side: state is "final", "live"
    or "future"; wins is 1 / 0.5 / 0 from the current scores (None if unplayed)."""
    if not _scored(m):
        return "future", None
    hs, as_ = m["home_score"], m["away_score"]
    mine, theirs = (hs, as_) if m["home"] == fid else (as_, hs)
    wins = 1.0 if mine > theirs else 0.5 if mine == theirs else 0.0
    return ("final" if game_final(m) else "live"), wins


def _wins_status(results, lo, hi):
    """Status + lean for "wins between `lo` and `hi` of these games"."""
    final = sum(w for s, w in results if s == "final")
    undecided = sum(1 for s, _ in results if s != "final")
    if final > hi or final + undecided < lo:
        return "dead", None
    if lo <= final and final + undecided <= hi:
        return "done", None
    if not any(s == "live" for s, _ in results):
        return "open", None
    # If the live games ended as they stand now:
    now = final + sum(w for s, w in results if s == "live")
    left = sum(1 for s, _ in results if s == "future")
    if now > hi or now + left < lo:
        return "open", "behind"
    if lo <= now and now + left <= hi:
        return "open", "ahead"
    return "open", None


def _totals(season, final_only):
    """({fid: wins}, {fid: points-for}) over the regular season, a tie counting
    as half a win; every scored game, or only final ones."""
    wins, pf = {}, {}
    for m in _reg_games(season):
        if not (_final(m) if final_only else _scored(m)):
            continue
        for f, a, b in ((m["home"], m["home_score"], m["away_score"]),
                        (m["away"], m["away_score"], m["home_score"])):
            wins[f] = wins.get(f, 0.0) + (1.0 if a > b else 0.5 if a == b else 0.0)
            pf[f] = pf.get(f, 0.0) + a
    for f in season.get("teams") or {}:
        wins.setdefault(f, 0.0)
        pf.setdefault(f, 0.0)
    return wins, pf


def _season_over(season):
    reg = season.get("weeks_in_regular_season") or 14
    return complete_through(season) >= reg


def _games_left(season, fid):
    """Regular-season games the team still has to finish (live ones included)."""
    return sum(1 for m in _reg_games(season)
               if fid in (m["home"], m["away"]) and not _final(m))


def _pf_ahead(season, team, others):
    """A points race: decided once every team in it has finished its regular
    season; until then it leans on the current totals, live scores included."""
    _, pf = _totals(season, final_only=False)
    rival = max(others, key=lambda f: pf.get(f, 0.0))
    gap = round(pf.get(team, 0.0) - pf.get(rival, 0.0), 1)
    out = {"detail": f"Ahead by {gap:.1f}" if gap > 0 else
           f"Behind by {-gap:.1f}" if gap < 0 else "Dead even"}
    if all(_games_left(season, f) == 0 for f in [team, *others]):
        out["status"] = "done" if gap > 0 else "dead"
        out["lean"] = None
        out["detail"] = None
    else:
        out["status"] = "open"
        out["lean"] = "ahead" if gap > 0 else "behind"
    return out


def _top_five(season, fid):
    """Done once a top-five finish is mathematically certain, dead once it's
    out of reach (lib.odds clinch math), exact when the season's over."""
    wins, pf = _totals(season, final_only=True)
    if _season_over(season):
        order = sorted(wins, key=lambda f: (wins[f], pf[f]), reverse=True)
        return "done" if fid in order[:TOP_FIVE] else "dead"
    left = [(m["home"], m["away"]) for m in _reg_games(season) if not _final(m)]
    if fid in clinched_top(wins, left, TOP_FIVE):
        return "done"
    if fid in eliminated_top(wins, left, TOP_FIVE):
        return "dead"
    return "open"


def _games_word(n):
    n = abs(n)
    return f"{n:g} game" + ("" if n == 1 else "s")


def _ahead(season, a, b):
    """Status + detail for "a finishes ahead of b" (wins, then points-for):
    decided as soon as the win totals can't cross, or once both teams are done."""
    wins, pf = _totals(season, final_only=True)
    la, lb = _games_left(season, a), _games_left(season, b)
    diff = wins[a] - wins[b]
    if diff:
        detail = f"{_games_word(diff)} {'ahead' if diff > 0 else 'back'}"
    else:
        detail = f"Level on wins, {'ahead' if pf[a] > pf[b] else 'behind'} on points"
    if wins[a] > wins[b] + lb:
        return "done", None
    if wins[a] + la < wins[b]:
        return "dead", None
    if la == 0 and lb == 0:
        return ("done" if (wins[a], pf[a]) > (wins[b], pf[b]) else "dead"), None
    return "open", detail


def _any_status(parts):
    """Status + lean for "at least one of these holds", from the parts' own."""
    if any(p["status"] == "done" for p in parts):
        return "done", None
    if all(p["status"] == "dead" for p in parts):
        return "dead", None
    if any(p["lean"] == "ahead" for p in parts):
        return "open", "ahead"
    if all(p["status"] == "dead" or p["lean"] == "behind" for p in parts):
        return "open", "behind"
    return "open", None


def _all_status(parts):
    """Status + lean for "every one of these holds", from the parts' own."""
    if any(p["status"] == "dead" for p in parts):
        return "dead", None
    if all(p["status"] == "done" for p in parts):
        return "done", None
    if any(p["lean"] == "behind" for p in parts):
        return "open", "behind"
    if all(p["status"] == "done" or p["lean"] == "ahead" for p in parts):
        return "open", "ahead"
    return "open", None



def _sixth_seed(season, fid):
    """Status + detail for "fid is the 6th seed": decided only once the regular
    season is over (points can always move); until then the detail says how the
    race for it stands today."""
    if _season_over(season):
        seeds = _league_seeds(season) or {}
        return ("done" if seeds.get(fid) == N_PLAYOFF else "dead"), None
    wins, _ = _totals(season, final_only=True)
    _, pf = _totals(season, final_only=False)
    order = sorted(wins, key=lambda f: (wins[f], pf[f]), reverse=True)
    if fid in order[:TOP_FIVE]:
        return "open", "In the top five today"
    rest = sorted(order[TOP_FIVE:], key=lambda f: pf[f], reverse=True)
    if rest[0] == fid:
        return "open", f"Holds it by {pf[fid] - pf[rest[1]]:.1f}"
    return "open", f"Behind by {pf[rest[0]] - pf[fid]:.1f}"


class Finishes:
    """The forecast's simulated seasons (lib.odds.simulate, observed one by
    one), for scoring the checklists: each box's chance is the share of
    simulated seasons in which it holds, and a tab's chance is the share in
    which the team reached its goal under the league's own seeding. Built from
    the same strength, seed and run count as the forecast table, the tab
    numbers are the table's numbers."""

    def __init__(self, season, strength, params=None, n=10000, seed=0, live=None):
        self.season = season
        base_res = {}
        for m in _reg_games(season):
            if _final(m):
                for f, a, b in ((m["home"], m["home_score"], m["away_score"]),
                                (m["away"], m["away_score"], m["home_score"])):
                    base_res[(m["week"], f)] = 1.0 if a > b else 0.5 if a == b else 0.0
        self.base_res = base_res
        self.reg = season.get("weeks_in_regular_season") or 14
        self.sims = []
        simulate(season, strength, params or Params(), n=n, seed=seed, live=live,
                 observe=self._observe)

    @classmethod
    def from_season(cls, season, params=None, n=4000, seed=0):
        """Simulate from the season's completed weeks, as lib.odds.forecast does."""
        p = params or Params()
        st = strengths(sorted(season.get("teams") or {}), team_scores(played_games(season)), p)
        return cls(season, st, p, n=n, seed=seed)

    def _observe(self, sim, res):
        own, wins, pf = {}, {}, {}
        for m in sim:
            if m["week"] > self.reg:
                continue
            h, a, hs, as_ = m["home"], m["away"], m["home_score"], m["away_score"]
            rh = 1.0 if hs > as_ else 0.5 if hs == as_ else 0.0
            for f, r, pts in ((h, rh, hs), (a, 1.0 - rh, as_)):
                wins[f] = wins.get(f, 0.0) + r
                pf[f] = pf.get(f, 0.0) + pts
                if (m["week"], f) not in self.base_res:
                    own[(m["week"], f)] = r
        self.sims.append({"res": own, "wins": wins, "pf": pf, "seeds": res["seeds"]})

    def result(self, sim, week, fid):
        return sim["res"].get((week, fid), self.base_res.get((week, fid)))

    def share(self, test):
        return sum(1 for sim in self.sims if test(sim)) / len(self.sims)

    def chance(self, c):
        """The share of simulated seasons in which condition `c` holds."""
        return self.share(lambda sim: _holds(self, c, sim))


def _holds(fin, c, sim):
    """Whether condition `c` holds in one simulated season (Finishes)."""
    if c.get("any"):
        return any(_holds(fin, p, sim) for p in c["any"])
    if c.get("all"):
        return all(_holds(fin, p, sim) for p in c["all"])
    if c.get("win"):
        return fin.result(sim, c["week"], c["win"]) == 1.0
    if c.get("pf_ahead"):
        pf = sim["pf"]
        return all(pf[c["pf_ahead"]] > pf[o] for o in c.get("of") or [])
    if c.get("top_five"):
        fids = c["top_five"] if isinstance(c["top_five"], list) else [c["top_five"]]
        return all(sim["seeds"][f] <= TOP_FIVE for f in fids)
    if c.get("sixth_seed"):
        return sim["seeds"][c["sixth_seed"]] == N_PLAYOFF
    if c.get("ahead"):
        w, pf = sim["wins"], sim["pf"]
        return (w[c["ahead"]], pf[c["ahead"]]) > (w[c["of"]], pf[c["of"]])
    weeks = list(c.get("weeks") or [])
    n = len(_games(fin.season, c["team"], weeks))
    total = sum(fin.result(sim, w, c["team"]) or 0.0 for w in weeks)
    return c.get("min_wins", 0) <= total <= c.get("max_wins", n)


def _game_keys(season, c):
    """The (week, home) keys of every game a condition depends on, or None if it
    depends on anything else (points, standings)."""
    if c.get("pf_ahead") or c.get("top_five") or c.get("ahead") or c.get("sixth_seed"):
        return None
    if c.get("any") or c.get("all"):
        keys = set()
        for part in c.get("any") or c.get("all"):
            k = _game_keys(season, part)
            if k is None:
                return None
            keys |= k
        return keys
    if c.get("win"):
        return {(w, m["home"]) for w, m in _games(season, c["win"], [c["week"]]).items()}
    return {(w, m["home"]) for w, m in _games(season, c["team"], c.get("weeks") or []).items()}


MAX_CHANCE_GAMES = 10


def condition_chance(season, c, win_prob=None, finishes=None):
    """The chance a condition ends up checked, or None when it can't be worked
    out. With Finishes: the share of the forecast's simulated seasons in which
    it holds (any condition). With just a win_prob function: game results only,
    every combination of the condition's undecided games weighted by win_prob
    and treated as independent."""
    if finishes is not None:
        return finishes.chance(c)
    if win_prob is None:
        return None
    keys = _game_keys(season, c)
    if keys is None:
        return None
    open_games = [m for m in _reg_games(season)
                  if (m["week"], m["home"]) in keys and not _final(m)]
    if len(open_games) > MAX_CHANCE_GAMES:
        return None
    total = 0.0
    for bits in product((0, 1), repeat=len(open_games)):
        weight, decided = 1.0, {}
        for m, away_wins in zip(open_games, bits):
            ph = win_prob(m["home"], m["away"])
            weight *= (1 - ph) if away_wins else ph
            g = {k: v for k, v in m.items() if k not in ("final", "played")}
            g["home_score"], g["away_score"] = (0.0, 1.0) if away_wins else (1.0, 0.0)
            decided[(m["week"], m["home"])] = g
        trial = dict(season, matchups=[decided.get((m.get("week"), m.get("home")), m)
                                       for m in season.get("matchups") or []])
        if _check(trial, c, None, None)["status"] == "done":
            total += weight
    return total


def check_condition(season, c, win_prob=None, finishes=None):
    """The condition with its status, lean, detail and (while it's open, given
    win_prob / finishes) `chance` filled in. An "any" or "all" whose parts are
    labeled also gets `kind` and `options`, each part with its own status,
    detail and chance."""
    out = _check(season, c, win_prob, finishes)
    chance = (condition_chance(season, c, win_prob, finishes)
              if out["status"] == "open" and (win_prob or finishes) else None)
    out["chance"] = None if chance is None else round(chance, 3)
    return out


def _check(season, c, win_prob, finishes):
    out = {"label": c.get("label") or "", "status": "open", "lean": None, "detail": None}
    for kind, combine in (("all", _all_status), ("any", _any_status)):
        if not c.get(kind):
            continue
        parts = [_check(season, p, None, None) for p in c[kind]]
        out["status"], out["lean"] = combine(parts)
        if out["status"] == "open":
            out["detail"] = next((p["detail"] for p in parts
                                  if p["status"] == "open" and p["detail"]), None)
        if all(p.get("label") for p in c[kind]):
            out["kind"], out["options"] = kind, []
            for p, r in zip(c[kind], parts):
                chance = (condition_chance(season, p, win_prob, finishes)
                          if (win_prob or finishes) and r["status"] == "open" else None)
                out["options"].append({"label": p["label"], "status": r["status"],
                                       "detail": r["detail"],
                                       "chance": None if chance is None else round(chance, 3)})
        return out
    if c.get("win"):
        g = _games(season, c["win"], [c["week"]]).get(c["week"])
        if g is None:
            return out
        state, wins = _result(g, c["win"])
        if state == "final":
            out["status"] = "done" if wins == 1.0 else "dead"
        elif state == "live":
            out["lean"] = "ahead" if wins == 1.0 else "behind"
        return out
    if c.get("pf_ahead"):
        out.update(_pf_ahead(season, c["pf_ahead"], list(c.get("of") or [])))
        return out
    if c.get("top_five"):
        fids = c["top_five"] if isinstance(c["top_five"], list) else [c["top_five"]]
        each = [_top_five(season, f) for f in fids]
        out["status"] = ("dead" if "dead" in each else
                         "done" if all(x == "done" for x in each) else "open")
        return out
    if c.get("sixth_seed"):
        out["status"], out["detail"] = _sixth_seed(season, c["sixth_seed"])
        return out
    if c.get("ahead"):
        out["status"], out["detail"] = _ahead(season, c["ahead"], c["of"])
        return out
    weeks = list(c.get("weeks") or [])
    results = [_result(m, c["team"]) for m in _games(season, c["team"], weeks).values()]
    lo = c.get("min_wins", 0)
    hi = c.get("max_wins", len(results))
    out["status"], out["lean"] = _wins_status(results, lo, hi)
    return out


# What a tab is for: whether a final seed reaches it, how the page phrases the
# chance, what the season-end line says either way, and the label for the
# chance left over after the routes ("any other way").
GOALS = {
    "playoffs": {
        "reached": lambda seed: seed <= N_PLAYOFF,
        "label": "to make the playoffs",
        "yes": "Made the playoffs.", "no": "Missed the playoffs.",
        "other": "Any other way: another combination of results, or a tiebreaker on points",
    },
    "bye": {
        "reached": lambda seed: seed <= 2,
        "label": "for a first-round bye",
        "yes": "Got a first-round bye.", "no": "No first-round bye.",
        "other": "On a tiebreaker: level on wins with a rival, ahead on points",
    },
    "avoid_sacko_bye": {
        "reached": lambda seed: seed not in SACKO_BYE_SEEDS,
        "label": "to stay out of the Sacko bye",
        "yes": "Stayed out of the Sacko bye.", "no": "Landed the Sacko bye.",
        "other": "Any other way: the 6th seed, or a tiebreaker on points",
    },
}

# Below this share, the "any other way" line isn't worth showing.
OTHER_MIN = 0.005


def _route_status(conds):
    done = sum(1 for c in conds if c["status"] == "done")
    if any(c["status"] == "dead" for c in conds):
        return "dead", done
    if conds and done == len(conds):
        return "in", done
    return "alive", done


def playoff_path(season, path, win_prob=None, finishes=None):
    """One team's tab, checked:

        {fid, title, nav, goal, goal_label, intro, footnote, in_text, out_text,
         final_text, status, final, chance, other, leak,
         routes: [{title, intro, status, done, total, chance, conditions}]}

    A path lists `routes` (or, as shorthand, one route's `conditions`). A route
    is "in" when every box is checked, "dead" once any box is dead. The tab is
    "in" once any route is in and "dead" once every route is dead and nothing
    else is left (`other`); otherwise "alive". Once the regular season is over,
    the actual seeding decides instead (`final`: True), by the path's `goal`.

    With Finishes: `chance` is the team's chance of its goal (the forecast's own
    number), each route's `chance` its share of that, counting each simulated
    season once, for the first route that gets the team there, and `other` the
    rest ({label, chance}), shown when it's at least OTHER_MIN. `leak` is the
    share where a route came through but the goal didn't (should be ~0: a route
    that leaks isn't a real route)."""
    goal = path.get("goal") or "playoffs"
    g = GOALS[goal]
    raw_routes = path.get("routes") or [{"conditions": path.get("conditions") or []}]
    routes = []
    for r in raw_routes:
        conds = [check_condition(season, c, win_prob, finishes) for c in r.get("conditions") or []]
        status, done = _route_status(conds)
        routes.append({"title": r.get("title") or "", "intro": r.get("intro") or "",
                       "status": status, "done": done, "total": len(conds),
                       "chance": None, "conditions": conds})
    chance = other = leak = None
    fid = path.get("fid")
    if finishes is not None and fid:
        reached = lambda sim: g["reached"](sim["seeds"][fid])
        claimed = [0] * len(routes)
        n_goal = n_other = n_leak = 0
        for sim in finishes.sims:
            hit = reached(sim)
            n_goal += hit
            first = next((i for i, r in enumerate(raw_routes)
                          if all(_holds(finishes, c, sim) for c in r.get("conditions") or [])),
                         None)
            if first is None:
                n_other += hit
            elif hit:
                claimed[first] += 1
            else:
                n_leak += 1
        n = len(finishes.sims)
        chance = round(n_goal / n, 3)
        for r, k in zip(routes, claimed):
            r["chance"] = round(k / n, 3)
        if n_other / n >= OTHER_MIN:
            other = {"label": path.get("other_label") or g["other"],
                     "chance": round(n_other / n, 3)}
        leak = round(n_leak / n, 3)
    final, final_text = False, None
    seeds = _league_seeds(season) if _season_over(season) else None
    if seeds and fid in seeds:
        final = True
        status = "in" if g["reached"](seeds[fid]) else "dead"
        final_text = g["yes"] if status == "in" else g["no"]
    elif any(r["status"] == "in" for r in routes):
        status = "in"
    elif all(r["status"] == "dead" for r in routes) and not other:
        status = "dead"
    else:
        status = "alive"
    return {"fid": fid, "title": path.get("title") or "",
            "nav": path.get("nav") or path.get("title") or "", "goal": goal,
            "goal_label": g["label"],
            "intro": path.get("intro") or "", "footnote": path.get("footnote") or "",
            "in_text": path.get("in_text") or "A route came through. He's in.",
            "out_text": path.get("out_text") or "The run is over.",
            "final_text": final_text, "status": status, "final": final,
            "chance": chance, "other": other, "leak": leak, "routes": routes}


def season_paths(season, paths_by_year, finishes=None):
    """The season's tabs (data/playoff_paths.yml), checked, and scored against
    `finishes` (the forecast's simulated seasons) when given. [] when none."""
    paths = (paths_by_year or {}).get(season["season"]) or []
    return [playoff_path(season, p, None, finishes) for p in paths]
