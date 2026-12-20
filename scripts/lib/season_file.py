"""Reading and writing one season file, data/seasons/<year>.yml.

A season is read into a plain dict, changed, and written back whole: the same few
keys in the same order with the same comments, so a diff shows only what changed.
`settle` runs before every write, so a file's state always matches its games.
"""

import datetime

import yaml

from .data import SEASONS_DIR, _read_yaml
from .playoff_order import corrected_standings
from .state import next_state


def read_season(year, seasons_dir=SEASONS_DIR):
    """A season's dict, or an empty new one when it has no file yet."""
    path = seasons_dir / f"{year}.yml"
    return _read_yaml(path) if path.exists() else {"season": year, "state": "preseason"}


def settle(season, **draft):
    """Bring the state up to date with the games (lib.state.next_state; `draft` is
    what ESPN says about the draft). A season that's over also gets its final
    order from the league's own bracket, which ESPN's ranking can disagree with."""
    season["state"] = next_state(season, **draft)
    if season["state"] == "complete":
        season["final_standings"] = corrected_standings(season)
    return season


def write_season(season, seasons_dir=SEASONS_DIR):
    path = seasons_dir / f"{season['season']}.yml"
    path.write_text(dump_season(season), encoding="utf-8")
    return path


def dump_season(season):
    """The file's text for a season dict."""
    updated = season.get("updated_at")
    if isinstance(updated, datetime.datetime):
        updated = updated.isoformat(timespec="seconds")
    lines = [
        f"# {season['season']} — imported from ESPN by scripts/import_espn.py. Re-run the importer",
        f"# to refresh; the locked, hand-maintained `draft_order:` below is preserved",
        f"# verbatim across imports. See ../../ARCHITECTURE.md.",
        "",
        f"season: {season['season']}",
        "source: the-league-espn-api",
        # When this season was last pulled from ESPN (UTC). Shown next to the
        # weekly scoreboard's Live badge so a live week says how fresh it is.
        *([f"updated_at: {updated}"] if updated else []),
        f"weeks_in_regular_season: {season['weeks_in_regular_season']}",
        "",
        "# Lifecycle state (see design/season-state.md) — the site renders off this,",
        "# and the importer advances it forward automatically. Set `drafting` by hand;",
        "# add `state_locked: true` to pin the state against auto-advance.",
        f"state: {season['state']}",
    ]
    if season.get("state_locked"):
        lines.append("state_locked: true")
    lines += [
        "",
        "# Draft order (1.01 first), franchise ids. Locked, hand-maintained data —",
        "# preserved verbatim across re-imports; remove the block to hide the draft",
        "# table on the season page.",
    ]
    if season.get("draft_order"):
        lines += ["draft_order:"] + [f"  - {fid}" for fid in season["draft_order"]]
    else:
        lines += ["draft_order: []"]
    lines += [
        "",
        "# This season's team name for each franchise (shown on per-season pages).",
        "teams:",
    ]
    lines += [f'  {fid}: "{name}"' for fid, name in (season.get("teams") or {}).items()]
    if season.get("team_logos"):
        lines += [
            "",
            "# ESPN team logo URL per franchise this season — small badges on the",
            "# owners table and weekly scoreboard. Refreshed each import.",
            "team_logos:",
        ]
        lines += [f'  {fid}: "{url}"' for fid, url in season["team_logos"].items()]
    lines += [
        "",
        "# Franchises seeded into the winners bracket (ESPN playoffSeed <= playoff",
        "# team count), in seed order. Used for the 'made the playoffs' count.",
    ]
    if season.get("playoff_teams"):
        lines += ["playoff_teams:"] + [f"  - {fid}" for fid in season["playoff_teams"]]
    else:
        lines += ["playoff_teams: []  # not seeded yet"]
    lines += [
        "",
        "# Final placement (ESPN's rankCalculatedFinal), used for the finish column.",
    ]
    if season.get("final_standings"):
        lines += ["final_standings:"] + [f"  - {fid}" for fid in season["final_standings"]]
    else:
        lines += ["final_standings: []"]
    if season.get("matchups"):
        lines += ["", "# The full schedule in three states: a final game carries scores; a live",
                  "# (in-progress) game carries scores + `final: false`; a future fixture is",
                  "# `played: false` with no scores. Only complete weeks (all games final)",
                  "# count toward standings/records/H2H.", "matchups:"]
        for m in season["matchups"]:
            pf = "true" if m.get("playoff") else "false"
            proj = ""
            if "home_proj" in m or "away_proj" in m:
                proj = f", home_proj: {m.get('home_proj', 0.0)}, away_proj: {m.get('away_proj', 0.0)}"
            if m.get("played", True) is False:
                lines.append(
                    f"  - {{ week: {m['week']:>2}, home: {m['home']}, away: {m['away']}, "
                    f"playoff: {pf}, played: false{proj} }}"
                )
            elif m.get("final", True) is False:
                lines.append(
                    f"  - {{ week: {m['week']:>2}, home: {m['home']}, away: {m['away']}, "
                    f"home_score: {m['home_score']}, away_score: {m['away_score']}, "
                    f"playoff: {pf}, final: false{proj} }}"
                )
            else:
                lines.append(
                    f"  - {{ week: {m['week']:>2}, home: {m['home']}, away: {m['away']}, "
                    f"home_score: {m['home_score']}, away_score: {m['away_score']}, playoff: {pf} }}"
                )
    else:
        lines += ["", "matchups: []  # no schedule yet"]
    lines += [
        "",
        "# Completed trades this season (franchise-keyed). ESPN reveals a trade's",
        "# contents only to its participants, so trades no merged account was in",
        "# come through as `complete: false` with empty assets and just the",
        "# accepting franchise — counted (shown as 'Trade Accepted'), but the",
        "# players/picks are unknown. `trades_complete` is true only when every",
        "# trade this season is fully detailed. `trades_known_for` lists the",
        "# franchises whose manager cookie was merged: their count is EXACT even",
        "# in an incomplete season (an undetailed trade is one they weren't in),",
        "# while everyone else's count is a floor ('at least N'). Feed managers'",
        "# cookies one at a time (update.sh trades --cookies FILE) to fill gaps — each",
        "# trade's `id` is ESPN's trade id, used to merge imports without clobbering.",
        "# FAAB isn't in ESPN's trade feed: to record it, add an asset to that trade",
        "# by hand — `- {from: <giver fid>, to: <receiver fid>, faab: 5}`. It renders",
        "# as '$5 FAAB' and re-imports keep it (a trade's on-disk detail is preserved).",
        f"trades_complete: {'true' if season.get('trades_complete', True) else 'false'}",
    ]
    if season.get("trades_known_for"):
        lines += ["trades_known_for:"] + [f"  - {fid}" for fid in season["trades_known_for"]]
    else:
        lines += ["trades_known_for: []  # no manager cookie tied to a franchise"]
    if season.get("trades"):
        # Nested structure — let PyYAML format it rather than hand-align by string.
        lines.append(yaml.safe_dump({"trades": season["trades"]}, sort_keys=False,
                                    allow_unicode=True, default_flow_style=False).rstrip())
    else:
        lines += ["trades: []  # none this season"]
    lines += [
        "",
        "# Keepers this season (franchise-keyed): the player each team kept and the",
        "# round it cost. From ESPN's draft; empty before the league kept players.",
    ]
    if season.get("keepers"):
        lines += ["keepers:"]
        for k in season["keepers"]:
            player = (k.get("player") or "").replace('"', '\\"')
            lines.append(f'  - {{ fid: {k["fid"]}, round: {k["round"]}, player: "{player}" }}')
    else:
        lines += ["keepers: []"]
    lines += [
        "",
        "# Waiver / free-agent activity this season (franchise-keyed): adds, drops,",
        "# and moves (adds + drops) per team. Adds and drops are league-wide on ESPN,",
        "# so these counts are EXACT whenever fetched. `transactions_known` is false",
        "# for seasons ESPN's transaction endpoint doesn't cover (very old years) —",
        "# those seasons don't contribute to the all-time transaction records or the",
        "# Tx/yr rate.",
        f"transactions_known: {'true' if season.get('transactions_known') else 'false'}",
    ]
    if season.get("transactions"):
        lines += ["transactions:"]
        for fid in sorted(season["transactions"]):
            c = season["transactions"][fid]
            lines.append(f'  {fid}: {{ adds: {c.get("adds", 0)}, '
                         f'drops: {c.get("drops", 0)}, moves: {c.get("moves", 0)} }}')
    else:
        lines += ["transactions: {}  # none fetched this season"]
    lines += [
        "",
        "# Everyone rostered this season per franchise: the union of drafted players,",
        "# waiver/FA adds, and trade acquisitions, deduped by player and tagged with",
        "# how they first arrived (via: draft|add|trade). Adds need the transactions",
        "# endpoint (2018+); trades need a merged cookie; the draft is always present,",
        "# so an older season may be draft-only. Recomputed in full each import.",
    ]
    if season.get("rosters"):
        lines.append(yaml.safe_dump({"rosters": season["rosters"]}, sort_keys=False,
                                    allow_unicode=True, default_flow_style=False).rstrip())
    else:
        lines += ["rosters: {}  # none captured"]
    return "\n".join(lines) + "\n"
