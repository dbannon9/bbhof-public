"""Summary (dashboard) and player-history calculations for the static site.

Streamlit-free versions of the calculations in app/pages/dashboard.py and
app/pages/player-page.py.
"""
from __future__ import annotations

import pandas as pd

from tracker_table import _max_years, _sort_text


def selected(votes: pd.DataFrame) -> pd.Series:
    return votes["is_player_selected"].fillna(False).astype(bool)


#%% Summary (app/pages/dashboard.py, one page per year)
# --------------------------------------------------------------------------
def year_summary(tables: dict[str, pd.DataFrame], year: int) -> dict:
    """Votes per player and the ballot-size distribution for one year.

    The Streamlit dashboard counted every year's ballots together under a
    "2026" heading; here everything is limited to the given year.
    """
    players, bbwaa = tables["players"], tables["bbwaa_ballots"]
    votes_all = tables["votes"]  # one row per voter per player per year
    yb = votes_all.loc[votes_all["year"] == year].copy()
    yb["sel"] = selected(yb)

    total_ballots = yb["voter_id"].nunique()

    on_ballot = bbwaa.loc[bbwaa["year"] == year, ["player_id"]].drop_duplicates()
    votes = yb.loc[yb["sel"]].groupby("player_id").size().rename("vote_count").reset_index()
    by_player = (
        on_ballot.merge(players[["player_id", "player_name"]], on="player_id", how="left")
        .merge(votes, on="player_id", how="left")
    )
    by_player["vote_count"] = by_player["vote_count"].fillna(0).astype(int)
    by_player["percentage"] = (
        by_player["vote_count"] / total_ballots * 100 if total_ballots else 0.0
    )
    by_player = by_player.sort_values(["vote_count", "player_name"], ascending=[False, True])

    # Votes on each ballot (a ballot with no boxes ticked counts as 0).
    # Always list 0 through 10, even when no ballot had that many.
    per_ballot = yb.groupby("voter_id")["sel"].sum().astype(int)
    counts = per_ballot.value_counts()
    sizes = sorted(set(range(0, 11)) | set(counts.index.astype(int)), reverse=True)
    distribution = pd.DataFrame(
        {"vote_count": sizes, "num_voters": [int(counts.get(n, 0)) for n in sizes]}
    )

    return {
        "year": year,
        "total_ballots": int(total_ballots),
        "players": by_player.to_dict("records"),
        "distribution": distribution.to_dict("records"),
    }


#%% Official BBWAA results (ballot_year.total_ballots, bbwaa_ballots.total_votes)
# --------------------------------------------------------------------------
def official_results(tables: dict[str, pd.DataFrame]) -> tuple[dict, dict]:
    """(year -> total ballots cast, (player_id, year) -> total votes).

    A year is in the first dict only when its total ballots and at least one
    player's total votes are filled in; otherwise the site shows no official
    rows or columns for it. A player missing total votes in such a year shows blank.
    """
    bb = tables["bbwaa_ballots"]
    votes = {
        (r.player_id, int(r.year)): int(r.total_votes)
        for r in bb.reindex(columns=["player_id", "year", "total_votes"]).itertuples(index=False)
        if pd.notna(r.total_votes)
    }
    years_with_votes = {y for _, y in votes}
    ballots = {
        int(r.year): int(r.total_ballots)
        for r in tables["ballot_year"].reindex(columns=["year", "total_ballots"]).itertuples(index=False)
        if pd.notna(r.total_ballots) and int(r.year) in years_with_votes and int(r.total_ballots) > 0
    }
    return ballots, {k: v for k, v in votes.items() if k[1] in ballots}


#%% Player history (app/pages/player-page.py, one page per player)
# --------------------------------------------------------------------------
def total_ballots_by_year(ballots: pd.DataFrame) -> pd.DataFrame:
    return ballots.groupby("year")["voter_id"].nunique().reset_index(name="total_ballots")


def player_history(tables: dict[str, pd.DataFrame], player_id, totals: pd.DataFrame) -> pd.DataFrame:
    votes_all, bbwaa = tables["votes"], tables["bbwaa_ballots"]

    years = bbwaa.loc[bbwaa["player_id"] == player_id, ["year"]].drop_duplicates()
    pb = votes_all.loc[(votes_all["player_id"] == player_id)]
    votes = pb.loc[selected(pb)].groupby("year").size().reset_index(name="vote_count")

    h = years.merge(votes, on="year", how="left").merge(totals, on="year", how="left")
    h["vote_count"] = h["vote_count"].fillna(0).astype(int)
    h["total_ballots"] = h["total_ballots"].fillna(0).astype(int)
    h["percentage"] = h["vote_count"] / h["total_ballots"].where(h["total_ballots"] > 0) * 100
    return h.sort_values("year", ascending=False)


#%% Voter history (one page per voter)
# --------------------------------------------------------------------------
def _named(ballots: pd.DataFrame) -> pd.DataFrame:
    """Ballots that are not anonymous. Anonymous ballots never appear on voter pages."""
    return ballots.loc[~ballots["is_anonymous"].fillna(False).astype(bool)]


def voters_with_pages(tables: dict[str, pd.DataFrame]) -> set:
    """Voters with at least one named (non-anonymous) ballot."""
    return set(_named(tables["ballots"])["voter_id"])


def voter_ballots(tables: dict[str, pd.DataFrame], voter_id) -> list[dict]:
    """Each named ballot the voter cast, newest year first, laid out like the admin
    panel's ballot form: every player on that year's BBWAA ballot, A to Z by last name,
    ticked or not.

    Each player also gets a change against the voter's ballot the year before, as on
    the tracker: "gain" (ticked now, not then) or "lose" (ticked then, not now). Only
    the year immediately before counts, and only when both ballots are named.

    "first" / "final" mark a player's first and last possible year on the ballot,
    by the same rule as the tracker (first_year_on_ballot and the 10/15-year limit)."""
    mine = tables["ballots"].loc[tables["ballots"]["voter_id"] == voter_id]
    ballots = _named(mine).sort_values("year", ascending=False)
    votes, bbwaa, players = tables["votes"], tables["bbwaa_ballots"], tables["players"]
    names = players.set_index("player_id")["player_name"]
    first_year = players.set_index("player_id")["first_year_on_ballot"]
    # Each ballot lists players by last name, then first name (accents ignored)
    sort_keys = {
        r.player_id: tuple(_sort_text(x) for x in (r.player_last, r.player_first, r.player_name))
        for r in players.itertuples(index=False)
    }
    by_year = {int(b.year): b for b in mine.itertuples(index=False)}

    out = []
    for b in ballots.itertuples(index=False):
        bv = votes.loc[votes["ballot_id"] == b.ballot_id]
        picked = set(bv.loc[selected(bv), "player_id"])
        on_ballot = set(bbwaa.loc[bbwaa["year"] == b.year, "player_id"]) | set(bv["player_id"])

        # Last year's named ballot: player_id -> ticked, for players on both ballots
        prev, last = {}, by_year.get(int(b.year) - 1)
        has_prev = last is not None and not (pd.notna(last.is_anonymous) and bool(last.is_anonymous))
        if has_prev:
            lv = votes.loc[votes["ballot_id"] == last.ballot_id]
            prev = dict(zip(lv["player_id"], selected(lv)))

        # Manual overrides (votes.force_change): count as a change only where there is
        # no comparison with last year's named ballot (ticked = gain, unticked = loss)
        forced = set(bv.loc[bv.reindex(columns=["force_change"])["force_change"]
                            .fillna(False).astype(bool), "player_id"])

        def first_final(pid):
            fy = first_year.get(pid)
            if pd.isna(fy):
                return False, False
            fy, y = int(fy), int(b.year)
            return fy == y, y - fy + 1 == _max_years(y, fy)

        def change(pid):
            now = pid in picked
            if pid not in prev:
                return ("gain" if now else "lose") if pid in forced else ""
            return "gain" if now and not prev[pid] else "lose" if prev[pid] and not now else ""

        rows = sorted(
            ({"id": pid, "name": str(names.get(pid, "")), "selected": pid in picked,
              "change": change(pid), "first": ff[0], "final": ff[1]}
             for pid in on_ballot for ff in [first_final(pid)]),
            key=lambda r: sort_keys.get(r["id"], ("", "", r["name"])),
        )
        out.append({
            "year": int(b.year),
            "ballot_id": b.ballot_id,
            "link": b.link_to_ballot,
            "added_date": b.added_date,
            "post": bool(b.is_post_announcement) if pd.notna(b.is_post_announcement) else False,
            "count": len(picked),
            # Chart lines: adds/drops vs last year's named ballot (None when there isn't one),
            # and picks of players in their first year on the ballot
            "adds": sum(r["change"] == "gain" for r in rows) if has_prev or forced else None,
            "drops": sum(r["change"] == "lose" for r in rows) if has_prev or forced else None,
            "firsts": sum(1 for pid in picked
                          if pd.notna(first_year.get(pid)) and int(first_year.get(pid)) == int(b.year)),
            "players": rows,
        })
    return out
