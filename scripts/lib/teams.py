"""Per-owner (franchise) profiles aggregated across every season.

Everything here is derived from the season data + franchise mapping: all-time
regular-season and playoff records, trophy case, season-by-season history, and
head-to-head vs every other owner. This only produces meaningful output for
seasons that have matchups (level 2).
"""

from .data import (name_of, short_name_of, season_trades_complete,
                   season_transactions_known, countable_matchups,
                   trade_asset_label)
from .standings import get_standings, provisional_standings
from .state import is_in_progress, state_of, state_at_least
from .overrides import co_champions, meaningless_keys, matchup_key
from .playoff_order import shiva_teams


def _blank(fid, franchises):
    return {
        "id": fid,
        "name": name_of(fid, franchises),
        "short": short_name_of(fid, franchises),
        "nickname": (franchises.get(fid) or {}).get("nickname", ""),
        "seasons": [],                                  # one entry per year played
        "reg": {"w": 0, "l": 0, "t": 0, "pf": 0.0, "pa": 0.0},
        "titles": 0.0, "runner_ups": 0, "thirds": 0, "berths": 0,
        "sackos": 0, "sacko_years": [],                 # dead-last finishes
        "champ_years": [],                              # list of (year, is_co)
        "trades": 0,                                    # trades participated in (a floor if not trades_known)
        "trades_known": True,                           # False if any season they played has undetailed trades
        "trade_log": [],                                # per-trade detail for the profile
        "transactions": 0,                              # waiver/FA moves (adds+drops) over known-tx seasons
        "tx_seasons": 0,                                # seasons played whose transactions are known
        "transactions_known": True,                     # False if any season they played has no tx data
        "tx_year": {},                                  # year -> moves, only for seasons with known tx data
        "keeper_log": [],                               # players kept, per season
        "h2h": {},                                      # opp id -> {w,l,t,pf,pa}
        "high_game": None,                              # best single-game score {score,year,week,opp}
        "low_game": None,                               # worst single-game score, same shape
    }


def _record_game(p, pts, opp_name, year, week):
    """Track a franchise's best/worst single-game score across all real games."""
    if pts is None:
        return
    g = {"score": round(pts, 1), "year": year, "week": week, "opp": opp_name}
    if p["high_game"] is None or g["score"] > p["high_game"]["score"]:
        p["high_game"] = g
    if p["low_game"] is None or g["score"] < p["low_game"]["score"]:
        p["low_game"] = g


def _apply_game(profiles, fid, opp, pts, opp_pts):
    rec = profiles[fid]["h2h"].setdefault(opp, {"w": 0, "l": 0, "t": 0, "pf": 0.0, "pa": 0.0})
    rec["pf"] += pts
    rec["pa"] += opp_pts
    if pts > opp_pts:
        rec["w"] += 1
    elif opp_pts > pts:
        rec["l"] += 1
    else:
        rec["t"] += 1


def compute_profiles(seasons, franchises, overrides=None, trade_seasons=None):
    """Return {franchise_id: profile}, richest first is up to the caller.

    Everything is gated on the season's lifecycle state (see lib/state):
      - standings / record / PF / head-to-head / trades / keepers: state >= season
        (a preseason/pre_draft/drafting season contributes nothing yet),
      - playoff berths: state >= playoffs (ESPN pre-fills seeds, so gate on state),
      - titles / runner-up / Sacko: state == complete.
    Trades are counted from `trade_seasons` (defaults to `seasons`)."""
    overrides = overrides or {}
    profiles = {}

    def prof(fid):
        if fid not in profiles:
            profiles[fid] = _blank(fid, franchises)
        return profiles[fid]

    for season in sorted(seasons, key=lambda s: s["season"], reverse=True):
        year = season["season"]
        # A season enters profiles only once it's live (>= season); preseason /
        # pre_draft / drafting contribute nothing yet.
        if not state_at_least(season, "season"):
            continue
        in_progress = is_in_progress(season)
        teams_map = season.get("teams", {})
        standings_rows = get_standings(season, franchises)
        if not standings_rows and in_progress:      # preseason: no games yet
            standings_rows = provisional_standings(season, franchises)
        rows = {r["id"]: r for r in standings_rows}
        co = set(co_champions(year, overrides))
        skip = meaningless_keys(season, overrides)
        team_count = len(rows)

        for fid, r in rows.items():
            p = prof(fid)
            p["seasons"].append({
                "year": year, "team": teams_map.get(fid) or r["name"],
                "finish": r["finish"], "record": r["record"],
                "pf": r["points_for"], "pa": r["points_against"],
                "team_count": team_count, "is_co": fid in co,
                "in_progress": in_progress,
            })
            p["reg"]["w"] += r["wins"]; p["reg"]["l"] += r["losses"]; p["reg"]["t"] += r["ties"]
            if r["points_for"] is not None:
                p["reg"]["pf"] += r["points_for"]; p["reg"]["pa"] += r["points_against"]
            # Titles / runner-up / third / Sacko are only awarded once complete.
            if state_of(season) == "complete":
                if fid in co:
                    p["titles"] += 0.5; p["champ_years"].append((year, True))
                elif not co and r["finish"] == 1:
                    p["titles"] += 1; p["champ_years"].append((year, False))
                elif r["finish"] == 2 and fid not in co:
                    p["runner_ups"] += 1
                elif r["finish"] == 3:
                    p["thirds"] += 1
                if r["finish"] == team_count:      # dead last = Sacko
                    p["sackos"] += 1; p["sacko_years"].append(year)

        in_playoffs = set()
        for m in countable_matchups(season):   # complete-week games only
            if matchup_key(m) in skip:      # meaningless consolation game
                continue
            h, a = m["home"], m["away"]
            hs, as_ = m["home_score"], m["away_score"]
            prof(h); prof(a)
            _apply_game(profiles, h, a, hs, as_)
            _apply_game(profiles, a, h, as_, hs)
            wk = m.get("week")
            _record_game(profiles[h], hs, short_name_of(a, franchises), year, wk)
            _record_game(profiles[a], as_, short_name_of(h, franchises), year, wk)
            if m.get("playoff"):
                in_playoffs.update((h, a))
        # A "playoff appearance" means the winners bracket (top seeds), and only
        # counts once the season has actually reached the playoffs — ESPN pre-fills
        # `playoff_teams` well before then, so gate on state, not its presence.
        # The teams come from the league's own seeding where it applies (ESPN's
        # list ignores the 6th-seed points rule).
        if state_at_least(season, "playoffs"):
            seeded = shiva_teams(season)
            for fid in (seeded if seeded is not None else in_playoffs):
                prof(fid)["berths"] += 1

    # Trades: counted from every season (finished OR in-progress), since a trade
    # is a complete event even mid-season. Every franchise on a trade gets credit;
    # complete trades also get a per-owner detail entry. ESPN scopes a trade's
    # contents to its participants, so a trade no cookie-holder was in lists only
    # its accepting team (credited) and carries no assets — it shows in that
    # owner's history as "Trade Accepted".
    #
    # Certainty is per owner: an undetailed trade is one no cookie-holder was in,
    # so a cookie-holder's count is exact even in an incomplete season. Everyone
    # else in a season with any undetailed trade is a floor (they might be a hidden
    # proposer), so trades_known=False for them.
    for season in sorted(trade_seasons if trade_seasons is not None else seasons,
                         key=lambda s: s["season"], reverse=True):
        year = season["season"]
        if not state_at_least(season, "season"):
            continue                      # no trades/keepers before the season is live
        teams_map = season.get("teams", {})
        played = {r["id"] for r in get_standings(season, franchises)}
        if not season_trades_complete(season):
            known_for = set(season.get("trades_known_for") or [])
            for fid in played:
                if fid not in known_for:
                    prof(fid)["trades_known"] = False

        # Waiver/FA activity: exact when the season was fetched (adds/drops are
        # league-wide). A known season adds to each player's move total and their
        # Tx/yr denominator; an unknown one just flags them as a floor so they
        # sit out the exact all-time transaction records.
        if season_transactions_known(season):
            txmap = season.get("transactions") or {}
            for fid in played:
                p = prof(fid)
                moves = (txmap.get(fid) or {}).get("moves", 0)
                p["tx_seasons"] += 1
                p["transactions"] += moves
                p["tx_year"][year] = moves      # 0 is a real value (played, no moves)
        else:
            for fid in played:
                prof(fid)["transactions_known"] = False
        for trade in season.get("trades") or []:
            members = trade.get("teams") or []
            assets = trade.get("assets") or []
            trade_complete = trade.get("complete", True)
            for fid in members:
                p = prof(fid)
                p["trades"] += 1
                if not trade_complete:
                    p["trade_log"].append({
                        "year": year, "week": trade.get("week") or 0,
                        "accepted": True, "got": [], "gave": [], "with": [],
                    })
                    continue
                others = [o for o in members if o != fid]
                p["trade_log"].append({
                    "year": year, "week": trade.get("week") or 0,
                    "got": [trade_asset_label(a) for a in assets if a.get("to") == fid],
                    "gave": [trade_asset_label(a) for a in assets if a.get("from") == fid],
                    "with": [{"id": o, "name": short_name_of(o, franchises),
                              "team": teams_map.get(o)} for o in others],
                })

        # Keepers: the player each team kept that season, and the round it cost.
        for k in season.get("keepers") or []:
            fid = k.get("fid")
            if fid:
                prof(fid)["keeper_log"].append({
                    "year": year, "round": k.get("round"), "player": k.get("player"),
                })

    for p in profiles.values():
        p["reg"]["pf"] = round(p["reg"]["pf"], 1)
        p["reg"]["pa"] = round(p["reg"]["pa"], 1)
        # An in-progress season counts toward record/PF and the season list, but
        # has no final placement yet — so it's left out of best/worst finish.
        finishes = [s["finish"] for s in p["seasons"] if not s.get("in_progress")]
        p["best_finish"] = min(finishes) if finishes else None
        p["worst_finish"] = max(finishes) if finishes else None
        p["avg_finish"] = round(sum(finishes) / len(finishes), 1) if finishes else None
        p["seasons_count"] = len(p["seasons"])
        # Transactions per year, over the seasons whose activity we actually have.
        p["tx_per_year"] = round(p["transactions"] / p["tx_seasons"], 1) if p["tx_seasons"] else 0.0
        # Tag each season row with that year's move count (None = no data → "—").
        for s in p["seasons"]:
            s["tx"] = p["tx_year"].get(s["year"])
        p["trade_log"].sort(key=lambda t: (t["year"], t["week"]), reverse=True)
        p["keeper_log"].sort(key=lambda k: (-k["year"], k["round"] or 0))
        p["reg"]["win_pct"] = win_pct(p["reg"]["w"], p["reg"]["l"], p["reg"]["t"])
        for rec in p["h2h"].values():
            rec["pf"] = round(rec["pf"], 1)
            rec["pa"] = round(rec["pa"], 1)

    return profiles


def empty_profile(fid, franchises):
    """A finalized, zero-stat profile for a franchise with no completed season
    yet — e.g. an owner who just took over a team in an in-progress season. Lets
    the owners index list them as an active member before they have a record."""
    p = _blank(fid, franchises)
    p.update(best_finish=None, worst_finish=None, avg_finish=None,
             seasons_count=0, tx_per_year=0.0)
    p["reg"]["win_pct"] = 0.0
    return p


def win_pct(w, l, t):
    games = w + l + t
    return (w + 0.5 * t) / games if games else 0.0


def rec_str(w, l, t):
    return f"{w}-{l}" + (f"-{t}" if t else "")


def fmt_titles(n):
    """Format a title count that may include half-titles: 0.5->'½', 2.5->'2½'."""
    whole = int(n)
    half = (n - whole) >= 0.5
    if whole == 0:
        return "½" if half else "0"
    return f"{whole}½" if half else str(whole)


def split_titles(champ_years):
    """(outright_years, co_years) from a profile's champ_years list of (year, is_co)."""
    outright = sorted(y for y, is_co in champ_years if not is_co)
    co = sorted(y for y, is_co in champ_years if is_co)
    return outright, co
