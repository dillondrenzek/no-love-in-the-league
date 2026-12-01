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
    {"label", "any": [condition, ...]}                at least one of these holds
                                                      (no labels needed inside)

and comes back with a `status`: "done" (decided in our favor), "dead" (decided
against), or "open" (still to be decided). An open condition also gets a
`lean`: "ahead" if the current scores would check the box, "behind" if they'd
kill it, None otherwise. Points races carry a `detail` ("Ahead by 45.3").
"""

from .data import game_final
from .odds import clinched_top, eliminated_top, complete_through
from .playoff_order import _league_seeds

TOP_FIVE = 5
N_PLAYOFF = 6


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


def _pf_ahead(season, team, others):
    """A points race: decided once every regular-season game is final; until
    then it leans on the current totals, live scores included."""
    _, pf = _totals(season, final_only=False)
    rival = max(others, key=lambda f: pf.get(f, 0.0))
    gap = round(pf.get(team, 0.0) - pf.get(rival, 0.0), 1)
    out = {"detail": f"Ahead by {gap:.1f}" if gap > 0 else
           f"Behind by {-gap:.1f}" if gap < 0 else "Dead even"}
    if _season_over(season):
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


def check_condition(season, c):
    """The condition with its status, lean and detail filled in."""
    out = {"label": c.get("label") or "", "status": "open", "lean": None, "detail": None}
    if c.get("any"):
        parts = [check_condition(season, p) for p in c["any"]]
        out["status"], out["lean"] = _any_status(parts)
        if out["status"] == "open":
            out["detail"] = next((p["detail"] for p in parts
                                  if p["status"] == "open" and p["detail"]), None)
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
    weeks = list(c.get("weeks") or [])
    results = [_result(m, c["team"]) for m in _games(season, c["team"], weeks).values()]
    lo = c.get("min_wins", 0)
    hi = c.get("max_wins", len(results))
    out["status"], out["lean"] = _wins_status(results, lo, hi)
    return out


def playoff_path(season, path):
    """One checklist, checked: {fid, title, nav, intro, footnote, in_text,
    out_text, status, final, done, total, conditions}.

    Overall `status` is "in" when every box is checked, "dead" as soon as any box
    is dead, otherwise "alive"; `in_text` / `out_text` say so on the page (a
    favorite's checklist can phrase a dead box as "not locked yet"). Once the
    regular season is over, the actual seeding decides instead (`final`: True):
    "in" for a top-six seed, "dead" otherwise, whatever the boxes say."""
    conds = [check_condition(season, c) for c in path.get("conditions") or []]
    done = sum(1 for c in conds if c["status"] == "done")
    final = False
    seeds = _league_seeds(season) if _season_over(season) else None
    if seeds and path.get("fid") in seeds:
        final = True
        status = "in" if seeds[path["fid"]] <= N_PLAYOFF else "dead"
    elif any(c["status"] == "dead" for c in conds):
        status = "dead"
    elif conds and done == len(conds):
        status = "in"
    else:
        status = "alive"
    return {"fid": path.get("fid"), "title": path.get("title") or "",
            "nav": path.get("nav") or path.get("title") or "",
            "intro": path.get("intro") or "", "footnote": path.get("footnote") or "",
            "in_text": path.get("in_text") or "Every box checked. He's in.",
            "out_text": path.get("out_text") or "The run is over.",
            "status": status, "final": final,
            "done": done, "total": len(conds), "conditions": conds}


def season_paths(season, paths_by_year):
    """The season's checklists (data/playoff_paths.yml), checked. [] when none."""
    return [playoff_path(season, p) for p in (paths_by_year or {}).get(season["season"]) or []]
