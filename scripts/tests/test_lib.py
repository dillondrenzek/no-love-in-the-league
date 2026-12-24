#!/usr/bin/env python3
"""Tests for the compute functions in scripts/lib.

Plain asserts, no test framework needed (keeps dependencies to just PyYAML).
Run from the repo root:

    .venv/bin/python scripts/tests/test_lib.py

Uses small in-memory fixtures so it never touches the real data files.
"""

import sys
import yaml
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.standings import (get_standings, record_string, parse_record,
                           has_points, win_pct, pct_string)
from lib.records import compute_records
from lib.teams import compute_profiles, rec_str, fmt_titles


# --- Explicit-standings season (the ESPN-import shape, no scores) ------------

def explicit_season(year=2025):
    return {
        "season": year,
        "standings": [
            {"finish": 1, "team": "Alpha", "record": "12-2-0"},
            {"finish": 2, "team": "Bravo", "record": "9-5-0"},
            {"finish": 3, "team": "Charlie", "record": "7-6-1"},
            {"finish": 4, "team": "Delta", "record": "1-13-0"},
        ],
    }


# --- Matchup season (scores present) ----------------------------------------

def matchup_season(year=2025):
    return {
        "season": year,
        "weeks_in_regular_season": 2,
        "teams": {"a": "Alpha Cats", "b": "Bravo Dogs", "c": "Charlie Birds", "d": "Delta Fish"},
        "matchups": [
            {"week": 1, "home": "a", "away": "b", "home_score": 100.0, "away_score": 90.0},
            {"week": 1, "home": "c", "away": "d", "home_score": 80.0, "away_score": 120.0},
            {"week": 2, "home": "a", "away": "c", "home_score": 110.0, "away_score": 70.0},
            {"week": 2, "home": "b", "away": "d", "home_score": 95.0, "away_score": 95.0},
            {"week": 3, "home": "d", "away": "a", "home_score": 200.0, "away_score": 60.0,
             "playoff": True},
        ],
    }


def test_trade_counts_and_most_trades_record():
    from lib.teams import compute_profiles
    s = matchup_season(2025)
    # Trades with no `complete: false` flag are treated as fully detailed; every
    # listed participant gets credit.
    s["trades"] = [
        {"week": 3, "teams": ["a", "b"], "assets": []},
        {"week": 5, "teams": ["a", "c"], "assets": []},
    ]
    profiles = compute_profiles([s], {})
    assert profiles["a"]["trades"] == 2          # participated in two trades
    assert profiles["a"]["trades_known"] is True # all their seasons fully detailed
    assert len(profiles["a"]["trade_log"]) == 2  # ...with a detail entry each
    assert profiles["b"]["trades"] == 1
    assert profiles["c"]["trades"] == 1
    assert profiles["d"]["trades"] == 0

    recs = {r["category"]: r for r in compute_records([s], {})}
    assert recs["Most Trades"]["value"] == "2"


def test_profile_high_low_single_game_scores():
    from lib.teams import compute_profiles
    s = matchup_season(2025)   # a scores 100 (wk1), 110 (wk2), 60 (wk3 playoff)
    profiles = compute_profiles([s], {})
    hi, lo = profiles["a"]["high_game"], profiles["a"]["low_game"]
    assert hi["score"] == 110.0 and hi["year"] == 2025 and hi["week"] == 2
    assert lo["score"] == 60.0 and lo["week"] == 3          # playoff games count
    # d's blowout win is its high; its tie its low.
    assert profiles["d"]["high_game"]["score"] == 200.0
    assert profiles["d"]["low_game"]["score"] == 95.0
    # A franchise with no games has no high/low (None, not an error).
    from lib.teams import empty_profile
    assert empty_profile("z", {})["high_game"] is None


def test_in_progress_season_trades_still_count():
    from lib.teams import compute_profiles
    done = matchup_season(2025)                       # finished, no trades
    live = {"season": 2026, "state": "season",
            "teams": {"a": "A", "b": "B"}, "matchups": [],
            "trades": [{"id": "x", "week": 1, "teams": ["a", "b"],
                        "assets": [{"from": "a", "to": "b", "label": "Player"}]}]}
    # Standings/records come from finished seasons; trades from both.
    profiles = compute_profiles([done], {}, trade_seasons=[done, live])
    assert profiles["a"]["trades"] == 1 and profiles["b"]["trades"] == 1  # 2026 counts
    assert profiles["a"]["seasons_count"] == 1        # but 2026 adds no season row
    assert profiles["a"]["trade_log"][0]["year"] == 2026
    recs = {r["category"]: r for r in compute_records([done], {}, live_seasons=[done, live])}
    assert recs["Most Trades"]["value"] == "1"


def test_in_progress_season_can_break_scoring_records():
    done = matchup_season(2025)                       # top week 200, top season 215 (d)
    live = {"season": 2026, "state": "season",
            "teams": {"a": "Alpha Cats", "b": "Bravo Dogs", "c": "C", "d": "D"},
            "matchups": [
                # Week 1 complete: a record-setting 250 and a 240-point blowout.
                {"week": 1, "home": "a", "away": "b", "home_score": 250.0, "away_score": 10.0},
                {"week": 1, "home": "c", "away": "d", "home_score": 90.0, "away_score": 80.0},
                # Week 2 still live: its 300 mustn't count yet.
                {"week": 2, "home": "a", "away": "c", "home_score": 300.0, "away_score": 1.0,
                 "final": False},
                {"week": 2, "home": "b", "away": "d", "home_score": 50.0, "away_score": 60.0},
            ]}
    recs = {r["category"]: r for r in compute_records([done], {}, live_seasons=[done, live])}
    week = recs["Most Points in a Week"]
    assert (week["value"], week["season"], week["week"]) == ("250.00", 2026, 1)
    assert recs["Biggest Blowout"]["value"] == "240.00"
    assert recs["Fewest Points in a Week"]["value"] == "10.00"
    # The live running total (250 thru Wk 1) already tops 2025's 215, and says so.
    season = recs["Most Points in a Season"]
    assert (season["value"], season["season"], season["sub_value"]) == ("250.00", 2026, "thru Wk 1")
    finished = [L for L in season["leaders"] if L["season"] == 2025]
    assert finished and all(L["sub_value"] is None for L in finished)
    # Season win-loss records are only settled at season's end: a 1-0 start
    # (a 1.000 pct) mustn't top Best Regular-Season Record.
    for cat in ("Best Regular-Season Record", "Worst Regular-Season Record"):
        assert all(L["season"] != 2026 for L in recs[cat]["leaders"])
    # Without a live pool, nothing from 2026 appears.
    recs = {r["category"]: r for r in compute_records([done], {})}
    assert recs["Most Points in a Week"]["value"] == "200.00"


def test_keeper_history_across_seasons():
    from lib.teams import compute_profiles
    done = matchup_season(2025)
    done["keepers"] = [{"fid": "a", "round": 2, "player": "RB X"},
                       {"fid": "b", "round": 13, "player": "WR Y"}]
    live = {"season": 2026, "state": "season", "teams": {"a": "A"},
            "matchups": [], "keepers": [{"fid": "a", "round": 5, "player": "QB Z"}]}
    profiles = compute_profiles([done], {}, trade_seasons=[done, live])
    a = profiles["a"]["keeper_log"]
    assert [k["year"] for k in a] == [2026, 2025]        # newest first, in-progress counts
    assert profiles["b"]["keeper_log"][0]["player"] == "WR Y"


def test_incomplete_trades_credit_and_log_accepted():
    from lib.teams import compute_profiles
    s = matchup_season(2025)
    s["trades_complete"] = False        # importer couldn't detail every trade
    s["trades"] = [
        {"week": 3, "teams": ["a", "b"],
         "assets": [{"from": "a", "to": "b", "label": "RB X"}]},        # complete
        {"week": 6, "teams": ["c"], "assets": [], "complete": False},   # c accepted; hidden proposer
    ]
    profiles = compute_profiles([s], {})
    # No cookie tied to a franchise -> everyone who played is a floor.
    for fid in ("a", "b", "c", "d"):
        assert profiles[fid]["trades_known"] is False
    # Counts credit every listed participant, including the accepting team.
    assert profiles["a"]["trades"] == 1
    assert profiles["c"]["trades"] == 1
    # The accepted-but-undetailed trade still shows in c's history as a bare
    # "Trade Accepted" entry (no parties, no flow).
    assert len(profiles["c"]["trade_log"]) == 1
    acc = profiles["c"]["trade_log"][0]
    assert acc["accepted"] is True and acc["with"] == [] and acc["got"] == []
    # The detailed trade logs a full entry, not an accepted stub.
    assert len(profiles["a"]["trade_log"]) == 1
    assert profiles["a"]["trade_log"][0].get("accepted") is not True
    # "Most Trades" shows even while a season is incomplete — a plain count over
    # the trades we can see (partial data is fine; owners can fix it by sharing).
    recs = {r["category"]: r for r in compute_records([s], {})}
    assert "Most Trades" in recs
    assert recs["Most Trades"]["value"] == "1"


def test_transactions_aggregate_and_records():
    from lib.teams import compute_profiles
    s = matchup_season(2025)
    s["transactions_known"] = True
    s["transactions"] = {
        "a": {"adds": 5, "drops": 4, "moves": 9},
        "b": {"adds": 1, "drops": 1, "moves": 2},
        "c": {"adds": 0, "drops": 0, "moves": 0},
        # d omitted: played a known season with zero moves -> counts as 0, exact.
    }
    profiles = compute_profiles([s], {})
    assert profiles["a"]["transactions"] == 9      # moves = adds + drops
    assert profiles["a"]["tx_seasons"] == 1
    assert profiles["a"]["tx_per_year"] == 9.0
    assert profiles["d"]["transactions"] == 0 and profiles["d"]["transactions_known"] is True
    recs = {r["category"]: r for r in compute_records([s], {})}
    assert recs["Most Transactions"]["value"] == "9"
    assert recs["Most Transactions"]["holder"] == "a"   # owner_id is None w/o a franchise map
    assert "Fewest Transactions" not in recs


def test_transactions_tx_per_year_averages_over_known_seasons():
    from lib.teams import compute_profiles
    s1 = matchup_season(2024); s1["transactions_known"] = True
    s1["transactions"] = {"a": {"adds": 6, "drops": 4, "moves": 10}}
    s2 = matchup_season(2025); s2["transactions_known"] = True
    s2["transactions"] = {"a": {"adds": 3, "drops": 1, "moves": 4}}
    profiles = compute_profiles([s1, s2], {})
    assert profiles["a"]["transactions"] == 14
    assert profiles["a"]["tx_seasons"] == 2
    assert profiles["a"]["tx_per_year"] == 7.0     # 14 moves / 2 known seasons


def test_transactions_records_rank_over_available_years():
    from lib.teams import compute_profiles
    known = matchup_season(2025); known["transactions_known"] = True
    known["transactions"] = {"a": {"adds": 2, "drops": 1, "moves": 3},
                             "b": {"adds": 8, "drops": 8, "moves": 16}}
    old = matchup_season(2014)                     # no tx data (pre-2018 baseline)
    profiles = compute_profiles([known, old], {})
    # The unknown pre-2018 season doesn't feed the rate or the record.
    assert profiles["a"]["tx_seasons"] == 1 and profiles["a"]["tx_per_year"] == 3.0
    # Records rank everyone with known data, even though all played an unknown year.
    recs = {r["category"]: r for r in compute_records([known, old], {})}
    assert recs["Most Transactions"]["holder"] == "b" and recs["Most Transactions"]["value"] == "16"
    assert "Fewest Transactions" not in recs


def test_most_transactions_in_a_season_record_and_sections():
    from lib.records import SEC_MOVES, SEC_STANDINGS, SEC_SCORING, SEC_TITLES
    s1 = matchup_season(2024); s1["transactions_known"] = True
    s1["transactions"] = {"a": {"adds": 5, "drops": 4, "moves": 9}}
    s2 = matchup_season(2025); s2["transactions_known"] = True
    s2["transactions"] = {"a": {"adds": 10, "drops": 8, "moves": 18},   # single-season high
                          "b": {"adds": 2, "drops": 2, "moves": 4}}
    recs = {r["category"]: r for r in compute_records([s1, s2], {})}
    hi = recs["Most Transactions in a Season"]
    assert hi["value"] == "18" and hi["holder"] == "a" and hi["season"] == 2025
    # Every record is tagged with one of the three known sections.
    valid = {SEC_MOVES, SEC_STANDINGS, SEC_SCORING, SEC_TITLES}
    assert all(r["section"] in valid for r in recs.values())
    assert hi["section"] == SEC_MOVES


def test_context_standings_moves_and_bests():
    from lib.context import standings_snapshot, recent_moves, league_bests
    s = matchup_season(2025)     # complete season
    s["trades"] = [{"week": 3, "teams": ["a", "b"], "assets": [
        {"from": "a", "to": "b", "label": "Player X"},
        {"from": "b", "to": "a", "label": "pick 5"}]}]
    s["rosters"] = {"a": [{"player": "Waiver Guy", "via": "add", "week": 4, "waiver": True},
                          {"player": "Drafted", "via": "draft", "round": 1}]}
    snap = standings_snapshot(s, {})
    assert snap and snap[0]["rank"] == 1 and snap[0]["record"]
    mv = recent_moves(s, {}, 3, 4)
    assert any("Player X" in t["detail"] for t in mv["trades"])
    assert mv["adds"] and mv["adds"][0]["player"] == "Waiver Guy"
    # A window that excludes both should come back empty.
    empty = recent_moves(s, {}, 6, 8)
    assert empty["trades"] == [] and empty["adds"] == []
    bests = league_bests([
        {"category": "Most Points in a Week", "value": "184.90", "holder": "Jack", "season": 2020},
        {"category": "Most Championships", "value": "3", "holder": "Henry"}])
    cats = [b["category"] for b in bests]
    assert "Most Points in a Week" in cats and "Most Championships" not in cats


def test_build_rosters_union_dedup_and_via():
    from import_espn import build_rosters
    # "Apollo" sorts before "Zeus" alphabetically but was drafted much later —
    # lets us prove draft picks are ordered by draft order, not by name.
    draft = [{"team_id": 1, "player_name": "Zeus", "player_id": 11, "round": 1, "overall_pick": 1},
             {"team_id": 1, "player_name": "Apollo", "player_id": 10, "round": 6, "overall_pick": 61},
             {"team_id": 2, "player_name": "CMC", "player_id": 12, "round": 1, "overall_pick": 2}]
    tx = [{"team_id": 1, "player_name": "Streamer", "player_id": 20,
           "action": "ADD", "scoring_period": 3, "type": "WAIVER"},
          {"team_id": 1, "player_name": "Apollo", "player_id": 10,
           "action": "DROP", "scoring_period": 8},              # drops ignored
          {"team_id": 2, "player_name": "FA Guy", "player_id": 21,
           "action": "ADD", "scoring_period": 2, "type": "FREEAGENT"}]
    # Trades already carry franchise ids in from/to (build_trades output).
    trades = [{"week": 4, "teams": ["jack", "zach"],
               "assets": [{"from": "zach", "to": "jack", "label": "Trade Star"},
                          {"from": "jack", "to": "zach", "label": "pick 18"}]}]
    out = build_rosters(draft, tx, trades, {1: "jack", 2: "zach"})

    jack = {e["player"]: e for e in out["jack"]}
    assert jack["Zeus"]["via"] == "draft" and jack["Zeus"]["round"] == 1
    assert jack["Streamer"]["via"] == "add" and jack["Streamer"]["waiver"] is True
    assert jack["Trade Star"]["via"] == "trade" and jack["Trade Star"]["week"] == 4
    assert "pick 18" not in jack                    # draft-pick asset is not a roster player
    # Draft picks ordered by draft order (Zeus #1 before Apollo #61), then the
    # in-season arrivals; not alphabetical.
    assert [e["player"] for e in out["jack"] if e["via"] == "draft"] == ["Zeus", "Apollo"]
    assert out["jack"][0]["via"] == "draft"
    zach = {e["player"]: e for e in out["zach"]}
    assert zach["FA Guy"]["via"] == "add" and zach["FA Guy"]["waiver"] is False


def test_standings_snapshot_live_season_sorts_by_record_not_seed():
    from lib.context import standings_snapshot
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}, "c": {"name": "Cy"}}
    # In-progress season: final_standings holds the PRESEASON/seeded order (c,b,a),
    # but after week 1 the live table must reflect actual W-L, not the seed.
    season = {
        "season": 2026, "state": "season",
        "teams": {"a": "A", "b": "B", "c": "C"},
        "final_standings": ["c", "b", "a"],          # seeded order, not results
        "matchups": [
            {"week": 1, "home": "a", "away": "b", "home_score": 130.0,
             "away_score": 90.0, "played": True, "final": True},
            {"week": 1, "home": "c", "away": "a", "home_score": 80.0,   # bye-less 3-team toy
             "away_score": 100.0, "played": True, "final": True},
        ],
    }
    snap = standings_snapshot(season, fr)
    # Ana 2-0 must lead despite being seeded last; Cy 0-1 last despite seeded first.
    assert snap[0]["owner"] == "Ana" and snap[0]["record"] == "2-0"
    assert snap[-1]["owner"] == "Cy"

    # A tie counts as half a win: a 0-0-1 team outranks a 0-1 team.
    tie_season = {
        "season": 2026, "state": "season", "teams": {"a": "A", "b": "B"},
        "final_standings": ["a", "b"],
        "matchups": [
            {"week": 1, "home": "a", "away": "b", "home_score": 90.0,
             "away_score": 90.0, "played": True, "final": True},   # a: 0-0-1
            {"week": 2, "home": "a", "away": "b", "home_score": 80.0,
             "away_score": 120.0, "played": True, "final": True},  # a: 0-1-1, b: 1-0-1
        ],
    }
    # After wk2: B is 1-0-1, A is 0-1-1 — B leads. (Toy 2-team; checks tie weighting.)
    ts = standings_snapshot(tie_season, fr)
    assert ts[0]["owner"] == "Ben" and "-1" in ts[0]["record"]
    # A complete season keeps get_standings' authoritative final_standings order.
    done = dict(season, state="complete")
    assert [r["owner"] for r in standings_snapshot(done, fr)] == ["Cy", "Ben", "Ana"]


def test_week_superlatives_picks_single_league_bests():
    from lib.context import week_superlatives
    rc = {
        "a": {"bench_points": 45.0, "top": {"player": "Allen", "actual": 30.0}},
        "b": {"bench_points": 55.4, "top": {"player": "Williams", "actual": 39.1}},
        "c": {"bench_points": 20.0, "top": {"player": "Gibbs", "actual": 31.1}},
    }
    s = week_superlatives(rc)
    # Exactly one league-high each: Williams' 39.1 and B's 55.4 bench — not A's 45.
    assert s["best_player"]["player"] == "Williams" and s["best_player"]["fid"] == "b"
    assert s["bench_leader"]["fid"] == "b" and s["bench_leader"]["points"] == 55.4
    # No per-player data -> nothing claimed.
    assert week_superlatives({}) == {"best_player": None, "bench_leader": None}


def test_perceived_strength_ranks_by_projection():
    from lib.context import perceived_strength
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}, "c": {"name": "Cy"}}
    rosters_ctx = {
        "a": {"proj_total": 120.5},
        "b": {"proj_total": 141.2},
        "c": {"proj_total": None},        # no projection — excluded from the ranking
    }
    rank = perceived_strength(rosters_ctx, fr)
    assert [r["owner"] for r in rank] == ["Ben", "Ana"]
    assert rank[0]["rank"] == 1 and rank[0]["proj_total"] == 141.2


def test_team_form_streaks_and_last_week():
    from lib.context import team_form
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}}
    # Two complete regular-season weeks; Ana wins both, Ben loses both.
    season = {"season": 2026, "teams": {"a": "A", "b": "B"}, "matchups": [
        {"week": 1, "home": "a", "away": "b", "home_score": 130.0, "away_score": 90.0,
         "played": True, "final": True},
        {"week": 2, "home": "b", "away": "a", "home_score": 100.0, "away_score": 150.0,
         "played": True, "final": True},
    ]}
    # Projection snapshot for week 2 so last_vs_proj computes.
    projections = {2: {"proj": {"a": 140.0, "b": 110.0}}}
    form = team_form(season, fr, upto_week=3, projections=projections)
    assert form["a"]["streak"] == "W2" and form["a"]["record"] == "2-0"
    assert form["b"]["streak"] == "L2"
    # Week 2 is the latest completed: Ana 150 (league high, +10 vs proj), Ben 100 (low).
    assert form["a"]["last_points"] == 150.0 and form["a"]["last_high"] is True
    assert form["a"]["last_vs_proj"] == 10.0
    assert form["b"]["last_low"] is True and form["b"]["last_vs_proj"] == -10.0
    # A future/early week with nothing complete before it yields empty form.
    assert team_form(season, fr, upto_week=1) == {}


def test_form_and_rankings_include_playoff_games():
    """Going into Week 16, streaks and the power ranking see Week 15's bracket
    games; a team on a bye keeps the numbers it had."""
    from lib.context import team_form
    from lib.power import _metrics_before, _order_at
    wk15 = {f"t{i:02d}": 100.0 for i in range(12)}
    wk15.update(t06=400.0, t11=1.0)                 # 6 seed blows out the 3; the 1 has a bye
    s = _playoff_season({15: wk15})
    before, after = team_form(s, {}, 15), team_form(s, {}, 16)
    n = int(before["t11"]["streak"][1:])
    assert before["t11"]["streak"] == after["t11"]["streak"] == f"W{n}"     # bye: unchanged
    assert after["t11"]["last_points"] is None and after["t06"]["last_high"]
    assert after["t06"]["streak"][0] == "W" and after["t09"]["streak"] == "L1"
    assert _metrics_before(s, 16)["t11"] == _metrics_before(s, 15)["t11"]
    assert _order_at(s, 16).index("t06") < _order_at(s, 15).index("t06")


def test_read_page_sections_recap_top_preview_bottom():
    import tempfile
    from lib.pages import read_preview, _read_page_section

    # New layout: recap gated on top, preview ungated at the very bottom.
    page = (
        "---\ntitle: Week 1\n---\n"
        "{% include sections/week_detail.html wk=wk %}\n\n"
        "{% if wk.state == \"complete\" %}\n<h2>The Recap</h2>\n\n"
        "<!-- Paste the agent's recap below. -->\n\n"
        "Jack torched the league for 166. Chaos reigns.\n\n"
        "### 🏆 Awards\n\n- **Team of the Week** — Gibbed\n{% endif %}\n\n"
        "<h2>The Preview</h2>\n\n"
        "<!-- Paste the preview below. python scripts/weekly_preview.py 2026 1 -->\n\n"
        "The wait is over. I've got Gibbed as the Lock.\n\n"
        "### 🔮 Picks\n\n- **Lock of the Week** — Gibbed for your pleasure\n"
    )
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "week-1.md"
        p.write_text(page, encoding="utf-8")
        # Preview (ungated, at bottom) reads to end of file.
        pv = read_preview(p)
        assert pv and "I've got Gibbed as the Lock" in pv and "Lock of the Week" in pv
        assert "Paste the preview" not in pv and "week_detail" not in pv
        assert "Team of the Week" not in pv          # recap didn't bleed in
        # Recap (gated) stops at {% endif %}, doesn't swallow the preview below it.
        rc = _read_page_section(p, "The Recap")
        assert rc and "torched the league for 166" in rc and "Team of the Week" in rc
        assert "I've got Gibbed as the Lock" not in rc

    # A page still holding the placeholder yields None (no real preview yet).
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "week-2.md"
        p.write_text(page.replace(
            "The wait is over. I've got Gibbed as the Lock.\n\n### 🔮 Picks\n\n"
            "- **Lock of the Week** — Gibbed for your pleasure\n",
            "_Preview coming soon._\n"), encoding="utf-8")
        assert read_preview(p) is None
    assert read_preview(Path(d) / "missing.md") is None


def test_playoff_bracket_matches_final_standings():
    """Across every season and playoff format (6- and 8-team fields, 10- and
    12-team leagues), each captioned placement game must agree with the final
    standings: its winner finished exactly one seat ahead of its loser, and the
    Shiva/Sacko captions name the actual champion and last-place team. Advancement
    is driven by the real ESPN matchups, so the brackets can't contradict how the
    season finished."""
    import glob
    import yaml as _yaml
    from lib.playoffs import playoff_bracket
    files = sorted(glob.glob(str(Path(__file__).resolve().parents[2]
                                 / "data" / "seasons" / "*.yml")))
    checked = 0
    for p in files:
        season = _yaml.safe_load(Path(p).read_text())
        b = playoff_bracket(season, {})
        if b is None or season["state"] != "complete":      # nothing settled yet
            continue
        checked += 1
        fs = season["final_standings"]
        pos = {f: i for i, f in enumerate(fs)}
        labelled = [g for key in ("shiva", "sacko")
                    for rnd in b[key]["rounds"] for g in rnd["games"] if g.get("label")]
        for g in labelled:
            pw, pl = pos[g["winner_fid"]], pos[g["loser_fid"]]
            assert pw < pl and pl - pw == 1, (p, g["label"], pw + 1, pl + 1)
            if g["label"] == "Shiva":
                assert pw == 0, (p, "Shiva winner not champion")
            if g["label"] == "Sacko":
                assert pl == len(fs) - 1, (p, "Sacko loser not last")
        # Every season with a bracket at least crowns its champion.
        assert any(g["label"] == "Shiva" for g in labelled), (p, "no Shiva game")
    assert checked >= 10, f"expected many seasons, checked {checked}"


def test_team_logos_latest_and_on_scoreboard():
    from generate_owners import latest_logos
    from lib.weeks import week_summary

    seasons = [
        {"season": 2024, "team_logos": {"a": "old-a.svg", "b": "b.svg"}},
        {"season": 2025, "team_logos": {"a": "new-a.svg"}},   # a updated, b unchanged
    ]
    logos = latest_logos(seasons)
    assert logos["a"] == "new-a.svg" and logos["b"] == "b.svg"

    season = {"season": 2026, "teams": {"a": "A", "b": "B"},
              "team_logos": {"a": "a.svg", "b": "b.svg"},
              "matchups": [{"week": 1, "home": "a", "away": "b", "home_score": 100.0,
                            "away_score": 90.0, "played": True, "final": True}]}
    board = week_summary(season, 1, {"a": {"name": "A"}, "b": {"name": "B"}})["scoreboard"]
    assert board[0]["home_logo"] == "a.svg" and board[0]["away_logo"] == "b.svg"
    # No logo block -> blank, not an error.
    bare = dict(season); bare.pop("team_logos")
    board2 = week_summary(bare, 1, {"a": {"name": "A"}, "b": {"name": "B"}})["scoreboard"]
    assert board2[0]["home_logo"] == "" and board2[0]["away_logo"] == ""


def test_week_updated_at_from_season_import_stamp():
    import datetime as _dt
    from lib.weeks import week_summary, _fmt_updated
    # A UTC stamp formats to Pacific, date + time, no year — from a string...
    assert _fmt_updated("2026-09-24T22:45:00+00:00") == "Sep 24, 3:45 PM PDT"
    # ...and from a datetime, which is what YAML parses an ISO timestamp into.
    assert _fmt_updated(_dt.datetime(2026, 9, 24, 22, 45,
                                     tzinfo=_dt.timezone.utc)) == "Sep 24, 3:45 PM PDT"
    assert _fmt_updated(None) is None
    assert _fmt_updated("not-a-date") is None
    # week_summary surfaces the season's updated_at (formatted); absent -> None.
    season = {"season": 2026, "teams": {"a": "A", "b": "B"},
              "updated_at": "2026-09-24T22:45:00+00:00",
              "matchups": [{"week": 1, "home": "a", "away": "b", "home_score": 55.0,
                            "away_score": 40.0, "played": True, "final": False}]}
    wk = week_summary(season, 1, {"a": {"name": "A"}, "b": {"name": "B"}})
    assert wk["updated_at"] == "Sep 24, 3:45 PM PDT"
    season.pop("updated_at")
    assert week_summary(season, 1, {"a": {"name": "A"}, "b": {"name": "B"}})["updated_at"] is None


def test_injury_note_and_roster_wide_detection():
    from lib.context import _injury_note, week_roster_context
    # Out / IR / Doubtful are always unavailable, whatever their line.
    assert _injury_note("OUT", True, 0, 0) == "Out"
    assert _injury_note("INJURY_RESERVE", False, 0, None) == "IR"
    assert _injury_note("DOUBTFUL", True, 14.0, 0) == "Doubtful"
    # Questionable but projected or scoring -> treated as played, not flagged.
    assert _injury_note("QUESTIONABLE", True, 12.0, None) is None
    assert _injury_note("QUESTIONABLE", True, 0, 8.4) is None
    # Questionable and clearly didn't play -> flagged.
    assert _injury_note("QUESTIONABLE", False, 0, 0) == "Questionable"
    assert _injury_note("", True, 0, 0) is None          # no status -> nothing
    # A benched IR player (not a starter) is surfaced in `injured`.
    ctx = week_roster_context({"a": [
        {"player": "Star WR", "pos": "WR", "starter": False, "proj": 0.0,
         "actual": 0.0, "injury": "INJURY_RESERVE"},
        {"player": "QB1", "pos": "QB", "starter": True, "proj": 20.0, "actual": 18.0},
    ]})["a"]
    inj = {p["player"]: p["status"] for p in ctx["injured"]}
    assert inj == {"Star WR": "IR"}


def test_week_roster_context_shapes():
    from lib.context import week_roster_context
    week_rosters = {
        "jack": [
            {"player": "Josh Allen", "pos": "QB", "starter": True, "proj": 24.0, "actual": 9.1},
            {"player": "CMC", "pos": "RB", "starter": True, "proj": 18.0, "actual": 31.2},
            {"player": "Benchy", "pos": "WR", "starter": False, "proj": 8.0, "actual": 20.0},
        ],
    }
    # Preview shape: starters + totals, no top/bust.
    prev = week_roster_context(week_rosters, want_actual=False)["jack"]
    assert prev["proj_total"] == 42.0
    assert len(prev["starters"]) == 2
    assert "top" not in prev and "bust" not in prev

    # Recap shape: top scorer, biggest bust, bench points.
    rec = week_roster_context(week_rosters, want_actual=True)["jack"]
    assert rec["actual_total"] == 40.3
    assert rec["bench_points"] == 20.0
    assert rec["top"]["player"] == "CMC" and rec["top"]["actual"] == 31.2
    assert rec["bust"]["player"] == "Josh Allen" and rec["bust"]["proj"] == 24.0
    # Empty in, empty out.
    assert week_roster_context({}, want_actual=True) == {}


def test_week_roster_context_byes():
    from lib.context import week_roster_context
    wr = {"kev": [
        {"player": "McMillan", "pos": "WR", "starter": False, "proj": 0.0,
         "pro_team": "CAR", "bye_week": 5},
        # Started on bye, and ESPN's soft tag must not double-list him as hurt.
        {"player": "Rice", "pos": "WR", "starter": True, "proj": 0.0,
         "injury": "QUESTIONABLE", "pro_team": "KC", "bye_week": 5},
        {"player": "Stafford", "pos": "QB", "starter": True, "proj": 20.0,
         "pro_team": "LAR", "bye_week": 6},
        {"player": "Hurt", "pos": "RB", "starter": False, "proj": 0.0,
         "injury": "OUT", "pro_team": "NYG", "bye_week": 8},
        {"player": "Old", "pos": "TE", "starter": False, "proj": 3.0},  # pre-bye snapshot
    ]}
    e = week_roster_context(wr, week=5)["kev"]
    assert [(p["player"], p["starter"], p["pro_team"]) for p in e["on_bye"]] == \
        [("McMillan", False, "CAR"), ("Rice", True, "KC")]
    assert [p["player"] for p in e["bye_next"]] == ["Stafford"]
    assert [p["player"] for p in e["injured"]] == ["Hurt"]
    # No week -> no bye detection (and Rice reads as a plain injury again).
    plain = week_roster_context(wr)["kev"]
    assert plain["on_bye"] == [] and plain["bye_next"] == []
    assert {p["player"] for p in plain["injured"]} == {"Rice", "Hurt"}


def test_bye_watch():
    from lib.context import bye_watch
    fr = {"kev": {"name": "Kevin"}, "lexi": {"name": "Lexi"}, "jack": {"name": "Jack"}}
    ctx = {
        "kev": {"on_bye": [{"player": "McMillan", "pos": "WR", "pro_team": "CAR", "starter": False},
                           {"player": "Kelce", "pos": "TE", "pro_team": "KC", "starter": False}],
                "bye_next": [{"player": "Chase", "pos": "WR", "pro_team": "CIN"}]},
        "lexi": {"on_bye": [{"player": "Rice", "pos": "WR", "pro_team": "KC", "starter": True}],
                 "bye_next": []},
        "jack": {"on_bye": [], "bye_next": []},
    }
    w = bye_watch(ctx, fr)
    assert w["teams"] == ["CAR", "KC"] and w["next_teams"] == ["CIN"]
    assert w["starting"] == [{"owner": "Lexi", "player": "Rice", "pos": "WR", "pro_team": "KC"}]
    assert [(r["owner"], r["count"]) for r in w["hardest_hit"]] == [("Kevin", 2), ("Lexi", 1)]
    assert [(r["owner"], r["count"]) for r in w["next_hardest_hit"]] == [("Kevin", 1)]
    assert bye_watch({}, fr) == {"teams": [], "next_teams": [], "starting": [],
                                 "hardest_hit": [], "next_hardest_hit": []}

    from lib.context import bye_note, bye_watch_lines
    assert bye_note(ctx["kev"]) == "McMillan (WR, CAR), Kelce (TE, KC)"
    assert bye_note(ctx["lexi"]) == "STARTING (a zero unless swapped out): Rice (WR, KC)"
    assert bye_note(ctx["jack"]) is None
    lines = bye_watch_lines(w, 5)
    assert lines[0] == "Bye watch — Week 5 (NFL teams off: CAR, KC):"
    assert lines[1] == "- Kevin (2): McMillan (WR, CAR), Kelce (TE, KC)"
    assert any("STARTING a player on bye" in l and "Lexi — Rice (WR, KC)" in l for l in lines)
    assert "Week 6 (NFL teams off: CIN)" in lines[-2] and lines[-1] == "- Kevin (1): Chase (WR, CIN)"
    # Recap mode drops the who's-off-now block but keeps the bye starters.
    rec = bye_watch_lines(w, 5, this_week=False)
    assert not any(l.startswith("Bye watch") for l in rec)
    assert rec[0].startswith("- STARTING a player on bye")
    assert bye_watch_lines(bye_watch({}, fr), 5) == []


def test_nfl_window_labels():
    from lib.nfl_schedule import window_label, fmt_kickoff
    # Kickoffs are UTC; windows are judged on the Eastern clock (EDT in October).
    assert window_label("2026-10-09T00:15:00Z") == "Thursday night"      # Thu 8:15 PM ET
    assert window_label("2026-10-11T13:30:00Z") == "Sunday morning (international)"
    assert window_label("2026-10-11T17:00:00Z") == "Sunday early"
    assert window_label("2026-10-11T20:25:00Z") == "Sunday late"
    assert window_label("2026-10-12T00:20:00Z") == "Sunday night"        # Sun 8:20 PM ET
    assert window_label("2026-10-13T00:15:00Z") == "Monday night"
    assert window_label("2026-11-26T17:30:00Z") == "Thursday afternoon"  # Thanksgiving (EST)
    assert window_label("2026-12-19T21:30:00Z") == "Saturday"
    assert fmt_kickoff("2026-10-09T00:15:00Z") == "Thu 8:15 PM ET"


def _wk5_schedule():
    return [
        {"week": 5, "kickoff": "2026-10-13T00:15:00Z", "away": "BUF", "home": "LAR"},
        {"week": 5, "kickoff": "2026-10-09T00:15:00Z", "away": "TB", "home": "DAL"},
        {"week": 5, "kickoff": "2026-10-11T17:00:00Z", "away": "CHI", "home": "GB"},
        {"week": 5, "kickoff": "2026-10-11T17:00:00Z", "away": "NO", "home": "MIN"},
        {"week": 6, "kickoff": "2026-10-16T00:15:00Z", "away": "SEA", "home": "DEN"},
    ]


def test_nfl_week_windows_and_lineup_split():
    from lib.nfl_schedule import week_windows, team_windows, lineup_by_window
    w = week_windows(_wk5_schedule(), 5)
    assert [x["label"] for x in w] == ["Thursday night", "Sunday early", "Monday night"]
    assert team_windows(w)["NO"] == "Sunday early" and "SEA" not in team_windows(w)
    starters = [
        {"player": "Puka", "pos": "WR", "actual": 29.2, "proj": 18.1, "pro_team": "LAR"},
        {"player": "Bucky", "pos": "RB", "actual": 30.5, "proj": 14.0, "pro_team": "TB"},
        {"player": "Lamb", "pos": "WR", "actual": 1.9, "proj": 15.5, "pro_team": "DAL"},
        {"player": "Kamara", "pos": "RB", "actual": 1.6, "proj": 9.7, "pro_team": "no"},
        {"player": "Byed", "pos": "RB", "actual": None, "proj": 0.0, "pro_team": "KC"},
        {"player": "Old", "pos": "TE", "actual": 3.0, "proj": 3.0},     # pre-v0.4.4 snapshot
    ]
    rows = lineup_by_window(starters, w)
    assert [(r["window"], r["points"]) for r in rows] == \
        [("Thursday night", 32.4), ("Sunday early", 1.6), ("Monday night", 29.2)]
    assert [p["player"] for p in rows[0]["players"]] == ["Bucky", "Lamb"]   # best first
    proj = lineup_by_window(starters, w, value="proj")
    assert proj[0]["points"] == 29.5
    assert lineup_by_window(starters, []) == []


def test_nfl_matchup_flow():
    from lib.nfl_schedule import week_windows, matchup_flow, flow_lines
    w = week_windows(_wk5_schedule(), 5)
    row = lambda win, pts, who="X": {"window": win, "points": pts,
                                     "players": [{"player": who, "pos": "WR", "points": pts}]}
    # Home leads early, away wins it on Monday night.
    home = [row("Thursday night", 30.0), row("Sunday early", 60.0)]
    away = [row("Sunday early", 70.0), row("Monday night", 25.0, "Puka")]
    f = matchup_flow(home, away, w, winner="away")
    assert [(c["home_run"], c["away_run"]) for c in f["checkpoints"]] == \
        [(30.0, 0.0), (90.0, 70.0), (90.0, 95.0)]
    assert f["took_lead_for_good"] == "Monday night" and f["comeback"]
    assert not f["wire_to_wire"] and f["lead_changes"] == 1
    assert f["max_deficit"] == {"window": "Thursday night", "points": 30.0}
    assert f["entering_last"] == {"window": "Monday night", "home_run": 90.0, "away_run": 70.0}
    lines = flow_lines(f, "Kevin", "Jack", home, away)
    assert lines[-2].startswith("  Monday night: 90.0–95.0 — Jack +25.0 (Puka 25.0)")
    assert "COMEBACK — trailed 70.0–90.0 going into Monday night" in lines[-1]
    # Wire to wire for the home side.
    g = matchup_flow(home, [row("Monday night", 10.0)], w, winner="home")
    assert g["wire_to_wire"] and g["took_lead_for_good"] == "Thursday night"
    assert not g["comeback"] and g["max_deficit"] is None
    # A tie names no winner; nothing to flow without lineups.
    assert matchup_flow(home, away, w, winner=None)["took_lead_for_good"] is None
    assert matchup_flow([], [], w)["checkpoints"] == []


def test_nfl_spotlight_skips_crowded_slates():
    from lib.nfl_schedule import week_windows, lineup_by_window, spotlight, plan_line
    w = week_windows(_wk5_schedule(), 5)
    by = {"jack": lineup_by_window([{"player": "Puka", "pos": "WR", "actual": 29.2,
                                     "proj": 18.1, "pro_team": "LAR"},
                                    {"player": "G", "pos": "QB", "actual": 20.0,
                                     "proj": 20.0, "pro_team": "GB"}], w),
          "kev": lineup_by_window([{"player": "Stafford", "pos": "QB", "actual": 30.2,
                                    "proj": 20.2, "pro_team": "LAR"}], w)}
    spot = spotlight(by, w, lambda f: f.title())
    assert [s["window"] for s in spot] == ["Monday night"]          # no Sunday slate
    assert [(p["owner"], p["player"]) for p in spot[0]["players"]] == \
        [("Kev", "Stafford"), ("Jack", "Puka")]
    assert plan_line(by["jack"]) == "Sunday early 1 starter (20.0 proj) · Monday night: Puka 29.2"


def test_nfl_schedule_import_roundtrip():
    import tempfile
    from import_espn import build_nfl_schedule, write_nfl_schedule
    from lib.data import load_nfl_schedule
    game = {"id": 7, "date": 1760314500000, "awayProTeamId": 2, "homeProTeamId": 18}
    data = {"settings": {"proTeams": [
        {"id": 2, "abbrev": "Buf", "proGamesByScoringPeriod": {"5": [game]}},
        {"id": 18, "abbrev": "NO", "proGamesByScoringPeriod": {"5": [game]}},  # same game twice
        {"id": 0, "abbrev": "FA"},
    ]}}
    games = build_nfl_schedule(data)
    assert games == [{"week": 5, "kickoff": "2025-10-13T00:15:00Z", "away": "BUF", "home": "NO"}]
    with tempfile.TemporaryDirectory() as d:
        write_nfl_schedule(games, 2026, out_dir=Path(d) / "nfl_schedule")
        # 'NO' must survive YAML as a string, not the boolean False.
        assert load_nfl_schedule(2026, data_dir=d) == games
        assert load_nfl_schedule(2025, data_dir=d) == []
    assert write_nfl_schedule([], 2026) is None


def test_snapshot_rosters_backfills_missing_and_refreshes_current():
    import tempfile
    from import_espn import snapshot_rosters, write_week_rosters
    from lib.data import load_week_rosters

    team_rows = [{"team_id": 1, "manager_id": "{SWID-A}", "team_name": "A"}]
    fr = {"aaa": {"espn_swid": "{SWID-A}"}}

    def rows(pts):
        return [{"team_id": 1, "manager_id": "{SWID-A}", "player_name": "P",
                 "position": "QB", "starter": True, "projected": 10.0, "actual": pts}]

    class FakeLeague:
        def __init__(self): self.calls = []
        def rosters(self, week=None):
            self.calls.append(week)
            return rows(50.0 + week)        # distinct actual per week

    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "rosters"          # loader reads <data_dir>/rosters/
        # Week 1 already captured (final) — must be left untouched.
        write_week_rosters(rows(99.0), 1, 2026, team_rows, out_dir=out)
        lg = FakeLeague()
        # Current week is 3; its rows are passed in (already fetched for projections).
        snapshot_rosters(lg, 2026, team_rows, current_week=3,
                         current_rows=rows(77.0), out_dir=out)
        # Week 2 was missing -> back-filled via lg.rosters(week=2); week 1 skipped;
        # week 3 written from current_rows (no fetch).
        assert lg.calls == [2]
        assert load_week_rosters(2026, 1, fr, data_dir=d)["aaa"][0]["actual"] == 99.0
        assert load_week_rosters(2026, 2, fr, data_dir=d)["aaa"][0]["actual"] == 52.0
        assert load_week_rosters(2026, 3, fr, data_dir=d)["aaa"][0]["actual"] == 77.0


def test_write_and_load_week_rosters_roundtrip():
    import tempfile
    from import_espn import write_week_rosters
    from lib.data import load_week_rosters

    rows = [
        {"team_id": 1, "manager_id": "{SWID-A}", "player_name": "Josh Allen",
         "position": "QB", "starter": True, "projected": 24.0, "actual": 9.1},
        {"team_id": 1, "manager_id": "{SWID-A}", "player_name": "Benchy",
         "position": "WR", "starter": False, "projected": 8.0, "actual": 20.0},
        {"team_id": 2, "manager_id": "{SWID-B}", "player_name": "CMC",
         "position": "RB", "starter": True, "projected": 18.0, "actual": 31.2,
         "pro_team": "SF", "bye_week": 8},      # client v0.4.4+ fields
    ]
    team_rows = [{"team_id": 1, "manager_id": "{SWID-A}", "team_name": "Team A"},
                 {"team_id": 2, "manager_id": "{SWID-B}", "team_name": "Team B"}]
    with tempfile.TemporaryDirectory() as d:
        out = write_week_rosters(rows, 1, 2026, team_rows, out_dir=Path(d) / "rosters")
        assert out and out.exists()
        # SWID join re-keys to franchise ids (case-insensitive, like projections).
        fr = {"aaa": {"espn_swid": "{swid-a}"}, "bbb": {"espn_swid": "{SWID-B}"}}
        loaded = load_week_rosters(2026, 1, fr, data_dir=d)
        assert set(loaded) == {"aaa", "bbb"}
        assert {p["player"] for p in loaded["aaa"]} == {"Josh Allen", "Benchy"}
        allen = next(p for p in loaded["aaa"] if p["player"] == "Josh Allen")
        assert allen["starter"] is True and allen["proj"] == 24.0 and allen["actual"] == 9.1
        # NFL team + bye ride along when the client reports them; older rows don't.
        cmc = loaded["bbb"][0]
        assert cmc["pro_team"] == "SF" and cmc["bye_week"] == 8
        assert allen["pro_team"] == "" and allen["bye_week"] is None
        raw = yaml.safe_load(out.read_text())
        assert raw["rosters"][0]["players"][0]["pro_team"] == ""      # unknown, not missing
        # A missing week returns {} (builders then omit per-player detail).
        assert load_week_rosters(2026, 9, fr, data_dir=d) == {}


def test_projection_report_line_and_calls():
    from lib.weeks import _projection_report
    s = matchup_season(2026)      # complete: wk1 a>b (100-90), d>c (120-80)
    wk_proj = {"a": 120.0, "b": 110.0, "c": 130.0, "d": 100.0}
    rows = {r["fav_team"]: r for r in _projection_report(s, 1, {}, wk_proj)}
    # a favored by 10 and a won -> hit; c favored by 30 but d won -> miss (upset).
    assert rows["Alpha Cats"]["spread"] == 10.0
    assert rows["Alpha Cats"]["decided"] is True and rows["Alpha Cats"]["result"] == "hit"
    assert rows["Charlie Birds"]["spread"] == 30.0 and rows["Charlie Birds"]["result"] == "miss"


def test_projection_report_pickem_missing_and_playoff():
    from lib.weeks import _projection_report
    s = matchup_season(2026)
    # Equal projections -> pick'em, no call even when decided.
    pk = _projection_report(s, 1, {}, {"a": 100.0, "b": 100.0})
    assert len(pk) == 1 and pk[0]["pickem"] is True and pk[0]["result"] is None
    # A matchup missing one team's projection is skipped entirely.
    assert _projection_report(s, 1, {}, {"a": 120.0}) == []
    # A playoff game gets its line too.
    po = {"season": 2026, "teams": {"a": "A", "b": "B"},
          "matchups": [{"week": 1, "home": "a", "away": "b",
                        "home_score": 100, "away_score": 90, "playoff": True}]}
    rows = _projection_report(po, 1, {}, {"a": 120.0, "b": 110.0})
    assert len(rows) == 1 and (rows[0]["fav_team"], rows[0]["spread"]) == ("A", 10.0)


def test_projection_report_pending_before_final():
    from lib.weeks import _projection_report
    live = {"season": 2026, "teams": {"a": "A", "b": "B"},
            "matchups": [{"week": 1, "home": "a", "away": "b",
                          "playoff": False, "played": False}]}
    rows = _projection_report(live, 1, {}, {"a": 120.0, "b": 110.0})
    assert rows[0]["decided"] is False and rows[0]["result"] is None
    assert rows[0]["spread"] == 10.0 and rows[0]["fav_team"] == "A"


def test_load_projections_maps_swid_to_fid():
    import os
    import tempfile
    from lib.data import load_projections
    fr = {"jack": {"id": "jack", "espn_swid": "{ABC}"},
          "zach": {"id": "zach", "espn_swid": "{def}"}}   # mixed case on purpose
    with tempfile.TemporaryDirectory() as d:
        pdir = os.path.join(d, "projections")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "2026-week-03.yml"), "w") as f:
            yaml.safe_dump({"season": 2026, "week": 3, "projections": [
                {"manager_id": "{abc}", "projected": 120.4,    # normalizes to jack
                 "team_name": "Gibbed"},
                {"manager_id": "{DEF}", "projected": 110.0},   # normalizes to zach
                {"manager_id": "{ZZZ}", "projected": 99.0},    # unknown -> dropped
            ]}, f)
        out = load_projections(2026, fr, data_dir=d)
    assert out == {3: {"captured_at": None, "proj": {"jack": 120.4, "zach": 110.0},
                       "names": {"jack": "Gibbed"}}}


def test_season_row_tx_and_tx_heatmap():
    from lib.teams import compute_profiles
    from generate_owners import tx_heatmap, _season_rows
    known = matchup_season(2025); known["transactions_known"] = True
    known["transactions"] = {"a": {"adds": 3, "drops": 2, "moves": 5},
                             "b": {"adds": 1, "drops": 0, "moves": 1}}  # c,d played, 0 moves
    old = matchup_season(2024)                     # no tx data for 2024
    profiles = compute_profiles([known, old], {})
    # Per-season rows: known year carries the count (0 is real), unknown year -> None.
    a_rows = {r["year"]: r["tx"] for r in _season_rows(profiles["a"])}
    assert a_rows[2025] == 5 and a_rows[2024] is None
    c_rows = {r["year"]: r["tx"] for r in _season_rows(profiles["c"])}
    assert c_rows[2025] == 0                        # played 2025, made no moves
    # Heatmap: only 2025 is a column; row totals + cell counts line up.
    hm = tx_heatmap(profiles, roster={"a", "b", "c", "d"})
    assert hm["years"] == [2025] and hm["max"] == 5
    a_row = next(r for r in hm["rows"] if r["name"].startswith("a") or r["id"] == "a")
    assert a_row["total"] == 5 and a_row["cells"][0]["count"] == 5


def test_cookie_holder_count_is_exact_in_incomplete_season():
    from lib.teams import compute_profiles
    s = matchup_season(2025)
    s["trades_complete"] = False
    s["trades_known_for"] = ["a"]       # a's manager cookie was merged
    s["trades"] = [
        {"week": 3, "teams": ["a", "b"],
         "assets": [{"from": "a", "to": "b", "label": "RB X"}]},
        {"week": 6, "teams": ["c"], "assets": [], "complete": False},
    ]
    profiles = compute_profiles([s], {})
    # a supplied a cookie, so an undetailed trade can't be theirs -> exact count.
    assert profiles["a"]["trades_known"] is True
    # Everyone else who played is still a floor.
    for fid in ("b", "c", "d"):
        assert profiles[fid]["trades_known"] is False


def test_season_trades_complete_inference():
    from lib.data import season_trades_complete
    assert season_trades_complete({"trades": [{"teams": ["a", "b"]}]}) is True
    assert season_trades_complete({"trades": [{"teams": ["a"], "complete": False}]}) is False
    assert season_trades_complete({"trades_complete": False, "trades": []}) is False
    assert season_trades_complete({"trades_complete": True}) is True


# --- Rules: scoring & roster history (lib/rules.py) --------------------------

def _rules_entry(year, passtd, ppr, flex, bench, fmt="H2H_POINTS"):
    scoring = {3: 0.04, 4: passtd, 24: 0.1, 43: 6}
    if ppr:
        scoring[53] = ppr
    roster = {0: 1, 2: 2, 4: 2, 6: 1, 16: 1, 17: 1, 20: bench, 21: 1}
    if flex:
        roster[23] = flex
    return {"season": year, "format": fmt, "scoring": scoring, "roster": roster}


def test_compute_rules_current_and_change_log():
    from lib.rules import compute_rules
    entries = [
        _rules_entry(2013, 4, 0, 0, 7),      # baseline: 4-pt pass TD, no FLEX
        _rules_entry(2014, 6, 0, 1, 6),      # pass TD 4->6, +FLEX, bench 7->6
        _rules_entry(2015, 6, 0.5, 1, 6),    # +half PPR
        _rules_entry(2016, 6, 0.5, 1, 6),    # no change this year
    ]
    r = compute_rules(entries)

    # current = the latest season, labeled (ESPN's official stat names).
    assert r["current"]["season"] == 2016
    pts = {s["label"]: s["points"] for s in r["current"]["scoring"]}
    assert pts["TD Pass"] == "6" and pts["Each reception"] == "0.5"
    rv = r["current"]["roster"]
    assert (rv["starters"], rv["bench"], rv["ir"], rv["total"]) == (9, 6, 1, 16)

    # Each current scoring row is flagged whether the league ever changed it, so
    # the rulebook can show just the house tweaks and route the rest to ESPN.
    changed = {s["label"]: s["changed"] for s in r["current"]["scoring"]}
    assert changed["TD Pass"] is True and changed["Each reception"] is True
    assert changed["Passing Yards"] is False and changed["Rushing Yards"] is False
    assert r["current"]["scoring_changed_count"] == 2

    # change log is newest-first and only lists years that actually moved.
    assert [c["season"] for c in r["changes"]] == [2015, 2014]
    y2014 = {i["label"]: i for i in r["changes"][1]["items"]}
    assert y2014["TD Pass"]["text"] == "TD Pass: 4 → 6"
    assert y2014["FLEX"]["op"] == "added" and y2014["FLEX"]["kind"] == "roster"
    assert y2014["Bench"]["text"] == "Bench: 7 → 6"
    y2015 = r["changes"][0]["items"]
    assert any(i["label"] == "Each reception" and i["op"] == "added" for i in y2015)


def test_compute_rules_format_change_and_empty():
    from lib.rules import compute_rules
    assert compute_rules([]) == {"current": None, "changes": []}
    assert compute_rules(None) == {"current": None, "changes": []}
    e = [_rules_entry(2013, 6, 0.5, 1, 6, "H2H_POINTS"),
         _rules_entry(2014, 6, 0.5, 1, 6, "H2H_CATEGORY")]
    item = compute_rules(e)["changes"][0]["items"][0]
    assert item["kind"] == "format"
    assert "H2H_POINTS → H2H_CATEGORY" in item["text"]


def test_scoring_map_reads_points_overrides():
    # ESPN's post-2023 format stores some items' value in pointsOverrides with a
    # base points of 0. Those must still count, or a scored stat looks "removed".
    from lib.rules import scoring_map_from_settings
    settings = {"scoringSettings": {"scoringItems": [
        {"statId": 4, "points": 5, "pointsOverrides": {"16": 5}},     # normal base
        {"statId": 98, "points": 0, "pointsOverrides": {"16": 2}},    # value only in override
        {"statId": 99, "points": 0.0, "pointsOverrides": {"16": 0}},  # genuinely unscored
        {"statId": 20, "points": -2, "pointsOverrides": {"16": -2}},  # negative base kept
    ]}}
    m = scoring_map_from_settings(settings)
    assert m[4] == 5
    assert m[98] == 2          # picked up from the override despite points: 0
    assert 99 not in m         # both zero -> not scored
    assert m[20] == -2


def test_compute_rules_unknown_id_falls_back():
    from lib.rules import compute_rules
    r = compute_rules([{"season": 2020, "format": "x",
                        "scoring": {999: 3}, "roster": {0: 1, 20: 6}}])
    assert any(s["label"] == "stat #999" for s in r["current"]["scoring"])


# --- Schedule generation (lib/schedule.py) ----------------------------------

def test_schedule_balanced_12_team_14_week():
    from lib.schedule import generate_schedule, validate, pair_counts
    teams = [f"t{i}" for i in range(12)]
    s = generate_schedule(teams, weeks=14, seed=1)
    assert validate(s, teams, 14)                 # raises if unbalanced
    assert len(s) == 14 and all(len(w) == 6 for w in s)
    pc = pair_counts(s)
    assert sum(1 for v in pc.values() if v == 2) == 18   # 18 pairs meet twice
    assert sum(1 for v in pc.values() if v == 1) == 48   # 48 meet once
    assert len(pc) == 66                                  # every pair meets


def test_schedule_deterministic_by_seed():
    from lib.schedule import generate_schedule
    teams = [f"t{i}" for i in range(12)]
    assert generate_schedule(teams, 14, seed=5) == generate_schedule(teams, 14, seed=5)
    assert generate_schedule(teams, 14, seed=5) != generate_schedule(teams, 14, seed=6)


def test_schedule_other_formats_and_odd_rejected():
    from lib.schedule import generate_schedule, validate, per_team
    # 10 teams / 13 weeks — the 2014-2015 format (4 rematches each).
    teams = [f"t{i}" for i in range(10)]
    s = generate_schedule(teams, weeks=13, seed=3)
    assert validate(s, teams, 13)
    assert all(len(v["twice"]) == 4 for v in per_team(s).values())
    # Odd team counts are rejected (league runs even, no byes).
    try:
        generate_schedule([f"t{i}" for i in range(11)], weeks=14)
        assert False, "odd team count should raise"
    except ValueError:
        pass


def test_parse_record():
    assert parse_record("9-5-0") == (9, 5, 0)
    assert parse_record("7-6-1") == (7, 6, 1)


def test_record_string_drops_zero_ties():
    assert record_string({"wins": 11, "losses": 2, "ties": 0}) == "11-2"
    assert record_string({"wins": 7, "losses": 6, "ties": 1}) == "7-6-1"


def test_explicit_standings_order_and_no_points():
    rows = get_standings(explicit_season())
    assert [r["finish"] for r in rows] == [1, 2, 3, 4]
    assert rows[0]["name"] == "Alpha" and rows[0]["record"] == "12-2"
    assert rows[2]["record"] == "7-6-1"
    assert not has_points(rows)


def test_matchup_standings_and_points():
    rows = get_standings(matchup_season(), {})
    by = {r["id"]: r for r in rows}
    assert by["a"]["wins"] == 2 and by["a"]["points_for"] == 210.0  # playoff excluded
    assert by["d"]["ties"] == 1
    assert has_points(rows)


def test_matchup_standings_show_season_team_name():
    rows = get_standings(matchup_season(), {})
    by = {r["id"]: r for r in rows}
    assert by["a"]["name"] == "Alpha Cats"   # season team name, not the franchise id


def test_score_record_holder_uses_team_name():
    recs = {r["category"]: r for r in compute_records([matchup_season()], {})}
    assert recs["Most Points in a Week"]["holder"] == "Delta Fish"


def test_most_points_in_a_loss_skips_ties_and_names_the_winner():
    recs = {r["category"]: r for r in compute_records([matchup_season()], {})}
    loss = recs["Most Points in a Loss"]
    # Bravo's 95 was a tie, so its best loss is the 90 against Alpha's 100.
    assert (loss["holder"], loss["value"], loss["sub_value"]) == ("Bravo Dogs", "90.00", "100.0–90.0")
    top = loss["leaders"][0]
    assert (top["season"], top["week"], top["opp_team"]) == (2025, 1, "Alpha Cats")
    assert [L["value"] for L in loss["leaders"]] == ["90.00", "80.00", "70.00", "60.00"]
    assert loss["section"] == "Scoring"
    # No losses yet (only ties), no record.
    tied = {"season": 2025, "weeks_in_regular_season": 1, "teams": {"a": "A", "b": "B"},
            "matchups": [{"week": 1, "home": "a", "away": "b",
                          "home_score": 90.0, "away_score": 90.0}]}
    assert "Most Points in a Loss" not in {r["category"] for r in compute_records([tied], {})}


def test_most_championships_counts_by_franchise_id_across_renames():
    # Same franchise "a" wins both seasons under different team names.
    s1 = matchup_season(2024)
    s2 = matchup_season(2025)
    s2["teams"] = dict(s2["teams"], a="Alpha Reborn")
    recs = {r["category"]: r for r in compute_records([s1, s2], {})}
    assert recs["Most Championships"]["value"] == "2", recs.get("Most Championships")


def test_records_standings_based():
    seasons = [explicit_season(2024), explicit_season(2025)]
    recs = {r["category"]: r for r in compute_records(seasons)}
    assert recs["Best Regular-Season Record"]["value"] == "12-2", recs["Best Regular-Season Record"]
    assert recs["Worst Regular-Season Record"]["value"] == "1-13", recs["Worst Regular-Season Record"]
    # Alpha wins both seasons' titles.
    assert recs["Most Championships"]["holder"] == "Alpha"
    assert recs["Most Championships"]["value"] == "2"


def test_most_sackos_record():
    from lib.records import SEC_TITLES
    # Delta finishes last (4th of 4) in both seasons -> 2 sackos.
    recs = {r["category"]: r
            for r in compute_records([explicit_season(2024), explicit_season(2025)])}
    sack = recs["Most Sackos"]
    assert sack["section"] == SEC_TITLES
    assert sack["holder"] == "Delta" and sack["value"] == "2"
    assert sack["tabular"] is False              # owner-only (no team/season columns)
    assert sack["leaders"][0]["value"] == "2"


def test_records_score_based_appear_with_matchups():
    recs = {r["category"]: r for r in compute_records([matchup_season()], {})}
    assert recs["Most Points in a Week"]["value"] == "200.00"
    assert recs["Biggest Blowout"]["holder"] == "Delta Fish"
    assert "Most Points in a Season" in recs
    assert recs["Most Points in a Season"]["week"] is None


def test_records_carry_ranked_leaders():
    # Three complete seasons so score records have several candidates to rank.
    recs = {r["category"]: r
            for r in compute_records([matchup_season(2023), matchup_season(2024),
                                      matchup_season(2025)], {})}
    wk = recs["Most Points in a Week"]
    lead = wk["leaders"]
    assert 1 < len(lead) <= 5                      # holder + runners-up, capped at 5
    assert lead[0]["value"] == wk["value"]          # top leader mirrors the record
    vals = [float(x["value"]) for x in lead]
    assert vals == sorted(vals, reverse=True)       # ranked, best first
    for L in lead:                                  # each row has the table's columns
        assert set(("team", "owner_name", "season", "value")) <= set(L)
    # Fewest Points is ranked ascending (worst = lowest first).
    fp = [float(x["value"]) for x in recs["Fewest Points in a Week"]["leaders"]]
    assert fp == sorted(fp)


def test_owner_profiles_totals_and_h2h():
    # Same franchises across two seasons; 'a' wins both.
    seasons = [matchup_season(2024), matchup_season(2025)]
    profiles = compute_profiles(seasons, {}, {})

    a = profiles["a"]
    assert a["seasons_count"] == 2
    assert a["titles"] == 2 and sorted(y for y, _ in a["champ_years"]) == [2024, 2025]
    # Reg season 2-0 each year -> 4-0 all time.
    assert (a["reg"]["w"], a["reg"]["l"]) == (4, 0), a["reg"]
    # No playoff_teams list -> fallback counts the post-season game 'a' played
    # each season, so 2 appearances.
    assert a["berths"] == 2, a["berths"]

    # Head-to-head is symmetric: a beat b twice (weeks 1), b lost to a twice.
    assert a["h2h"]["b"]["w"] == 2 and profiles["b"]["h2h"]["a"]["l"] == 2


def test_rec_str():
    assert rec_str(4, 0, 0) == "4-0"
    assert rec_str(7, 6, 1) == "7-6-1"


def test_berths_use_winners_bracket_seeds():
    s = matchup_season(2025)
    s["playoff_teams"] = ["a", "c"]      # only these two made the winners bracket
    profiles = compute_profiles([s], {}, {})
    assert profiles["a"]["berths"] == 1 and profiles["c"]["berths"] == 1
    assert profiles["b"]["berths"] == 0 and profiles["d"]["berths"] == 0


def test_berths_fallback_without_seed_list():
    s = matchup_season(2025)              # no playoff_teams -> fallback counts the
    profiles = compute_profiles([s], {}, {})  # one post-season game's participants
    assert profiles["a"]["berths"] == 1 and profiles["d"]["berths"] == 1


def test_berths_follow_the_sixth_seed_points_rule():
    """From 2024 the 6th seed is the most points for outside the top five, not
    ESPN's 6th by record. In _odds_season higher tNN always wins, so by record
    it's t11..t06; give t05 extra points in a game it wins anyway and the points
    rule seeds t05 6th instead."""
    from lib.playoff_order import shiva_teams
    s = _odds_season(14)
    s["state"] = "playoffs"
    s["playoff_teams"] = ["t11", "t10", "t09", "t08", "t07", "t06"]   # ESPN's list
    assert shiva_teams(s)[5] == "t06"
    m = next(m for m in s["matchups"] if {m["home"], m["away"]} == {"t05", "t00"})
    m["home_score" if m["home"] == "t05" else "away_score"] += 500
    assert shiva_teams(s) == ["t11", "t10", "t09", "t08", "t07", "t05"]
    profs = compute_profiles([s], {})
    assert profs["t05"]["berths"] == 1 and profs["t06"]["berths"] == 0
    # Before 2024, ESPN's list stands.
    s["season"] = 2023
    assert shiva_teams(s)[5] == "t06"


def test_berths_real_seasons():
    """ESPN listed Luke (2025) and Trevor (2026) in the Shiva bracket; by the
    league's rules it was Trevor (2025) and Kevin (2026)."""
    from lib.data import load_seasons
    from lib.playoff_order import shiva_teams
    got = {s["season"]: shiva_teams(s) for s in load_seasons(include_in_progress=True)}
    assert "purpsworth" in got[2025] and "lukstein" not in got[2025]
    assert "kevbots22" in got[2026] and "purpsworth" not in got[2026]
    assert set(got[2024]) == {"lukstein", "schirmerj", "henpen28", "theoceanpulse",
                              "sturmanator15", "jackperkins74"}


def test_sacko_counts_last_place():
    # 4-team season; whoever finishes last (finish == team_count) gets a Sacko.
    profiles = compute_profiles([matchup_season(2025)], {}, {})
    last = max(profiles.values(), key=lambda p: p["seasons"][0]["finish"])
    assert last["seasons"][0]["team_count"] == 4
    assert last["sackos"] == 1 and last["sacko_years"] == [2025]
    # Exactly one Sacko handed out.
    assert sum(p["sackos"] for p in profiles.values()) == 1


def test_fmt_titles_half():
    assert fmt_titles(0.5) == "½"
    assert fmt_titles(2) == "2"
    assert fmt_titles(2.5) == "2½"


def test_co_champions_split_half_titles():
    # Two seasons; in 2024 the title is a co-championship shared by a and b.
    seasons = [matchup_season(2024), matchup_season(2025)]
    overrides = {"co_champions": {2024: ["a", "b"]}}
    profiles = compute_profiles(seasons, {}, overrides)
    # a: outright champ 2025 (1.0) + co-champ 2024 (0.5) = 1.5
    assert profiles["a"]["titles"] == 1.5, profiles["a"]["titles"]
    # b: only the 2024 co-championship = 0.5
    assert profiles["b"]["titles"] == 0.5, profiles["b"]["titles"]
    co_years = [y for y, is_co in profiles["a"]["champ_years"] if is_co]
    assert co_years == [2024]


def _vs(profiles, a, b):
    r = (profiles[a]["h2h"].get(b) or {"w": 0, "l": 0, "t": 0})
    return (r["w"], r["l"], r["t"])


def test_only_bracket_games_count():
    """ESPN's pairings are never trusted in the playoffs (_playoff_season pairs
    teams in id order, all wrong): records and head-to-head see the bracket's."""
    from lib.playoffs import counted_games
    wk15 = {f"t{i:02d}": 100.0 + i for i in range(12)}
    wk15["t00"], wk15["t10"] = 1.0, 999.0              # two teams with a bye
    s = _playoff_season({15: wk15})
    played = {frozenset((m["home"], m["away"])) for m in counted_games(s) if m["week"] == 15}
    assert played == {frozenset(p) for p in (("t08", "t07"), ("t09", "t06"),
                                             ("t05", "t02"), ("t04", "t03"))}
    base, now = compute_profiles([_odds_season(14)], {}), compute_profiles([s], {})
    assert _vs(now, "t00", "t01") == _vs(base, "t00", "t01")        # ESPN's game: no
    w, l, t = _vs(base, "t08", "t07")
    assert _vs(now, "t08", "t07") == (w + 1, l, t)                  # the bracket's: yes
    recs = {r["category"]: r for r in compute_records([s], {}, live_seasons=[s])}
    assert recs["Most Points in a Week"]["value"] != "999.00"
    # A live playoff week counts for nothing yet.
    assert not [m for m in counted_games(_playoff_season({15: wk15}, live=("t08",)))
                if m["week"] == 15]


def test_counted_games_in_real_seasons():
    from lib.data import load_seasons
    from lib.playoffs import counted_games
    seasons = {s["season"]: s for s in load_seasons(include_in_progress=True)}
    pairs = lambda y, wk: {frozenset((m["home"], m["away"])) for m in counted_games(seasons[y])
                           if m["week"] == wk}
    # Both on a bye: never a game, in any season.
    assert frozenset(("theoceanpulse", "lukstein")) not in pairs(2026, 15)
    assert frozenset(("lukstein", "unclebadtouch38")) not in pairs(2023, 15)
    # 2025's 9th-place game counts, though ESPN had both teams playing others.
    assert frozenset(("whowonthelastsuperbowl", "henpen28")) in pairs(2025, 17)
    assert len(pairs(2025, 17)) == 4
    # Before 2024 ESPN's other games stand: 2022 has all 18 of its playoff games.
    assert sum(bool(m.get("playoff")) for m in counted_games(seasons[2022])) == 18


def test_most_first_overall_record():
    def s(year, order):
        return {"season": year,
                "standings": [{"finish": 1, "team": "X", "record": "1-0-0"}],
                "draft_order": order}
    # 'a' holds the 1.01 in 2019 and 2020; 'b' once in 2021.
    seasons = [s(2019, ["a", "b", "c"]), s(2020, ["a", "c", "b"]), s(2021, ["b", "a", "c"])]
    recs = {r["category"]: r for r in compute_records(seasons, {})}
    assert "Most Times Drafting 1.01" in recs, recs.keys()
    assert recs["Most Times Drafting 1.01"]["value"] == "2"
    assert recs["Most Times Drafting 1.01"]["owner_name"] == "a"

    # Not a record until someone's done it more than once.
    once = [s(2019, ["a", "b"]), s(2020, ["b", "a"])]
    recs2 = {r["category"] for r in compute_records(once, {})}
    assert "Most Times Drafting 1.01" not in recs2


def test_season_state_normalization_and_ordering():
    from lib.state import state_of, state_at_least, is_in_progress, STATE_ORDER
    # Explicit state wins.
    assert state_of({"state": "playoffs"}) == "playoffs"
    # A file without a valid state is history: complete.
    assert state_of({"season": 2019}) == "complete" and state_of({"state": ""}) == "complete"

    assert state_at_least({"state": "complete"}, "playoffs") is True
    assert state_at_least({"state": "season"}, "playoffs") is False
    assert state_at_least({"state": "season"}, "season") is True

    # is_in_progress = anything not yet complete.
    assert is_in_progress({"state": "season"}) is True
    assert is_in_progress({"state": "pre_draft"}) is True
    assert is_in_progress({"state": "complete"}) is False
    assert STATE_ORDER[0] == "preseason" and STATE_ORDER[-1] == "complete"


def test_load_seasons_state_filtering():
    import tempfile, yaml as _yaml
    from pathlib import Path as _Path
    from lib.data import load_seasons
    with tempfile.TemporaryDirectory() as d:
        d = _Path(d)
        (d / "2019.yml").write_text(_yaml.safe_dump({"season": 2019, "state": "complete"}))
        (d / "2026.yml").write_text(_yaml.safe_dump({"season": 2026, "state": "season"}))
        # Default excludes the not-yet-complete season; the flag includes it.
        assert [s["season"] for s in load_seasons(d)] == [2019]
        assert [s["season"] for s in load_seasons(d, include_in_progress=True)] == [2026, 2019]


def _weeks_season(through, listed=None, state="season", **extra):
    """A 14-week season complete through `through`, with games on file up to week
    `listed` (later ones unplayed). ESPN lists each playoff round only once it's
    set, so `listed` can stop short of Week 17."""
    ms = []
    for w in range(1, (listed or max(14, through)) + 1):
        m = {"week": w, "home": "a", "away": "b", "playoff": w > 14}
        m.update({"home_score": 100.0, "away_score": 90.0} if w <= through else {"played": False})
        ms.append(m)
    return {"season": 2026, "state": state, "weeks_in_regular_season": 14, "matchups": ms, **extra}


def test_next_state_before_the_draft():
    from lib.state import next_state
    new = {"season": 2027, "matchups": []}
    assert next_state(new) == "preseason"
    assert next_state(new, draft_order_set=True) == "pre_draft"
    # `drafting` is set by hand and holds until the draft has run.
    hand = dict(new, state="drafting")
    assert next_state(hand, draft_order_set=True) == "drafting"
    assert next_state(hand, draft_order_set=True, draft_run=True) == "season"


def test_next_state_follows_the_weeks():
    from lib.state import next_state
    assert next_state(_weeks_season(13)) == "season"
    live = _weeks_season(13)
    live["matchups"][13].update(home_score=50.0, away_score=40.0, final=False, played=True)
    assert next_state(live) == "season"
    # Playoffs the moment Week 14 is final, whether or not ESPN has listed Week 15.
    assert next_state(_weeks_season(14)) == next_state(_weeks_season(14, listed=15)) == "playoffs"
    # A finished playoff round isn't a finished season, even when it's the last
    # week on file: ESPN hasn't listed the next round yet.
    assert next_state(_weeks_season(15, state="playoffs")) == "playoffs"
    assert next_state(_weeks_season(16, state="playoffs")) == "playoffs"
    assert next_state(_weeks_season(17, state="playoffs")) == "complete"
    # Never backward, and pinned when locked.
    assert next_state(_weeks_season(13, state="playoffs")) == "playoffs"
    assert next_state(_weeks_season(17, state="season", state_locked=True)) == "season"


def test_season_to_update_survives_new_years():
    import datetime
    from lib.state import season_to_update
    day = lambda *d: datetime.date(*d)
    live, done = _weeks_season(16, state="playoffs"), _weeks_season(17, state="complete")
    # The 2026 finals end in January 2027: keep pulling 2026 until it's complete.
    assert season_to_update([live], day(2027, 1, 3)) == 2026
    # Complete: nothing new until the next season starts in July.
    assert season_to_update([done], day(2027, 1, 6)) == 2026
    assert season_to_update([done], day(2027, 6, 30)) == 2026
    assert season_to_update([done], day(2027, 7, 1)) == 2027


def test_stored_states_match_the_rules():
    """Every season on file is in the state its weeks say it's in."""
    from lib.data import load_seasons
    from lib.state import next_state, played_state, state_of
    for s in load_seasons(include_in_progress=True):
        assert next_state(s) == state_of(s), s["season"]
        if state_of(s) in ("season", "playoffs", "complete"):
            assert played_state(s) == state_of(s), s["season"]


def test_now_points_at_the_newest_season():
    from generate_weeks import now_data
    now = now_data(_weeks_season(14, listed=15, state="playoffs"))
    assert (now["week"], now["latest_week"], now["url"]) == (15, 14, "/seasons/2026/week-14/")
    # A new season with nothing played links to its own page, not last year's finals.
    now = now_data(dict(_weeks_season(0), season=2027))
    assert (now["season_no"], now["week"], now["url"]) == (14, 1, "/seasons/2027/")


def test_profile_aggregation_gated_by_state():
    # A live (season-state) year with ESPN's pre-filled playoff seeds must NOT
    # grant berths or titles, but still appears as a season row. A complete year
    # grants titles/Sacko/berths. A pre_draft year contributes nothing at all.
    live = {"season": 2026, "state": "season",
            "teams": {"a": "A", "b": "B"},
            "final_standings": ["a", "b"], "playoff_teams": ["a", "b"], "matchups": []}
    done = {"season": 2025, "state": "complete", "teams": {"a": "A", "b": "B"},
            "standings": [{"finish": 1, "team": "a", "record": "2-0"},
                          {"finish": 2, "team": "b", "record": "0-2"}],
            "playoff_teams": ["a"]}
    profs = compute_profiles([live, done], {})
    assert profs["a"]["titles"] == 1          # only from the complete season
    assert profs["a"]["berths"] == 1          # 2026's pre-filled seeds don't count
    assert profs["b"]["sackos"] == 1
    assert profs["b"]["berths"] == 0
    assert len(profs["a"]["seasons"]) == 2    # live season still shows as a row

    pre = {"season": 2027, "state": "pre_draft", "teams": {"a": "A"},
           "final_standings": ["a"]}
    profs2 = compute_profiles([pre, done], {})
    assert all(s["year"] != 2027 for s in profs2["a"]["seasons"])  # not in profiles yet
def test_week_summary_scoreboard_and_highlights():
    from lib.state import complete_weeks
    from lib.weeks import week_summary
    season = matchup_season()  # weeks 1-2 regular, week 3 playoff
    fr = {k: {"name": k.upper()} for k in ("a", "b", "c", "d")}
    assert complete_weeks(season) == {1, 2, 3}

    wk1 = week_summary(season, 1, fr)
    assert wk1["state"] == "complete"
    assert len(wk1["scoreboard"]) == 2
    # a(100) def b(90); d(120) def c(80)
    g = wk1["scoreboard"][0]
    assert g["winner_id"] in ("a", "d") and g["tie"] is False
    hi = {h["key"]: h for h in wk1["highlights"]}
    assert hi["top"]["value"] == "120.00"      # Delta's 120 is the week's best
    assert hi["low"]["value"] == "80.00"       # Charlie's 80 the worst
    assert hi["blowout"]["value"] == "+40.00"  # 120-80
    assert hi["closest"]["value"] == "10.00"   # 100-90

    # A tie week (week 2 has b 95 - d 95) still summarizes cleanly.
    wk2 = week_summary(season, 2, fr)
    tie_game = [g for g in wk2["scoreboard"] if g["tie"]]
    assert tie_game and tie_game[0]["winner_id"] is None

    # A week with no games is Future with an empty scoreboard.
    wk9 = week_summary(season, 9, fr)
    assert wk9["state"] == "future" and wk9["scoreboard"] == []


def test_week_states_future_live_complete():
    from lib.state import week_state
    from lib.weeks import week_summary
    season = {"season": 2026, "state": "season", "teams": {"a": "A", "b": "B", "c": "C", "d": "D"},
              "matchups": [
                  {"week": 1, "home": "a", "away": "b", "home_score": 100.0, "away_score": 90.0},
                  {"week": 2, "home": "a", "away": "c", "home_score": 110.0, "away_score": 70.0},
                  {"week": 2, "home": "b", "away": "d", "home_score": 60.0, "away_score": 55.0, "final": False},
                  {"week": 3, "home": "a", "away": "d", "played": False},
              ]}
    fr = {k: {"name": k.upper()} for k in ("a", "b", "c", "d")}
    assert week_state(season, 1) == "complete"
    assert week_state(season, 2) == "in_progress"
    assert week_state(season, 3) == "future"

    # Complete week: scoreboard has a winner + highlights.
    w1 = week_summary(season, 1, fr)
    assert w1["scoreboard"][0]["winner_id"] == "a" and w1["scoreboard"][0]["scored"] is True
    assert len(w1["highlights"]) == 4

    # In-progress week: live score shown, live flag set, NO highlights.
    w2 = week_summary(season, 2, fr)
    live = [g for g in w2["scoreboard"] if g["live"]]
    assert live and live[0]["scored"] is True and live[0].get("winner_id") is None
    assert w2["highlights"] == []

    # Future week: fixture listed, no score, no highlights.
    w3 = week_summary(season, 3, fr)
    assert w3["scoreboard"][0]["scored"] is False
    assert w3["highlights"] == []


def test_week_completeness_gates_season_stats():
    from lib.standings import get_standings
    from lib.records import compute_records
    from lib.data import regular_season_matchups
    from lib.state import complete_weeks, game_final, game_has_score
    season = {"season": 2026, "state": "season",
              "teams": {"a": "A", "b": "B", "c": "C", "d": "D"},
              "matchups": [
                  # Week 1: both games final -> complete week, counts toward stats.
                  {"week": 1, "home": "a", "away": "b", "home_score": 100.0, "away_score": 90.0},
                  {"week": 1, "home": "c", "away": "d", "home_score": 80.0, "away_score": 120.0},
                  # Week 2: one final + one LIVE -> week NOT complete, neither counts yet.
                  {"week": 2, "home": "a", "away": "c", "home_score": 110.0, "away_score": 70.0},
                  {"week": 2, "home": "b", "away": "d", "home_score": 60.0, "away_score": 55.0, "final": False},
                  # Week 3: all future fixtures.
                  {"week": 3, "home": "a", "away": "d", "playoff": False, "played": False},
                  {"week": 3, "home": "b", "away": "c", "playoff": False, "played": False},
              ]}
    # Game-level helpers.
    assert game_final(season["matchups"][0]) is True     # final
    assert game_final(season["matchups"][3]) is False    # live
    assert game_has_score(season["matchups"][3]) is True    # live carries a score
    assert game_has_score(season["matchups"][4]) is False   # future carries none
    # Only week 1 is complete; week 2 (a live game) and week 3 (future) don't count.
    assert complete_weeks(season) == {1}
    assert len(regular_season_matchups(season)) == 2
    rows = {r["id"]: r for r in get_standings(season, {})}
    assert rows["a"]["record"] == "1-0"   # week-2 win is live, not counted
    assert rows["c"]["record"] == "0-1"
    # Score records come from week 1 only (120), not the live 110 in week 2.
    recs = {r["category"]: r for r in compute_records([season], {})}
    assert recs["Most Points in a Week"]["value"] == "120.00"


def test_season_rows_provisional_table_for_live_season():
    from lib.seasons import season_rows
    fr = {"a": {"name": "A"}, "b": {"name": "B"}}
    # A live season with no games yet shows a 0-0 table in final_standings order.
    live = {"season": 2026, "state": "season", "teams": {"a": "A", "b": "B"},
            "final_standings": ["b", "a"], "matchups": []}
    sr = season_rows(live, fr, {}, {})
    assert [r["team"] for r in sr["rows"]] == ["B", "A"]     # current order
    assert all(r["record"] == "0-0" for r in sr["rows"])
    # PF/PA columns show at 0 for the live season (fill in as games play).
    assert sr["points"] is True
    assert all(r["pf"] == 0.0 for r in sr["rows"])
    # A not-yet-live season (preseason) gets no provisional table.
    pre = {"season": 2027, "state": "preseason", "teams": {"a": "A"},
           "final_standings": ["a"], "matchups": []}
    assert season_rows(pre, fr, {}, {})["rows"] == []


def test_win_pct_and_pct_string():
    assert win_pct(9, 5) == 9 / 14
    assert win_pct(7, 6, 1) == 7.5 / 14          # a tie is half a win
    assert win_pct(0, 0) == 0.0                   # no games -> 0, no divide-by-zero
    assert pct_string(0.75) == ".750"             # no leading zero
    assert pct_string(1.0) == "1.000"
    assert pct_string(0.0) == ".000"
    assert pct_string(7.5 / 14) == ".536"


def test_season_rows_carry_win_pct():
    from lib.seasons import season_rows
    fr = {"a": {"name": "A"}, "b": {"name": "B"}, "c": {"name": "C"}}
    # a: 2-0, b: 1-1, c: 0-2 over a round robin.
    season = {"season": 2030, "state": "complete",
              "teams": {"a": "A", "b": "B", "c": "C"},
              "matchups": [
                  {"week": 1, "home": "a", "away": "b",
                   "home_score": 100, "away_score": 90},
                  {"week": 1, "home": "c", "away": "a",
                   "home_score": 80, "away_score": 110},
                  {"week": 2, "home": "b", "away": "c",
                   "home_score": 95, "away_score": 70}]}
    rows = {r["team"]: r for r in season_rows(season, fr, {}, {})["rows"]}
    assert rows["A"]["pct_str"] == "1.000"
    assert rows["B"]["pct_str"] == ".500"
    assert rows["C"]["pct_str"] == ".000"


def test_games_behind_counts_a_tie_as_half_a_game():
    from lib.standings import games_behind, gb_string
    # 7-3 leads; 6-3-1 is half a game back; 6-4 a full game; 4-6 three.
    gbs = games_behind([(7, 3, 0), (6, 3, 1), (6, 4, 0), (4, 6, 0)])
    assert gbs == [0.0, 0.5, 1.0, 3.0]
    assert [gb_string(g) for g in gbs] == ["—", "0.5", "1", "3"]
    # Two teams level at the top both lead.
    assert games_behind([(5, 2, 0), (5, 2, 0), (3, 4, 0)]) == [0.0, 0.0, 2.0]
    assert games_behind([]) == []


def test_all_play_records_compare_every_score_each_week():
    from lib.standings import all_play_records
    season = {"matchups": [
        {"week": 1, "home": "a", "away": "b", "home_score": 120, "away_score": 100},
        {"week": 1, "home": "c", "away": "d", "home_score": 100, "away_score": 80},
        {"week": 2, "home": "a", "away": "c", "home_score": 90, "away_score": 110},
        {"week": 2, "home": "b", "away": "d", "home_score": 95, "away_score": 70},
        # Playoffs and unfinished weeks don't count.
        {"week": 3, "home": "a", "away": "b", "home_score": 50, "away_score": 60,
         "final": False},
        {"week": 15, "home": "a", "away": "d", "home_score": 10, "away_score": 200,
         "playoff": True},
    ]}
    ap = all_play_records(season)
    # Wk 1: a beats all 3; b and c tie at 100 and beat d. Wk 2: c, b, a, d.
    assert ap == {"a": (4, 2, 0), "b": (3, 2, 1), "c": (4, 1, 1), "d": (0, 6, 0)}
    assert all_play_records({"matchups": []}) == {}


def test_season_rows_carry_gb_and_all_play():
    from lib.seasons import season_rows
    fr = {f: {"name": f.upper()} for f in "abcd"}
    season = {"season": 2030, "state": "season",
              "teams": {f: f.upper() for f in "abcd"},
              "matchups": [
                  {"week": 1, "home": "a", "away": "b", "home_score": 120, "away_score": 100},
                  {"week": 1, "home": "c", "away": "d", "home_score": 90, "away_score": 90},
                  {"week": 2, "home": "a", "away": "c", "home_score": 110, "away_score": 100},
                  {"week": 2, "home": "b", "away": "d", "home_score": 95, "away_score": 70}]}
    rows = {r["owner_id"]: r for r in season_rows(season, fr, {}, {})["rows"]}
    assert rows["a"]["gb"] == "—"                 # 2-0
    assert rows["b"]["gb"] == "1"                      # 1-1
    assert rows["c"]["gb"] == "1.5"                    # 0-1-1
    assert rows["d"]["gb"] == "1.5"
    assert rows["a"]["all_play"] == "6-0"
    assert rows["c"]["all_play"] == "2-3-1"
    # Explicit-standings seasons have no scores, so no all-play.
    old = season_rows(dict(explicit_season(), state="complete"), {}, {}, {})["rows"]
    assert all("all_play" not in r for r in old)
    assert [r["gb"] for r in old] == ["—", "3", "4.5", "11"]


def test_power_rankings_explicit_order_and_movement():
    from lib.power import power_rankings
    season = {"season": 2026, "teams": {"a": "A", "b": "B", "c": "C"}}
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}, "c": {"name": "Cy"}}
    # Week 1: explicit editorial order (no games to compute from), everyone NEW.
    wk1 = power_rankings(season, 1, fr, {"a": "top"},
                         order=["a", "b", "c"], records={"a": "0-0"})
    assert [r["fid"] for r in wk1] == ["a", "b", "c"]
    assert all(r["is_new"] for r in wk1)
    assert wk1[0]["record"] == "0-0" and wk1[0]["blurb"] == "top"
    # Week 2: new order, movement measured against week 1's explicit order.
    wk2 = power_rankings(season, 2, fr, order=["c", "a", "b"],
                         prev_order=["a", "b", "c"],
                         records={"c": "1-0", "a": "0-0-1", "b": "0-1"})
    by = {r["fid"]: r for r in wk2}
    assert by["c"]["rank"] == 1 and by["c"]["movement"] == 2   # 3 -> 1, up 2
    assert by["a"]["movement"] == -1                           # 1 -> 2, down 1
    assert by["b"]["movement"] == -1 and by["c"]["record"] == "1-0"
    assert not any(r["is_new"] for r in wk2)
    # No order and no prior games -> nothing to rank.
    assert power_rankings(season, 1, fr) == []


def test_trade_faab_asset_label_and_render():
    from lib.data import trade_asset_label
    assert trade_asset_label({"label": "Jared Goff"}) == "Jared Goff"
    assert trade_asset_label({"faab": 1}) == "$1 FAAB"        # whole dollars, no .0
    assert trade_asset_label({"faab": 2.5}) == "$2.5 FAAB"
    assert trade_asset_label({}) == ""
    # A FAAB asset flows through the season page's trade breakdown.
    from generate_seasons import season_trades
    season = {"season": 2026, "teams": {"a": "A", "b": "B"},
              "trades": [{"id": "t1", "week": 3, "teams": ["a", "b"], "assets": [
                  {"from": "a", "to": "b", "label": "Josh Downs"},
                  {"from": "a", "to": "b", "faab": 1},
                  {"from": "b", "to": "a", "label": "Jared Goff"}]}]}
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}}
    parties = {p["owner_name"]: p for p in season_trades(season, fr)[0]["parties"]}
    assert parties["Ana"]["gave"] == ["Josh Downs", "$1 FAAB"]
    assert parties["Ben"]["gave"] == ["Jared Goff"]


def test_manual_faab_survives_reimport_merge():
    import import_espn
    # On re-import ESPN yields the same trade without FAAB (it's not in the feed);
    # the on-disk version with the hand-added FAAB must win.
    existing = [{"id": "t1", "week": 3, "teams": ["a", "b"], "assets": [
        {"from": "a", "to": "b", "label": "Josh Downs"},
        {"from": "a", "to": "b", "faab": 1},
        {"from": "b", "to": "a", "label": "Jared Goff"}]}]
    fresh = [{"id": "t1", "week": 3, "teams": ["a", "b"], "assets": [
        {"from": "a", "to": "b", "label": "Josh Downs"},
        {"from": "b", "to": "a", "label": "Jared Goff"}]}]
    merged = import_espn.merge_trade_sets(existing, fresh)
    assert len(merged) == 1
    assert any(a.get("faab") == 1 for a in merged[0]["assets"])


def test_injury_status_preserved_across_reimport():
    import tempfile, import_espn
    from pathlib import Path as _P
    teams = [{"team_id": 1, "manager_id": "S1", "team_name": "A"}]
    def row(inj):
        return [{"team_id": 1, "manager_id": "S1", "player_name": "Star WR",
                 "position": "WR", "starter": True, "projected": 12.0,
                 "actual": 0.0, "injury": inj}]
    with tempfile.TemporaryDirectory() as d:
        out = _P(d)
        # Mid-week import captures the OUT status...
        import_espn.write_week_rosters(row("OUT"), 3, 2026, teams, out_dir=out)
        # ...then a post-game import comes back with the status cleared.
        import_espn.write_week_rosters(row(""), 3, 2026, teams, out_dir=out)
        doc = yaml.safe_load((out / "2026-week-03.yml").read_text())
        p = doc["rosters"][0]["players"][0]
        assert p["injury"] == "OUT"       # preserved, not blanked
        # A fresh, different status still wins over the recorded one.
        import_espn.write_week_rosters(row("QUESTIONABLE"), 3, 2026, teams, out_dir=out)
        doc = yaml.safe_load((out / "2026-week-03.yml").read_text())
        assert doc["rosters"][0]["players"][0]["injury"] == "QUESTIONABLE"


def test_preserve_final_matchups_never_demotes():
    import import_espn
    existing = [{"week": 3, "home": "a", "away": "b",
                 "home_score": 100.0, "away_score": 90.0}]          # final on disk
    fresh = [{"week": 3, "home": "a", "away": "b", "home_score": 100.0,
              "away_score": 90.0, "final": False}]                  # ESPN still live
    merged = import_espn.preserve_final_matchups(existing, fresh)
    assert merged[0].get("final") is not False                     # kept final
    # A brand-new live game (no final version on disk) passes through unchanged.
    live_new = [{"week": 4, "home": "a", "away": "b", "home_score": 5.0,
                 "away_score": 4.0, "final": False}]
    assert import_espn.preserve_final_matchups([], live_new)[0]["final"] is False


def test_finalize_week_settles_the_season():
    import tempfile, weekly_recap
    from lib.season_file import read_season, write_season
    with tempfile.TemporaryDirectory() as d:
        where = {"seasons_dir": Path(d)}
        s = _weeks_season(13, teams={"a": "A", "b": "B"}, final_standings=["a", "b"])
        s["matchups"][13].update(home_score=50.5, away_score=40.0, final=False)
        del s["matchups"][13]["played"]
        write_season(s, **where)
        assert read_season(2026, **where)["state"] == "season"
        assert weekly_recap.finalize_week(2026, 14, **where) == 1
        after = read_season(2026, **where)
        # The last regular-season week is final, so the season is in the playoffs.
        assert after["matchups"][13]["home_score"] == 50.5 and "final" not in after["matchups"][13]
        assert after["state"] == "playoffs"
        assert weekly_recap.finalize_week(2026, 14, **where) == 0        # nothing left live


def _fake_espn(**over):
    """A stand-in for the ESPN client: two teams, a 14-week season, Week 14 live."""
    class Fake:
        year, sport, authenticated, swid = 2026, "ffl", True, "{S1}"
        calls = []
        def __getattr__(self, name):
            def call(*a, **k):
                self.calls.append(name)
                v = over.get(name)
                if isinstance(v, Exception):
                    raise v
                return v() if callable(v) else v
            return call
    Fake.calls = []
    return Fake()


_FAKE_TEAMS = [{"team_id": 1, "manager_id": "{S1}", "team_name": "A", "logo": ""},
               {"team_id": 2, "manager_id": "{S2}", "team_name": "B", "logo": ""}]


def test_scores_pull_leaves_everything_else_alone():
    import import_espn
    season = _weeks_season(13, teams={"a": "Old", "b": "B"}, draft_order=["b", "a"],
                           trades=[{"id": "t"}], rosters={"a": [{"player": "P"}]})
    season["matchups"][13].update(home_proj=120.0, away_proj=110.0)
    games = [{"week": 14, "home_team_id": 1, "away_team_id": 2, "home_score": 30.0,
              "away_score": 20.0, "winner": "UNDECIDED", "is_playoff": False}]
    rows = [{"team_id": t, "wins": t, "points_for": 1.0, "playoff_seed": 3 - t} for t in (1, 2)]
    lg = _fake_espn(season={"matchups": games, "standings": rows},
                    league_json={"settings": {"scheduleSettings": {
                        "matchupPeriodCount": 14, "playoffTeamCount": 1}}})
    import_espn.pull_scores(lg, season, _FAKE_TEAMS, {1: "a", 2: "b"})
    live = season["matchups"][-1]
    assert (live["home_score"], live["final"]) == (30.0, False)
    assert (live["home_proj"], live["away_proj"]) == (120.0, 110.0)      # still showing
    assert season["teams"]["a"] == "A" and season["playoff_teams"] == ["b"]
    assert season["final_standings"] == ["b", "a"]
    assert season["draft_order"] == ["b", "a"] and season["trades"] == [{"id": "t"}]
    assert season["rosters"] == {"a": [{"player": "P"}]}


def test_failed_pull_keeps_what_is_on_file():
    import import_espn
    down = import_espn.ApiError("no", 404)
    kept = {"keepers": [{"fid": "a"}], "transactions": {"a": {"adds": 1}},
            "transactions_known": True, "trades": [{"id": "t", "assets": [1]}],
            "rosters": {"a": [{"player": "P"}]}}
    season = {"season": 2026, **kept}
    lg = _fake_espn(trades=down, transactions=down, rosters=down)
    import_espn.pull_moves(lg, season, _FAKE_TEAMS, {1: "a", 2: "b"}, None)
    import_espn.pull_rosters(lg, season, _FAKE_TEAMS, {1: "a", 2: "b"})
    assert season == {"season": 2026, **kept}


def test_update_arguments():
    from import_espn import EVERYTHING, parse_args
    assert parse_args([]).parts == EVERYTHING and parse_args([]).years == []
    a = parse_args(["rosters", "scores", "2025"])
    assert a.parts == ["scores", "rosters"] and a.years == [2025]
    assert "projections" not in EVERYTHING and "trades" not in EVERYTHING


def test_season_file_roundtrip():
    """Reading a season and writing it back loses nothing, for every season on file."""
    from lib.data import SEASONS_DIR
    from lib.season_file import dump_season, read_season
    for p in SEASONS_DIR.glob("*.yml"):
        s = read_season(int(p.stem))
        text = dump_season(s)
        assert yaml.safe_load(text) == s, p.name


def test_recent_moves_handles_faab_asset():
    from lib.context import recent_moves
    season = {"season": 2026, "teams": {"a": "A", "b": "B"},
              "trades": [{"week": 3, "teams": ["a", "b"], "assets": [
                  {"from": "a", "to": "b", "label": "Josh Downs"},
                  {"from": "b", "to": "a", "faab": 1}]}]}
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}}
    out = recent_moves(season, fr, 1, 5)          # must not KeyError on the FAAB leg
    detail = " ".join(t["detail"] for t in out["trades"])
    assert "$1 FAAB" in detail and "Josh Downs" in detail


def test_power_prep_window():
    from lib.power import prep_window_problem
    def g(week, final, scored=True):
        return {"week": week, "home": "a", "away": "b", "final": final,
                "home_score": 100 if scored else None,
                "away_score": 90 if scored else None}
    # Week 3 final, week 4 not started -> the window is open.
    season = {"season": 2026, "matchups": [g(3, True), g(4, False, scored=False)]}
    assert prep_window_problem(season, 4) is None
    # Week 3 still live -> too early.
    season = {"season": 2026, "matchups": [g(3, False), g(4, False, scored=False)]}
    assert "isn't final" in prep_window_problem(season, 4)
    # Week 4 already kicked off -> too late.
    season = {"season": 2026, "matchups": [g(3, True), g(4, False)]}
    assert "kicked off" in prep_window_problem(season, 4)
    # Week 1 has no prior week to wait on.
    assert prep_window_problem({"season": 2026, "matchups": []}, 1) is None


def test_power_generated():
    import tempfile
    from lib.data import power_generated
    with tempfile.TemporaryDirectory() as d:
        assert not power_generated(2026, 4, data_dir=d)
        (Path(d) / "power").mkdir()
        (Path(d) / "power" / "2026-week-04.yml").write_text("blurbs: {}\n")
        assert power_generated(2026, 4, data_dir=d)


def test_power_scaffold_roundtrips_long_blurbs():
    import tempfile
    import weekly_power
    long = ("Wade's next: a long blurb with a colon, an apostrophe, and \"quotes\" "
            "that runs well past eighty characters so a YAML dump would wrap it.")
    rows = [{"fid": "a", "rank": 1, "team": "A"}, {"fid": "b", "rank": 2, "team": "B"}]
    old = weekly_power.POWER_DIR
    with tempfile.TemporaryDirectory() as d:
        weekly_power.POWER_DIR = Path(d)
        try:
            path = weekly_power._scaffold_blurbs(2099, 1, rows)
            doc = yaml.safe_load(path.read_text())
            assert doc["blurbs"] == {"a": "", "b": ""}
            # Re-scaffolding a filled file keeps every blurb intact.
            orig = weekly_power.load_power_blurbs
            weekly_power.load_power_blurbs = lambda y, w: {"a": long, "b": "short"}
            try:
                weekly_power._scaffold_blurbs(2099, 1, rows)
            finally:
                weekly_power.load_power_blurbs = orig
            doc = yaml.safe_load(path.read_text())
            assert doc["blurbs"] == {"a": long, "b": "short"}
        finally:
            weekly_power.POWER_DIR = old


def test_week_power_rankings_moves_against_prior_editorial_order():
    import tempfile
    from lib.power import week_power_rankings, power_rankings
    fr = {"a": {"name": "Ana"}, "b": {"name": "Ben"}, "c": {"name": "Cy"}}
    g = lambda w, h, a, hs, as_: {"week": w, "home": h, "away": a,
                                  "home_score": hs, "away_score": as_}
    season = {"season": 2026, "teams": {"a": "A", "b": "B", "c": "C"},
              "matchups": [g(1, "a", "b", 150, 100), g(1, "c", "a", 90, 120),
                           g(2, "b", "c", 140, 80), g(2, "a", "c", 130, 70)]}
    computed = [r["fid"] for r in power_rankings(season, 3, fr)]
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "power").mkdir()
        # Week 2 was ranked by hand, in the reverse of what week 3 computes.
        (Path(d) / "power" / "2026-week-02.yml").write_text(
            "order: [" + ", ".join(reversed(computed)) + "]\n")
        rows = week_power_rankings(season, 3, fr, data_dir=d)
    assert [r["fid"] for r in rows] == computed      # this week's rank: computed
    by = {r["fid"]: r for r in rows}
    assert by[computed[0]]["movement"] == 2           # 3rd by hand -> 1st, up 2
    assert by[computed[1]]["movement"] == 0
    assert by[computed[2]]["movement"] == -2


def _odds_season(weeks_played, reg=14):
    """12 teams, circle-method schedule; team tNN always scores 100 + 5*NN, so
    higher numbers always win. Weeks after `weeks_played` are unscored."""
    teams = [f"t{i:02d}" for i in range(12)]
    ms, rot = [], teams[1:]
    for w in range(1, reg + 1):
        order = [teams[0]] + rot
        for i in range(6):
            h, a = order[i], order[11 - i]
            m = {"week": w, "home": h, "away": a, "home_score": None, "away_score": None}
            if w <= weeks_played:
                m["home_score"] = 100 + 5 * int(h[1:])
                m["away_score"] = 100 + 5 * int(a[1:])
            ms.append(m)
        rot = rot[-1:] + rot[:-1]
    return {"season": 2026, "teams": {t: t.upper() for t in teams},
            "weeks_in_regular_season": reg, "matchups": ms}


def test_odds_strengths_shrink_toward_center():
    from lib.odds import Params, strengths
    p = Params(sigma=20, tau=10)
    st = strengths(["a", "b"], {"a": [140, 140], "b": [100, 100]}, p)
    assert 100 < st["b"][0] < 120 < st["a"][0] < 140      # pulled toward 120
    assert st["a"][1] < 10                                  # data narrows the prior
    # No games yet: everyone sits at the fallback center, unless projections say otherwise.
    st = strengths(["a", "b"], {}, p)
    assert abs(st["a"][0] - p.league_mean) < 1e-9 and abs(st["b"][0] - p.league_mean) < 1e-9
    st = strengths(["a", "b"], {}, Params(proj_weight=1.0), proj={"a": 130, "b": 110})
    assert abs(st["a"][0] - (p.league_mean + 10)) < 1e-9
    assert abs(st["b"][0] - (p.league_mean - 10)) < 1e-9


def test_odds_simulation_follows_league_rules():
    from lib.odds import Params, forecast, OUTCOMES
    from lib.state import complete_through
    season = _odds_season(14)                      # regular season fully played
    assert complete_through(season) == 14
    _, res = forecast(season, Params(), n=300, seed=1)
    # Exactly one Shiva and one Sacko per sim; six teams on each side.
    for o, total in (("shiva", 1), ("sacko", 1), ("top3", 3), ("bye", 2),
                     ("playoffs", 6), ("sacko_bracket", 6), ("sacko_bye", 2)):
        assert abs(sum(r[o] for r in res.values()) - total) < 1e-9, o
    # Seeds are locked: t11..t07 by record, then the points wildcard (t06).
    made = {f for f, r in res.items() if r["playoffs"] == 1.0}
    assert made == {f"t{i:02d}" for i in range(6, 12)}
    assert all(res[f"t{i:02d}"]["playoffs"] == 0.0 for i in range(6))
    assert res["t11"]["bye"] == res["t10"]["bye"] == 1.0 and res["t09"]["bye"] == 0.0
    # The bottom two by record (t00, t01) get the Sacko bye; nobody else does.
    assert res["t00"]["sacko_bye"] == res["t01"]["sacko_bye"] == 1.0
    assert all(res[f"t{i:02d}"]["sacko_bye"] == 0.0 for i in range(2, 12))
    assert all(set(r) >= set(OUTCOMES) for r in res.values())


def test_odds_partial_season_and_labels():
    from lib.odds import Params, forecast, pct_label, truncate
    from lib.state import complete_through
    season = _odds_season(3)
    assert complete_through(season) == 3
    _, res = forecast(season, Params(), n=500, seed=2)
    assert res["t11"]["playoffs"] > res["t00"]["playoffs"]
    assert res["t00"]["sacko"] > res["t11"]["sacko"]
    assert complete_through(truncate(_odds_season(14), 5)) == 5
    assert pct_label(0) == "<1%" and pct_label(0.004) == "<1%"
    assert pct_label(1) == ">99%" and pct_label(0.234) == "23%"
    # Exactly 0.5% / 99.5% / 2.5%: half rounds up, and never to 0% or 100%.
    assert pct_label(0.005) == "1%" and pct_label(0.995) == "99%"
    assert pct_label(0.025) == "3%"


def test_odds_forecast_rows_sorted_with_colors():
    from lib.odds import Params, forecast, forecast_rows
    season = _odds_season(4)
    st, res = forecast(season, Params(), n=300, seed=3)
    rows = forecast_rows(season, {}, st, res)
    # Standings order: most wins first (no ties in this fixture), PF breaking level records.
    keys = [(-int(r["record"].split("-")[0]), -float(r["pf"])) for r in rows]
    assert keys == sorted(keys)
    top = next(r for r in rows if r["fid"] == "t11")
    assert top["record"] == "4-0" and top["cells"]["playoffs"]["color"].startswith("#")
    assert set(top["cells"]) == {"sacko_bye", "playoffs", "bye"}
    assert "_key" not in top


def test_odds_color_whites_out_negligible_odds():
    from lib.odds import odds_color, NEGLIGIBLE_COLOR
    from lib.render import warm_heat
    assert odds_color(0) == NEGLIGIBLE_COLOR and odds_color(0.004) == NEGLIGIBLE_COLOR
    assert odds_color(0.005) == warm_heat(0.005)            # shows as 1%, keeps the ramp
    assert odds_color(0.5) == warm_heat(0.5) and odds_color(1) == warm_heat(1)


def test_odds_cells_dim_negligible_values_including_zero():
    from lib.odds import Params, forecast, forecast_rows, odds_cell, NEGLIGIBLE_COLOR
    assert odds_cell(0) == {"text": "<1%", "color": NEGLIGIBLE_COLOR, "dim": True}
    assert odds_cell(0.004)["dim"] and not odds_cell(0.005)["dim"]
    season = _odds_season(4)
    st, res = forecast(season, Params(), n=300, seed=3)
    cells = [c for r in forecast_rows(season, {}, st, res) for c in r["cells"].values()]
    zero = [c for c in cells if c["text"] == "<1%"]
    assert zero and all(c["dim"] and c["color"] == NEGLIGIBLE_COLOR for c in zero)
    assert all(not c["dim"] for c in cells if c["text"] != "<1%")


def _brute_force_clinches(wins, games, k):
    """Test oracle: try every outcome of `games` and keep the teams that finish
    with at most k-1 others level or above in all of them."""
    import itertools
    ok = set(wins)
    for bits in itertools.product((0, 1), repeat=len(games)):
        w = dict(wins)
        for (a, b), x in zip(games, bits):
            w[a if x else b] += 1
        ok = {t for t in ok if sum(1 for g in w if g != t and w[g] >= w[t]) <= k - 1}
    return ok


def test_odds_clinched_top_counts_ties_as_threats():
    from lib.odds import clinched_top
    games = [("a", "e"), ("b", "f"), ("c", "d")]
    wins = {"a": 12, "b": 11, "c": 8, "d": 8, "e": 7, "f": 7}
    assert clinched_top(wins, games, 2) == {"a", "b"}   # nobody else can reach 11
    wins["c"] = 10                                      # c can now tie b at 11
    assert clinched_top(wins, games, 2) == {"a"}
    assert clinched_top({"a": 3, "b": 3}, [], 1) == set()   # dead even: no lock
    assert clinched_top(dict.fromkeys("ab", 0), [("a", "b")] * 3, 1) == set()


def test_odds_clinched_top_uses_the_remaining_schedule():
    from lib.odds import clinched_top
    # T is 11-0; B-F are 8-3 and need to win out to tie, with three games left.
    wins = dict(T=11, B=8, C=8, D=8, E=8, F=8, G=2, H=2, I=2, J=2, K=2, L=2)
    later = [("B", "G"), ("C", "H"), ("D", "I"), ("E", "J"), ("F", "K"), ("T", "L"),
             ("B", "H"), ("C", "I"), ("D", "J"), ("E", "K"), ("F", "L"), ("T", "G")]
    # B and C still play each other, so only one of them can reach 11: T is in.
    rivals = [("B", "C"), ("D", "G"), ("E", "H"), ("F", "I"), ("T", "J"), ("K", "L")]
    assert "T" in clinched_top(wins, rivals + later, 5)
    # Same records, but B and C play the bottom teams instead: all five can tie T.
    apart = [("B", "K"), ("C", "L"), ("D", "G"), ("E", "H"), ("F", "I"), ("T", "J")]
    assert "T" not in clinched_top(wins, apart + later, 5)


def test_odds_clinched_top_matches_brute_force():
    import random
    from lib.odds import clinched_top, clinch_status, played_games
    for weeks in (12, 13):                              # the round-robin fixture
        season = _odds_season(weeks)
        wins = dict.fromkeys(season["teams"], 0)
        for m in played_games(season):
            wins[m["home"] if m["home_score"] > m["away_score"] else m["away"]] += 1
        games = [(m["home"], m["away"]) for m in season["matchups"]
                 if m["home_score"] is None]
        status = clinch_status(season)
        assert status["playoffs"] == _brute_force_clinches(wins, games, 5)
        assert status["bye"] == _brute_force_clinches(wins, games, 2)
    rng = random.Random(7)                              # random records and pairings
    teams = [f"x{i}" for i in range(12)]
    for _ in range(25):
        wins = {t: rng.randint(1, 13) for t in teams}
        games = []
        for _week in range(2):
            order = rng.sample(teams, 12)
            games += [(order[i], order[i + 1]) for i in range(0, 12, 2)]
        for k in (2, 5):
            assert clinched_top(wins, games, k) == _brute_force_clinches(wins, games, k)


def test_odds_clinch_status_and_labels():
    from lib.odds import Params, forecast, forecast_rows, clinch_status
    # After 11 weeks of the round robin, tNN has exactly NN wins with 3 to play.
    season = _odds_season(11)
    status = clinch_status(season)
    # t11 (11 wins): only t08-t10 can reach 11. t10: t11 and t07-t09. t09: five
    # threats, and the schedule lets all five catch it.
    assert status["playoffs"] == {"t11", "t10"}
    assert status["bye"] == set()
    st, res = forecast(season, Params(), n=300, seed=5)
    assert res["t11"]["playoffs"] == 1.0 and res["t10"]["playoffs"] == 1.0
    rows = {r["fid"]: r for r in forecast_rows(season, {}, st, res)}
    assert rows["t11"]["cells"]["playoffs"]["text"] == "✓"
    assert rows["t11"]["cells"]["playoffs"]["title"] == "Clinched"
    assert rows["t11"]["cells"]["playoffs"]["clinched"] is True
    assert rows["t11"]["cells"]["bye"]["text"] != "✓"
    assert rows["t09"]["cells"]["playoffs"]["text"].endswith("%")
    # Out of the bye: t11 (11) and t10 (10) both beat anyone who can't pass 9.
    assert status["no_bye"] == {f"t{i:02d}" for i in range(7)}
    assert rows["t06"]["cells"]["bye"]["text"] == "✕"
    assert rows["t06"]["cells"]["bye"]["dim"] is True
    assert rows["t07"]["cells"]["bye"]["text"] != "✕"
    # Safe from the bottom two: the top of the table, never the bottom.
    assert "t11" in status["no_sacko_bye"] and "t10" in status["no_sacko_bye"]
    assert not {"t00", "t01", "t02"} & status["no_sacko_bye"]
    assert rows["t11"]["cells"]["sacko_bye"]["text"] == "✕"
    assert rows["t00"]["cells"]["sacko_bye"]["text"] != "✕"
    # Nothing is locked before a game is played.
    assert clinch_status(_odds_season(0)) == {"playoffs": set(), "bye": set(),
                                              "no_bye": set(), "no_sacko_bye": set()}


def test_seeding_counts_a_tie_as_half_a_win():
    from lib.playoff_order import _record_stats, _reg_seeds
    # a ties b (100-100), then both lose; c beats a and b, d loses twice but
    # outscores everyone. a and b (0-1-1) must seed above d (0-2), whatever the PF.
    season = {"weeks_in_regular_season": 14, "matchups": [
        {"week": 1, "home": "a", "away": "b", "home_score": 100, "away_score": 100},
        {"week": 1, "home": "c", "away": "d", "home_score": 151, "away_score": 150},
        {"week": 2, "home": "c", "away": "a", "home_score": 90, "away_score": 80},
        {"week": 2, "home": "b", "away": "d", "home_score": 141, "away_score": 140},
        {"week": 3, "home": "d", "away": "c", "home_score": 139, "away_score": 140},
        {"week": 3, "home": "a", "away": "b", "home_score": 70, "away_score": 60},
    ]}
    stats = _record_stats(season)
    assert stats["a"][0] == 1.5 and stats["b"][0] == 1.5 and stats["d"][0] == 0
    seeds = _reg_seeds(season)
    assert seeds["c"] == 1 and seeds["d"] == 4      # 0-3 is last despite the most PF


def test_odds_clinched_top_with_a_half_win():
    from lib.odds import clinched_top
    # f has 7.5 wins (a tie) and loses out; g has 7 with one game left vs h.
    # g needs only half a game to pass f, but a future tie can't be banked, so
    # g still has to win that game: if h wins it, f is ahead of g.
    wins = {"f": 7.5, "g": 7, "h": 2}
    assert "f" not in clinched_top(wins, [("g", "h")], 1)   # g can still win out
    assert "f" in clinched_top(wins, [], 1)                  # nothing left: f stays ahead
    # From 6.5, winning out draws g level at 7.5, and level counts as a threat;
    # from 6, g tops out at 7 and f is locked in.
    assert "f" not in clinched_top({"f": 7.5, "g": 6.5, "h": 2}, [("g", "h")], 1)
    assert "f" in clinched_top({"f": 7.5, "g": 6, "h": 2}, [("g", "h")], 1)


def test_odds_eliminated_top_needs_k_teams_strictly_out_of_reach():
    from lib.odds import eliminated_top
    wins = {"a": 8, "b": 8, "c": 7, "d": 3}
    games = [("d", "c"), ("d", "a")]          # d can reach 5 at most
    assert eliminated_top(wins, games, 2) == {"d"}
    # Level on wins isn't out of reach: c can reach 8, and 8 isn't > 8.
    assert "c" not in eliminated_top(wins, games, 2)
    assert eliminated_top(wins, games, 4) == set()


def _gap_season():
    """Eight teams, two weeks played, two to go (weeks_in_regular_season=4)."""
    teams = {f: f.upper() for f in "abcdefgh"}
    played = [  # (week, home, away, home_score, away_score)
        (1, "a", "h", 120, 100), (1, "b", "g", 110, 105), (1, "c", "f", 100, 130),
        (1, "d", "e", 90, 90),
        (2, "a", "b", 100, 95), (2, "c", "d", 106, 100), (2, "e", "f", 110, 99),
        (2, "g", "h", 140, 80),
    ]
    ms = [{"week": w, "home": h, "away": a, "home_score": hs, "away_score": as_}
          for w, h, a, hs, as_ in played]
    for w in (3, 4):
        for h, a in (("a", "c"), ("b", "d"), ("e", "g"), ("f", "h")):
            ms.append({"week": w, "home": h, "away": a, "home_score": None,
                       "away_score": None, "played": False})
    return {"season": 2030, "weeks_in_regular_season": 4, "teams": teams,
            "matchups": ms}


def test_odds_forecast_rows_follow_current_seeds():
    from lib.odds import forecast_rows
    # Make h lose a shootout to g (210-200): h is 0-2, last by record, but has
    # 300 PF. Seeds 1-5 go by record (a, e, g, f, c), h (300, the points
    # wildcard) is the 6th seed, and b (1-1) and d (0-1-1) follow by record.
    season = _gap_season()
    for m in season["matchups"]:
        if m["week"] == 2 and m["home"] == "g":
            m["home_score"], m["away_score"] = 210, 200
    blank = {o: 0.0 for o in ("sacko", "sacko_bracket", "playoffs", "bye", "top3",
                              "shiva", "sacko_bye")}
    res = {f: dict(blank, wins=0.0) for f in season["teams"]}
    st = {f: (110.0, 5.0) for f in season["teams"]}
    rows = forecast_rows(season, {}, st, res)
    assert [r["fid"] for r in rows] == ["a", "e", "g", "f", "c", "h", "b", "d"]
    assert [r["seed"] for r in rows] == list(range(1, 9))


def test_odds_wildcard_gaps_spread_the_pf_deficit_over_games_left():
    from lib.odds import wildcard_gaps
    gaps = wildcard_gaps(_gap_season())
    # By record (a tie = half a win, PF breaks level records): a 2-0, e 1-0-1,
    # then the 1-1 teams by PF: g 245, f 229, c 206 — the top five.
    # They get the fallback number (dimmed): cushion over the 6th seed (b, 205).
    assert gaps["g"]["gap"] == -20.0 and gaps["g"]["text"] == "40.0 (+20.0)"   # 40 PF / 2
    assert gaps["g"]["pf_gap"] == -40.0
    assert gaps["c"]["gap"] == -0.5 and gaps["g"]["dim"] is True
    assert gaps["a"]["title"] == ("Top five by record. If it drops out: "
                                  "15.0 PF ahead of the 6th seed with 2 games left")
    assert gaps["e"]["gap"] == 2.5 and gaps["e"]["text"] == "−5.0 (−2.5)"       # 200 < 205
    # Outside: b (1-1, 205), d (0-1-1, 190), h (0-2, 180). b holds the wildcard.
    assert gaps["b"]["text"] == "WC"
    assert gaps["d"]["gap"] == 7.5 and gaps["d"]["text"] == "−15.0 (−7.5)"   # 15 PF / 2 games
    assert (gaps["d"]["total"], gaps["d"]["ppg"]) == ("−15.0", "(−7.5)")
    assert gaps["d"]["dim"] is False
    assert gaps["h"]["gap"] == 12.5                                  # 25 PF / 2
    assert "2 games left" in gaps["h"]["title"]
    # Season over: nothing left to chase.
    done = _gap_season()
    done["matchups"] = [m for m in done["matchups"] if m["week"] <= 2]
    assert wildcard_gaps(done)["h"]["text"] == "—"
    assert wildcard_gaps(done)["a"]["text"] == "—"


def _live_fixture(weeks_played=13, done=True):
    """_odds_season with the next week live: every home team leads 150-50, with
    final: false, plus a roster per team (one starter per NFL game) and kickoffs.
    `done` puts both NFL games in the past; otherwise one is still to come."""
    import datetime
    season = _odds_season(weeks_played)
    wk = weeks_played + 1
    for m in season["matchups"]:
        if m["week"] == wk:
            m.update(home_score=150.0, away_score=50.0, final=False)
    now = datetime.datetime(2030, 11, 20, 20, 0, tzinfo=datetime.timezone.utc)
    early = (now - datetime.timedelta(hours=5)).isoformat()
    late = (now - datetime.timedelta(hours=5) if done else
            now + datetime.timedelta(hours=1)).isoformat()
    schedule = [{"week": wk, "kickoff": early, "away": "AAA", "home": "BBB"},
                {"week": wk, "kickoff": late, "away": "CCC", "home": "DDD"}]
    rosters = {f: [{"starter": True, "proj": 10.0, "pro_team": "AAA"},
                   {"starter": True, "proj": 30.0, "pro_team": "CCC"},
                   {"starter": True, "proj": 8.0, "pro_team": "ZZZ"},    # bye
                   {"starter": False, "proj": 99.0, "pro_team": "DDD"}]  # bench
               for f in season["teams"]}
    return season, rosters, schedule, now


def test_odds_live_week_splits_remaining_projection_by_kickoff():
    import datetime
    from lib.odds import live_week, GAME_HOURS
    season, rosters, schedule, now = _live_fixture(done=False)
    live = live_week(season, rosters, schedule, now)
    assert live["week"] == 14
    t = live["teams"]["t00"]
    # Only the CCC starter's game is still to come: 30 of 48 projected points.
    assert t["remaining"] == 30.0 and t["share"] == round(30 / 48, 4)
    assert {x["score"] for x in live["teams"].values()} == {150.0, 50.0}
    # Halfway through a game, half of its projection is still to come.
    schedule[1]["kickoff"] = (now - datetime.timedelta(hours=GAME_HOURS / 2)).isoformat()
    assert live_week(season, rosters, schedule, now)["teams"]["t00"]["remaining"] == 15.0
    # No live week without scores, rosters or kickoff times.
    assert live_week(_odds_season(13), rosters, schedule, now) is None
    assert live_week(season, {}, schedule, now) is None
    assert live_week(season, rosters, [], now) is None


def test_odds_live_week_that_is_over_plays_out_as_scored():
    from lib.odds import Params, forecast, live_week, played_games
    season, rosters, schedule, now = _live_fixture(done=True)
    live = live_week(season, rosters, schedule, now)
    assert all(t["share"] == 0.0 for t in live["teams"].values())
    wins = {f: 0 for f in season["teams"]}
    for m in played_games(season):
        wins[m["home"] if m["home_score"] > m["away_score"] else m["away"]] += 1
    for m in season["matchups"]:
        if m["week"] == 14:
            wins[m["home"]] += 1                 # every home team leads 150-50
    _, res = forecast(season, Params(), n=200, seed=3, live=live)
    assert {f: r["wins"] for f, r in res.items()} == {f: float(w) for f, w in wins.items()}
    # A finished live week rates teams exactly as the final week will.
    from lib.odds import strengths, team_scores
    teams = sorted(season["teams"])
    final = [dict(m) for m in season["matchups"]]
    for m in final:
        m.pop("final", None)
    st_live, _ = forecast(season, Params(), n=10, seed=3, live=live)
    st_final = strengths(teams, team_scores(played_games(dict(season, matchups=final))),
                         Params())
    assert all(abs(st_live[f][0] - st_final[f][0]) < 1e-9 for f in teams)
    # Without the live week, week 14 is a fresh coin flip weighted by strength.
    _, res0 = forecast(season, Params(), n=200, seed=3)
    assert {f: r["wins"] for f, r in res0.items()} != {f: float(w) for f, w in wins.items()}


def test_odds_as_of_now_counts_live_games_at_current_scores():
    from lib.odds import (Params, as_of_now, clinch_status, forecast, forecast_rows,
                          played_games)
    season = _odds_season(12)
    assert as_of_now(season) == (season, None)          # nothing live: unchanged
    wk13 = [m for m in season["matchups"] if m["week"] == 13]
    for m in wk13:                                       # away team leads every game
        m.update(home_score=40.0, away_score=60.0, final=False)
    wk13[0].update(home_score=0.0, away_score=0.0)       # not started: 0-0
    now, week = as_of_now(season)
    assert week == 13
    assert len(played_games(now)) == len(played_games(season)) + 5
    assert not any(m["week"] == 13 and m["home"] == wk13[0]["home"]
                   for m in played_games(now))           # 0-0 isn't a tie
    assert all(m.get("final") is False for m in wk13)    # the original is untouched
    st, res = forecast(season, Params(), n=50, seed=1)
    rows = {r["fid"]: r for r in forecast_rows(season, {}, st, res, now=now)}
    leader, trailer = wk13[1]["away"], wk13[1]["home"]
    rec = lambda f: sum(map(int, rows[f]["record"].split("-")[:2]))
    assert rec(leader) == rec(trailer) == 13             # 12 final + the live game
    real = {r["fid"]: r for r in forecast_rows(season, {}, st, res)}
    assert float(rows[leader]["pf"]) == float(real[leader]["pf"]) + 60.0
    # The ✓ follows the current results, not just the final ones.
    marked = {f for f, r in rows.items() if r["cells"]["playoffs"].get("clinched")}
    assert marked == clinch_status(now)["playoffs"]


def test_odds_as_projected_counts_the_live_week_at_projected_finals():
    from lib.odds import Params, as_projected, as_of_now, forecast, forecast_rows, live_week
    season, rosters, schedule, now = _live_fixture(done=False)   # home leads 150-50
    game = next(m for m in season["matchups"] if m["week"] == 14)
    h, a = game["home"], game["away"]
    for p in rosters[a]:                       # the trailer has a monster still to play
        if p["pro_team"] == "CCC":
            p["proj"] = 200.0
    live = live_week(season, rosters, schedule, now)
    proj, week = as_projected(season, live)
    assert week == 14
    pg = next(m for m in proj["matchups"] if m["week"] == 14 and m["home"] == h)
    assert (pg["home_score"], pg["away_score"]) == (180.0, 250.0)   # 150+30 vs 50+200
    assert "final" not in pg
    st, res = forecast(season, Params(), n=50, seed=2, live=live)
    rows = {r["fid"]: r for r in forecast_rows(season, {}, st, res, now=proj)}
    cur = {r["fid"]: r for r in forecast_rows(season, {}, st, res,
                                               now=as_of_now(season)[0])}
    wins = lambda rs, f: int(rs[f]["record"].split("-")[0])
    assert wins(rows, a) == wins(cur, a) + 1      # projected to win, trailing now
    assert wins(rows, h) == wins(cur, h) - 1
    # No live week to project: falls back to current scores.
    assert as_projected(season, None) == as_of_now(season)


def test_playoff_path_checks_each_box():
    from lib.paths import playoff_path
    g = lambda w, h, a, hs=None, as_=None, final=True: dict(
        week=w, home=h, away=a, home_score=hs, away_score=as_,
        **({} if final else {"final": False}))
    season = {"season": 2026, "weeks_in_regular_season": 14, "matchups": [
        g(12, "me", "x", 110, 100),                 # won: done
        g(13, "me", "x", 90, 95, final=False),      # trailing live
        g(14, "me", "y"),                           # not played
        g(12, "k", "z", 120, 100),                  # k won one...
        g(13, "k", "z", 80, 100, final=False),      # ...losing live...
        g(14, "k", "y"),                            # ...one to go
        g(12, "t", "z", 100, 100),                  # a tie: half a win
    ]}
    path = {"fid": "me", "title": "Run", "conditions": [
        {"label": "a", "win": "me", "week": 12},
        {"label": "b", "win": "me", "week": 13},
        {"label": "c", "win": "me", "week": 14},
        {"label": "d", "team": "k", "weeks": [12, 13, 14], "max_wins": 1},
        {"label": "e", "team": "k", "weeks": [12, 13, 14], "max_wins": 2},
        {"label": "f", "team": "k", "weeks": [12], "max_wins": 0},
        {"label": "g", "team": "t", "weeks": [12], "max_wins": 0.5},
    ]}
    p = playoff_path(season, path)
    route = p["routes"][0]               # a bare `conditions` list is one route
    got = {c["label"]: (c["status"], c["lean"]) for c in route["conditions"]}
    assert got["a"] == ("done", None)
    assert got["b"] == ("open", "behind")
    assert got["c"] == ("open", None)
    # k has 1 win, is losing live, and has one to go. "At most 1" still needs the
    # last one lost too, so no lean; "at most 2" holds whatever happens next if
    # the live game stays a loss, so it leans our way.
    assert got["d"] == ("open", None)
    assert got["e"] == ("open", "ahead")
    assert got["f"] == ("dead", None)             # k already won in Week 12
    assert got["g"] == ("done", None)             # a tie is half a win
    assert p["status"] == "dead" and route["done"] == 2 and route["total"] == 7
    # Every box checked: in.
    won = {"fid": "me", "conditions": [{"label": "a", "win": "me", "week": 12}]}
    assert playoff_path(season, won)["status"] == "in"
    assert playoff_path(season, {"fid": "me", "conditions": path["conditions"][:3]})["status"] == "alive"


def test_playoff_path_any_of():
    from lib.paths import check_condition
    g = lambda w, h, a, hs=None, as_=None, final=True: dict(
        week=w, home=h, away=a, home_score=hs, away_score=as_,
        **({} if final else {"final": False}))
    season = {"season": 2026, "weeks_in_regular_season": 14, "matchups": [
        g(12, "n", "x", 90, 100),                   # n lost
        g(13, "n", "y", 80, 100, final=False),      # n losing live
        g(12, "r", "x", 120, 100),                  # r won
        g(13, "r", "y", 120, 100, final=False),     # r winning live
    ]}
    n0 = {"team": "n", "weeks": [12, 13], "max_wins": 0}
    r0 = {"team": "r", "weeks": [12, 13], "max_wins": 0}
    r_won = {"win": "r", "week": 12}
    chk = lambda *parts: (lambda c: (c["status"], c["lean"]))(
        check_condition(season, {"label": "x", "any": list(parts)}))
    assert chk(n0, r0) == ("open", "ahead")      # n's live loss would settle it
    assert chk(r0, r_won) == ("done", None)      # one part already done
    assert chk(r0) == ("dead", None)             # every part dead
    assert chk(r0, {"win": "r", "week": 13}) == ("open", "ahead")
    assert chk(r0, {"win": "n", "week": 13}) == ("open", "behind")
    # all-of, and nested inside any-of.
    n_lost = {"team": "n", "weeks": [12], "max_wins": 0}       # done
    assert chk({"all": [n_lost, r_won]}) == ("done", None)
    assert chk({"all": [n_lost, r0]}) == ("dead", None)
    assert chk({"all": [n_lost, {"win": "n", "week": 13}]}) == ("open", "behind")
    assert chk({"all": [n_lost, {"win": "r", "week": 13}]}) == ("open", "ahead")
    assert chk(r0, {"all": [n_lost, r_won]}) == ("done", None)


def test_playoff_path_points_races_top_five_and_season_end():
    from lib.paths import check_condition, playoff_path
    season = _odds_season(13)          # tNN scores 100 + 5*NN; one week to go
    chk = lambda c: (lambda r: (r["status"], r["lean"], r["detail"]))(
        check_condition(season, dict(c, label="x")))
    # 13 weeks in: t06 has 65 more points than t05, t11 the most of all.
    assert chk({"pf_ahead": "t06", "of": ["t05", "t04"]}) == ("open", "ahead", "Ahead by 65.0")
    assert chk({"pf_ahead": "t06", "of": ["t11"]}) == ("open", "behind", "Behind by 325.0")
    # t11 (13-0) has clinched a top-five finish; t00 (0-13) is out of reach.
    assert chk({"top_five": "t11"})[0] == "done"
    assert chk({"top_five": ["t11", "t00"]})[0] == "dead"
    assert chk({"team": "t11", "weeks": [12, 13, 14], "min_wins": 2})[0] == "done"
    assert chk({"team": "t00", "weeks": [12, 13], "min_wins": 1})[0] == "dead"
    assert chk({"team": "t00", "weeks": [12, 13, 14], "min_wins": 1})[0] == "open"
    # A points race can't be decided until the season's over.
    assert chk({"any": [{"top_five": "t00"}, {"pf_ahead": "t00", "of": ["t11"]}]})[:2] == (
        "open", "behind")
    # Season over: points races settle, and the seeding decides each tab.
    done = _odds_season(14)
    chk = lambda c: check_condition(done, dict(c, label="x"))["status"]
    assert chk({"pf_ahead": "t06", "of": ["t05"]}) == "done"
    assert chk({"pf_ahead": "t05", "of": ["t06"]}) == "dead"
    # t06 is the 6th seed (top scorer outside the top five) even with a dead box.
    p = playoff_path(done, {"fid": "t06", "conditions": [{"win": "t06", "week": 14}]})
    assert (p["status"], p["final"]) == ("in", True)
    p = playoff_path(done, {"fid": "t05", "conditions": []})
    assert (p["status"], p["final"]) == ("dead", True)


def test_playoff_path_option_chances():
    from lib.paths import check_condition, condition_chance
    season = _odds_season(12)                      # two weeks to go
    coin = lambda a, b: 0.5
    t00 = lambda wk: next(m for m in season["matchups"]
                          if m["week"] == wk and "t00" in (m["home"], m["away"]))
    one = {"win": "t00", "week": 13}
    assert condition_chance(season, one, coin) == 0.5
    both = {"team": "t00", "weeks": [13, 14], "min_wins": 2}
    assert condition_chance(season, both, coin) == 0.25
    # Overlapping games count once: "wins week 13" or "wins both" is just week 13.
    assert condition_chance(season, {"any": [one, both]}, coin) == 0.5
    # A decided game is fixed: t00 already lost week 12.
    assert condition_chance(season, {"win": "t00", "week": 12}, coin) == 0.0
    # Points races have no chance to compute.
    assert condition_chance(season, {"pf_ahead": "t00", "of": ["t01"]}, coin) is None
    # The win_prob is read from the home side.
    m = t00(13)
    home_wins = lambda a, b: 1.0 if a == m["home"] else 0.0
    assert condition_chance(season, {"win": m["home"], "week": 13}, home_wins) == 1.0
    # Labeled parts of an "any" come back as options, each with its own chance.
    c = check_condition(season, {"label": "x", "any": [dict(one, label="a"),
                                                       dict(both, label="b")]}, coin)
    assert [(o["label"], o["status"], o["chance"]) for o in c["options"]] == [
        ("a", "open", 0.5), ("b", "open", 0.25)]
    # Unlabeled parts: no options list.
    assert "options" not in check_condition(season, {"label": "x", "any": [one, both]}, coin)


def test_playoff_path_ahead_goals_and_finishes():
    from lib.odds import Params, forecast
    from lib.paths import Finishes, check_condition, condition_chance, playoff_path
    season = _odds_season(12)          # tNN scores 100 + 5*NN; two weeks to go
    chk = lambda c: (lambda r: (r["status"], r["detail"]))(
        check_condition(season, dict(c, label="x")))
    # t05 (5-7) vs t04 (4-8): a game apart with two left, so either can still pass.
    assert chk({"ahead": "t05", "of": "t04"}) == ("open", "1 game ahead")
    # t11 (12-0) can't be caught by t00 (0-12).
    assert chk({"ahead": "t11", "of": "t00"})[0] == "done"
    assert chk({"ahead": "t00", "of": "t11"})[0] == "dead"
    # The 6th seed today: top five by record are t07-t11; t06 has the most points
    # of the rest, 60 more than t05 (5 a week over 12 weeks).
    assert chk({"sixth_seed": "t06"}) == ("open", "Holds it by 60.0")
    assert chk({"sixth_seed": "t05"}) == ("open", "Behind by 60.0")
    assert chk({"sixth_seed": "t11"}) == ("open", "In the top five today")

    # Scored against the forecast's own simulated seasons: same strength, seed
    # and run count give exactly the forecast's numbers.
    st, res = forecast(season, Params(), n=2000, seed=7)
    fin = Finishes(season, st, Params(), n=2000, seed=7)
    for f in ("t05", "t06", "t11"):
        tab = playoff_path(season, {"fid": f, "conditions": []}, None, fin)
        assert tab["chance"] == round(res[f]["playoffs"], 3)
    ch = lambda c: condition_chance(season, c, None, fin)
    a, b = ch({"ahead": "t05", "of": "t04"}), ch({"ahead": "t04", "of": "t05"})
    assert 0.5 < a < 1 and abs(a + b - 1) < 1e-9
    assert ch({"top_five": "t11"}) == 1.0
    assert ch({"pf_ahead": "t11", "of": ["t00"]}) == 1.0     # 660 up, two to play
    assert ch({"sixth_seed": "t06"}) + ch({"sixth_seed": "t05"}) <= 1.0
    # A box agrees with its parts.
    one = {"label": "a", "win": "t05", "week": 13}
    two = {"label": "b", "win": "t05", "week": 14}
    box = check_condition(season, {"label": "x", "any": [one, two]}, None, fin)
    assert box["chance"] >= max(o["chance"] for o in box["options"])
    assert check_condition(season, one, None, fin)["chance"] == box["options"][0]["chance"]
    assert check_condition(season, {"label": "x", "ahead": "t11", "of": "t00"},
                           None, fin)["chance"] is None          # already decided
    # Routes: each simulated season counts once, for the first route that got
    # the team there, so the routes plus "any other way" add up to the tab.
    tab = playoff_path(season, {"fid": "t06", "routes": [
        {"title": "Top five", "conditions": [{"label": "x", "top_five": "t06"}]},
        {"title": "6th seed", "conditions": [{"label": "y", "sixth_seed": "t06"}]}]},
        None, fin)
    total = sum(r["chance"] for r in tab["routes"]) + ((tab["other"] or {}).get("chance") or 0)
    assert abs(total - tab["chance"]) < 0.002 and tab["leak"] == 0.0
    assert tab["other"] is None          # those two routes are every way in
    # A route that leaks (comes through without the goal) is caught.
    leaky = playoff_path(season, {"fid": "t05", "conditions": [one]}, None, fin)
    assert leaky["leak"] > 0
    # Labeled parts of an "all" come back as options too.
    c = check_condition(season, {"label": "x", "all": [
        {"label": "a", "ahead": "t11", "of": "t00"},
        {"label": "b", "ahead": "t05", "of": "t04"}]}, None, fin)
    assert c["kind"] == "all" and [o["status"] for o in c["options"]] == ["done", "open"]
    # Season over: each goal is settled by the seeding.
    done = _odds_season(14)
    path = lambda fid, goal: playoff_path(done, {"fid": fid, "goal": goal, "conditions": []})
    assert (path("t11", "bye")["status"], path("t11", "bye")["final_text"]) == (
        "in", "Got a first-round bye.")
    assert path("t09", "bye")["status"] == "dead"            # 3rd seed
    assert path("t00", "avoid_sacko_bye")["final_text"] == "Landed the Sacko bye."
    assert path("t02", "avoid_sacko_bye")["status"] == "in"  # 10th of 12
    assert path("t01", "avoid_sacko_bye")["status"] == "dead"


def test_projected_bracket_from_seeds():
    from lib.playoffs import projected_bracket
    season = _odds_season(12)
    seeds = {f"t{i:02d}": 12 - i for i in range(12)}      # t11 = 1 seed ... t00 = 12
    b = projected_bracket(season, {}, seeds)
    r1 = b["shiva"]["rounds"][0]
    assert r1["week"] == 15 and b["shiva"]["rounds"][2]["week"] == 17
    # Byes for 1 and 2 on the outside, 4 v 5 and 3 v 6 in the middle.
    assert [g["bye"] for g in r1["games"]] == [True, False, False, True]
    pair = lambda g: (g["home"]["seed"], g["away"]["seed"] if g["away"] else None)
    assert [pair(g) for g in r1["games"]] == [(1, None), (4, 5), (3, 6), (2, None)]
    assert r1["games"][0]["home"]["fid"] == "t11"
    # Round 2 reseeds (2025+): the 1 seed draws the lowest seed left.
    semi = b["shiva"]["rounds"][1]["games"][0]
    assert semi["home"]["seed"] == 1 and semi["away"] == {"tbd": "Lowest seed left"}
    labels = [g["label"] for r in b["shiva"]["rounds"] for g in r["games"]]
    assert "Shiva" in labels and "3rd Place" in labels and "5th Place" in labels
    s1 = b["sacko"]["rounds"][0]
    assert [pair(g) for g in s1["games"]] == [(11, None), (7, 10), (8, 9), (12, None)]
    assert [g["label"] for g in b["sacko"]["rounds"][2]["games"]] == ["Sacko", "9th Place"]
    # Before reseeding (2024) the second round follows the first-round games.
    old = projected_bracket(dict(season, season=2024), {}, seeds)
    assert old["shiva"]["rounds"][1]["games"][0]["away"] == {"tbd": "Winner of 4 vs 5"}
    # Needs all twelve seeds.
    assert projected_bracket(season, {}, {"t00": 1}) is None


def test_season_bracket_seeded_once_regular_season_ends():
    from lib.playoffs import playoff_bracket
    # A week left to play: no bracket yet.
    assert playoff_bracket(_odds_season(13), {}) is None
    # Regular season over, no playoff games yet: seeded from the final standings.
    b = playoff_bracket(_odds_season(14), {})
    assert b["seeded"] is True
    pair = lambda g: (g["home"]["seed"], g["away"]["seed"] if g["away"] else None)
    assert [pair(g) for g in b["shiva"]["rounds"][0]["games"]] == [
        (1, None), (4, 5), (3, 6), (2, None)]
    assert b["shiva"]["rounds"][0]["games"][0]["home"]["fid"] == "t11"    # best record
    assert [pair(g) for g in b["sacko"]["rounds"][0]["games"]] == [
        (11, None), (7, 10), (8, 9), (12, None)]


def _playoff_season(scores, live=()):
    """_odds_season, regular season done (t11 = 1 seed ... t00 = 12), plus playoff
    weeks from `scores` {week: {fid: score}}. Teams are paired the way ESPN might,
    not by our bracket: in fid order, so every pairing on file is wrong."""
    s = _odds_season(14)
    s["state"] = "playoffs"
    for wk, sc in scores.items():
        fids = sorted(sc)
        for h, a in zip(fids[::2], fids[1::2]):
            m = {"week": wk, "home": h, "away": a, "playoff": True,
                 "home_score": sc[h], "away_score": sc[a]}
            if h in live or a in live:
                m["final"] = False
            s["matchups"].append(m)
    return s


def test_live_bracket_fills_in_by_our_rules():
    from lib.playoffs import bracket_matchups, live_bracket
    fids = lambda g: (g["home"].get("fid"), g["away"].get("fid"))
    r = lambda b, kind, n: b[kind]["rounds"][n - 1]["games"]
    # Round 1 final. Seeds: t11=1, t10=2, t09=3, t08=4, t07=5, t06=6, t05=7 ... t00=12.
    wk15 = {f"t{i:02d}": 100.0 for i in range(12)}
    wk15.update(t06=150.0, t08=140.0, t02=130.0)     # 6 beats 3, 4 beats 5, 10 beats 7
    b = live_bracket(_playoff_season({15: wk15}), {})
    assert b["seeded"] is False
    g45, g36 = r(b, "shiva", 1)[1:3]
    assert (g45["winner_fid"], g36["winner_fid"]) == ("t08", "t06")
    assert (g45["home"]["score"], g45["away"]["score"]) == (140.0, 100.0)
    # Reseed: the 1 seed draws the 6, the 2 seed the 4; the losers play for 5th.
    assert [fids(g) for g in r(b, "shiva", 2)] == [("t11", "t06"), ("t10", "t08"),
                                                  ("t09", "t07")]
    # Sacko: 10 and 8 advance to 7th place; 12 meets the better-seeded loser (7), 11 the 9.
    assert [fids(g) for g in r(b, "sacko", 2)] == [("t02", "t04"), ("t00", "t05"),
                                                  ("t01", "t03")]
    assert r(b, "shiva", 3)[0]["home"] == {"tbd": "Semifinal winner"}
    # One game still live: scores show, nobody has won it, and nobody is seeded on.
    b = live_bracket(_playoff_season({15: wk15}, live=("t08",)), {})
    g45 = r(b, "shiva", 1)[1]
    assert g45["live"] and not g45["decided"] and g45["home"]["score"] == 140.0
    assert r(b, "shiva", 2)[0]["away"] == {"tbd": "Lowest seed left"}
    # The Sacko side of Week 16 is already set, but the week waits for both brackets.
    from lib.state import season_weeks
    partial = _playoff_season({15: wk15}, live=("t08",))
    assert bracket_matchups(partial, 16) and season_weeks(partial)[-1] == 15
    # No bracket before the regular season is over.
    assert live_bracket(_odds_season(13), {}) is None


def test_live_bracket_matches_settled_seasons():
    """Walked forward, the finished 2024 and 2025 playoffs come out exactly as
    playoff_order settles them: the same pairings and winners in every round."""
    from lib.data import load_seasons
    from lib.playoffs import live_bracket, playoff_bracket

    def key(b):
        return {k: [sorted((g["label"] or "", sorted((g["home"]["fid"],
                                                      (g["away"] or {}).get("fid") or "bye")),
                            "" if g.get("bye") else g["winner_fid"]) for g in r["games"])
                    for r in b[k]["rounds"]] for k in ("shiva", "sacko")}
    for s in load_seasons():
        if s["season"] in (2024, 2025):
            assert key(live_bracket(s, {})) == key(playoff_bracket(s, {}))


def test_playoff_week_summary_groups_by_bracket():
    from lib.state import current_week, season_weeks
    from lib.weeks import week_summary
    s = _playoff_season({})
    # ESPN schedules the two Sacko byes against each other; it isn't a real game.
    s["matchups"] += [{"week": 15, "home": h, "away": a, "playoff": True, "played": False,
                       "home_proj": 110.0, "away_proj": 99.5}
                      for h, a in (("t00", "t01"), ("t07", "t08"), ("t06", "t09"),
                                   ("t02", "t05"), ("t03", "t04"))]
    assert season_weeks(s)[-1] == 15 and current_week(s) == 15
    w = week_summary(s, 15, {})
    assert w["state"] == "future" and w["playoff"]["round"] == 1
    shiva, sacko = w["playoff"]["groups"]
    ids = lambda grp: [(g["home_seed"], g["away_seed"]) for g in grp["games"]]
    assert ids(shiva) == [(4, 5), (3, 6)] and ids(sacko) == [(7, 10), (8, 9)]
    assert [(b["fid"], b["seed"]) for b in shiva["byes"]] == [("t11", 1), ("t10", 2)]
    assert [(b["fid"], b["seed"]) for b in sacko["byes"]] == [("t01", 11), ("t00", 12)]
    # Projections follow the team, not ESPN's home/away.
    assert (shiva["games"][0]["home_proj"], shiva["games"][0]["away_proj"]) == (99.5, 110.0)
    assert week_summary(s, 14, {})["playoff"] is None
    # Round 1 final: highlights cover the bracket's games, and Week 16 opens.
    wk15 = {f"t{i:02d}": 100.0 + i for i in range(12)}
    wk15["t00"] = 5.0                                  # a bye team's score doesn't count
    s = _playoff_season({15: wk15})
    w = week_summary(s, 15, {})
    assert w["state"] == "complete" and len(w["scoreboard"]) == 4
    assert next(h for h in w["highlights"] if h["key"] == "low")["value"] == "102.00"
    assert season_weeks(s)[-1] == 16 and current_week(s) == 16


def test_odds_rooting_goal_picks_the_open_question():
    from lib.odds import rooting_goal
    assert rooting_goal(1.0, 0.96, 0.0) == "bye"             # in, bye still open
    assert rooting_goal(0.54, 0.0, 0.03) == "playoffs"       # in the hunt
    assert rooting_goal(0.01, 0.0, 0.16) == "avoid_sacko_bye"  # long shot: Sacko race
    assert rooting_goal(0.01, 0.0, 0.0) == "playoffs"        # long shot, nothing below
    assert rooting_goal(0.0, 0.0, 0.71) == "avoid_sacko_bye"
    assert rooting_goal(1.0, 1.0, 0.0) is None               # bye all but locked
    assert rooting_goal(1.0, 0.0, 0.0) is None               # in, no bye chance
    assert rooting_goal(0.0, 0.0, 1.0) is None               # Sacko bye locked


def test_odds_rooting_guide_reads_this_weeks_swings():
    from lib.odds import Params, forecast, rooting_guide
    season = _odds_season(11)                               # three weeks to go
    st, res = forecast(season, Params(), n=2000, seed=9)
    guide = rooting_guide(season, st, Params(), {}, n=2000, seed=9)
    assert guide["week"] == 12 and len(guide["rows"]) == 12
    for r in guide["rows"]:
        assert len(r["root"]) <= 2
        if r["goal"]:
            # Same seed, same simulation: "now" matches the forecast.
            key = {"bye": "bye", "playoffs": "playoffs"}.get(r["goal"])
            if key:
                assert r["now_p"] == round(res[r["fid"]][key], 4)
            # Winning never hurts your own goal.
            if r["win_p"] is not None and r["lose_p"] is not None:
                assert r["win_p"] >= r["lose_p"]
            assert all(" over " in x for x in r["root"])
        else:
            assert r["settled"] and r["now"] is None
    assert rooting_guide(_odds_season(14), st, Params(), {}, n=10) == {}


def test_odds_trend_arrows():
    from lib.odds import Params, forecast, forecast_rows, trend, truncate
    assert trend(0.50, None, 0.02) is None                 # no prior week
    assert trend(0.51, 0.50, 0.02, scale=100) is None      # inside the noise
    assert trend(0.56, 0.50, 0.02, scale=100) == {"dir": "up", "text": "▲6"}
    assert trend(110.0, 112.3, 0.5, digits=1) == {"dir": "down", "text": "▼2.3"}
    season = _odds_season(4)
    now = forecast(season, Params(), n=400, seed=4)
    prev = forecast(truncate(season, 3), Params(), n=400, seed=3)
    rows = {r["fid"]: r for r in forecast_rows(season, {}, *now, prev=prev)}
    assert "trend" in rows["t00"]["cells"]["playoffs"]
    assert rows["t11"]["pf"] == "620.0"                     # 4 games x 155
    assert rows["t11"]["pf_color"] == "#ee6b3b" and rows["t00"]["pf_color"] == "#fdf3e0"
    # Without a prior week there are no arrows at all.
    plain = forecast_rows(season, {}, *now)
    assert all(r["cells"]["playoffs"]["trend"] is None for r in plain)


def test_current_week_is_first_unfinished():
    from lib.state import current_week, latest_week, season_weeks
    g = lambda w, final, scored: {"week": w, "home": "a", "away": "b",
                                  "home_score": 100 if scored else None,
                                  "away_score": 90 if scored else None, "final": final}
    s = {"weeks_in_regular_season": 3,
         "matchups": [g(1, True, True), g(2, True, True), g(3, False, False)]}
    assert current_week(s) == 3 and latest_week(s) == 2     # next up (not started)
    s["matchups"][2] = g(3, False, True)
    assert current_week(s) == 3 and latest_week(s) == 3     # live
    s["matchups"][1] = g(2, False, True)
    assert current_week(s) == 2
    s["matchups"] = [g(1, True, True), g(2, True, True), g(3, True, True)]
    assert current_week(s) == 4 and season_weeks(s) == [1, 2, 3, 4]   # playoffs next
    s["matchups"] += [g(w, True, True) for w in (4, 5, 6)]
    assert current_week(s) is None and latest_week(s) == 6  # season over


def test_keeper_cost_rule():
    from lib.keepers import keeper_cost
    assert keeper_cost(9) == 7                              # two rounds earlier
    assert keeper_cost(3) == 1
    assert keeper_cost(14) == 12
    assert keeper_cost(None) == 13                          # undrafted
    assert keeper_cost(1) is None and keeper_cost(2) is None  # ineligible


def test_current_roster_rows_cost_follows_draft_round():
    from lib.keepers import draft_rounds, current_roster_rows
    season = {"rosters": {
        "a": [{"player": "Stud", "via": "draft", "round": 1},
              {"player": "Sleeper", "via": "draft", "round": 11},
              {"player": "Pickup", "via": "add", "week": 3}],
        "b": [{"player": "Traded", "via": "draft", "round": 6},
              {"player": "Sleeper", "via": "trade", "week": 4}],
    }}
    rounds = draft_rounds(season)
    assert rounds == {"Stud": 1, "Sleeper": 11, "Traded": 6}
    players = [{"player": "Pickup", "pos": "WR"}, {"player": "Traded", "pos": "RB"},
               {"player": "Sleeper", "pos": "WR"}, {"player": "Stud", "pos": "WR"},
               {"player": "Kicker", "pos": "K"}, {"player": "Gunslinger", "pos": "QB"}]
    rows = current_roster_rows(players, rounds)
    # Position order (QB, RB, WR, ..., K), then draft round, undrafted last.
    assert [r["player"] for r in rows] == [
        "Gunslinger", "Traded", "Stud", "Sleeper", "Pickup", "Kicker"]
    by = {r["player"]: r for r in rows}
    assert by["Traded"]["cost"] == "R4"            # a trade doesn't change the cost
    assert by["Sleeper"]["cost"] == "R9" and by["Sleeper"]["basis"] == "Drafted R11"
    assert by["Pickup"]["cost"] == "R13" and by["Pickup"]["basis"] == "Undrafted"
    assert by["Stud"]["cost"] == "Ineligible" and by["Stud"]["ineligible"]
    assert not by["Sleeper"]["ineligible"]


def test_latest_roster_snapshot():
    import tempfile
    from lib.data import latest_roster_snapshot
    with tempfile.TemporaryDirectory() as d:
        assert latest_roster_snapshot(d) is None
        (Path(d) / "rosters").mkdir()
        for name in ("2025-week-17.yml", "2026-week-02.yml", "2026-week-10.yml", "notes.yml"):
            (Path(d) / "rosters" / name).write_text("")
        assert latest_roster_snapshot(d) == (2026, 10)      # numeric, not lexical


def test_pregame_line_upset_and_vs_projection():
    from lib.context import pregame_line
    # Luke (a) projected 79.1, Jack (b) 109.4; Luke won 125.3-106.4 -> upset.
    ln = pregame_line(79.1, 109.4, 125.3, 106.4)
    assert ln["favorite"] == "b" and ln["spread"] == 30.3 and ln["upset"] is True
    assert ln["vs_proj_a"] == 46.2 and ln["vs_proj_b"] == -3.0
    # Favorite wins -> no upset; tie on projection -> no favorite, no upset.
    assert pregame_line(120.0, 100.0, 130.0, 90.0)["upset"] is False
    even = pregame_line(100.0, 100.0, 90.0, 110.0)
    assert even["favorite"] is None and even["upset"] is False
    assert pregame_line(None, 100.0, 90.0, 110.0) is None


def test_renamed_teams():
    from lib.context import renamed_teams
    before = {"jack": "Gibbed for Dillbot's pleasure", "zach": "Tuten Your Mom",
              "wade": "God's Commissioner", "gone": "Old"}
    after = {"jack": "Unplug Dillbot", "zach": "Tuten Your Mom ",
             "wade": "God's  Commissioner", "new": "New"}
    assert renamed_teams(before, after) == [
        {"fid": "jack", "old": "Gibbed for Dillbot's pleasure", "new": "Unplug Dillbot"}]
    assert renamed_teams({}, after) == []


def test_h2h_record():
    from lib.context import h2h_record
    profiles = {"wade": {"h2h": [{"opp_id": "kevin", "record": "19-4-1"}]}}
    assert h2h_record(profiles, "wade", "kevin") == "19-4-1"
    assert h2h_record(profiles, "wade", "luke") is None
    assert h2h_record({}, "wade", "kevin") is None


def test_swing_players_and_decisive_bench_swap():
    from lib.context import swing_players, decisive_bench_swap
    entry = {
        "starters": [
            {"player": "Stroud", "pos": "QB", "proj": 17.1, "actual": 25.9},
            {"player": "Pitts", "pos": "TE", "proj": 7.2, "actual": 20.5},
            {"player": "Boston", "pos": "WR", "proj": 11.5, "actual": 2.0},
            {"player": "Henry", "pos": "RB", "proj": 17.6, "actual": 4.5},
            {"player": "NoProj", "pos": "WR", "proj": None, "actual": 9.0},
        ],
        "bench": [
            {"player": "Shaheed", "pos": "WR", "proj": 8.4, "actual": 11.3},
            {"player": "BenchRB", "pos": "RB", "proj": 5.0, "actual": 5.0},
        ],
    }
    sw = swing_players(entry)
    assert [r["player"] for r in sw["booms"]] == ["Pitts"]          # +13.3; Stroud +8.8 too small
    assert [r["player"] for r in sw["busts"]] == ["Henry"]                  # Boston -9.5 is under the bar
    # Lost by 1.1: Shaheed for Boston (+9.3) flips it; RB swap (+0.5) doesn't.
    swap = decisive_bench_swap(entry, 1.1)
    assert swap["bench"] == "Shaheed" and swap["starter"] == "Boston" and swap["gain"] == 9.3
    assert decisive_bench_swap(entry, 20.0) is None                 # nothing big enough
    assert decisive_bench_swap({}, 1.0) is None


def test_lineup_alerts_open_slot_and_zero_projection():
    from lib.context import week_roster_context, lineup_alerts
    wr = {"wade": [
        {"player": "Bryce Young", "pos": "QB", "starter": True, "proj": 19.2},
        {"player": "Montgomery", "pos": "RB", "starter": True, "proj": 0.0,
         "injury": "QUESTIONABLE"},
        {"player": "Pollard", "pos": "RB", "starter": False, "proj": 12.6},
        {"player": "Roschon", "pos": "RB", "starter": False, "proj": 8.4},
        {"player": "McConkey", "pos": "WR", "starter": False, "proj": 0.0,
         "pro_team": "LAC", "bye_week": 7},
    ]}
    e = week_roster_context(wr, week=7)["wade"]
    assert [b["player"] for b in e["bench"]] == ["Pollard", "Roschon"]   # bye excluded
    al = lineup_alerts(e, 3)
    assert al["open_slots"] == 1 and al["filled"] == 2
    assert al["best_bench"] == {"player": "Pollard", "pos": "RB", "proj": 12.6}
    assert al["zero_proj"] == ["Montgomery"]
    # Full lineup, everyone projected -> nothing to flag.
    full = {"starters": [{"player": "A", "proj": 10.0}], "bench": []}
    assert lineup_alerts(full, 1) is None


def _halfway_season():
    # 4 teams, 4-week regular season -> halfway after week 2.
    g = lambda w, h, a, hs=None, as_=None, **k: dict(week=w, home=h, away=a,
                                                     home_score=hs, away_score=as_, **k)
    return {"season": 2026, "weeks_in_regular_season": 4,
            "teams": {"a": "A", "b": "B", "c": "C", "d": "D"},
            "matchups": [
                g(1, "a", "b", 120.0, 100.0), g(1, "c", "d", 90.0, 95.0),
                g(2, "a", "c", 110.0, 112.0), g(2, "b", "d", 130.0, 80.0),
                g(3, "a", "d", 140.0, 70.0, final=False), g(3, "b", "c"),
                g(4, "a", "b", played=False), g(4, "c", "d", played=False),
                g(5, "a", "b", 99.0, 98.0, playoff=True),
            ]}


def test_halfway_snapshot_and_completion():
    from lib.halfway import halfway_week, snapshot
    from lib.state import complete_through
    s = _halfway_season()
    assert halfway_week(s) == 2
    assert complete_through(s) == 2                    # week 3 still live
    snap = snapshot(s, 2)
    wk3 = [m for m in snap["matchups"] if m["week"] == 3]
    assert all(m["home_score"] is None and m["played"] is False for m in wk3)
    assert not any(m.get("playoff") for m in snap["matchups"])
    assert snap["teams"] == s["teams"] and s["matchups"][4]["home_score"] == 140.0
    # A finished season still snapshots as mid-season: no final order, no tags.
    from lib.state import state_of
    assert state_of(snapshot(dict(s, state="complete"), 2)) == "season"


def test_team_halves_resume_and_schedule():
    from lib.halfway import team_halves, schedule_ranks
    h = team_halves(_halfway_season(), 2)
    a = h["a"]
    assert a["record"] == "1-1" and a["pf"] == 230.0 and a["avg"] == 115.0
    # Week 1: 120 beats b(100), c(90), d(95); week 2: 110 beats b? no, b=130; d=80 yes.
    assert a["all_play"] == "4-2"
    assert a["big_win"]["opp"] == "b" and a["bad_loss"]["opp"] == "c"
    assert a["close"] == "0-1" and a["streak"] == "L1"
    assert [r["opp"] for r in a["remaining"]] == ["d", "b"]
    assert a["remaining_opp_avg"] == round((87.5 + 115.0) / 2, 1)
    assert h["d"]["pf_rank"] == 4 and h["b"]["big_win"]["pa"] == 80.0
    # Points against: d faced 220 (90 + 130), the most; a faced 212 (100 + 112).
    assert h["d"]["pa"] == 220.0 and h["d"]["pa_rank"] == 1
    assert a["pa"] == 212.0 and a["pa_rank"] == 2
    ranks = schedule_ranks(h)
    assert sorted(ranks.values()) == [1, 2, 3, 4]


def test_second_half_slate_flags_rematches_and_races():
    from lib.halfway import team_halves, second_half_slate
    s = _halfway_season()
    s["matchups"].append(dict(week=4, home="a", away="c", home_score=None, away_score=None))
    h = team_halves(s, 2)
    slate = second_half_slate(h, "a")
    assert [r["opp"] for r in slate] == ["d", "b", "c"]
    d, b, c = slate
    assert d["rematch"] is None and d["opp_record"] == "1-1" and d["race"] is True
    assert b["rematch"]["res"] == "W" and b["rematch"]["pf"] == 120.0
    assert c["rematch"]["res"] == "L" and c["gap"] == 1.0 - 1.0
    assert not any(r["twice"] for r in slate)
    assert second_half_slate(h, "zzz") == []


def test_card_chips_shade_all_play_and_schedule():
    from lib.halfway import team_halves, card_chips, schedule_ranks
    from lib.render import warm_heat
    h = team_halves(_halfway_season(), 2)
    chips = card_chips(h)
    best = max(h, key=lambda f: int(h[f]["all_play"].split("-")[0]))
    assert chips[best]["all_play"] == {"text": h[best]["all_play"], "color": warm_heat(1.0)}
    ranks = schedule_ranks(h)
    toughest = min(ranks, key=ranks.get)
    easiest = max(ranks, key=ranks.get)
    assert chips[toughest]["sos"]["rank"] == "1st" and chips[toughest]["sos"]["of"] == 4
    # a's remaining opponents are d (1-1) and b (1-1): combined 2-2.
    assert chips["a"]["sos"]["record"] == "2-2"
    assert chips["a"]["sos"]["text"] == f'{chips["a"]["sos"]["rank"]} (101.2 ppg)'
    assert chips[toughest]["sos"]["color"] == warm_heat(1.0)
    assert chips[easiest]["sos"]["rank"] == "4th" and chips[easiest]["sos"]["color"] == warm_heat(0.0)


def test_bye_load_past_and_ahead():
    from lib.halfway import bye_load
    by_week = {
        # Week 1 predates ESPN's bye data; Chase's bye comes from week 2.
        1: {"lexi": [{"player": "Chase", "bye_week": None},
                     {"player": "Love", "bye_week": None}]},
        2: {"lexi": [{"player": "Chase", "bye_week": 2},
                     {"player": "Love", "bye_week": 5},
                     {"player": "Rice", "bye_week": 5}]},
        3: {"lexi": [{"player": "Love", "bye_week": 5},
                     {"player": "Rice", "bye_week": 5},
                     {"player": "Adams", "bye_week": 2}]},   # picked up after his bye
    }
    load = bye_load(by_week, 2)["lexi"]
    assert load["past"] == {2: ["Chase"]}
    assert load["ahead"] == {5: ["Love", "Rice"]}             # latest roster only
    assert bye_load({}, 2) == {}


def test_halfway_freeze_and_thaw():
    from lib.halfway import freeze, thaw
    entry = {"year": 2026, "state": "complete", "intro": "old intro", "outlook": "old",
             "standings_rows": [{"owner_id": "a", "finish": 1}],
             "teams": [{"fid": "a", "record": "5-2", "blurb": "old blurb"},
                       {"fid": "b", "record": "2-5", "blurb": ""}]}
    frozen = freeze(entry)
    assert "intro" not in frozen and "outlook" not in frozen
    assert frozen["teams"] == [{"fid": "a", "record": "5-2"}, {"fid": "b", "record": "2-5"}]
    assert entry["teams"][0]["blurb"] == "old blurb"           # input untouched
    page = thaw(frozen, {"intro": "new intro", "teams": {"a": "new blurb"}})
    assert page["intro"] == "new intro" and page["outlook"] == ""
    assert [t["blurb"] for t in page["teams"]] == ["new blurb", ""]
    assert page["standings_rows"] == entry["standings_rows"]
    assert thaw(frozen, None)["teams"][0]["blurb"] == ""


def test_load_halfway_snapshot():
    import tempfile
    from lib.data import load_halfway_snapshot
    with tempfile.TemporaryDirectory() as d:
        assert load_halfway_snapshot(2026, data_dir=d) is None
        (Path(d) / "halfway").mkdir()
        (Path(d) / "halfway" / "2026.snapshot.yml").write_text("# frozen\nyear: 2026\nas_of_week: 7\n")
        assert load_halfway_snapshot(2026, data_dir=d) == {"year": 2026, "as_of_week": 7}


def test_draft_scorecard():
    from lib.halfway import draft_scorecard
    rosters = {
        "a": [{"player": "Star", "via": "draft", "round": 1},
              {"player": "Bust", "via": "draft", "round": 2},
              {"player": "Gem", "via": "draft", "round": 10},
              {"player": "Pickup", "via": "add"}],
        "b": [{"player": "Solid", "via": "draft", "round": 1}],
    }
    points = {"a": {"Star": 90.0, "Gem": 60.0, "Pickup": 50.0},
              "b": {"Solid": 100.0}}
    card = draft_scorecard(rosters, points)
    a = card["a"]
    assert a["drafted"] == 150.0 and a["total"] == 200.0 and a["share"] == 0.75
    assert a["early"] == [(1, "Star", 90.0), (2, "Bust", 0.0)]   # busts stay listed
    assert a["best"] == [(1, "Star", 90.0), (10, "Gem", 60.0)]
    assert a["rank"] == 1 and card["b"]["rank"] == 2
    assert draft_scorecard({}, {}) == {}


def test_starter_points_and_best_moves():
    from lib.halfway import starter_points, best_moves
    by_week = {
        1: {"lexi": [{"player": "Love", "starter": True, "actual": 27.2},
                     {"player": "Shaheed", "starter": False, "actual": 11.3}]},
        2: {"lexi": [{"player": "Love", "starter": True, "actual": 21.2},
                     {"player": "Douglas", "starter": True, "actual": 16.1},
                     {"player": "Bye", "starter": True, "actual": None}]},
    }
    pts = starter_points(by_week)["lexi"]
    assert pts == {"Love": 48.4, "Douglas": 16.1}          # bench + no-score skipped
    assert best_moves(["Douglas", "Love", "Shaheed", "Love"], pts) == [
        ("Love", 48.4), ("Douglas", 16.1)]
    assert best_moves(["Nobody"], pts) == []


def test_read_yaml_cache_is_safe():
    """Cached parses: a caller's edits never leak into the next read, and a file
    rewritten mid-run is read afresh."""
    import tempfile
    from lib.data import _read_yaml
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.yml"
        p.write_text("games: [1, 2]\n")
        _read_yaml(p)["games"].append(3)
        assert _read_yaml(p) == {"games": [1, 2]}
        p.write_text("games: [1, 2, 3, 4]\n")
        assert _read_yaml(p) == {"games": [1, 2, 3, 4]}


def test_page_templates_include_real_files():
    """The pages our scripts scaffold must include templates that exist: one wrong
    path fails the whole Jekyll build, not just that page."""
    import re
    root = Path(__file__).resolve().parents[2]
    files = [*(root / "scripts").glob("*.py"), *(root / "scripts" / "lib").glob("*.py")]
    found = {(p.name, inc) for p in files
             for inc in re.findall(r"\{%\s*include\s+([\w./-]+\.html)", p.read_text(encoding="utf-8"))}
    assert len({name for name, _ in found}) >= 4            # owner, season, week, halfway
    missing = sorted(f for f in found if not (root / "docs/_includes" / f[1]).is_file())
    assert not missing, missing


def run():
    tests =[v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} tests passed.")


if __name__ == "__main__":
    run()
