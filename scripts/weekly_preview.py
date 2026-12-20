#!/usr/bin/env python3
"""Prep a weekly *preview*: write the computed facts file for the upcoming week.

Companion to weekly_recap.py. Where the recap looks back at a complete week, the
preview looks forward at a week that hasn't finished. It reads the week's fixtures
plus each owner's résumé + last-season standing, the all-time head-to-head,
projected lineups, form and projected strength, and writes a lean facts file.

    python scripts/weekly_preview.py 2026 1

Then point your agent at agents/weekly-preview.md and ask it to write the week's
preview: it reads this facts file plus the season's prior editions from
docs/seasons/, and you paste its reply into the week page under "The Preview"
(which shows until the week is complete). Only works while the week is future or in
progress — a complete week gets a recap, not a preview.
"""

import argparse
import sys
from pathlib import Path

from lib.data import load_projections, load_settings, short_name_of
from lib.facts import (bests_lines, built, load_season, moves_lines, standings_lines,
                       week_context, write_facts)
from lib.playoffs import bracket_byes, title_for
from lib.state import week_state
from lib.weeks import _games_in_week
from lib.context import (perceived_strength, team_form, bye_note, bye_watch_lines,
                         lineup_alerts)
from lib.rules import STARTER_SLOTS
from lib.nfl_schedule import plan_line, spotlight_lines, fmt_kickoff
from lib.pages import scaffold_page

ROOT = Path(__file__).resolve().parent.parent
AGENT_SPEC = ROOT / "agents" / "weekly-preview.md"


def _fmt_best(bf):
    if not bf:
        return "—"
    if bf.get("type") == "shiva":
        return f"Shiva ({', '.join(map(str, bf.get('years') or []))})"
    if bf.get("type") == "cochamp":
        return f"Co-champ ({', '.join(map(str, bf.get('years') or []))})"
    return bf.get("ordinal") or "—"


def _last_season_bit(prof):
    """Most-recent-season framing for stakes and story: 'reigning champ', 'reigning
    sacko', last year's finish, or a rookie flag for a first-timer (like a new
    league member). Returns None when there's nothing to say."""
    completed = [s for s in (prof.get("seasons") or []) if not s.get("in_progress")]
    if not completed:
        return "rookie — first season in the league"
    last = max(completed, key=lambda s: s.get("year", 0))
    tag, fin, yr = last.get("tag"), last.get("finish"), last.get("year")
    special = {"shiva": "REIGNING CHAMP", "sacko": "reigning sacko"}.get(tag)
    if special:
        return f"last year ({yr}): {fin} — {special}"
    return f"last year ({yr}): {fin}" if fin else None


def _owner_line(name, prof):
    if not prof:
        return f"{name}: no league history yet"
    r = prof["resume"]
    titles = r.get("titles", "0")
    base = (f"{name}: all-time {r['all_time']} ({r['win_pct']}), "
            f"{titles} title(s), best finish {_fmt_best(r.get('best_finish'))}")
    bit = _last_season_bit(prof)
    return f"{base}; {bit}" if bit else base


def _h2h_line(home_name, home_prof, away_fid, away_name):
    for h in (home_prof or {}).get("h2h", []):
        if h.get("opp_id") == away_fid:
            parts = (h["record"].split("-") + ["0", "0"])[:2]
            w, l = int(parts[0]), int(parts[1])
            verb = "leads" if w > l else "trails" if l > w else "is even with"
            return f"Head-to-head: {home_name} {verb} {away_name} {h['record']} all-time"
    return "Head-to-head: first meeting"


def _alert_line(al):
    """'1 empty starting slot (9 of 10 filled); best bench option Tony Pollard (RB)
    12.6 proj; starting a player projected for zero: David Montgomery'."""
    if not al:
        return None
    bits = []
    if al["open_slots"]:
        s = "slot" if al["open_slots"] == 1 else "slots"
        bit = f"{al['open_slots']} empty starting {s} ({al['filled']} of {al['slots']} filled)"
        if al.get("best_bench"):
            b = al["best_bench"]
            bit += f"; best bench option {b['player']} ({b['pos']}) {b['proj']:.1f} proj"
        bits.append(bit)
    if al["zero_proj"]:
        bits.append("starting a player projected for zero: " + ", ".join(al["zero_proj"]))
    return "; ".join(bits)


def _starting_slots(year):
    """Number of starting lineup slots for a season, from data/settings.yml (falls
    back to the latest season on file). None when settings were never imported."""
    seasons = load_settings() or []
    entry = next((e for e in seasons if e.get("season") == year), None) or \
        (seasons[-1] if seasons else None)
    roster = (entry or {}).get("roster") or {}
    return sum(v for k, v in roster.items() if int(k) in STARTER_SLOTS) or None


def _lineup_line(entry):
    """Projected starters, best first: 'Josh Allen (QB) 22.1, CMC (RB) 18.4, …'."""
    if not entry or not entry.get("starters"):
        return None
    starters = sorted(entry["starters"], key=lambda s: (s.get("proj") or 0), reverse=True)
    bits = [f"{s['player']} ({s['pos']}) {s['proj']:.1f}" for s in starters
            if s.get("proj") is not None]
    line = ", ".join(bits) if bits else None
    out = [f"{p['player']} ({p['status']})" for p in entry.get("injured") or []]
    if out and line:
        line += f" — out/inactive: {', '.join(out)}"
    return line


def _form_line(entry):
    """'W3, last week 148.2 (league high, +12.4 vs proj)' — the momentum hook."""
    if not entry:
        return None
    bits = [f"on a {entry['streak']} run" if entry.get("streak") else None]
    lp = entry.get("last_points")
    if lp is not None:
        extra = []
        if entry.get("last_high"):
            extra.append("league high")
        if entry.get("last_low"):
            extra.append("league low")
        vp = entry.get("last_vs_proj")
        if vp is not None:
            extra.append(f"{'+' if vp >= 0 else ''}{vp} vs proj")
        tail = f" ({', '.join(extra)})" if extra else ""
        bits.append(f"last week {lp:.1f}{tail}")
    bits = [b for b in bits if b]
    return "; ".join(bits) if bits else None


def data_block(year, week, games, season, franchises, profiles, ctx):
    teams = season.get("teams", {})
    rosters = ctx.get("rosters") or {}
    form = ctx.get("form") or {}

    def team_name(fid):
        return teams.get(fid) or short_name_of(fid, franchises)

    lines = [f"## Preview: {year}, Week {week}", "", "Upcoming matchups:"]
    rnd = week - (season.get("weeks_in_regular_season") or week)
    if any(m.get("bracket") for m in games):
        byes = bracket_byes(season, week)
        lines[1:2] = ["", f"PLAYOFFS, round {rnd} of 3. These are the only games that count: "
                      "ESPN also pairs up teams with a bye. Shiva bracket: win to advance. "
                      "Sacko bracket: a loss sinks a team toward the Sacko (last place)."]
        for kind in ("shiva", "sacko"):
            if byes[kind]:
                lines.insert(-1, f"{title_for(kind)} byes: " + ", ".join(
                    f"{team_name(f)} ({short_name_of(f, franchises)})" for f in byes[kind]))
        lines.insert(-1, "")
    for m in games:
        h, a = m["home"], m["away"]
        hn, an = short_name_of(h, franchises), short_name_of(a, franchises)
        lines.append(f"- {team_name(h)} ({hn}) vs {team_name(a)} ({an})")
        if m.get("bracket"):
            place = f", {m['label']} game" if m.get("label") else ""
            lines.append(f"    {title_for(m['bracket'])}, round {rnd}{place}: "
                         f"{hn} is the {m['home_seed']} seed, {an} the {m['away_seed']} seed")
        if m.get("home_proj") is not None and m.get("away_proj") is not None:
            lines.append(f"    ESPN projection: {team_name(h)} {m['home_proj']:.1f} "
                         f"– {team_name(a)} {m['away_proj']:.1f}")
        lines.append(f"    {_owner_line(hn, profiles.get(h))}")
        lines.append(f"    {_owner_line(an, profiles.get(a))}")
        lines.append(f"    {_h2h_line(hn, profiles.get(h), a, an)}")
        for fid, who in ((h, hn), (a, an)):
            lu = _lineup_line(rosters.get(fid))
            if lu:
                lines.append(f"    {who}'s projected starters: {lu}")
        for fid, who in ((h, hn), (a, an)):
            al = _alert_line(lineup_alerts(rosters.get(fid), ctx.get("starting_slots")))
            if al:
                lines.append(f"    LINEUP ALERT — {who}: {al}")
        for fid, who in ((h, hn), (a, an)):
            bn = bye_note(rosters.get(fid))
            if bn:
                lines.append(f"    {who}'s players on bye: {bn}")
        for fid, who in ((h, hn), (a, an)):
            pl = plan_line((ctx.get("by_window") or {}).get(fid))
            if pl:
                lines.append(f"    {who}'s lineup by kickoff window: {pl}")
        for fid, who in ((h, hn), (a, an)):
            fl = _form_line(form.get(fid))
            if fl:
                lines.append(f"    {who}'s form: {fl}")

    windows = ctx.get("windows") or []
    if windows:
        lines += ["", "Kickoff windows this week, in order (who opens the week Thursday "
                  "night, who's still playing Monday night):"]
        for w in windows:
            games = "; ".join(f"{g['away']} @ {g['home']} ({fmt_kickoff(g['kickoff'])})"
                              for g in w["games"])
            lines.append(f"- {w['label']}: {games}")
        spot = spotlight_lines(ctx.get("spotlight"))
        if spot:
            lines += ["", "Projected starters in the standalone windows (everything but the "
                      "Sunday afternoon slates), best projection first:"] + spot

    strength = ctx.get("strength") or []
    if strength:
        lines += ["", "Projected strength this week (starter projections, best "
                  "first — the 'team to beat' on paper):"]
        for s in strength:
            lines.append(f"- {s['rank']}. {s['owner']} — {s['proj_total']:.1f} projected")

    byes = bye_watch_lines(ctx.get("byes"), week)
    if byes:
        lines += [""] + byes

    lines += standings_lines(ctx.get("standings"), "entering this week")
    lines += moves_lines(ctx.get("moves") or {})
    lines += bests_lines(ctx.get("bests"))

    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Prep a weekly preview (prompt for upcoming matchups).")
    ap.add_argument("year", type=int)
    ap.add_argument("week", type=int)
    args = ap.parse_args()

    season, franchises = load_season(args.year)
    state = week_state(season, args.week)
    if state == "complete":
        sys.exit(f"{args.year} week {args.week} is complete — write a recap "
                 f"(weekly_recap.py), not a preview.")
    games = _games_in_week(season, args.week)
    if not games:
        sys.exit(f"No matchups known for {args.year} week {args.week} yet — "
                 f"import the schedule first.")

    scaffold_page(args.year, args.week)   # ensure the page exists
    ctx = week_context(season, franchises, args.week, actual=False)
    ctx.update(
        strength=perceived_strength(ctx["rosters"], franchises) if ctx["rosters"] else [],
        form=team_form(season, franchises, args.week, load_projections(args.year, franchises)),
        starting_slots=_starting_slots(args.year))
    facts = write_facts(f"{args.year}-week-{args.week:02d}.preview", data_block(
        args.year, args.week, games, season, franchises, built("owner_profiles"), ctx))

    spec_rel = AGENT_SPEC.relative_to(ROOT)
    print(f"Week {args.week}, {args.year} ({state}): {len(games)} matchup(s).", file=sys.stderr)
    print(f"  facts: {facts}", file=sys.stderr)
    print(f"\nNext: point your agent at {spec_rel} and ask it to write the Week "
          f"{args.week} preview. It reads the facts file above plus the season's prior "
          "editions from docs/seasons/. Paste its reply under \"The Preview\" on the "
          "page, then run: python scripts/build.py", file=sys.stderr)


if __name__ == "__main__":
    main()
