# bbhof-public
Public page for the BBHOF tracker

A static version of the Streamlit app's public pages (Home tracker, Dashboard,
Players), served by GitHub Pages. The admin panel stays in the Streamlit app.

## What gets built

| Page | URL |
| --- | --- |
| Latest year's tracker | `/` |
| Tracker for each ballot year | `/tracker/<year>/` |
| Vote totals and ballot sizes per year (was Dashboard) | `/summary/<year>/` |
| All players, filter by year or name | `/players/` |
| One player's voting history and chart | `/players/<name>/` |
| All voters with a public ballot, filter by year or name | `/voters/` |
| One voter's votes per year (chart) and every public ballot | `/voters/<name>/` |

Only rendered pages and totals are published. Anonymous voters are masked
exactly as in the Streamlit tracker; no raw ballot or voter tables go out.

## Files

- `build_site.py` reads the tables from Neon once and writes the site into `_site/`
- `tracker_table.py` tracker grid, a Streamlit-free copy of `app/tracker_table.py`
- `pages_data.py` summary and player-history numbers, from `app/pages/dashboard.py` and `player-page.py`
- `templates/` page layouts (Jinja2), `static/style.css` the app's navy and red theme
- `.github/workflows/deploy.yml` builds and deploys on a push to main, nightly, or by hand

## Build locally

```
pip install -r requirements.txt
python build_site.py
python -m http.server -d _site
```

Then open http://localhost:8000. Locally the database URL comes from the
Streamlit app's `app/.streamlit/secrets.toml` one folder up, or from a
`DATABASE_URL` environment variable.

## One-time GitHub setup

1. Settings → Secrets and variables → Actions → New repository secret:
   `DATABASE_URL` = the Neon connection URL (a read-only Neon role is best).
2. Settings → Pages → Source: **GitHub Actions**.
3. Actions → Build and deploy site → Run workflow.

The site is then at https://dbannon9.github.io/bbhof-public/.
