#!/usr/bin/env python3
"""Emit the owner data + thin per-owner stub pages.

  docs/_data/owners.yml          - owners-index rows (rendered by docs/teams/index.md)
  docs/_data/owner_profiles.yml  - per-owner profile data, keyed by franchise id
  docs/teams/<id>.md             - a stub page that includes _includes/sections/owner_profile.html

Python computes every display value (records, chip colors, tags, honors, best
finish); the Liquid templates only assemble markup.

    .venv/bin/python scripts/generate_owners.py
"""

from pathlib import Path

import yaml

from lib.data import (load_franchises, load_seasons, short_name_of,
                      latest_roster_snapshot, load_week_rosters)
from lib.keepers import draft_rounds, current_roster_rows
from lib.teams import compute_profiles, empty_profile, rec_str, fmt_titles, split_titles
from lib.overrides import load_overrides
from lib.render import warm_heat, heat_color
from lib.standings import pct_string, win_pct

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "teams"
DATA_DIR = ROOT / "docs" / "_data"


def ordinal(n):
    if n is None:
        return "—"
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def sorted_profiles(profiles):
    return sorted(
        profiles.values(),
        key=lambda p: (p["titles"], p["reg"]["win_pct"], p["reg"]["w"]),
        reverse=True,
    )


def _best_finish_data(p):
    outright, co = split_titles(p["champ_years"])
    if outright:
        return {"type": "shiva", "years": outright}
    if co:
        return {"type": "cochamp", "years": co}
    best = p["best_finish"]
    yrs = sorted(s["year"] for s in p["seasons"] if s["finish"] == best)
    return {"type": "place", "ordinal": ordinal(best), "years": yrs}


def _game_tile(g):
    """Shape a best/worst single-game score for the résumé tile: the score plus
    a compact context (short year + opponent). None when the owner has no games."""
    if not g:
        return None
    return {"score": g["score"], "year": g["year"], "opp": g["opp"]}


def _season_tag(s):
    if s.get("in_progress"):     # nothing decided yet — no Shiva/Sacko tag
        return None
    if s["is_co"]:
        return "cochamp"
    if s["finish"] == 1:
        return "shiva"
    if s["finish"] == s["team_count"]:
        return "sacko"
    return None


# --- Owners index -----------------------------------------------------------

def latest_logos(seasons):
    """{fid: logo URL} using each franchise's most recent season logo (later years
    win), from the season YAML `team_logos:` blocks. Empty until an import with a
    logo-aware client has run."""
    out = {}
    for s in sorted(seasons, key=lambda s: s["season"]):
        for fid, url in (s.get("team_logos") or {}).items():
            if url:
                out[fid] = url
    return out


def _owner_row(p, logos=None):
    reg = p["reg"]
    return {
        "id": p["id"], "name": p["name"], "seasons": p["seasons_count"],
        "logo": (logos or {}).get(p["id"], ""),
        "record": rec_str(reg["w"], reg["l"], reg["t"]),
        "win_pct": pct_string(reg["win_pct"]), "win_color": heat_color(reg["win_pct"], 0.3, 0.7),
        "titles": fmt_titles(p["titles"]), "sackos": p["sackos"],
        "trades": p.get("trades", 0),
        "best_finish": _best_finish_data(p),
    }


def current_roster(seasons):
    """Franchise ids fielding a team in the most recent season on record —
    including an in-progress one — i.e. the league's current membership. This is
    what makes an owner 'active': a mid-season ownership change (a new manager in
    this year's `teams:`) flips who's active even before the season is final."""
    if not seasons:
        return set()
    latest = max(seasons, key=lambda s: s["season"])
    return set((latest.get("teams") or {}).keys())


def draft_heatmap(seasons, franchises, roster=None):
    """Owners × draft-slot grid: how many times each owner drafted from each slot
    (slot 1 = the 1.01), across every draft on record — including an in-progress
    season's projected order. Active owners (in `roster`) come first, then
    inactive; within each group by total picks then name. Each cell carries a heat
    color scaled to the busiest cell. Returns None when no draft data exists."""
    roster = roster or set()
    counts = {}                       # fid -> {slot: n}
    max_slot = 0
    for season in seasons:
        order = season.get("draft_order") or []
        max_slot = max(max_slot, len(order))
        for slot, fid in enumerate(order, start=1):
            row = counts.setdefault(fid, {})
            row[slot] = row.get(slot, 0) + 1
    if not counts:
        return None

    slots = list(range(1, max_slot + 1))
    max_count = max(n for d in counts.values() for n in d.values())
    rows = []
    for fid, d in counts.items():
        cells = [{"slot": s, "count": d.get(s, 0),
                  "color": heat_color(d.get(s, 0), 0, max_count) if d.get(s) else None}
                 for s in slots]
        rows.append({
            "id": fid if fid in franchises else None,
            "name": short_name_of(fid, franchises),
            "total": sum(d.values()), "cells": cells,
        })
    rows.sort(key=lambda r: (r["id"] not in roster, -r["total"], r["name"].lower()))
    return {"slots": slots, "max": max_count, "rows": rows}


def tx_heatmap(profiles, roster=None):
    """Owners × season grid of waiver/FA moves (adds + drops), built from the
    per-year totals on each profile — so only seasons with known transaction data
    appear as columns, plus a trailing Tx/yr figure. Rows are sorted by Tx/yr
    (busiest managers first), then name. Each cell is heat-scaled to the busiest
    cell; a cell is blank when the owner didn't play that year or made no moves
    (matching the draft heatmap). Returns None until any transaction data exists."""
    roster = roster or set()
    year_set = set()
    for p in profiles.values():
        year_set |= set(p.get("tx_year", {}))
    years = sorted(year_set)
    if not years:
        return None

    all_counts = [n for p in profiles.values() for n in p.get("tx_year", {}).values()]
    max_count = max(all_counts) if all_counts else 0
    rows = []
    for p in profiles.values():
        d = p.get("tx_year", {})
        if not d:
            continue
        cells = [{"year": y, "count": d.get(y),
                  "color": heat_color(d[y], 0, max_count) if d.get(y) else None}
                 for y in years]
        rows.append({"id": p["id"], "name": p["short"],
                     "total": sum(d.values()), "tx_per_year": p.get("tx_per_year", 0.0),
                     "cells": cells})
    # Active owners first, then inactive; within each by Tx/yr (busiest first).
    rows.sort(key=lambda r: (r["id"] not in roster, -r["tx_per_year"],
                             r["name"].lower()))
    return {"years": years, "max": max_count, "rows": rows}


def finish_heatmap(profiles, roster=None):
    """Owners × season grid of where each manager finished that year (1 = Shiva,
    last = Sacko). A hotter cell is a better finish, normalized within that
    season's field size (10- and 12-team years are comparable). Rows are sorted by
    average finish (best first), active owners above inactive; a blank cell means
    the owner didn't play that year (or it's still in progress). Returns None until
    there's a finished season."""
    roster = roster or set()
    year_tc = {}                       # year -> that season's team count
    for p in profiles.values():
        for s in p.get("seasons", []):
            if s.get("in_progress"):
                continue
            year_tc[s["year"]] = max(year_tc.get(s["year"], 0), s.get("team_count") or 0)
    years = sorted(year_tc)
    if not years:
        return None
    rows = []
    for p in profiles.values():
        fin = {s["year"]: s["finish"] for s in p.get("seasons", [])
               if not s.get("in_progress")}
        if not fin:
            continue
        cells = []
        for y in years:
            f = fin.get(y)
            tc = year_tc.get(y, 0)
            color = heat_color(tc - f, 0, tc - 1) if f and tc > 1 else None
            cells.append({"year": y, "finish": f, "color": color})
        rows.append({"id": p["id"], "name": p["short"],
                     "avg_finish": p.get("avg_finish"), "cells": cells})
    rows.sort(key=lambda r: (r["id"] not in roster,
                             r["avg_finish"] if r["avg_finish"] is not None else 99,
                             r["name"].lower()))
    return {"years": years, "rows": rows}


def owners_data(profiles, roster, logos=None):
    ranked = sorted_profiles(profiles)
    return {
        "active": [_owner_row(p, logos) for p in ranked if p["id"] in roster],
        "inactive": [_owner_row(p, logos) for p in ranked if p["id"] not in roster],
    }


# --- Per-owner profile ------------------------------------------------------

def _honors(p):
    bits = []
    outright, co = split_titles(p["champ_years"])
    if outright:
        bits.append({"emoji": "🏆", "text": f"{len(outright)}× Shiva ({', '.join(map(str, outright))})", "strong": True})
    if co:
        bits.append({"emoji": "🤝", "text": f"Co-champ ({', '.join(map(str, co))})", "strong": True})
    if p["runner_ups"]:
        bits.append({"emoji": "🥈", "text": f"{p['runner_ups']}× Runner-Up", "strong": False})
    if p["thirds"]:
        bits.append({"emoji": "🥉", "text": f"{p['thirds']}× Third", "strong": False})
    if p["sackos"]:
        yrs = ", ".join(str(y) for y in sorted(p["sacko_years"]))
        bits.append({"emoji": "💩", "text": f"{p['sackos']}× Sacko ({yrs})", "strong": True})
    if p["berths"]:
        bits.append({"emoji": "", "text": f"{p['berths']}× Playoffs", "strong": False})
    return bits


def _season_rows(p, logos_by_year=None):
    logos_by_year = logos_by_year or {}
    # Heat-scale the PF chips over completed seasons only — an in-progress season
    # has a partial (low) total that would skew the scale and mis-color itself, so
    # it shows its running PF without a heat chip.
    pfs = [s["pf"] for s in p["seasons"]
           if s["pf"] is not None and not s.get("in_progress")]
    lo, hi = (min(pfs), max(pfs)) if pfs else (0, 0)
    rows = []
    for s in p["seasons"]:
        row = {"year": s["year"], "team": s["team"], "tag": _season_tag(s),
               "logo": logos_by_year.get(s["year"], {}).get(p["id"], ""),
               "finish": ordinal(s["finish"]), "record": s["record"],
               "tx": s.get("tx"),      # moves that year; None when no data (renders "—")
               "in_progress": s.get("in_progress", False)}
        if s["pf"] is not None:
            row["pf"] = s["pf"]
            row["pa"] = s["pa"]
            if not s.get("in_progress"):
                row["pf_color"] = heat_color(s["pf"], lo, hi)
        rows.append(row)
    return rows


def _h2h_rows(p, profiles):
    opps = [(oid, r) for oid, r in p["h2h"].items() if oid in profiles]
    opps.sort(key=lambda kv: profiles[kv[0]]["short"].lower())
    rows = []
    for oid, r in opps:
        games = r["w"] + r["l"] + r["t"]
        wp = win_pct(r["w"], r["l"], r["t"])
        rows.append({
            "opp_id": oid, "opp_short": profiles[oid]["short"],
            "record": rec_str(r["w"], r["l"], r["t"]),
            "win_pct": pct_string(wp), "win_color": warm_heat(wp),
            "avg_pf": round(r["pf"] / games, 1), "avg_pa": round(r["pa"] / games, 1),
        })
    return rows


def _profile_data(p, profiles, logos=None, logos_by_year=None):
    reg = p["reg"]
    return {
        "name": p["name"],
        "nickname": p.get("nickname", ""),
        "logo": (logos or {}).get(p["id"], ""),
        "honors": _honors(p),
        "resume": {
            "all_time": rec_str(reg["w"], reg["l"], reg["t"]),
            "win_pct": pct_string(reg["win_pct"]),
            "titles": fmt_titles(p["titles"]),
            "sackos": p["sackos"],
            "playoff_apps": p["berths"],
            "trades": p.get("trades", 0),
            "trades_known": p.get("trades_known", True),
            "tx_per_year": p.get("tx_per_year", 0.0),
            "tx_known": p.get("transactions_known", True),
            "seasons": p["seasons_count"],
            "best_finish": _best_finish_data(p),
            "avg_finish": p.get("avg_finish"),
            "high_game": _game_tile(p.get("high_game")),
            "low_game": _game_tile(p.get("low_game")),
        },
        "seasons": _season_rows(p, logos_by_year),
        "h2h": _h2h_rows(p, profiles),
        "trades": p.get("trade_log", []),
        "trades_known": p.get("trades_known", True),
        "keepers": p.get("keeper_log", []),
    }


STUB = """---
layout: owner
title: {name}
permalink: /teams/{id}/
owner_id: {id}
---
{{% assign profile = site.data.owner_profiles[page.owner_id] %}}
{{% include sections/owner_profile.html p=profile %}}
"""


def main():
    franchises = load_franchises()
    # Include the in-progress season: its live record counts toward all-time
    # totals and shows as a season-by-season row (compute_profiles awards no
    # title/sacko for it). Trades already counted from the same list.
    seasons = load_seasons(include_in_progress=True)
    overrides = load_overrides()
    profiles = compute_profiles(seasons, franchises, overrides)

    # A current owner with no season at all yet still lists as active via a
    # zero-stat profile (safety net; a rostered owner normally has a live row).
    roster = current_roster(seasons)
    for fid in roster:
        if fid not in profiles:
            profiles[fid] = empty_profile(fid, franchises)

    logos = latest_logos(seasons)
    logos_by_year = {s["season"]: (s.get("team_logos") or {}) for s in seasons}
    owners = owners_data(profiles, roster, logos)
    # Finish History heatmap — where each manager placed every year, sorted by
    # average finish (active owners above inactive).
    fin_hm = finish_heatmap(profiles, roster)
    if fin_hm:
        owners["finish_heatmap"] = fin_hm
    # Draft Order History heatmap — every draft on record, including 2026's
    # projected order; active owners first, then inactive.
    heatmap = draft_heatmap(seasons, franchises, roster)
    if heatmap:
        owners["draft_heatmap"] = heatmap
    # Transaction History heatmap — waiver/FA moves per owner per season, over the
    # years we have data for. Same layout as the draft heatmap.
    tx_hm = tx_heatmap(profiles, roster)
    if tx_hm:
        owners["tx_heatmap"] = tx_hm

    # Roster history: every player a franchise rostered each season (see the
    # importer's `rosters:` block), newest year first. Only years with data show.
    owner_rosters = {}
    for s in seasons:
        for fid, entries in (s.get("rosters") or {}).items():
            owner_rosters.setdefault(fid, {})[s["season"]] = entries
    profiles_data = {pid: _profile_data(p, profiles, logos, logos_by_year)
                     for pid, p in profiles.items()}
    for fid, by_year in owner_rosters.items():
        if fid in profiles_data:
            profiles_data[fid]["rosters"] = [
                {"year": y, "players": by_year[y]} for y in sorted(by_year, reverse=True)]

    # Current roster: each active owner's players in the newest weekly snapshot,
    # with what each would cost to keep (from that season's draft rounds).
    snap = latest_roster_snapshot()
    if snap:
        year, week = snap
        season = next((s for s in seasons if s["season"] == year), {})
        rounds = draft_rounds(season)
        for fid, players in load_week_rosters(year, week, franchises).items():
            if fid in profiles_data and fid in roster:
                profiles_data[fid]["current_roster"] = {
                    "year": year, "week": week,
                    "players": current_roster_rows(players, rounds)}

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "owners.yml").write_text(
        yaml.safe_dump(owners, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (DATA_DIR / "owner_profiles.yml").write_text(
        yaml.safe_dump(profiles_data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    # Owner pages are scaffolded once, then hand-editable: only create a stub
    # for an owner that doesn't have a page yet. Delete a page to regenerate it.
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    created = 0
    for pid, p in profiles.items():
        path = OUT_DIR / f"{pid}.md"
        if not path.exists():
            path.write_text(STUB.format(name=p["name"], id=pid), encoding="utf-8")
            created += 1

    print(f"Wrote docs/_data/owners.yml, owner_profiles.yml; "
          f"created {created} new owner page(s), kept {len(profiles) - created} as-is")


if __name__ == "__main__":
    main()
