#!/usr/bin/env python3
"""Pull the league's data from ESPN into data/. Run it through scripts/update.sh,
which rebuilds the site afterwards.

    import_espn.py [what ...] [season ...] [options]

Words say what to pull, numbers say which seasons. With no words it pulls all of:

    scores     games, standings, team names     -> data/seasons/<year>.yml
    rosters    this week's lineups, projections -> data/rosters/, and the season file
    moves      draft, trades, adds and drops    -> data/seasons/<year>.yml
    schedule   NFL kickoff times                -> data/nfl_schedule/<year>.yml
    rules      scoring and lineup settings      -> data/settings.yml

Two more run only when named:

    projections   this week's pre-game line, saved once  -> data/projections/
    trades        one manager's trade details, with --cookies FILE. ESPN shows a
                  trade's contents only to the managers in it.

With no season it updates the unfinished one (lib.state.season_to_update). A
complete season is history: only `rules` and `trades` touch it without --patch.

Each season file is read once, updated by each pull, and written once. Hand-kept
fields (`draft_order`, `state_locked`) pass through untouched. Nothing here runs
when the site builds. Private league: put your ESPN cookies in .espn-cookies (see
.espn-cookies.example).
"""

import argparse
import datetime
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

try:
    from the_league_espn_api import League, ApiError
    from the_league_espn_api import DEFAULT_LEAGUE_ID, HOST, build_headers, fetch
except ImportError:
    sys.exit("the-league-espn-api is not installed. Run: pip install -r requirements-dev.txt")

from lib.data import load_seasons, load_settings
from lib.rules import format_from_settings, roster_map_from_settings, scoring_map_from_settings
from lib.season_file import dump_season, read_season, settle, write_season
from lib.standings import get_standings
from lib.state import (game_final, game_has_score, played_state, season_to_update,
                       state_at_least, state_of)

ROOT = Path(__file__).resolve().parent.parent
ROSTERS_DIR = ROOT / "data" / "rosters"
PROJECTIONS_DIR = ROOT / "data" / "projections"
NFL_SCHEDULE_DIR = ROOT / "data" / "nfl_schedule"
FRANCHISES_PATH = ROOT / "data" / "franchises.yml"
SETTINGS_PATH = ROOT / "data" / "settings.yml"
COOKIES_PATH = ROOT / ".espn-cookies"

EVERYTHING = ["scores", "rosters", "moves", "schedule", "rules"]
ON_REQUEST = ["projections", "trades"]
FROZEN_OK = {"rules", "trades"}         # safe on a complete season


def note(text):
    print(f"  {text}", file=sys.stderr)


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def ask(what, fetch_rows):
    """Rows from ESPN, or None when it won't give them (old seasons 404). Callers
    keep what's on file then, so a bad response never wipes good data."""
    try:
        return fetch_rows()
    except ApiError as e:
        note(f"{what} unavailable (ESPN {getattr(e, 'status', e)}); kept what's on file.")
        return None


def clean_name(text):
    """Collapse ESPN's stray double-spaces / trailing spaces in a team name."""
    return re.sub(r"\s+", " ", text or "").strip()


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "unknown"


def merge_trade_sets(existing, fresh):
    """Union trades by ESPN trade id, preferring the fully-detailed version over an
    undetailed 'accepted' stub. This is what lets managers' cookies arrive one at a
    time: each import fills in the trades that account can see without dropping
    detail an earlier import already recorded."""
    by_id = {}
    for t in list(existing) + list(fresh):
        tid = t.get("id")
        if tid is None:
            continue
        cur = by_id.get(tid)
        if cur is None or (not cur.get("assets") and t.get("assets")):
            by_id[tid] = t
    return sorted(by_id.values(), key=lambda x: (x.get("week") or 0, x.get("teams") or []))


def resolve_franchises(team_rows, registry):
    """Map each team_id -> franchise id, updating `registry` (list of dicts).

    Matches an existing franchise by SWID so the same owner keeps one id across
    seasons; records each season's team name as an alias. A brand-new owner is
    seeded with their first name (our public display convention).
    """
    by_swid = {f["espn_swid"]: f for f in registry if f.get("espn_swid")}
    used_ids = {f["id"] for f in registry}
    team_to_fid = {}

    for t in team_rows:
        swid = t.get("manager_id") or None
        team_name = clean_name(t.get("team_name"))
        display = (t.get("first_name") or "").strip() or clean_name(t.get("user_name")) or team_name
        entry = by_swid.get(swid) if swid else None

        if entry is None:
            base = slug(display or team_name)
            fid = base
            i = 2
            # Always de-dupe against ids already in use — even for a SWID owner.
            # A new owner whose first name slugs to an id another franchise already
            # holds (e.g. a second "Lexi") must get a distinct id, or two registry
            # entries would collide on one id and share a /teams/<id>/ page.
            while fid in used_ids:
                fid, i = f"{base}-{i}", i + 1
            entry = {"id": fid, "name": display or team_name, "aliases": []}
            if swid:
                entry["espn_swid"] = swid
                by_swid[swid] = entry
            registry.append(entry)
            used_ids.add(fid)

        if display and (not entry.get("name") or entry["name"] == entry["id"]):
            entry["name"] = display
        if team_name and team_name not in entry.setdefault("aliases", []):
            entry["aliases"].append(team_name)

        team_to_fid[t["team_id"]] = entry["id"]

    return team_to_fid


def _pick_label(overall, team_count):
    """A traded draft pick as 'round.pick' (e.g. 1.11), from its overall number."""
    try:
        o = int(overall)
    except (TypeError, ValueError):
        return "draft pick"
    if team_count and team_count > 0:
        rnd, pir = (o - 1) // team_count + 1, (o - 1) % team_count + 1
        return f"{rnd}.{pir:02d} pick"
    return f"pick {o}"


def build_trades(trade_rows, team_to_fid, team_count):
    """Group the client's per-asset trade rows into one entry per completed trade,
    franchise-keyed: {week, teams (participants), assets [{from, to, label}]}.

    ESPN only reveals a trade's contents to its participants, so trades the
    merged accounts didn't take part in come back with `contents_available:
    False`. We keep those too, marked `complete: false` with `assets: []` and
    only the accepting franchise in `teams` (the one side ESPN does tell us) —
    so the trade still counts, but downstream knows its details are unknown.
    Every entry has an explicit `complete` flag."""
    groups = defaultdict(list)
    for r in trade_rows:
        groups[r["trade_id"]].append(r)

    trades = []
    for tid, items in groups.items():
        week = items[0].get("scoring_period") or 0
        participants, assets = set(), []
        for r in items:
            if r.get("asset_type") not in ("player", "draft_pick"):
                continue  # 'unavailable' row — no item detail for this account
            f = team_to_fid.get(r.get("from_team_id"))
            t = team_to_fid.get(r.get("to_team_id"))
            for fid in (f, t):
                if fid:
                    participants.add(fid)
            if r.get("asset_type") == "player":
                label = r.get("player_name") or "player"
            else:
                label = _pick_label(r.get("draft_pick_overall"), team_count)
            assets.append({"from": f, "to": t, "label": label})

        if assets:
            # Fully detailed — no `complete` flag needed (absent == complete).
            trades.append({
                "id": tid,
                "week": week,
                "teams": sorted(participants),
                "assets": assets,
            })
        else:
            # Contents unknown to us: record it with just the accepting side so
            # the trade is still counted, flagged incomplete.
            acceptor = next((team_to_fid.get(r.get("to_team_id")) for r in items
                             if team_to_fid.get(r.get("to_team_id"))), None)
            trades.append({
                "id": tid,
                "week": week,
                "teams": [acceptor] if acceptor else [],
                "assets": [],
                "complete": False,
            })
    trades.sort(key=lambda x: (x["week"], x["teams"]))
    return trades


def build_transactions(tx_rows, team_to_fid):
    """Per-franchise waiver/free-agent activity from `League.transactions()` rows:
    {fid: {adds, drops, moves}}. Every add and every drop is one move (a claim
    that drops a player is two moves). Adds/drops are league-wide on ESPN, so
    these counts are exact whenever the endpoint returns."""
    counts = {}
    for r in tx_rows or []:
        fid = team_to_fid.get(r.get("team_id"))
        if not fid:
            continue
        c = counts.setdefault(fid, {"adds": 0, "drops": 0})
        action = r.get("action")
        if action == "ADD":
            c["adds"] += 1
        elif action == "DROP":
            c["drops"] += 1
    for c in counts.values():
        c["moves"] = c["adds"] + c["drops"]
    return counts


def build_keepers(draft_rows, team_to_fid):
    """Kept players this season, franchise-keyed: {fid, round, player}. A keeper is
    a drafted pick flagged keeper=True, and its round is the cost. Empty before the
    league started keeping players."""
    out = []
    for p in draft_rows or []:
        if not p.get("keeper"):
            continue
        out.append({
            "fid": team_to_fid.get(p.get("team_id")),
            "round": p.get("round"),
            "player": clean_name(p.get("player_name")),
        })
    out.sort(key=lambda k: (k["round"] or 0, k["player"]))
    return out


def build_matchups(matchup_rows, team_to_fid):
    """Franchise-keyed games — the full schedule in three states:

      - final   : ESPN decided a winner (HOME/AWAY/TIE) → carries scores, no flag.
      - live     : undecided but points are on the board (game in progress) →
                   carries live scores + `final: false` (shown, but never counted).
      - future  : undecided with no points yet → `played: false`, no scores.

    Only complete weeks (all games final) count toward season stats — see
    lib.data.complete_weeks. Final games omit the flags so finished seasons dump
    byte-identically. Byes are skipped; home/away is assigned by team id for
    diff-clean re-imports."""
    out = []
    for m in matchup_rows:
        winner = m.get("winner")
        if winner == "BYE":
            continue
        h_id, a_id = m.get("home_team_id"), m.get("away_team_id")
        if not h_id or not a_id:
            continue
        final = winner in ("HOME", "AWAY", "TIE")
        hs, as_ = m.get("home_score"), m.get("away_score")
        live = (not final) and bool((hs or 0) or (as_ or 0))   # undecided w/ points
        if a_id < h_id:             # normalize: lower team id is "home"
            h_id, a_id, hs, as_ = a_id, h_id, as_, hs
        row = {
            "week": m["week"],
            "home": team_to_fid.get(h_id),
            "away": team_to_fid.get(a_id),
            "playoff": bool(m.get("is_playoff")),
        }
        if final or live:
            row["home_score"] = round(float(hs or 0), 2)
            row["away_score"] = round(float(as_ or 0), 2)
            if live:
                row["final"] = False
        else:
            row["played"] = False
        out.append(row)
    out.sort(key=lambda x: (x["week"], x["home"] or ""))
    return out


def preserve_final_matchups(existing, fresh):
    """A game never un-finishes. If a matchup was already recorded final on disk,
    keep that final row even when a later ESPN pull briefly reports it as still
    live (ESPN can lag in stamping the winner after the last whistle). This is what
    lets a week be finalized right after its final game — for an early recap —
    without a subsequent import walking it back. Matched by (week, home, away)."""
    was_final = {(m.get("week"), m.get("home"), m.get("away")): m
                 for m in (existing or []) if game_final(m) and game_has_score(m)}
    out = []
    for m in fresh:
        key = (m.get("week"), m.get("home"), m.get("away"))
        prior = was_final.get(key)
        if prior is not None and m.get("final") is False:
            out.append(prior)          # keep the finalized row, don't demote it
        else:
            out.append(m)
    return out


def write_week_rosters(rows, week, year, team_rows, out_dir=ROSTERS_DIR):
    """Persist a week's per-player roster rows to
    data/rosters/<year>-week-<nn>.yml so the weekly preview/recap builders can
    read player scorelines offline instead of re-fetching from ESPN.

    Keyed by owner SWID (`manager_id`) so it stays joinable to a franchise even
    when a team is renamed — the same join `data/projections/` uses. This writes
    one week's file in place; `snapshot_rosters` decides which weeks to (re)write —
    the current week is refreshed as actuals fill in, past weeks are kept once
    captured.

    Each entry is one team: {manager_id, team_id, team_name, players:[{player,
    pos, starter, proj, actual, injury, pro_team, bye_week}]}. `pro_team` is the
    NFL abbreviation and `bye_week` that team's bye — static per player, so any
    week's snapshot can say who's off this week or next. Returns the written Path, or None if
    there was nothing joinable to write.

    Injuries are preserved across re-imports: ESPN clears a player's injury status
    once the week is final, so a post-game import would otherwise blank out the OUT/
    QUESTIONABLE flags a mid-week import captured. When the fresh status is empty we
    fall back to whatever this week's file already recorded — injuries are critical
    fantasy context, so we never let a blank overwrite a known one. (Capture is still
    best mid-week: run the update while the week is live to catch statuses first.)"""
    tid_to_swid = {t.get("team_id"): (t.get("manager_id") or "") for t in (team_rows or [])}
    tid_to_name = {t.get("team_id"): t.get("team_name", "") for t in (team_rows or [])}

    # Injuries already recorded for this week — {(team_id, player): status} — so a
    # later, injury-cleared import doesn't erase them.
    prev_injury = {}
    target = out_dir / f"{year}-week-{week:02d}.yml"
    if target.exists():
        try:
            old = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
            for e in old.get("rosters") or []:
                tid = e.get("team_id")
                for p in e.get("players") or []:
                    if p.get("injury"):
                        prev_injury[(tid, p.get("player"))] = p["injury"]
        except (OSError, yaml.YAMLError):
            prev_injury = {}

    def num(v):
        return round(float(v), 2) if isinstance(v, (int, float)) else None

    by_team = {}
    for r in rows or []:
        tid = r.get("team_id")
        swid = r.get("manager_id") or tid_to_swid.get(tid) or ""
        key = (tid, swid)
        entry = by_team.setdefault(key, {
            "manager_id": swid,
            "team_id": tid,
            "team_name": tid_to_name.get(tid, ""),
            "players": [],
        })
        entry["players"].append({
            "player": r.get("player_name"),
            "pos": r.get("position"),
            "starter": bool(r.get("starter")),
            "proj": num(r.get("projected")),
            "actual": num(r.get("actual")),
            # Fresh status wins; a blank falls back to what we already recorded.
            "injury": r.get("injury") or prev_injury.get((tid, r.get("player_name")), ""),
            "pro_team": r.get("pro_team") or "",
            "bye_week": r.get("bye_week") or None,
        })

    entries = [v for _, v in sorted(by_team.items(), key=lambda kv: kv[0][0] or 0)]
    if not entries:
        return None

    doc = {
        "season": year,
        "week": week,
        "captured_at": now_utc(),
        "rosters": entries,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{year}-week-{week:02d}.yml"
    out.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    try:
        shown = out.relative_to(ROOT)
    except ValueError:
        shown = out
    print(f"Rosters: wrote {shown} — week {week}, {len(entries)} teams.", file=sys.stderr)
    return out


def snapshot_rosters(lg, year, team_rows, current_week, current_rows, out_dir=ROSTERS_DIR):
    """Persist a per-week roster snapshot for every week 1..current_week, so the
    full season is kept on disk for future reference — not just the live week.

    Past weeks are **write-once**: if their file already exists it's left alone
    (their actuals are final and stable), so we don't clobber history and we only
    ever back-fill the weeks we're missing. The current week is **refreshed** every
    import so its actuals fill in as games go final; its rows were already fetched
    for projections, so they're reused without a second call. Degrades quietly per
    week if ESPN can't return an older week."""
    for w in range(1, current_week + 1):
        target = out_dir / f"{year}-week-{w:02d}.yml"
        if w == current_week:
            rows = current_rows
        elif target.exists():
            continue                       # already captured — leave final data intact
        else:
            try:
                rows = lg.rosters(week=w)   # back-fill a week we never snapshotted
            except Exception as e:          # network/auth/API — skip just this week
                print(f"NOTE: rosters for week {w} unavailable ({e}); skipped.",
                      file=sys.stderr)
                continue
        if rows:
            write_week_rosters(rows, w, year, team_rows, out_dir=out_dir)


def build_nfl_schedule(data):
    """ESPN's `proTeamSchedules_wl` JSON -> the season's NFL games, one row each:
    [{week, kickoff, away, home}], sorted by kickoff. `kickoff` is ISO-8601 UTC
    ('2026-10-09T00:15:00Z'), `away`/`home` upper-cased team abbreviations, `week`
    the fantasy scoring period. Every game is listed under both teams in ESPN's
    payload; de-duplicated by game id."""
    teams = (data.get("settings") or {}).get("proTeams") or []
    abbrev = {t.get("id"): (t.get("abbrev") or "").upper() for t in teams}
    seen, games = set(), []
    for t in teams:
        for period, rows in (t.get("proGamesByScoringPeriod") or {}).items():
            for g in rows or []:
                if g.get("id") in seen or not g.get("date"):
                    continue
                seen.add(g.get("id"))
                ko = datetime.datetime.fromtimestamp(g["date"] / 1000, datetime.timezone.utc)
                games.append({"week": int(period),
                              "kickoff": ko.strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "away": abbrev.get(g.get("awayProTeamId"), ""),
                              "home": abbrev.get(g.get("homeProTeamId"), "")})
    games.sort(key=lambda g: (g["kickoff"], g["away"]))
    return games


def fetch_nfl_schedule(year, sport="ffl", timeout=30):
    """The season's NFL schedule from ESPN's public, league-independent pro
    schedule view (no cookies) — the same view the client reads bye weeks from,
    kept here with its kickoff times. Returns [] if ESPN refuses or is unreachable."""
    url = f"{HOST}/apis/v3/games/{sport}/seasons/{year}?view=proTeamSchedules_wl"
    try:
        return build_nfl_schedule(json.loads(fetch(url, build_headers(), timeout)))
    except Exception as e:                  # network/HTTP/JSON — non-fatal
        print(f"NOTE: NFL schedule for {year} unavailable ({e}); skipped.", file=sys.stderr)
        return []


def write_nfl_schedule(games, year, out_dir=NFL_SCHEDULE_DIR):
    """Persist the NFL schedule to data/nfl_schedule/<year>.yml. Rewritten every
    import (flexed games move), with no timestamp, so an unchanged schedule makes
    no diff. Returns the Path, or None when there was nothing to write."""
    if not games:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{year}.yml"
    header = ("# NFL kickoff times (UTC) from ESPN's public pro schedule. Written by\n"
              "# scripts/import_espn.py — don't hand-edit. Orders a fantasy week's\n"
              "# scoring by game window (Thursday night ... Monday night).\n")
    rows = "\n".join(f"  - {{ week: {g['week']}, kickoff: '{g['kickoff']}', "
                     f"away: '{g['away']}', home: '{g['home']}' }}" for g in games)
    out.write_text(f"{header}season: {year}\ngames:\n{rows}\n", encoding="utf-8")
    return out


def build_rosters(draft_rows, tx_rows, trades, team_to_fid):
    """Everyone who was on each franchise's roster this season, franchise-keyed:
    {fid: [{player, via, round|week, waiver?}]}.

    The union of three sources, deduped by player name and tagged with how the
    player *first* arrived (earliest wins; draft is treated as before week 1):
      - drafted picks (from the draft),
      - waiver / free-agent ADDs (from transactions; 2018+ only),
      - trade acquisitions (assets received; draft-pick assets are skipped).
    Players are ordered by arrival. Recomputed in full each import — the sources
    are league-wide/complete, so no on-disk merge is needed."""
    rosters = {}   # fid -> {name_key: entry (+ _sort)}

    def consider(fid, name, sort_key, entry):
        if not fid or not name:
            return
        team = rosters.setdefault(fid, {})
        key = name.strip().lower()
        cur = team.get(key)
        if cur is None or sort_key < cur["_sort"]:
            team[key] = {**entry, "_sort": sort_key}

    for p in draft_rows or []:
        if p.get("player_id") in (None, -1):
            continue
        # Sort drafted players by draft order (overall pick, else round), and keep
        # them ahead of any in-season trade/add — this whole band stays < 0.5.
        overall = p.get("overall_pick")
        rnd = p.get("round") or 0
        sort_key = (overall if overall is not None else rnd * 100) / 10000.0
        consider(team_to_fid.get(p.get("team_id")), p.get("player_name"), sort_key,
                 {"player": p.get("player_name"), "via": "draft", "round": rnd})

    for t in trades or []:
        week = t.get("week") or 0
        for a in t.get("assets") or []:
            label = a.get("label") or ""
            if a.get("to") and label and not label.lower().startswith("pick"):
                consider(a["to"], label, week + 0.5,
                         {"player": label, "via": "trade", "week": week})

    for r in tx_rows or []:
        if r.get("action") != "ADD":
            continue
        week = r.get("scoring_period") or 0
        consider(team_to_fid.get(r.get("team_id")), r.get("player_name"), week + 0.6,
                 {"player": r.get("player_name"), "via": "add", "week": week,
                  "waiver": r.get("type") == "WAIVER"})

    out = {}
    for fid, players in rosters.items():
        entries = sorted(players.values(), key=lambda e: (e["_sort"], e["player"].lower()))
        for e in entries:
            e.pop("_sort", None)
        out[fid] = entries
    return out


def starter_totals(rows):
    """{team_id: projected points}: each team's starters, summed."""
    totals = {}
    for r in rows:
        if r.get("starter") and isinstance(r.get("projected"), (int, float)):
            totals[r["team_id"]] = totals.get(r["team_id"], 0.0) + r["projected"]
    return {tid: round(v, 2) for tid, v in totals.items()}


# --- The pulls. Each takes the ESPN client, the season dict to update, this
# --- season's team rows, and {team_id: franchise id}.

def carry_projections(existing, fresh):
    """Keep the projections already on file for games that aren't final, so a
    scores-only pull doesn't drop them."""
    old = {(m["week"], m["home"], m["away"]): m for m in existing or []}
    for m in fresh:
        if not game_final(m):
            prior = old.get((m["week"], m["home"], m["away"])) or {}
            m.update({k: prior[k] for k in ("home_proj", "away_proj") if k in prior})
    return fresh


def pull_scores(lg, season, team_rows, fids):
    espn = lg.season()
    sched = (lg.league_json("mSettings").get("settings") or {}).get("scheduleSettings") or {}
    matchups = preserve_final_matchups(season.get("matchups"),
                                       build_matchups(espn["matchups"], fids))
    season["matchups"] = carry_projections(season.get("matchups"), matchups)
    season["weeks_in_regular_season"] = (
        sched.get("matchupPeriodCount")
        or max((m["week"] for m in matchups if not m["playoff"]), default=0))

    teams = {fids[t["team_id"]]: clean_name(t["team_name"]) for t in team_rows}
    gone = [f for f in season.get("teams") or {} if f not in teams]
    if gone:
        note(f"Ownership change: {', '.join(gone)} no longer has a team."
             + (" Fix draft_order in the season file by hand."
                if set(gone) & set(season.get("draft_order") or []) else ""))
    season["teams"] = teams
    season["team_logos"] = {fids[t["team_id"]]: t["logo"] for t in team_rows if t.get("logo")}

    # ESPN's playoff seeds, in order. lib.playoff_order.shiva_teams has the league's.
    spots = sched.get("playoffTeamCount") or 0
    seeded = [r for r in espn["standings"] if 0 < (r.get("playoff_seed") or 0) <= spots]
    season["playoff_teams"] = [fids.get(r["team_id"])
                               for r in sorted(seeded, key=lambda r: r["playoff_seed"])]
    # Final places once the season is over, the current order until then.
    if played_state(season) == "complete":
        rank = lambda r: r.get("final_rank") or 999
    else:
        rank = lambda r: (-(r.get("wins") or 0), -(r.get("points_for") or 0.0))
    season["final_standings"] = [fids.get(r["team_id"])
                                 for r in sorted(espn["standings"], key=rank)]
    season["updated_at"] = now_utc()


def pull_rosters(lg, season, team_rows, fids):
    """This week's lineups (and any past week we never captured), plus each team's
    projected total on its game until the game is final."""
    rows = ask("Rosters", lg.rosters)
    if not rows:
        return
    week, totals = rows[0]["week"], starter_totals(rows)
    proj = {fids.get(tid): total for tid, total in totals.items()}
    for m in season.get("matchups") or []:
        if m["week"] == week and not game_final(m):
            for side in ("home", "away"):
                if proj.get(m[side]) is not None:
                    m[side + "_proj"] = proj[m[side]]
    snapshot_rosters(lg, season["season"], team_rows, week, rows)


def pull_moves(lg, season, team_rows, fids, draft_rows):
    """Keepers, trades, adds and drops, and who was on each roster this season."""
    pull_trades(lg, season, team_rows, fids)
    tx_rows = ask("Adds and drops", lg.transactions)
    if tx_rows is not None:
        season["transactions"] = build_transactions(tx_rows, fids)
        season["transactions_known"] = True
    if draft_rows is not None:
        season["keepers"] = build_keepers(draft_rows, fids)
    if not season.get("rosters") or (draft_rows is not None and tx_rows is not None):
        season["rosters"] = build_rosters(draft_rows, tx_rows, season.get("trades"), fids)


def pull_trades(lg, season, team_rows, fids):
    """Trades, merged into what's on file by ESPN trade id. The account asking sees
    every detail of its own trades, so its franchise's count is now exact."""
    rows = ask("Trades", lg.trades)
    if rows is None:
        return
    on_file = season.get("trades") or []
    if any("id" not in t for t in on_file):     # from before trades carried ids
        on_file = []
    season["trades"] = merge_trade_sets(on_file, build_trades(rows, fids, len(fids)))
    season["trades_complete"] = all(t.get("complete", True) for t in season["trades"])
    swid = lambda s: (s or "").strip().strip("{}").upper()
    mine = {fids[t["team_id"]] for t in team_rows
            if swid(lg.swid) and swid(t.get("manager_id")) == swid(lg.swid)}
    season["trades_known_for"] = sorted(mine | set(season.get("trades_known_for") or []))


def pull_projections(lg, season, team_rows):
    """Save the week's projected totals before kickoff: the line results are graded
    against. Written once per week, so the first capture stands."""
    rows = ask("Projections", lg.rosters)
    totals = starter_totals(rows or [])
    if not totals:
        return note("No starter projections yet, so nothing saved.")
    year, week = season["season"], rows[0]["week"]
    out = PROJECTIONS_DIR / f"{year}-week-{week:02d}.yml"
    if out.exists():
        return note(f"{out.relative_to(ROOT)} already saved; kept the pre-game line.")
    teams = {t["team_id"]: t for t in team_rows}
    doc = {"season": year, "week": week, "captured_at": now_utc(),
           "projections": [{"team_id": tid,
                            "manager_id": teams.get(tid, {}).get("manager_id", ""),
                            "team_name": teams.get(tid, {}).get("team_name", ""),
                            "projected": total} for tid, total in sorted(totals.items())]}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    note(f"Wrote {out.relative_to(ROOT)}.")


def pull_rules(lg, year):
    """This season's scoring and lineup settings, as raw ESPN ids (lib/rules.py
    labels them at build time). Other seasons' entries are left alone."""
    settings = (ask("Rules", lambda: lg.league_json("mSettings")) or {}).get("settings") or {}
    scoring, roster = scoring_map_from_settings(settings), roster_map_from_settings(settings)
    if not scoring and not roster:
        return note("No scoring or lineup settings returned.")
    entry = {"season": year, "format": format_from_settings(settings),
             "scoring": {int(k): v for k, v in sorted(scoring.items())},
             "roster": {int(k): v for k, v in sorted(roster.items())}}
    entries = sorted([e for e in load_settings() if e["season"] != year] + [entry],
                     key=lambda e: e["season"])
    SETTINGS_PATH.write_text(
        "# ESPN scoring & roster settings, one entry per season. Written by\n"
        "# scripts/import_espn.py (the `rules` pull) — do not hand-edit. RAW ESPN\n"
        "# stat/slot ids; scripts/lib/rules.py labels them and diffs seasons into the\n"
        "# rulebook's 'Rule changes' log.\n\n"
        + yaml.safe_dump({"seasons": entries}, sort_keys=False, allow_unicode=True),
        encoding="utf-8")


def load_registry():
    """data/franchises.yml as its list of entries."""
    return (yaml.safe_load(FRANCHISES_PATH.read_text(encoding="utf-8"))
            if FRANCHISES_PATH.exists() else None) or []


def save_registry(registry):
    FRANCHISES_PATH.write_text(
        "# Owner -> franchise mapping, maintained by scripts/import_espn.py.\n"
        "# `id` is stable across seasons (keyed off the owner's ESPN SWID). Names are\n"
        "# first-name-only by choice — no last names on the public site. Edit `name`\n"
        "# and `nickname` freely; `nickname` shows as the tagline on the owner's\n"
        "# profile. Add `aliases` if a team name is missing.\n\n"
        + yaml.safe_dump(registry, sort_keys=False, allow_unicode=True),
        encoding="utf-8")


def import_season(year, parts, args):
    """Run the named pulls for one season."""
    season = read_season(year)
    if state_of(season) == "complete" and not args.patch and not args.stdout:
        skipped = [p for p in parts if p not in FROZEN_OK]
        # An all-of-it run on a finished season has nothing to do.
        parts = [] if parts == EVERYTHING else [p for p in parts if p in FROZEN_OK]
        if skipped:
            note(f"{year} is complete, so its history is left alone (--patch overrides).")
        if not parts:
            return
    lg = League(year=year, league_id=args.league_id, cookies_file=(
        args.cookies or os.environ.get("ESPN_COOKIES_FILE") or str(COOKIES_PATH)))
    if not lg.authenticated:
        note("No ESPN cookies found. This is a private league: fill in .espn-cookies.")
    print(f"{year}: {', '.join(parts)}", file=sys.stderr)

    team_rows, registry = lg.teams(), load_registry()
    fids = resolve_franchises(team_rows, registry)

    if {"scores", "rosters", "moves", "trades"} & set(parts):
        # The draft matters to `moves`, and until it's run, to the season's state.
        draft_rows = None
        if "moves" in parts or not state_at_least(season, "season"):
            draft_rows = ask("Draft", lg.draft)
        if "scores" in parts:
            pull_scores(lg, season, team_rows, fids)
        if "moves" in parts:
            pull_moves(lg, season, team_rows, fids, draft_rows)
        elif "trades" in parts:
            pull_trades(lg, season, team_rows, fids)
        if "rosters" in parts and not args.stdout:
            pull_rosters(lg, season, team_rows, fids)

        before, draft = state_of(season), {}
        if not state_at_least(season, "season"):
            order = (lg.league_json("mSettings").get("settings") or {}).get("draftSettings") or {}
            draft = {"draft_order_set": bool(order.get("pickOrder")),
                     "draft_run": any(p.get("player_id") not in (None, -1)
                                      for p in draft_rows or [])}
        settle(season, **draft)
        if args.stdout:
            print(dump_season(season))
            return
        write_season(season)
        save_registry(registry)
        if season["state"] != before:
            note(f"State: {before} → {season['state']}.")
        if "scores" in parts:
            print(records_table(season), file=sys.stderr)

    if "schedule" in parts:
        write_nfl_schedule(fetch_nfl_schedule(year, lg.sport), year)
    if "rules" in parts:
        pull_rules(lg, year)
    if "projections" in parts:
        pull_projections(lg, season, team_rows)


def records_table(season):
    """Regular-season records as computed here, to eyeball against ESPN."""
    rows = sorted(get_standings(season), reverse=True,
                  key=lambda r: (r["wins"] + 0.5 * r["ties"], r["points_for"]))
    return "\n".join(f"  {r['record']:<8} {r['points_for']:>8.1f}  {r['id']}" for r in rows)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description="Pull league data from ESPN. Words say what, numbers say which seasons.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__[__doc__.index("Words say"):])
    ap.add_argument("what", nargs="*", metavar="what|season",
                    help=f"{', '.join(EVERYTHING + ON_REQUEST)}; or a year")
    ap.add_argument("--every-season", action="store_true", help="every season on file")
    ap.add_argument("--patch", action="store_true", help="also rewrite complete seasons")
    ap.add_argument("--cookies", metavar="FILE", help="use this manager's cookie file")
    ap.add_argument("--stdout", action="store_true",
                    help="print the season file instead of writing anything")
    ap.add_argument("--league-id", type=int, default=DEFAULT_LEAGUE_ID,
                    help="another ESPN league")
    args = ap.parse_args(argv)
    if args.cookies and not Path(args.cookies).is_file():
        ap.error(f"no cookie file at {args.cookies}")      # or ESPN's client would use yours
    args.years = [int(w) for w in args.what if w.isdigit()]
    named = [w for w in args.what if not w.isdigit()]
    for w in named:
        if w not in EVERYTHING + ON_REQUEST:
            ap.error(f"don't know how to pull {w!r}: choose from "
                     f"{', '.join(EVERYTHING + ON_REQUEST)}")
    args.parts = [p for p in EVERYTHING + ON_REQUEST if p in named] or EVERYTHING
    return args


def main():
    args = parse_args()
    seasons = load_seasons(include_in_progress=True)
    years = args.years or ([s["season"] for s in seasons] if args.every_season
                           else [season_to_update(seasons, datetime.date.today())])
    failed = []
    for year in years:
        try:
            import_season(year, args.parts, args)
        except ApiError as e:
            failed.append(year)
            print(f"{year}: ESPN refused ({e}). Nothing written for it.", file=sys.stderr)
    if failed:
        sys.exit(f"Failed: {', '.join(map(str, failed))}")


if __name__ == "__main__":
    main()
