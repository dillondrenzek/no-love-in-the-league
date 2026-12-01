"""Playoff-path checklists: a team's list of results it needs (or that would lock
up its spot), hand-written in data/playoff_paths.yml and checked against the
scores.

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
kill it, None otherwise. Points races carry a `detail` ("Ahead by 45.3").

An "any" or "all" condition whose parts carry their own `label` also lists
them as `options` ({label, status, chance}) with its `kind`, so the page can
show each part on its own line. Given a Ratings model, an open part gets a
`chance` from the forecast's team ratings (see condition_chance).
"""

import math
import random
from itertools import product

from .data import game_final
from .odds import (Params, clinched_top, eliminated_top, complete_through,
                   played_games, strengths, team_scores)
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


class Ratings:
    """Chances for the checklists from the forecast's model (lib.odds.strengths,
    the same one its simulation plays out: each simulated season draws a team's
    level ~ N(mean, sd), then each remaining game's score ~ N(level, sigma)).
    The rest of the regular season is simulated once, `draws` times, and every
    box is scored against the same simulated finishes, so a box, its parts and a
    whole tab always agree with each other. Seeded, so a rebuild on the same
    data gives the same numbers."""

    DRAWS = 4000

    def __init__(self, season, params=None, seed=None, draws=None):
        self.season = season
        self.p = params or Params()
        self.st = strengths(sorted(season.get("teams") or {}),
                            team_scores(played_games(season)), self.p)
        self.seed = (season.get("season") or 0) * 100 + complete_through(season) \
            if seed is None else seed
        self.draws = draws or self.DRAWS
        self._sims = None

    def win_prob(self, a, b):
        """The chance team `a` outscores team `b` in one game."""
        (ma, sa), (mb, sb) = self.st[a], self.st[b]
        sd = math.sqrt(sa * sa + sb * sb + 2 * self.p.sigma ** 2)
        return 0.5 * (1 + math.erf((ma - mb) / (sd * math.sqrt(2))))

    def sims(self):
        """The simulated finishes: [{res: {(week, fid): 1 / 0.5 / 0},
        wins: {fid: total}, pf: {fid: total}, top5: {fid, ...}}]."""
        if self._sims is None:
            rng = random.Random(self.seed)
            games = _reg_games(self.season)
            done = [m for m in games if _final(m)]
            left = [m for m in games if not _final(m)]
            base_res, base_w, base_pf = {}, {}, {}
            for f in self.season.get("teams") or {}:
                base_w[f], base_pf[f] = 0.0, 0.0
            for m in done:
                for f, a, b in ((m["home"], m["home_score"], m["away_score"]),
                                (m["away"], m["away_score"], m["home_score"])):
                    r = 1.0 if a > b else 0.5 if a == b else 0.0
                    base_res[(m["week"], f)] = r
                    base_w[f] = base_w.get(f, 0.0) + r
                    base_pf[f] = base_pf.get(f, 0.0) + a
            teams = list(base_w)
            sigma = self.p.sigma
            out = []
            for _ in range(self.draws):
                level = {f: rng.gauss(*self.st[f]) for f in teams}
                res, wins, pf = dict(base_res), dict(base_w), dict(base_pf)
                for m in left:
                    h, a = m["home"], m["away"]
                    hs, as_ = rng.gauss(level[h], sigma), rng.gauss(level[a], sigma)
                    win = h if hs > as_ else a
                    lose = a if win == h else h
                    res[(m["week"], win)], res[(m["week"], lose)] = 1.0, 0.0
                    wins[win] += 1
                    pf[h] += hs
                    pf[a] += as_
                top5 = set(sorted(teams, key=lambda f: (wins[f], pf[f]),
                                  reverse=True)[:TOP_FIVE])
                out.append({"res": res, "wins": wins, "pf": pf, "top5": top5})
            self._sims = out
        return self._sims

    def chance(self, c):
        """The share of simulated finishes in which condition `c` holds."""
        sims = self.sims()
        return sum(1 for sim in sims if _holds(self.season, c, sim)) / len(sims)


def _holds(season, c, sim):
    """Whether condition `c` holds in one simulated finish (Ratings.sims)."""
    if c.get("any"):
        return any(_holds(season, p, sim) for p in c["any"])
    if c.get("all"):
        return all(_holds(season, p, sim) for p in c["all"])
    if c.get("win"):
        return sim["res"].get((c["week"], c["win"])) == 1.0
    if c.get("pf_ahead"):
        pf = sim["pf"]
        return all(pf[c["pf_ahead"]] > pf[o] for o in c.get("of") or [])
    if c.get("top_five"):
        fids = c["top_five"] if isinstance(c["top_five"], list) else [c["top_five"]]
        return all(f in sim["top5"] for f in fids)
    if c.get("ahead"):
        w, pf = sim["wins"], sim["pf"]
        return (w[c["ahead"]], pf[c["ahead"]]) > (w[c["of"]], pf[c["of"]])
    weeks = list(c.get("weeks") or [])
    n = len(_games(season, c["team"], weeks))
    total = sum(sim["res"].get((w, c["team"]), 0.0) for w in weeks)
    return c.get("min_wins", 0) <= total <= c.get("max_wins", n)


def _game_keys(season, c):
    """The (week, home) keys of every game a condition depends on, or None if it
    depends on anything else (points, standings)."""
    if c.get("pf_ahead") or c.get("top_five") or c.get("ahead"):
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


def condition_chance(season, c, win_prob=None, ratings=None):
    """The chance a condition ends up checked, or None when it can't be worked
    out. With a Ratings model: the share of its simulated finishes where the
    condition holds (any condition). With just a win_prob function: game
    results only, every combination of the condition's undecided games weighted
    by win_prob and treated as independent."""
    if ratings is not None:
        return ratings.chance(c)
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


def check_condition(season, c, win_prob=None, ratings=None):
    """The condition with its status, lean, detail and (while it's open, given
    win_prob / ratings) `chance` filled in. An "any" or "all" whose parts are
    labeled also gets `kind` and `options`, each part with its own status,
    detail and chance."""
    out = _check(season, c, win_prob, ratings)
    chance = (condition_chance(season, c, win_prob, ratings)
              if out["status"] == "open" and (win_prob or ratings) else None)
    out["chance"] = None if chance is None else round(chance, 3)
    return out


def _check(season, c, win_prob, ratings):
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
                chance = (condition_chance(season, p, win_prob, ratings)
                          if (win_prob or ratings) and r["status"] == "open" else None)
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
    if c.get("ahead"):
        out["status"], out["detail"] = _ahead(season, c["ahead"], c["of"])
        return out
    weeks = list(c.get("weeks") or [])
    results = [_result(m, c["team"]) for m in _games(season, c["team"], weeks).values()]
    lo = c.get("min_wins", 0)
    hi = c.get("max_wins", len(results))
    out["status"], out["lean"] = _wins_status(results, lo, hi)
    return out


# What a checklist is for, how the final seeding settles it once the regular
# season is over, and what the tab says then.
GOALS = {
    "playoffs": (lambda seed: seed <= N_PLAYOFF,
                 "Made the playoffs.", "Missed the playoffs."),
    "bye": (lambda seed: seed <= 2,
            "Got a first-round bye.", "No first-round bye."),
    "avoid_sacko_bye": (lambda seed: seed not in SACKO_BYE_SEEDS,
                        "Stayed out of the Sacko bye.", "Landed the Sacko bye."),
}


def playoff_path(season, path, win_prob=None, ratings=None):
    """One checklist, checked: {fid, title, nav, goal, intro, footnote, in_text,
    out_text, final_text, status, final, chance, done, total, conditions}.
    `chance` is the chance of checking every box (Ratings), while it's open.

    Overall `status` is "in" when every box is checked, "dead" as soon as any box
    is dead, otherwise "alive"; `in_text` / `out_text` say so on the page (a
    favorite's checklist can phrase a dead box as "not locked yet"). Once the
    regular season is over, the actual seeding decides instead (`final`: True)
    by the path's `goal` ("playoffs", "bye" or "avoid_sacko_bye"), whatever the
    boxes say, and `final_text` reports it."""
    conds = [check_condition(season, c, win_prob, ratings)
             for c in path.get("conditions") or []]
    done = sum(1 for c in conds if c["status"] == "done")
    goal = path.get("goal") or "playoffs"
    reached, yes_text, no_text = GOALS[goal]
    final, final_text = False, None
    seeds = _league_seeds(season) if _season_over(season) else None
    if seeds and path.get("fid") in seeds:
        final = True
        status = "in" if reached(seeds[path["fid"]]) else "dead"
        final_text = yes_text if status == "in" else no_text
    elif any(c["status"] == "dead" for c in conds):
        status = "dead"
    elif conds and done == len(conds):
        status = "in"
    else:
        status = "alive"
    chance = None
    if status == "alive" and ratings is not None:
        chance = round(ratings.chance({"all": path.get("conditions") or []}), 3)
    return {"fid": path.get("fid"), "title": path.get("title") or "",
            "nav": path.get("nav") or path.get("title") or "", "goal": goal,
            "intro": path.get("intro") or "", "footnote": path.get("footnote") or "",
            "in_text": path.get("in_text") or "Every box checked. He's in.",
            "out_text": path.get("out_text") or "The run is over.",
            "final_text": final_text, "status": status, "final": final, "chance": chance,
            "done": done, "total": len(conds), "conditions": conds}


def season_paths(season, paths_by_year):
    """The season's checklists (data/playoff_paths.yml), checked, with chances on
    each labeled part of an "any" / "all" box from the forecast's ratings.
    [] when none."""
    paths = (paths_by_year or {}).get(season["season"]) or []
    if not paths:
        return []
    ratings = Ratings(season) if len(season.get("teams") or {}) > 1 else None
    win_prob = ratings.win_prob if ratings else None
    return [playoff_path(season, p, win_prob, ratings) for p in paths]
