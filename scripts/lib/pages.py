"""The week pages (docs/seasons/<year>/week-<n>.md): created once from a template,
then yours to write in. The build and the weekly writing scripts share this."""

import re
from pathlib import Path

from .data import ROOT

SEASON_PAGE_DIR = ROOT / "docs" / "seasons"
FIRST_SEASON = 2014


def season_no(year):
    """Season number, counting 2014 as Season 1."""
    return year - FIRST_SEASON + 1


PAGE_TEMPLATE = """---
layout: page
title: Week %%WEEK%% · %%YEAR%%
permalink: /seasons/%%YEAR%%/week-%%WEEK%%/
season_year: %%YEAR%%
season_no: %%NO%%
week: %%WEEK%%
---
{% assign wk = site.data.weeks["%%YEAR%%-%%WEEK%%"] %}
{% include sections/week_detail.html wk=wk %}

{% if wk.state == "complete" %}
<h2>The Recap</h2>

<!-- Paste the agent's recap below. Prep the facts with:
     python scripts/weekly_recap.py %%YEAR%% %%WEEK%%
     then have your agent (agents/weekly-recap.md) write it.
     It's Markdown: a chaotic column, then a "### 🏆 Awards" list. The recap only
     renders once the week is complete, and sits above the preview. -->

_Recap coming soon._
{% endif %}

<h2>The Preview</h2>

<!-- Paste the preview below. Prep the facts with:
     python scripts/weekly_preview.py %%YEAR%% %%WEEK%%
     then have your agent (agents/weekly-preview.md) write it.
     The preview stays at the bottom of the page all season, below the recap. -->

_Preview coming soon._

{% include sections/week_power.html wk=wk %}
"""


def scaffold_page(year, week):
    """Create docs/seasons/<year>/week-<n>.md if missing. Returns (path, created)."""
    out_dir = SEASON_PAGE_DIR / str(year)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"week-{week}.md"
    if path.exists():
        return path, False
    text = (PAGE_TEMPLATE.replace("%%YEAR%%", str(year)).replace("%%WEEK%%", str(week))
            .replace("%%NO%%", str(season_no(year))))
    path.write_text(text, encoding="utf-8")
    return path, True


_PLACEHOLDERS = {"_Preview coming soon._", "_Recap coming soon._"}


def _read_page_section(page_path, heading):
    """Pull the prose pasted under `<h2>{heading}</h2>` on a week page. A section
    runs until the next `<h2>`, a closing `{% endif %}`, or end of file — so it
    works whether the block is Liquid-gated (the recap) or ungated at the bottom of
    the page (the preview). Strips the paste-instructions comment. Returns the
    markdown, or None if it's missing or still the placeholder."""
    if not page_path or not Path(page_path).exists():
        return None
    text = Path(page_path).read_text(encoding="utf-8")
    m = re.search(rf"<h2>\s*{re.escape(heading)}\s*</h2>(.*?)(?=<h2|\{{%\s*endif\s*%\}}|\Z)",
                  text, re.DOTALL)
    if not m:
        return None
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.DOTALL).strip()
    if not body or body in _PLACEHOLDERS:
        return None
    return body


def read_preview(page_path):
    """The preview prose pasted into this week's page. None if none was written yet.
    Used only to warn when the recap is prepped before its preview exists — the
    agent itself reads the preview straight from the page for continuity."""
    return _read_page_section(page_path, "The Preview")
