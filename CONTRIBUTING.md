# Contributing to Daily Brief

Thanks for helping make the brief sharper. The goal of this project is simple: **more signal, less noise**.
Every change should make the brief more useful, more trustworthy or easier to read.

## Good first contributions

* **A better source.** Add a reliable RSS feed to `sources.json` in the right section. Prefer primary sources
  (central banks, statistics offices, company newsrooms) and outlets with original reporting.
* **A broken feed.** The app's *Sources* tab lists feeds that failed. Find the new address or a replacement.
* **Noise that slipped through.** Add a muted word or pattern to `app_settings.json` (start it with `re:` for a regular expression).
* **An interest group.** New topics with sensible words and a weight from 1 to 3.

## Ground rules

1. **No AI rewriting of news.** Headlines and excerpts stay the publishers' own words, with a link.
2. **Nothing is silently dropped.** Filtered stories go to *Filtered out*, failed feeds show in *Sources*.
3. **No secrets in the repo.** Tokens and chat ids live in GitHub secrets and Cloudflare Worker secrets only.
4. **Free to run.** Changes should keep working on the free tiers of GitHub Actions and Cloudflare Workers.

## Making a change

```powershell
git clone https://github.com/subedisameer/daily-brief
cd daily-brief
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py
```

* Keep pull requests small and focused, and say in the description what you changed and how you checked it.
* For UI changes, add a screenshot.
* For new feeds, say how many items the feed returned in the last 24 hours.
* Test the Telegram reply locally with a test bot before changing `telegram_commands.py` or `worker/worker.js`.

## Project layout

| Path | What it is |
|---|---|
| `app.py`, `app_ui.html`, `widget.html` | Desktop app, local server and desktop widget |
| `daily_brief.py` | Feed fetching and the PDF briefs |
| `ranking.py` | Which news matters: grouping reports of one event, tags, noise filter and score |
| `impact.py`, `impact_playbooks.json` | What it means: event patterns and what usually follows |
| `ai.py` | Optional explanations and summary with your own free Groq key, or Ollama |
| `signals.py` | Watchlist signals, My portfolio news and Big jumps (25%+ green-candle alerts), from Yahoo Finance and Google News |
| `nepse.py` | My NEPSE shares: reads broker messages, average cost, fees, tax and bonus shares, judges trades, follows companies |
| `nepse_look.py` | The verdict on each NEPSE share, yearly profit and P/E, sector moves, your limits, and what the AI may see |
| `holdings_photo.py` | Reads a screenshot of holdings with the Windows text reader (or Groq, on request) into a table to check |
| `portfolio_daily.py` | The daily analysis on My portfolio: short-term and long-term views, risks, what changed, the notification |
| `buy_ideas.py` | Buy ideas: the strongest stock of each watchlist and the five chart formations |
| `recommend.py` | Daily picks: finding, choosing and remembering projects, tools, sites and videos (`python -m unittest discover tests`) |
| `winutil.py` | Placing and closing the app's own windows on Windows |
| `storage.py` | Safe saving of the app's own files |
| `tests/` | Tests, also run on Windows for every pull request: `python -m unittest discover tests` |
| `telegram_commands.py` | Builds and sends the Telegram replies |
| `worker/` | Cloudflare Worker that receives Telegram commands |
| `packaging/` | PyInstaller + Inno Setup build for the Windows installers |
| `.github/workflows/` | Telegram replies, PDF briefs and release builds |
| `sources.json`, `app_settings.json` | Sources, interests, muted words and market symbols |
