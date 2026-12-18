"""Build the static BBHOF site into _site/.

Reads every table from Neon once, then writes:
  index.html                   latest year's tracker
  tracker/<year>/index.html    tracker grid for each ballot year
  summary/<year>/index.html    vote totals and ballot sizes for each year
  players/index.html           all players, filterable by year
  players/<slug>/index.html    one player's voting history and chart
  voters/index.html            all voters with a named ballot, filterable by year
  voters/<slug>/index.html     one voter's votes per year (chart) and every ballot

Database URL: the DATABASE_URL environment variable (set as a GitHub Actions
secret). When it isn't set, it falls back to the Streamlit app's
app/.streamlit/secrets.toml next to this folder, for local builds.

    python build_site.py            # build into _site/
    python -m http.server -d _site  # preview at http://localhost:8000
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import create_engine

from pages_data import (official_results, player_history, total_ballots_by_year, voter_ballots,
                        voters_with_pages, year_summary)
from tracker_table import (_ballot_link, fixed, _short_date, build_model, render_table,
                           summary_stats, tracker_data, VOTER_COLORS_FROM)

HERE = Path(__file__).resolve().parent
OUT = HERE / "_site"
LOCAL_SECRETS = HERE.parent / "app" / ".streamlit" / "secrets.toml"

SITE_TITLE = "Baseball Hall of Fame Tracker"
BG, GRID, ACCENT = "#000e29", "#949caa", "#ba0c2f"


#%% Data
# --------------------------------------------------------------------------
def fail(message: str) -> None:
    """Stop the build. On GitHub Actions the message also shows on the run's summary page."""
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::error title=Site build failed::{message}")
    sys.exit(message)


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url and LOCAL_SECRETS.exists():
        with LOCAL_SECRETS.open("rb") as f:
            url = tomllib.load(f)["connections"]["neon"]["url"]
    if not url:
        fail("DATABASE_URL is not set. On GitHub add it under Settings > Secrets and "
             "variables > Actions; locally keep app/.streamlit/secrets.toml next to this folder.")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def load_tables() -> dict[str, pd.DataFrame]:
    try:
        engine = create_engine(database_url())
        with engine.connect() as conn:
            tables = {
                name: pd.read_sql_table(name, conn)
                for name in ("players", "voters", "ballots", "votes", "bbwaa_ballots", "ballot_year")
            }
        engine.dispose()
    except Exception as e:  # show the cause without echoing the URL or password
        fail(f"Could not read from the database: {type(e).__name__}: "
             f"{str(e).splitlines()[0][:300]}")
    for name in ("ballots", "votes", "bbwaa_ballots"):
        tables[name]["year"] = tables[name]["year"].astype(int)
    return stand_in_voters(split_private(tables))


def split_private(tables: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Private ballots (ballots.is_private: the voter is on the BBWAA's list but their
    votes are unknown) are not public ballots, so they leave tables["ballots"] and
    every count built from it. They are kept in tables["private_ballots"] only for
    tracker row colors (a private ballot last year counts like an anonymous one)."""
    b = tables["ballots"]
    private = b.reindex(columns=["is_private"])["is_private"].fillna(False).astype(bool)
    tables["private_ballots"] = b.loc[private]
    tables["ballots"] = b.loc[~private]
    votes = tables["votes"]
    tables["votes"] = votes.loc[~votes["ballot_id"].isin(tables["private_ballots"]["ballot_id"])]
    return tables


def stand_in_voters(tables: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Blank ballots from the BBWAA's "including N blank ballots" are stored as
    anonymous ballots with no voter (admin Input Final Counts). Every page groups and
    counts ballots by voter, so each one gets its own stand-in voter here (id = minus
    the ballot id, named "Anonymous") and then counts like any other anonymous ballot.
    Nothing is written back to the database."""
    b = tables["ballots"]
    missing = b["voter_id"].isna()
    if not missing.any():
        return tables
    stand_in = -b.loc[missing, "ballot_id"].astype(int)
    b = b.copy()
    b.loc[missing, "voter_id"] = stand_in
    b["voter_id"] = b["voter_id"].astype(int)
    tables["ballots"] = b

    v = tables["votes"].copy()
    by_ballot = dict(zip(b.loc[missing, "ballot_id"], stand_in))
    no_voter = v["voter_id"].isna() & v["ballot_id"].isin(by_ballot)
    v.loc[no_voter, "voter_id"] = v.loc[no_voter, "ballot_id"].map(by_ballot)
    v = v.loc[v["voter_id"].notna()]  # a vote row with no ballot voter can't be placed
    v["voter_id"] = v["voter_id"].astype(int)
    tables["votes"] = v

    extra = pd.DataFrame({"voter_id": stand_in.to_numpy(), "voter_name": "Anonymous",
                          "voter_first": "", "voter_last": "Anonymous", "is_anonymous": True})
    tables["voters"] = pd.concat([tables["voters"], extra.reindex(columns=tables["voters"].columns)],
                                 ignore_index=True)
    return tables


#%% Helpers
# --------------------------------------------------------------------------
def plain(name: str) -> str:
    """'Álex Rodríguez' -> 'alex rodriguez', for URLs and sorting."""
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", plain(name)).strip("-") or "player"


def make_slugs(df: pd.DataFrame, id_col: str, name_col: str) -> dict:
    """id -> url slug, unique even when two people share a name."""
    slugs, seen = {}, set()
    for i, name in df.sort_values(id_col)[[id_col, name_col]].itertuples(index=False):
        s = slugify(str(name))
        if s in seen:
            s = f"{s}-{i}"
        seen.add(s)
        slugs[i] = s
    return slugs


def player_slugs(players: pd.DataFrame) -> dict:
    return make_slugs(players, "player_id", "player_name")


# Lines the player chart can show: (key, label, color, history column, shown at first).
# The picker above the chart turns each one on or off (static/chart-lines.js).
CHART_LINES = [
    ("total", "Total Ballots", "#ffffff", "off_pct", True),
    ("public", "Public Ballots", "#4d9bff", "percentage", True),
    ("first", "First Time Voters", "#2ec4b6", "ft_pct", False),
    ("anon", "Anonymous Ballots", "#b57cff", "anon_pct", False),
    ("pre", "Pre-Announcement Ballots", "#ffd60a", "pre_pct", False),
    ("post", "Post-Announcement Ballots", "#ff4d5e", "post_pct", False),
]


# Gained / lost votes shown in a line's tooltip: line key -> (gained column, lost column).
# The other lines have none: anonymous ballots count toward gains or losses only with
# votes.force_change, and first-time voters have no ballot the year before.
CHART_CHANGES = {
    "total": ("gained", "lost"),   # same numbers as Public
    "public": ("gained", "lost"),
    "pre": ("pre_gained", "pre_lost"),
    "post": ("post_gained", "post_lost"),
}


def history_chart(history: pd.DataFrame) -> str:
    """One line per group in CHART_LINES, all drawn up front. A year with no number
    for a group (no official totals yet, first tracked year, no pre/post split,
    no anonymous ballots) leaves a gap in that line."""
    data = history.sort_values("year")
    fig = go.Figure()
    for key, label, color, col, on in CHART_LINES:
        ys = [None if v is None or v != v else float(v) for v in data[col]]
        # Tooltip numbers are formatted here (halves round up); Plotly's own
        # formatting would round some halves down
        custom = [["" if y is None else fixed(y)] for y in ys]
        extra = ""
        if key in CHART_CHANGES:
            g, l = CHART_CHANGES[key]
            custom = [c + [_count(a), _count(b)] for c, a, b in zip(custom, data[g], data[l])]
            extra = "<br>Gained: %{customdata[1]} · Lost: %{customdata[2]}"
        fig.add_trace(go.Scatter(
            x=data["year"], y=ys, mode="lines+markers", name=label, meta=key,
            visible=True if on else False, connectgaps=False,
            line=dict(color=color, width=2.5), marker=dict(size=7), customdata=custom,
            hovertemplate=f"{label}<br>%{{x}}: %{{customdata[0]}}%{extra}<extra></extra>",
        ))
    fig.add_hline(y=75, line=dict(color=GRID, dash="dash"),
                  annotation_text="75% to be elected", annotation_font_color="white")
    axis = dict(color="white", gridcolor="rgba(148,156,170,.25)", linecolor=GRID, zeroline=False)
    fig.update_layout(
        paper_bgcolor=BG, plot_bgcolor=BG, font=dict(color="white"),
        margin=dict(l=60, r=20, t=20, b=50), height=380, showlegend=False,
        xaxis=dict(axis, title="Year", dtick=1,
                   range=[data["year"].min() - 1, data["year"].max() + 1]),
        yaxis=dict(axis, title="Percentage of Ballots", range=[0, 102], dtick=25, ticksuffix="%"),
    )
    return fig.to_html(full_html=False, include_plotlyjs="cdn", div_id="history-chart",
                       config={"displayModeBar": False, "responsive": True})


def _count(v) -> str:
    """A gained/lost count for a tooltip; a dash when there's no number."""
    return "–" if v is None or v != v else str(int(v))


# Lines the voter chart can show: (key, label, color, ballot field, shown at first)
VOTER_CHART_LINES = [
    ("total", "Total Votes", "#ffffff", "count", True),
    ("adds", "Adds", "#4ade80", "adds", False),      # tracker's gain green
    ("drops", "Drops", "#f87171", "drops", False),   # tracker's lost-vote red (text shade)
    ("firsts", "First Year Selections", "#2ec4b6", "firsts", False),
]


def voter_chart(ballots: list[dict]) -> str:
    """One line per VOTER_CHART_LINES entry, all drawn up front. Years the voter
    didn't vote (or voted anonymously) leave a gap; so do adds/drops in a year with
    no named ballot the year before."""
    by_year = {b["year"]: b for b in ballots}
    lo, hi = min(by_year), max(by_year)
    xs = list(range(lo, hi + 1))
    fig = go.Figure()
    for key, label, color, field, on in VOTER_CHART_LINES:
        fig.add_trace(go.Scatter(
            x=xs, y=[by_year[y][field] if y in by_year else None for y in xs],
            mode="lines+markers", name=label, meta=key, visible=True if on else False,
            line=dict(color=color, width=2.5), marker=dict(size=7), connectgaps=False,
            hovertemplate=f"{label}<br>%{{x}}: %{{y}}<extra></extra>",
        ))
    axis = dict(color="white", gridcolor="rgba(148,156,170,.25)", linecolor=GRID, zeroline=False)
    fig.update_layout(
        paper_bgcolor=BG, plot_bgcolor=BG, font=dict(color="white"),
        margin=dict(l=50, r=10, t=10, b=40), height=280, showlegend=False,
        xaxis=dict(axis, title="Year", dtick=1 if hi - lo <= 6 else 2, range=[lo - 1, hi + 1]),
        yaxis=dict(axis, title="Players", range=[-0.3, 10.4], dtick=1),
    )
    return fig.to_html(full_html=False, include_plotlyjs="cdn", div_id="history-chart",
                       config={"displayModeBar": False, "responsive": True})


# Summary page "Ballot size statistics": groups the histogram's pills pick from
# (key, label, color, unused, shown at first), same colors as the player chart.
# Order (Danny): Total, Public, First Time, Pre, Post, Anonymous, then Private (table only).
SIZE_GROUPS = [
    ("public", "Public", "#4d9bff", None, True),
    ("first", "First Time Voters", "#2ec4b6", None, False),
    ("pre", "Pre-Announcement", "#ffd60a", None, False),
    ("post", "Post-Announcement", "#ff4d5e", None, False),
    ("anon", "Anonymous", "#b57cff", None, False),
]


def ballot_sizes(sizes: dict[str, list[int]], official_n: int | None, official_votes: int) -> dict:
    """Average ballot size per group, and the histogram of ballot sizes (0-10).

    Total average = official BBWAA votes summed / official ballots when the year's
    official totals are filled in, otherwise the public average. Groups with no
    ballots (no anonymous ballots, no pre/post split yet, first tracked year for
    first time voters) are left out of the table and the pills.

    Private (table only; no per-ballot data) = official minus public, ballots and
    votes, shown like pre/post only in years with a pre/post split, and only when
    the official totals are filled in.
    """
    groups = [(k, label, color) for k, label, color, _, _ in SIZE_GROUPS if sizes.get(k)]
    avg = {k: sum(sizes[k]) / len(sizes[k]) for k, _, _ in groups}
    official = official_votes / official_n if official_n else None
    total_avg = official if official is not None else avg.get("public")
    rows = ([("Total", official_n, official)] if official is not None else [])
    rows += [(label, len(sizes[k]), avg[k]) for k, label, _ in groups]
    private_n = official_n - len(sizes["public"]) if official is not None else 0
    if sizes.get("post") and private_n > 0:
        private_votes = official_votes - sum(sizes["public"])
        rows.append(("Private", private_n, private_votes / private_n))
    return {"rows": rows, "groups": [(k, label, color, None, k == "public") for k, label, color in groups],
            "chart": size_chart(sizes, groups, avg, total_avg, official is not None) if groups else None}


def size_chart(sizes, groups, avg, total_avg, is_official) -> str:
    """Histogram of ballot sizes, one bar trace per group (only the picked one shown,
    static/chart-lines.js). Dotted lines: total average (white, always on) and the
    picked group's average (its color); they are layout shapes named by group."""
    total_label = "Total average" if is_official else "Total average (public)"
    fig = go.Figure()
    shapes = []
    for k, label, color in groups:
        n = len(sizes[k])
        counts = [sizes[k].count(i) for i in range(11)]
        fig.add_trace(go.Bar(
            x=list(range(11)), y=counts, name=label, meta=k, visible=k == "public",
            marker=dict(color=color, line=dict(width=0)), opacity=0.85,
            hoverlabel=dict(bgcolor="#0b1730", bordercolor=color, font=dict(color="white")),
            customdata=[fixed(c / n * 100) for c in counts],
            hovertemplate=(f"<b>%{{x}} vote ballots ({label})</b><br>"
                           f"%{{y}} ballots · %{{customdata}}% of {n:,}<br>"
                           f"{total_label}: {fixed(total_avg, 2)}<br>{label} average: {fixed(avg[k], 2)}<extra></extra>"),
        ))
        shapes.append(dict(type="line", name=k, visible=k == "public", xref="x", yref="paper",
                           x0=avg[k], x1=avg[k], y0=0, y1=1, line=dict(color=color, width=2, dash="dot")))
    shapes.append(dict(type="line", name="total", xref="x", yref="paper", x0=total_avg, x1=total_avg,
                       y0=0, y1=1, line=dict(color="#ffffff", width=2, dash="dot")))
    axis = dict(color="white", gridcolor="rgba(148,156,170,.25)", linecolor=GRID, zeroline=False)
    fig.update_layout(
        paper_bgcolor=BG, plot_bgcolor=BG, font=dict(color="white"), shapes=shapes,
        margin=dict(l=55, r=15, t=15, b=45), height=330, showlegend=False, bargap=0.12,
        hoverlabel=dict(align="left"),
        xaxis=dict(axis, title="Votes per Ballot", dtick=1, range=[-0.6, 10.6], gridcolor="rgba(0,0,0,0)"),
        yaxis=dict(axis, title="Count of Ballots", rangemode="tozero"),
    )
    return fig.to_html(full_html=False, include_plotlyjs="cdn", div_id="history-chart",
                       config={"displayModeBar": False, "responsive": True})


#%% Build
# --------------------------------------------------------------------------
def main() -> None:
    tables = load_tables()
    years = sorted(tables["bbwaa_ballots"]["year"].unique().tolist(), reverse=True)
    latest = years[0]
    players = tables["players"]
    slugs = player_slugs(players)
    voters = tables["voters"]
    paged_voters = voters_with_pages(tables)  # voters with a named (non-anonymous) ballot
    vslugs = make_slugs(voters.loc[voters["voter_id"].isin(paged_voters)], "voter_id", "voter_name")
    totals = total_ballots_by_year(tables["ballots"])  # one row per voter per year

    env = Environment(loader=FileSystemLoader(HERE / "templates"),
                      autoescape=select_autoescape(["html"]))
    env.filters["fixed"] = fixed  # {{ x|fixed(1) }}: halves round up, unlike '%.1f'
    # Changes with style.css, so browsers fetch the new file after each style change
    css_version = hashlib.sha1((HERE / "static" / "style.css").read_bytes()).hexdigest()[:8]
    env.globals.update(site_title=SITE_TITLE, years=years, latest=latest, css_version=css_version)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    shutil.copytree(HERE / "static", OUT / "static")
    (OUT / ".nojekyll").write_text("")

    def write(rel: str, template: str, **ctx) -> None:
        path = OUT / rel / "index.html" if rel else OUT / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        root = "../" * (rel.count("/") + 1) if rel else ""
        path.write_text(env.get_template(template).render(root=root, **ctx), encoding="utf-8")

    # Expected number of ballots for each year (tracker header: every year it's filled;
    # summary "needed" columns: latest year only)
    expected = {
        int(r.year): int(r.expected_voters)
        for r in tables["ballot_year"].itertuples()
        if pd.notna(r.expected_voters)
    }

    # Ballots collected so far for each year, and the build date (US Eastern) they're as of
    collected = dict(zip(totals["year"].astype(int), totals["total_ballots"].astype(int)))
    # Of those, how many are verified / unverified (a ballot missing the flag counts as verified)
    b = tables["ballots"]
    ver = b.assign(v=b.reindex(columns=["is_verified"])["is_verified"].fillna(True).astype(bool))
    ver = ver.groupby(["year", "voter_id"])["v"].all().groupby("year").agg(["sum", "count"])
    verified = {int(y): (int(r["sum"]), int(r["count"] - r["sum"])) for y, r in ver.iterrows()}
    # BBWAA results page for each year (ballot_year.bbwaa_ballots_link), linked from "Total Ballots"
    bbwaa_link = {
        int(r.year): _ballot_link(r.bbwaa_ballots_link)
        for r in tables["ballot_year"].reindex(columns=["year", "bbwaa_ballots_link"]).itertuples(index=False)
        if _ballot_link(r.bbwaa_ballots_link)
    }
    today = datetime.now(ZoneInfo("America/New_York"))
    as_of = f"{today:%B} {today.day}, {today.year}"

    # Has the BBWAA released this year's ballots yet (announcement_date reached)? Before then
    # nothing can be verified, so the tracker says Fully Public/Anonymous instead of
    # Verified/Unverified. A year with no announcement date counts as released, except the
    # latest year.
    announce = {
        int(r.year): pd.Timestamp(r.announcement_date).date()
        for r in tables["ballot_year"].reindex(columns=["year", "announcement_date"]).itertuples(index=False)
        if pd.notna(r.announcement_date)
    }

    def before_drop(y):
        return today.date() < announce[y] if y in announce else y == latest

    # Official BBWAA results, for years where they are filled in
    official_n, official_votes = official_results(tables)

    # First tracked year (no first-time voter stats) and first year with a pre/post split
    first_tracked_year = int(tables["ballots"]["year"].min())
    post = tables["ballots"].loc[tables["ballots"]["is_post_announcement"].fillna(False).astype(bool), "year"]
    split_from = int(post.min()) if len(post) else None

    # Tracker and summary, one page per year
    changes = {}  # (player_id, year) -> gained/lost/net from that year's tracker, for player pages
    for year in years:
        model = build_model(tracker_data(tables, year), year, first_tracked_year, split_from)
        model["official_n"] = official_n.get(year)
        model["before_drop"] = before_drop(year)
        for pl, st in zip(model["players"], model["stats"]):
            v = official_votes.get((pl["id"], year)) if model["official_n"] else None
            st["off_votes"] = v
            st["off_pct"] = v / model["official_n"] * 100 if v is not None else None
        for pl, st in zip(model["players"], model["stats"]):
            changes[(pl["id"], year)] = {
                k: st[k] for k in ("votes", "pct", "gained", "lost", "net", "ft_pct", "anon_pct", "pre_pct", "post_pct",
                                   "pre_gained", "pre_lost", "post_gained", "post_lost")}
        for rel in ([f"tracker/{year}", ""] if year == latest else [f"tracker/{year}"]):
            root = "../" * (rel.count("/") + 1) if rel else ""
            links = {pid: f"{root}players/{s}/" for pid, s in slugs.items()}
            vlinks = {vid: f"{root}voters/{s}/" for vid, s in vslugs.items()}
            write(rel, "tracker.html", page="tracker", year=year,
                  expected=expected.get(year), collected=collected.get(year, 0),
                  verified=verified.get(year, (0, 0)), before_drop=model["before_drop"], bbwaa_link=bbwaa_link.get(year),
                  as_of=as_of if year == latest else None, official_n=official_n.get(year), table=render_table(model, links, vlinks))
        write(f"summary/{year}", "summary.html", page="summary", year=year,
              s=year_summary(tables, year), slugs=slugs,
              stats=summary_stats(model, expected.get(year), collected.get(year, 0)),
              show_needed=year == latest,  # the four "needed" columns: current year only
              # First-time voters are tracked from VOTER_COLORS_FROM on; the first tracked
              # year has no earlier ballots to compare gains/losses against
              show_ft=year >= VOTER_COLORS_FROM, show_changes=year != first_tracked_year,
              # Private = official total minus the ballots we track (blank without totals)
              private_n=(max(official_n[year] - collected.get(year, 0), 0) or None) if official_n.get(year) else None,
              official_n=official_n.get(year),
              sizes=ballot_sizes(model["ballot_sizes"], official_n.get(year),
                                 sum(v for (_, y), v in official_votes.items() if y == year)))

    # Players
    on_ballot = tables["bbwaa_ballots"].groupby("player_id")["year"].apply(
        lambda y: sorted(set(y), reverse=True))
    index_rows = []
    for p in players.sort_values("player_name", key=lambda s: s.map(plain)).itertuples(index=False):
        if p.player_id not in on_ballot.index:
            continue
        history = player_history(tables, p.player_id, totals)
        for k in ("gained", "lost", "net"):
            history[k] = [changes.get((p.player_id, int(y)), {}).get(k, 0) for y in history["year"]]
        # Public votes and % from the tracker, so the player page matches it
        for k, col in (("votes", "vote_count"), ("pct", "percentage")):
            history[col] = [changes.get((p.player_id, int(y)), {}).get(k, h)
                            for y, h in zip(history["year"], history[col])]
        for k in ("ft_pct", "anon_pct", "pre_pct", "post_pct",  # chart lines; None = gap
                  "pre_gained", "pre_lost", "post_gained", "post_lost"):  # their tooltips
            history[k] = pd.Series([changes.get((p.player_id, int(y)), {}).get(k) for y in history["year"]],
                                   index=history.index, dtype=object)
        # Object columns, so a missing number stays None instead of becoming NaN
        off = [official_votes.get((p.player_id, int(y))) for y in history["year"]]
        history["off_votes"] = pd.Series(off, index=history.index, dtype=object)
        history["off_pct"] = pd.Series(
            [None if v is None else v / official_n[int(y)] * 100 for v, y in zip(off, history["year"])],
            index=history.index, dtype=object)
        write(f"players/{slugs[p.player_id]}", "player.html", page="players",
              name=p.player_name, history=history.to_dict("records"),
              show_official=any(v is not None for v in off),
              chart=history_chart(history), chart_lines=CHART_LINES)
        index_rows.append({"name": p.player_name, "slug": slugs[p.player_id],
                           "years": on_ballot[p.player_id]})
    write("players", "players_index.html", page="players", players=index_rows)

    # Player list for the search box on each player page (names and years only)
    search = [[r["name"], r["slug"], min(r["years"]), max(r["years"])] for r in index_rows]
    (OUT / "static" / "players.js").write_text(
        "window.BBHOF_PLAYERS = " + json.dumps(search, ensure_ascii=False, default=int) + ";\n",
        encoding="utf-8")

    # Voters: named ballots only; anonymous ballots never appear here
    voter_rows = []
    for v in voters.sort_values("voter_name", key=lambda s: s.map(plain)).itertuples(index=False):
        if v.voter_id not in vslugs:
            continue
        ballots = voter_ballots(tables, v.voter_id)
        for b in ballots:
            b["link"] = _ballot_link(b["link"])
            b["added"] = _short_date(b.pop("added_date"))
            for r in b["players"]:
                r["slug"] = slugs.get(r["id"])
        write(f"voters/{vslugs[v.voter_id]}", "voter.html", page="voters",
              name=v.voter_name, ballots=ballots, chart=voter_chart(ballots),
              chart_lines=VOTER_CHART_LINES)
        voter_rows.append({"name": v.voter_name, "slug": vslugs[v.voter_id],
                           "years": [b["year"] for b in ballots]})
    write("voters", "voters_index.html", page="voters", voters=voter_rows)
    search = [[r["name"], r["slug"], min(r["years"]), max(r["years"])] for r in voter_rows]
    (OUT / "static" / "voters.js").write_text(
        "window.BBHOF_VOTERS = " + json.dumps(search, ensure_ascii=False, default=int) + ";\n",
        encoding="utf-8")

    print(f"Built {len(years)} years, {len(index_rows)} players and {len(voter_rows)} voters into {OUT}")


if __name__ == "__main__":
    main()
