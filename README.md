<p align="center">
  <img src="assets/icon.png" width="112" alt="Daily Brief icon">
</p>

<h1 align="center">Daily Brief</h1>

<p align="center">
  <b>The news that moves money, markets and technology. Nothing else.</b><br>
  A Windows desktop app, a desktop widget and a Telegram bot that turn 56 trusted sources into one short, ranked brief.
</p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-1f4f8a">
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-3776ab">
  <img alt="Telegram" src="https://img.shields.io/badge/telegram-%2Fbrief-26a5e4">
  <img alt="Cost" src="https://img.shields.io/badge/runs%20on-free%20tiers-2ea44f">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-lightgrey">
  <img alt="No AI rewriting" src="https://img.shields.io/badge/headlines-publishers'%20own%20words-f0b429">
</p>

---

## Why this exists

Every morning there are thousands of headlines. Maybe twenty of them matter to someone who follows
**money markets, finance, business, startups, the economy and technology**. The rest is deals, reviews,
quizzes, "10 best laptops" lists and the same story rewritten by fifty outlets.

Daily Brief reads 56 sources (wire services, central banks, The Economist, Economic Times, IEEE Spectrum,
EE Times, TechCrunch, CNBC and more), keeps only the past 24 hours, throws away the noise, and ranks
what is left with one simple idea:

> **A story that many independent newsrooms report, on a topic you care about, is probably important.**

There is no AI rewriting the news. Every headline and excerpt is the publisher's own, with a link to the original.

## What you get

| | |
|---|---|
| **Desktop app** | A clean reading window: *Top today*, then Technology, Business & Startups, and Economy & World. Read stories fade, you can save or hide stories, and a market strip shows the S&P 500, Nasdaq, Nifty 50, US 10-year yield, dollar, gold, oil and bitcoin. |
| **What it means** | Big market-moving news (a central-bank rate move, an oil shock, new tariffs, a war, a bank failure...) gets a **⚡ What happens next** panel: the effect on the US market first (indices, yields, dollar, and the US sectors and stocks likely to gain or lose), what usually follows, what is less likely, which markets to watch with today's live moves, what it means for Nepal and South Asia, and what happened last time. |
| **Desktop widget** | A small window in the corner of your screen with the top headlines and live prices. It can start when you sign in to Windows. |
| **Telegram bot** | Send `/brief` to the bot in a private chat or a group and get the headlines with links about a minute later. |
| **PDF briefs** *(optional)* | Three printable PDFs (Technology; Business, Finance & Startups; Economy & World), built by GitHub Actions on demand. |

<p align="center">
  <img src="assets/app.png" width="760" alt="The Daily Brief desktop app showing Top today with market prices">
</p>
<p align="center">
  <img src="assets/widget.png" width="300" alt="The Daily Brief desktop widget">
</p>

## How a story earns its place

1. **Only the past 24 hours.** Items without a publish date are dropped, because they can't be proven recent.
2. **Same story, one card.** Headlines from different outlets about the same event are merged, and the card says
   "5 outlets" and links to each of them so you can compare coverage.
3. **Your interests count.** Money markets and rates, global summits (G20, G7, IMF, World Bank, OPEC, Davos) weigh the
   most, then markets, earnings, economy, startups, AI, chips, robotics and quantum. Matching stories get tags that
   say *why* they matter, and funding rounds show the amount ("Raised $8.2M").
4. **Noise goes to its own tab.** Deals, reviews, gift guides, quizzes, celebrity news and "best of" lists move to
   *Filtered out*. Nothing is deleted, so you can always check what was hidden.
5. **Balance.** *Top today* takes at most three stories from any one section (two from geopolitics), so one busy
   topic can't crowd out the rest.

You can change the interest words, their weights and the muted words in **Settings**.

## What it means: what happens next

You read "Bank of Japan raises rates to 1.5%". Instead of searching what that means, open the story's
**⚡ What happens next** panel (or the *What it means* tab, or `/impact` in Telegram):

* **US market first:** how the S&P 500, Nasdaq, Dow, the 10-year Treasury yield and the dollar usually react,
  with *today's* move next to each, marked "moving as usual" or "moving the other way so far", plus the US
  sectors and big US stocks likely to gain or lose (for a BOJ hike: high-flying tech such as Nvidia and Tesla,
  and bitcoin-linked stocks, are most at risk).
* **Likely next:** the yen strengthens, Japanese bond yields rise, exporters suffer, carry trades unwind...
* **Less likely:** another hike at the very next meeting, a lasting global crash...
* **Other markets to watch:** USD/JPY, Nikkei, bitcoin, each with its usual direction and today's move.
* **Nepal & South Asia:** how it reaches you (remittances, the rupee peg, fuel prices).
* **Last time:** what happened after the last similar event.

The patterns live in [`impact_playbooks.json`](impact_playbooks.json): 29 kinds of event, from Fed, BOJ, RBI and
Nepal Rastra Bank decisions to inflation and jobs surprises, oil shocks, tariffs, sanctions, chip export controls,
bank failures, crypto crashes, credit downgrades, wars and ceasefires. They are matched against headlines with
plain patterns, no AI, and are always labelled as general patterns, not forecasts. Market-moving stories also rank higher.

### Optional AI (free): Groq or Ollama

Everything above works with **no AI and no key**: the patterns, live prices and ranking cost nothing.

To also get an **Explain with AI** button on every story and a short AI summary of the top stories:

* **Groq (easiest, free):** sign in at [console.groq.com](https://console.groq.com), create a key under
  *API Keys*, and paste it into the app's **Settings → Groq API key**. It is saved only on your PC
  (`%APPDATA%\DailyBrief\state.json`), never in this repo. For the Telegram bot, add the same key as the
  repository secret `GROQ_API_KEY`: `/impact` then adds a short, labelled AI note to the top events.
* **Ollama (fully on your PC):** install [Ollama](https://ollama.com) and a model; used when no Groq key is set.

**Never put an API key in the code or in a commit.** This repo is public, and bots scan GitHub for keys within
minutes. Everyone who uses the app pastes in their own free key.

AI only writes what you ask for, is always labelled, and never rewrites the headlines.

**Also new:** a **NEW** mark on stories that arrived since you last looked, and a source that fails (rate limit,
outage) keeps showing its last good headlines instead of vanishing.

## Sources

| Brief | Sections | Examples |
|---|---|---|
| Technology | AI & ML · Electronics, Chips & Robotics · IT, Software & Security · General Tech | IEEE Spectrum, EE Times, Hackaday, The Robot Report, Tom's Hardware, Ars Technica, The Register, BleepingComputer, Hugging Face, MIT Technology Review |
| Business, Finance & Startups | Business & Markets · Startups & Venture | CNBC, MarketWatch, BBC Business, NPR, TechCrunch, Crunchbase News, Sifted, Inc42 |
| Economy & World | Economy & Policy · Global events (G20, G7, IMF & summits) · The Economist & Economic Times · Geopolitics (kept short) | Federal Reserve, ECB, Bank of England, The Economist, Economic Times, Google News event search, BBC World, Al Jazeera, UN News |

Every source lives in [`sources.json`](sources.json). The **Sources** tab in the app shows which feeds failed on the
last refresh, so a gap never looks like a quiet news day.

## Install on Windows

1. Download the installer from the [latest release](../../releases/latest):
   - **`DailyBrief-Setup.exe`** installs the app.
   - **`DailyBrief-Setup-with-Widget.exe`** installs the app and the desktop widget, with an option to show the widget at sign-in.
2. Double-click it. It installs for your user only and doesn't ask for admin rights.
   Windows may show *"Windows protected your PC"* because the installer isn't code-signed. Click **More info**, then **Run anyway**.
3. Open **Daily Brief** from the Start menu or your desktop.

**Uninstall:** Start menu, then *Uninstall Daily Brief*, or Windows Settings, then Apps. It asks whether to keep your saved stories.

## Telegram bot

| Command | Reply |
|---|---|
| `/brief` | Top today, what the biggest events mean, then the main stories of every brief |
| `/top` | Only the most important stories |
| `/impact` | Today's market-moving events, what usually happens next, and today's market moves |
| `/tech` · `/business` · `/economy` | One brief in full |
| `/events` | G20, G7, IMF, World Bank and other big summits |
| `/economist` | The Economist and Economic Times |
| `/help` | The list of commands |

Only chats on the allow-list get answers. Anyone else gets "This bot is private" with their chat id, which is also the
easiest way to find a new group's id.

## How it works

```mermaid
flowchart LR
    subgraph Sources
      RSS[56 RSS feeds<br/>news, central banks,<br/>magazines, tech press]
    end
    subgraph PC[Your Windows PC]
      APP[Desktop app<br/>& widget]
    end
    subgraph Cloud[Free cloud services]
      CF[Cloudflare Worker<br/>receives commands]
      GH[GitHub Actions<br/>fetches & ranks news]
    end
    TG[Telegram<br/>private chat or group]

    RSS --> APP
    TG -- "/brief" --> CF
    CF -- "start job" --> GH
    RSS --> GH
    GH -- "headlines + links" --> TG
```

* **Desktop app** (`app.py`, `app_ui.html`, `widget.html`): a small local web server bound to `127.0.0.1` with a
  Microsoft Edge app window on top. It refreshes every hour while open and keeps your read, saved and hidden stories in
  `%APPDATA%\DailyBrief`.
* **Ranking and fetching** (`daily_brief.py`, `app.py`): parallel RSS fetching with `feedparser`, conservative
  headline matching to merge the same story, and the scoring described above.
* **Telegram** (`worker/worker.js`, `telegram_commands.py`, `.github/workflows/commands.yml`): Telegram sends each
  message to a Cloudflare Worker, which checks the chat against the allow-list, replies "Fetching…", and starts a
  GitHub Actions job. The job builds the brief with the same ranking as the app and posts it.
* **Installers** (`packaging/`): PyInstaller freezes the app and Inno Setup wraps it. Pushing a `v*` tag runs
  `.github/workflows/release.yml`, which builds both installers on a clean Windows machine and attaches them to a release.

Everything runs on free tiers: GitHub Actions minutes are only used when you ask for a brief.

## Run from source

```powershell
git clone https://github.com/subedisameer/daily-brief
cd daily-brief
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py            # full app
.venv\Scripts\python app.py --widget   # desktop widget
```

Build the installers yourself (needs Inno Setup 6 and `pip install pyinstaller`):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Version 1.0.0
```

PDF briefs: `python daily_brief.py --hours 24 --out briefs`

## Set up your own Telegram bot

<details>
<summary>Step by step (about 15 minutes, all free)</summary>

1. Create a bot with **@BotFather** (`/newbot`) and keep the token secret.
2. In your GitHub repo, add the secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`
   (comma-separated if you have several chats; group ids start with `-100`).
3. Create a fine-grained GitHub token limited to this repository with **Actions: Read and write**.
4. Deploy the Worker:
   ```
   cd worker
   npx wrangler login
   npx wrangler deploy
   npx wrangler secret put TELEGRAM_BOT_TOKEN
   npx wrangler secret put WEBHOOK_SECRET      # any long random string
   npx wrangler secret put GITHUB_TOKEN        # the token from step 3
   npx wrangler secret put ALLOWED_CHATS       # same ids as TELEGRAM_CHAT_ID
   ```
5. Open `https://<your-worker>.workers.dev/setup?key=<WEBHOOK_SECRET>` once. It connects the bot and fills in its command menu.

A bot can only have one receiver, so other tools that poll the same bot stop receiving its messages.
</details>

## Customize

* **Interests and muted words:** the app's **Settings**, or the defaults in [`app_settings.json`](app_settings.json).
* **Sources:** add or remove feeds in [`sources.json`](sources.json). `"weight": 2` ranks a feed higher,
  `"max_items"` caps it, `"summary": false` hides noisy excerpts, and `"split_source": true` takes the
  publisher's name from "Headline - Publisher" titles.
* **What happens next:** edit or add event patterns in [`impact_playbooks.json`](impact_playbooks.json).
  The app picks up changes on the next refresh.
* **Market strip:** the `markets` list in `app_settings.json` (Yahoo Finance symbols).

## Honest limits

* Headlines are only as good as the feeds. Some sites block automated readers, and the Sources tab shows which ones failed.
* Merging "the same story" is deliberately cautious, so related stories sometimes stay separate.
* Market prices come from Yahoo Finance's public data and can be delayed.
* *What happens next* describes how markets have usually reacted in the past. Every event is different, and
  markets often move before the news when it was expected. It is not financial advice.
* The installer isn't code-signed yet, which is why Windows asks before running it.

## Contributing

Ideas, new sources and fixes are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and open an issue first for anything big.


## License

[MIT](LICENSE). Use it, change it, share it, and keep the credit.

<p align="center"><sub>Built for people who want the signal, not the noise.</sub></p>
