"""Summary (dashboard) and player-history calculations for the static site.

Streamlit-free versions of the calculations in app/pages/dashboard.py and
app/pages/player-page.py.
"""
from __future__ import annotations

import pandas as pd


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
