"""Tracker grid for the static site.

A Streamlit-free copy of app/tracker_table.py. The model (build_model) is the
same; the data comes from tables already loaded into memory instead of
per-year SQL queries, and render_table() returns an HTML fragment that the
site's page template wraps, instead of a whole page for an iframe.
"""
from __future__ import annotations

import html
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd


def fixed(v, places: int = 1) -> str:
    """v with `places` decimals, halves rounded up (1.25 -> 1.3), as in normal
    rounding. Python's own formatting rounds halves to the even digit (1.25 -> 1.2),
    and floats like 1.15 are stored a hair low, so first trim the float noise
    at 9 decimals, then round half up."""
    d = Decimal(f"{float(v):.9f}")
    return str(d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))

MAX_YEARS = 10           # since 2015
MAX_YEARS_OLD_RULE = 15  # before 2015, and for players grandfathered in 2015
# First-time and returning voter coloring starts here: the BBWAA voter lists
# (who could vote) are only official back to 2015.
VOTER_COLORS_FROM = 2015


def _max_years(year: int, first_year: int) -> int:
    """Same rule as the admin panel: players whose first ballot was 2005 or earlier kept the 15-year limit."""
    if year < 2015 or first_year <= 2005:
        return MAX_YEARS_OLD_RULE
    return MAX_YEARS


#%% Data
# --------------------------------------------------------------------------
# Same rows the Streamlit version gets from SQL_PLAYERS, SQL_BALLOTS,
# SQL_VOTERS and SQL_EARLIER_VOTERS, built from the full tables.

def tracker_data(tables: dict[str, pd.DataFrame], year: int) -> dict[str, pd.DataFrame]:
    players, voters = tables["players"], tables["voters"]
    ballots, votes, bbwaa = tables["ballots"], tables["votes"], tables["bbwaa_ballots"]

    # SQL_PLAYERS
    on_ballot = bbwaa.loc[bbwaa["year"] == year, ["player_id"]]
    year_players = (
        on_ballot.merge(
            players[["player_id", "player_name", "player_first", "player_last", "first_year_on_ballot"]],
            on="player_id", how="left",
        )
        .rename(columns={"player_name": "name"})
        .drop_duplicates(subset="player_id")
    )
    # Columns run A to Z by last name, then first name
    year_players["sort_key"] = [
        tuple(_sort_text(x) for x in (r.player_last, r.player_first, r.name))
        for r in year_players.itertuples(index=False)
    ]
    year_players = year_players.sort_values("sort_key", kind="stable").drop(columns="sort_key")

    # SQL_BALLOTS: vote rows, with is_anonymous from their ballot. force_change is the
    # admin's manual override (Manual Overwrites page); missing in older data = False.
    year_ballots = votes.loc[votes["year"].isin([year, year - 1])].reindex(
        columns=["ballot_id", "voter_id", "player_id", "year", "is_player_selected", "force_change"],
    ).merge(ballots[["ballot_id", "is_anonymous"]], on="ballot_id", how="left")

    # SQL_VOTERS (plus each ballot's link), sorted by last name
    this_year = ballots.loc[ballots["year"] == year].reindex(
        columns=["voter_id", "ballot_id", "is_anonymous", "is_verified", "link_to_ballot",
                 "added_date", "is_post_announcement"])
    # A ballot missing is_verified (older data) counts as verified
    anon = (
        this_year.assign(is_anonymous=this_year["is_anonymous"].fillna(False).astype(bool),
                         unverified=~this_year["is_verified"].fillna(True).astype(bool))
        .groupby("voter_id", as_index=False)[["is_anonymous", "unverified"]].any()
        .rename(columns={"is_anonymous": "voter_is_anonymous", "unverified": "voter_is_unverified"})
    )
    year_voters = (
        voters.reindex(columns=["voter_id", "voter_name", "voter_first", "voter_last", "first_eligible"])
        .merge(anon, on="voter_id", how="inner")
        .merge(this_year[["voter_id", "ballot_id", "link_to_ballot", "added_date", "is_post_announcement"]]
               .drop_duplicates("voter_id"),
               on="voter_id", how="left")
        .rename(columns={"voter_name": "name"})
    )
    # Sections, in order: pre-announcement public, post-announcement public,
    # pre-announcement anonymous/unverified, post-announcement anonymous/unverified.
    # Public ballots run by last name; anonymous/unverified ones by date added
    # (unknown dates last), so "Anonymous n" numbers follow the date order.
    def sort_key(r):
        hidden = _b(r.voter_is_anonymous) or _b(r.voter_is_unverified)
        if hidden:
            d = r.added_date
            when = (1, "") if d is None or pd.isna(d) else (0, pd.Timestamp(d).isoformat())
            rest = when + (str(r.ballot_id),)
        else:
            rest = tuple(_sort_text(x) for x in (r.voter_last, r.voter_first, r.name))
        return (hidden, _b(r.is_post_announcement)) + rest
    year_voters["sort_key"] = [sort_key(r) for r in year_voters.itertuples(index=False)]
    year_voters = year_voters.sort_values("sort_key", kind="stable").drop(columns="sort_key")

    # SQL_EARLIER_VOTERS
    this_year_ids = set(this_year["voter_id"])
    # Each earlier ballot of this year's voters, with year and is_anonymous. Private
    # ballots (votes unknown, kept out of tables["ballots"]) count here like anonymous ones.
    private = tables.get("private_ballots")
    every = ballots.reindex(columns=["voter_id", "year", "is_anonymous"]).assign(
        is_anonymous=lambda d: d["is_anonymous"].fillna(False).astype(bool))
    if private is not None and len(private):
        every = pd.concat([every, private[["voter_id", "year"]].assign(is_anonymous=True)],
                          ignore_index=True)
    earlier = every.loc[(every["year"] < year) & every["voter_id"].isin(this_year_ids)]
    last_year = every.loc[every["year"] == year - 1, ["voter_id", "is_anonymous"]]

    return {
        "players": year_players,
        "ballots": year_ballots,
        "voters": year_voters,
        "earlier_voters": earlier.drop_duplicates(),
        "last_year_voters": last_year.drop_duplicates(),
    }


def _sort_text(x) -> str:
    """'Ñúñez' -> 'nunez', blank for missing, so names sort alphabetically."""
    if x is None or (not isinstance(x, str) and pd.isna(x)):
        return ""
    return unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode().lower().strip()


def _ballot_link(x) -> str:
    """The voter's ballot link, only if it is a web address."""
    if x is None or (not isinstance(x, str) and pd.isna(x)):
        return ""
    x = str(x).strip()
    return x if x.lower().startswith(("https://", "http://")) else ""


#%% Model (from app/tracker_table.py, plus ballot links)
# --------------------------------------------------------------------------
def _b(x) -> bool:
    """NULL-safe bool."""
    if x is None or pd.isna(x):
        return False
    return bool(x)


def _short_date(d) -> str:
    """Ballot's added date as M/D/YY, blank when unknown."""
    if d is None or pd.isna(d):
        return ""
    d = pd.Timestamp(d)
    return f"{d.month}/{d.day}/{d:%y}"


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def build_model(data: dict[str, pd.DataFrame], year: int, first_tracked_year: int | None = None,
                split_from: int | None = None) -> dict:
    """first_tracked_year: the earliest year with any ballots. Nobody is a first-time
    voter that year (tracking started then; it wasn't everyone's first vote), so its
    first-time stats are blank (None).

    split_from: the earliest year with any post-announcement ballot. Before it there
    is no pre/post split, so pre_pct and post_pct are blank (None).
    """
    track_ft = first_tracked_year is None or year != first_tracked_year
    color_voters = year >= VOTER_COLORS_FROM
    players = data["players"]
    ballots = data["ballots"]
    voters = data["voters"]
    # Pre/post split only once this year has post-announcement ballots (Danny: no
    # pre-announcement summary until after announcement day)
    has_split = (split_from is not None and year >= split_from and "is_post_announcement" in voters
                 and voters["is_post_announcement"].fillna(False).astype(bool).any())
    # Row colors (Danny, Dec 15), for named ballots this year:
    #   named ballot last year (verified or not)            -> no color
    #   first eligible year                                 -> teal (first-time voter)
    #   anonymous or private last year, named ballot earlier -> purple
    #   anonymous or private last year, no earlier named one -> brown
    #   anything else (skipped last year, or first tracked
    #   ballot after the first eligible year)               -> orange (returning)
    # First eligible year = the earlier of voters.first_eligible and the first ballot.
    earlier_df = data["earlier_voters"]
    first_ballot = earlier_df.groupby("voter_id")["year"].min().to_dict()
    named_past = set(earlier_df.loc[~earlier_df["is_anonymous"].astype(bool), "voter_id"])
    ly = data["last_year_voters"]
    named_last_year = set(ly.loc[~ly["is_anonymous"].astype(bool), "voter_id"])
    anon_last_year = set(ly.loc[ly["is_anonymous"].astype(bool), "voter_id"])

    cur, prev = {}, {}
    forced = set()  # (voter_id, player_id) this year with votes.force_change on
    anon_ballot_voters = set()
    prev_anon_voters = set()  # voters with an anonymous vote row last year (gains/losses)
    for r in ballots.itertuples(index=False):
        key = (r.voter_id, r.player_id)
        if r.year == year:
            cur[key] = _b(r.is_player_selected)
            if _b(getattr(r, "force_change", None)):
                forced.add(key)
            if _b(r.is_anonymous):
                anon_ballot_voters.add(r.voter_id)
        else:
            prev[key] = _b(r.is_player_selected)
            if _b(r.is_anonymous):
                prev_anon_voters.add(r.voter_id)

    plist = []
    for p in players.itertuples(index=False):
        first = int(p.first_year_on_ballot) if pd.notna(p.first_year_on_ballot) else year
        plist.append(
            {
                "id": p.player_id,
                "name": str(p.name),
                "is_new": first == year,
                "is_last": year - first + 1 == _max_years(year, first),
                "ordinal": _ordinal(year - first + 1),
            }
        )

    rows, anon_n = [], 0
    gained = {p["id"]: 0 for p in plist}
    lost = {p["id"]: 0 for p in plist}
    votes = {p["id"]: 0 for p in plist}
    on_ballot = {p["id"]: 0 for p in plist}
    ft_votes = {p["id"]: 0 for p in plist}
    ft_n = 0
    # New and returning voters together (summary row "% of new and returning voters")
    nr_votes = {p["id"]: 0 for p in plist}
    nr_n = 0
    # Votes and ballot counts for the player-page chart's groups
    groups = ("anon", "pre", "post")
    g_votes = {g: {p["id"]: 0 for p in plist} for g in groups}
    g_n = dict.fromkeys(groups, 0)
    # Size (votes) of every ballot in each group, for the summary's ballot size stats
    sizes = {g: [] for g in ("public", "first", "anon", "pre", "post")}
    # Gained / lost votes within the pre and post groups (chart tooltips)
    g_gained = {g: {p["id"]: 0 for p in plist} for g in ("pre", "post")}
    g_lost = {g: {p["id"]: 0 for p in plist} for g in ("pre", "post")}

    for v in voters.itertuples(index=False):
        vid = v.voter_id
        is_anon = _b(v.voter_is_anonymous) or vid in anon_ballot_voters
        if is_anon:
            anon_n += 1
            label = f"Anonymous {anon_n}"
        else:
            label = str(v.name)

        # Anonymous ballots count everywhere (stat rows, pre/post, Anonymous line)
        # except gains/losses (only with votes.force_change) and first-time/returning,
        # since an anonymous voter can't be matched to earlier years.
        color = ""
        if not is_anon and vid not in named_last_year:
            fe = getattr(v, "first_eligible", None)
            eligible = min(year, first_ballot.get(vid, year))
            if fe is not None and pd.notna(fe):
                eligible = min(eligible, int(fe))
            if eligible == year:
                color = "teal"
            elif vid in anon_last_year:
                color = "purple" if vid in named_past else "brown"
            else:
                color = "orange"
        # First time voters = teal; new and returning = teal + orange (not purple/brown)
        first_time = track_ft and color == "teal"
        ft_n += first_time
        returning = color == "orange"
        new_or_ret = track_ft and (first_time or returning)
        nr_n += new_or_ret
        is_post = _b(getattr(v, "is_post_announcement", None))
        in_groups = (["anon"] if is_anon else []) + ["post" if is_post else "pre"]
        change_group = "post" if is_post else "pre"
        for g in in_groups:
            g_n[g] += 1
        cells = []
        for p in plist:
            pid = p["id"]
            key = (vid, pid)
            sel = cur.get(key)
            if sel is not None:
                on_ballot[pid] += 1
                votes[pid] += int(sel)
                if first_time:
                    ft_votes[pid] += int(sel)
                if new_or_ret:
                    nr_votes[pid] += int(sel)
                for g in in_groups:
                    g_votes[g][pid] += int(sel)

            state = ""
            # No gain/loss when either this year's or last year's ballot is anonymous
            comparable = (sel is not None and key in prev and not p["is_new"]
                          and not is_anon and vid not in prev_anon_voters)
            if comparable:
                if (not prev[key]) and sel:
                    state = "gain"
                elif prev[key] and (not sel):
                    state = "lose"
            elif sel is not None and key in forced:
                # Manual override (votes.force_change): where the normal rule can't
                # compare, a ticked vote counts as a gain and an unticked one as a loss.
                # Never on top of the normal rule, so a vote can't count twice.
                state = "gain" if sel else "lose"
            if state:
                (gained if state == "gain" else lost)[pid] += 1
                (g_gained if state == "gain" else g_lost)[change_group][pid] += 1
            cells.append({"selected": bool(sel), "state": state})

        size = sum(c["selected"] for c in cells)
        for g in ["public"] + (["first"] if first_time else []) + in_groups:
            sizes[g].append(size)
        rows.append(
            {
                "label": label,
                # Never link an anonymous row to a voter page
                "vid": None if is_anon else vid,
                "anon": is_anon,
                # Anonymous or unverified: listed in the anonymous/unverified sections
                "hidden": is_anon or _b(getattr(v, "voter_is_unverified", None)),
                # Anonymous last year: purple (named ballot before that) or brown (none)
                "was_anon": color == "purple",
                "anon_only": color == "brown",
                # Never link an anonymous ballot: the link could reveal the voter
                "link": "" if is_anon else _ballot_link(getattr(v, "link_to_ballot", None)),
                # First-time / returning coloring only from VOTER_COLORS_FROM on
                "first_time": color == "teal" and color_voters,
                "returning": returning and color_voters,
                "total": sum(c["selected"] for c in cells),
                "added": _short_date(getattr(v, "added_date", None)),
                "post": _b(getattr(v, "is_post_announcement", None)),
                "cells": cells,
            }
        )

    stats = []
    for p in plist:
        pid = p["id"]
        pct = votes[pid] / on_ballot[pid] * 100 if on_ballot[pid] else 0.0

        def group_pct(g):
            if not g_n[g] or (g in ("pre", "post") and not has_split):
                return None
            return g_votes[g][pid] / g_n[g] * 100

        stats.append(
            {
                "votes": votes[pid],
                "pct": pct,
                # None (blank) in the first tracked year
                "ft_pct": (ft_votes[pid] / ft_n * 100 if ft_n else 0.0) if track_ft else None,
                "nr_pct": (nr_votes[pid] / nr_n * 100 if nr_n else 0.0) if track_ft else None,
                "pre_gained": g_gained["pre"][pid] if has_split else None,
                "pre_lost": g_lost["pre"][pid] if has_split else None,
                "post_gained": g_gained["post"][pid] if has_split else None,
                "post_lost": g_lost["post"][pid] if has_split else None,
                "anon_pct": group_pct("anon"),
                "pre_pct": group_pct("pre"),
                "post_pct": group_pct("post"),
                "gained": gained[pid],
                "lost": lost[pid],
                "net": gained[pid] - lost[pid],
            }
        )
    # Pre/post only from the first year with a split; first time blank in the first tracked year
    if not has_split:
        sizes["pre"], sizes["post"] = [], []
    if not track_ft:
        sizes["first"] = []
    return {"year": year, "players": plist, "stats": stats, "rows": rows,
            "ballot_sizes": sizes,
            "first_time_n": ft_n if track_ft else None,
            "new_ret_n": nr_n if track_ft else None,
            "color_voters": color_voters}


#%% Summary statistics (the tracker's stat rows, one row per player, for the summary page)
# --------------------------------------------------------------------------
ELECT_PCT, KEEP_PCT = 75, 5


def _needed(target_pct: int, votes: int, expected: int | None, remaining: int | None) -> dict:
    """Votes still needed to reach target_pct of all expected ballots, and the share of
    the remaining (not yet public) ballots that takes.

    kind: "" (show the numbers), "none" (no expected count: dash),
    "done" (target already reached), "elim" (needs more than the remaining ballots).
    """
    if expected is None:
        return {"kind": "none", "votes": None, "pct": None}
    target = -(-target_pct * expected // 100)  # ceil(target% x expected), exact integer math
    need = max(target - votes, 0)
    if need == 0:
        return {"kind": "done", "votes": 0, "pct": None}
    if need > remaining:
        return {"kind": "elim", "votes": need, "pct": None}
    return {"kind": "", "votes": need, "pct": need / remaining * 100}


def summary_stats(m: dict, expected: int | None, collected: int) -> dict:
    """The tracker's summary rows for each player, in the tracker's order, plus
    votes / % of remaining ballots needed for 75% and for 5%.

    Remaining ballots = expected - collected (never below 0). Anonymous ballots
    count everywhere here, same as the tracker.
    """
    remaining = max(expected - collected, 0) if expected is not None else None
    rows = []
    for p, s in zip(m["players"], m["stats"]):
        rows.append({
            "id": p["id"], "name": p["name"], "ordinal": p["ordinal"],
            "is_new": p["is_new"], "is_last": p["is_last"],
            **s,
            "elect": _needed(ELECT_PCT, s["votes"], expected, remaining),
            "keep": ({"kind": "last", "votes": None, "pct": None} if p["is_last"]
                     else _needed(KEEP_PCT, s["votes"], expected, remaining)),
        })
    return {"rows": rows, "expected": expected, "collected": collected,
            "remaining": remaining, "first_time_n": m.get("first_time_n"),
            "new_ret_n": m.get("new_ret_n")}


#%% HTML fragment (same markup as app/tracker_table.py; CSS lives in static/style.css)
# --------------------------------------------------------------------------
def legend(color_voters: bool = True, year: int | None = None) -> str:
    """Color key above the grid. Before VOTER_COLORS_FROM there is no first-time
    or returning voter coloring, so the key only names first year on ballot."""
    last = str(year - 1) if year else "last year"
    first = ("First-time voter / first year on ballot" if color_voters else "First year on ballot")
    items = [
        '<span><i style="background:var(--gain)"></i>Gained vote</span>',
        '<span><i style="background:var(--lose)"></i>Lost vote</span>',
        f'<span><i style="background:var(--new-bg);box-shadow:inset 0 -3px var(--new)"></i>{first}</span>',
    ]
    if color_voters:
        items.append('<span><i style="background:var(--ret-bg);box-shadow:inset 0 -3px var(--ret)"></i>'
                     f'Returning Voter (did not vote in {last})</span>')
    items += [
        '<span><i style="background:var(--wanon-bg);box-shadow:inset 0 -3px var(--wanon)"></i>'
        f'Not public in {last}</span>',
        '<span><i style="background:var(--banon-bg);box-shadow:inset 0 -3px var(--banon)"></i>'
        'First-time public</span>',
        '<span><i style="background:var(--final-bg);box-shadow:inset 0 -3px var(--final-line)"></i>Final year on ballot</span>',
    ]
    return '<div class="legend">' + "".join(items) + "</div>"


def render_table(m: dict, player_links: dict | None = None, voter_links: dict | None = None) -> str:
    """Legend + scrolling tracker table. player_links maps player_id -> href,
    voter_links voter_id -> href (anonymous rows are never linked)."""
    esc = html.escape
    player_links = player_links or {}
    voter_links = voter_links or {}
    players, stats, rows = m["players"], m["stats"], m["rows"]
    n = len(players)

    head = [f'<th class="stick">{m["year"]} Ballots</th>']
    for p in players:
        cls = " ".join(c for c, on in (("new", p["is_new"]), ("last", p["is_last"])) if on)
        name = esc(p["name"])
        href = player_links.get(p["id"])
        if href:
            name = f'<a href="{esc(href)}" target="_blank" rel="noopener">{name}</a>'
        head.append(
            f'<th class="{cls}"><span class="ln">{name}</span>'
            f'<span class="yr">{p["ordinal"]}</span></th>'
        )
    head.append('<th class="tot">Total Votes</th>')
    head.append('<th class="added">Date Added</th>')

    def count_cell(v, kind):
        """Gained (green) / lost (red) count; zero stays white."""
        return f'<td class="c {kind}-n">{v}</td>' if v else '<td class="c">0</td>'

    def stat_row(label, fn, cls=""):
        tds = "".join(fn(s) for s in stats)
        return f'<tr class="stat {cls}"><td class="stick">{label}</td>{tds}<td class="tot"></td><td class="added"></td></tr>'

    def net_cell(s):
        n = s["net"]
        cls = "net-pos" if n > 0 else "net-neg" if n < 0 else ""
        return f'<td class="c {cls}">{n:+d}</td>' if n else '<td class="c">0</td>'

    def pct_cell(v):
        return (
            f'<td class="c pct" style="background-image:linear-gradient(to top,'
            f'var(--bar) {fixed(v)}%,transparent {fixed(v)}%)">{fixed(v)}%</td>'
        )

    def maybe_pct(v):
        return pct_cell(v) if v is not None else '<td class="c"></td>'

    official = []
    if m.get("official_n"):
        official = [
            stat_row("Total %", lambda s: maybe_pct(s.get("off_pct"))),
            stat_row("Total Votes", lambda s: f'<td class="c">{"" if s.get("off_votes") is None else s["off_votes"]}</td>'),
        ]

    body = official + [
        stat_row("Public %", lambda s: pct_cell(s["pct"])),
        stat_row("Public Votes", lambda s: f'<td class="c">{s["votes"]}</td>'),
        stat_row("First-time and Newly Returning %" + (f' ({m["new_ret_n"]})' if m.get("new_ret_n") is not None else ""),
                 lambda s: maybe_pct(s["nr_pct"])),
        stat_row("Gained Votes", lambda s: count_cell(s["gained"], "gain")),
        stat_row("Lost Votes", lambda s: count_cell(s["lost"], "lose")),
        stat_row("Net +/-", net_cell),
    ]

    def band(label):
        return (f'<tr class="band"><td class="stick">{label}</td>'
                f'<td colspan="{n + 2}"></td></tr>')

    # Sections, in the row order tracker_data() sorts them into. Empty sections are left out.
    def section(r):
        return (bool(r.get("hidden")), bool(r.get("post")))
    titles = {
        (False, False): "Pre-Announcement Public Ballots",
        (False, True): "Post-Announcement Public Ballots",
        # Before the BBWAA releases its ballots nothing can be verified yet
        (True, False): ("Pre-Announcement Anonymous Ballots" if m.get("before_drop")
                        else "Pre-Announcement Anonymous/Unverified Ballots"),
        (True, True): "Post-Announcement Anonymous/Unverified Ballots",
    }
    counts = {}
    for r in rows:
        counts[section(r)] = counts.get(section(r), 0) + 1
    body.append(band(f"Public Ballots ({len(rows)})"))

    for i, r in enumerate(rows):
        if i == 0 or section(r) != section(rows[i - 1]):
            body.append(band(f"{titles[section(r)]} ({counts[section(r)]})"))
        classes = " ".join(c for c, on in (("ft", r["first_time"]), ("ret", r.get("returning")),
                                            ("wanon", r.get("was_anon")), ("banon", r.get("anon_only")), ("anon", r["anon"])) if on)
        tds = "".join(
            f'<td class="c {c["state"]}">{"x" if c["selected"] else ""}</td>' for c in r["cells"]
        )
        vhref = voter_links.get(r.get("vid")) if not r["anon"] else None
        name = (f'<a class="vn" href="{esc(vhref)}" target="_blank" rel="noopener">{esc(r["label"])}</a>' if vhref
                else f'<span class="vn">{esc(r["label"])}</span>')
        if r.get("link"):
            name += (f'<a class="bl" href="{esc(r["link"])}" target="_blank" '
                     f'rel="noopener noreferrer"><span class="bl-x">link to </span>ballot</a>')
        body.append(
            f'<tr class="voter"><td class="stick {classes}" title="{esc(r["label"])}">'
            f'<div class="vcell">{name}</div></td>{tds}<td class="c tot">{r["total"]}</td>'
            f'<td class="c added">{esc(r.get("added", ""))}</td></tr>'
        )

    return (
        f"{legend(m.get('color_voters', True), m.get('year'))}<div class='wrap'><table class='tracker'><thead><tr>{''.join(head)}</tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )
