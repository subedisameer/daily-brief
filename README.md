<p align="center">
  <img src="assets/icon.png" width="112" alt="Daily Brief icon">
</p>

<h1 align="center">Daily Brief</h1>

<p align="center">
  <b>The news that moves money, markets and technology. Nothing else.</b><br>
  A Windows desktop app, a desktop widget and a Telegram bot that turn 60 trusted sources into one short, ranked brief.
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

Daily Brief reads 60 sources (Reuters, Bloomberg, WSJ and FT headlines, central banks, The Economist, Economic Times,
IEEE Spectrum, EE Times, TechCrunch, CNBC and more), keeps only the past 24 hours, throws away the noise, and ranks
what is left with one simple idea:

> **A story that many independent newsrooms report, on a topic you care about, is probably important.**

There is no AI rewriting the news. Every headline and excerpt is the publisher's own, with a link to the original.

## What you get

| | |
|---|---|
| **Desktop app** | A clean reading window: *Top today*, then Technology, Business & Startups, and Economy & World. Read stories fade, you can save or hide stories, and a market strip shows the S&P 500, Nasdaq, Nifty 50, US 10-year yield, dollar, gold, oil and bitcoin. |
| **What it means** | Big market-moving news (a central-bank rate move, an oil shock, new tariffs, a war, a bank failure...) gets a **What happens next** panel: the effect on the US market first (indices, yields, dollar, and the US sectors and stocks likely to gain or lose), what usually follows, what is less likely, which markets to watch with today's live moves, what it means for Nepal and South Asia, and what happened last time. |
| **Desktop widget** | A small window in the corner of your screen with the top headlines and live prices. It can start when you sign in to Windows. |
| **Daily picks** | Eight new projects, tools, sites, AI models and videos chosen for you every day, each with the reason it was picked. Vote *Useful* or *Not for me* and the next days follow your taste. Every past day is kept, and nothing is recommended twice. |
| **My portfolio** | After every US market close, a short-term and a long-term view of each stock, fund and coin you own, the top 3 things to look at, the risks of the whole mix and what is coming up in the next two weeks, with one Windows notification a day. Plus only the news that matters: earnings, filings, analyst and management changes, deals, legal news and big moves. |
| **My NEPSE shares** | For the Nepal Stock Exchange: paste the "Purchased on" and "Sold on" messages your broker sends you, any number at once. The app works out your average cost, fees, tax and profit, tells you for every trade whether it was a good or a weak moment and how it turned out, and follows prices, results, dividends, company notices and news of what you hold. You can also check a share before you buy it. No AI, account or login. |
| **Big jumps** | Every stock on Nasdaq, NYSE or NYSE American that is up 25% or more today on a green candle, with the headlines that explain the move. A Windows notification pops up for each new one, and a Telegram message if you set that up. |
| **Buy ideas** | The strongest stock of each of your watchlists, with a six-month chart, any chart formation from the last three sessions highlighted in color, and the price below which the idea is wrong. |
| **Watchlist signals** | Paste or import your watchlists and get EMA trend and timing signals, the latest headlines and upcoming earnings for every ticker, sorted into *turning up*, *turning down*, *wait for earnings* and *watch*. It scans itself after every US market close and can send the result to your own Telegram bot. Free: no account, API key or AI. |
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
2. **Same event, one card.** Reports of one event are merged across all sections, also when the headlines use different
   words. The card says "5 outlets" and links to each of them. More outlets rank a story higher; sites the app doesn't
   know count less, and a headline that only asks a question ranks lower.
3. **Your interests count.** Money markets and rates weigh the most, then global summits (G20, G7, IMF, World Bank,
   OPEC, Davos), markets, earnings, economy, startups, AI, chips, robotics and quantum. Matching stories get tags that
   say *why* they matter, and funding rounds show the amount ("Raised $8.2M").
4. **Noise goes to its own tab.** Deals, reviews, gift guides, quizzes, celebrity news, stock-tip articles and "best of" lists move to
   *Filtered out*. Nothing is deleted, so you can always check what was hidden.
5. **Balance.** *Top today* takes at most three stories from any one section (two from geopolitics), so one busy
   topic can't crowd out the rest.

You can change the interest words, their weights and the muted words in **Settings**.

## Daily picks

<p align="center">
  <img src="assets/picks.png" width="700" alt="The Daily picks view">
</p>

Once a day, while the app or widget is open, it looks for things worth your time in five places: new GitHub projects,
*Show HN* posts, YouTube videos that Hacker News rated highly (the idea behind [HackerTube](https://hackertube.org)),
trending Hugging Face models and apps, and Product Hunt launches. All free, with no account or key.

* **Chosen for you.** Popularity, your interests from **Settings**, the topics in today's news, the stories you saved and
  your votes decide the order. Each card says *why* it is there.
* **A mix.** One topic or one kind of thing can't fill the list.
* **Cleaned up.** Projects with thousands of stars but almost no forks (often bought stars), Apple-only apps, cracks and
  cheats, and pages that aren't in English are left out.
* **History.** *History* lists every earlier day, *Marked useful* keeps your favourites, and the search box looks through
  all of it. **Show me more** adds four extra picks to today.
* **Private.** The choosing happens on your PC. The sites only see the same general searches from everyone, never your
  interests, votes or history, which stay in `%APPDATA%\DailyBrief\picks.json`.

## Watchlist signals

Open **Watchlist signals** in the sidebar, press **Edit watchlists**, and paste one list per line
(`Growth: NVDA, MSFT, AMZN`) or import `.txt` / `.csv` exports from TradingView or OpenMarket. Your lists
stay on your PC in `%APPDATA%\DailyBrief\watchlists.json` and are never part of this repository.

<p align="center">
  <img src="assets/signals.png" width="700" alt="The Watchlist signals view with sample lists">
</p>

For every ticker the scan reads two years of daily prices from Yahoo Finance and works out:

| | |
|---|---|
| **Trend** | *Up* when the price and the 50-day EMA are above the 200-day EMA, *Down* when both are below, otherwise *Mixed*. |
| **Signals** (last 3 to 5 sessions) | 9 EMA crossing the 21 EMA, the price reclaiming or losing the 50 EMA, golden and death crosses, pullbacks that held the 21 or 50 EMA, and *extended* warnings (more than 20% above the 50 EMA, or RSI above 75). |
| **Call** | *Buy-watch*, *Hold*, *Hold, don't chase*, *Trim-watch*, *Wait* or *Avoid for now*, with the EMA level that would cancel it. |
| **Catalysts** | The next earnings date (names reporting within 3 days move to *Wait for earnings*), the average analyst target, and the latest headlines with a simple good / bad keyword tone. |

**How much to trust it.** In ten years of prices for 350 large US companies that were well known in 2016, none of these
signals did better than the other stocks on the same day over the next 20 trading days: every difference was 0.1 points or
less. The trend showed risk, not direction: the worst 1 in 20 stocks marked *Down* lost 15% or more, of those marked *Up* 11%.
The signals are a list of what to look at, not buy and sell orders, and the app never places trades.

**Automation.** While the app or the desktop widget is open, the scan runs once after every US close (or every weekday
at a time you choose), about a minute for 400 tickers. To get it on your phone, create a bot with **@BotFather**, then
enter its token and your chat id in the same window and tick *Also send each scan to Telegram*. The token is stored only
on your PC.

**My portfolio.** Keep a watchlist named *Portfolio* (or pick one in the view) with the tickers you own. The view
checks them every hour while the app is open and shows only headlines from the past 3 days that name the company and
are about earnings, filings, analyst or management changes, deals, legal or regulatory news, or a big move (5% in a day,
10% for 2x funds). Advice pieces ("Should you buy…?", "Top 5 stocks…") are left out. Headlines come from Yahoo Finance
and Google News, in the publishers' own words.

After each US close (4:15 PM in New York, 2 or 3 AM in Nepal), or as soon as you next open the app or the widget, it also
analyses every holding on that day's closing prices and shows one Windows notification:

- **Days to weeks:** a trend light. *Up* when the 9-day average is above the 21-day, the 21-day above the 50-day and the
  price above the 200-day. *Down* when the 9-day is below the 21-day and the price below the 200-day. Otherwise *Mixed*.
  2x, 3x and inverse funds also get *Keep*, *Tighten stop* or *Exit signal*.
- **2 to 5 years:** *Hold*, *Add on weakness*, *Review thesis* or *Consider exiting*, from the longer trend, sales growth,
  profit and analysts' estimate changes. A 2x fund is judged on the stock behind it. Press *Show the checks* to see why.
- **The whole mix:** how much sits in 2x funds, your largest holding, cash, how hard it moves with the S&P 500, and pairs
  that move together. For your account value, gain and real weights, press *Position sizes* and enter lines like
  `AAPL 10 @ 182.50` and `CASH 1500`. They stay on your PC.

Tested on 99 well-known US stocks from 2018 to 2026, the trend light showed risk, not direction: a month later, stocks
marked *Down* had done as well as those marked *Up*, but with deeper falls on the way. The same held for the exit signal
on 2x and 3x funds. These are research opinions, not orders, and nothing here places trades.

**My NEPSE shares.** Copy the messages from your phone or mail and paste them into the box, old and new together. The
same message twice is counted once. You can also type what you hold, like `NABIL 100 @ 512.30`, or a trade, like
`sold NTC 20 @ 931 on 2026-12-08`. If you sold something the app never saw you buy, it says so and leaves that profit out.

- **Money:** average cost with all fees (what MeroShare calls WACC), break-even price, gain after selling costs, and
  profit and capital gains tax on sales. When the message gives the bill amount, the cost matches it to the paisa.
  Bonus shares are added on the day the exchange adjusts the price. Right shares are up to you, so the app only tells you.
- **Right or not:** two separate answers. The *entry* or *exit* is judged only on what could be known the evening before.
  *Right so far* or *Wrong so far* looks at the price since, once 10 trading days have passed.
- **What needs a look:** EDIS and payment reminders after a trade, book closes, big moves, shares falling on their own,
  new notices and positions that have grown too big. One Windows notification a day, after the 3 PM close.

**A screenshot instead of typing.** Paste a screenshot of your holdings from MeroShare, TMS or your broker's app (Ctrl+V), drag over
the table, and press *Read it on this PC*. The text reader built into Windows does the work, so the picture goes nowhere. You check
the table, correct it if needed, and save. If a picture is too blurry, you can have it read by Groq with your own free key; that sends
the marked part to Groq. Pictures are never saved.

**A verdict on every share.** *Looks good*, *Mixed* or *Looks weak*, from five checks: is it falling on its own, its trend, its sector,
its profit, and its price for that profit (P/E over the last four quarters). Every check shows its numbers. Next to it come your own
limits, which you can change: a stop 10% below your average cost, at most 10% of your money in one share and 30% in one sector, at
least 200 trading days of prices, and no buying more of a falling share. All of this is plain arithmetic on your PC. With a free Groq key or
Ollama, *Explain in plain words* turns a verdict into a few sentences. The AI only gets public facts about the company, and any sentence with
a number that is not in those facts is left out.

About 60 chart rules and a machine-learning model were tested on about 270 NEPSE shares from June 2018 to December 2026.
Most showed nothing dependable, including MACD, Supertrend and RSI, and are not used. The one result that held up in every
period: a share falling while the NEPSE index was not did about 3% worse than others over the next three months. The start of
`nepse.py` has the details. Profit growth, losses, P/E and the sector's last months were tested the same way and did not dependably pick better
shares, so the verdict describes a share and forecasts nothing (`nepse_look.py`). Any single share can do the opposite, and buying and selling once costs about 1%.

Your trades stay in `%APPDATA%\DailyBrief\nepse.json`; the client code and bank account in the messages are not saved. Prices and company
data come from two free MIT-licensed projects, [yonepse](https://github.com/Shubhamnpk/yonepse) and
[nepal-market-data](https://github.com/binayabaral/nepal-market-data), and can be late or wrong. This is not investment
advice, and the app never logs in to TMS or MeroShare.

**Buy ideas.** Made from the same prices as the watchlist scan, after every US close. Only company shares count: funds,
indexes and crypto are left out, and so is your *Portfolio* list as a sector. A stock is ranked by its gain over the 12 months
before last month, and must be above its 200-day average. The strongest of each list is shown, up to ten. The five formations
(pullback, bull flag, tight base, 52-week high, sharp dip) are timing hints. In ten years of prices for 350 large US companies
that were well known in 2016, such a list gained about 11% a year against 13% for holding all of them, and no formation did
clearly better than another of these stocks bought on the same day. So use it to decide what to look at first.

**Big jumps.** While the US market is open (9:30 AM to 4 PM New York time, 8:15 PM to 2:45 AM in Nepal) the app
checks Yahoo Finance's free screener every 15 minutes for stocks up 25% or more on the day, priced above $1, with at
least 300,000 shares traded. *Green* means the price is above the day's open, so the jump is holding rather than
fading. Each new green jump pops up a Windows notification once a day (untick *Notify me* in the view to stop them),
and goes to Telegram too if you turned that on under Watchlist signals. Jumps that fell back below the open are listed
separately, without a notification. A jump is news, not a buy signal: in US data from 2021 to 2026, the typical stock
bought the day after a 25% jump was about 9% lower three months later and 28% lower a year later, and green candles
did no better than red ones.

**Without the app.** `signals.py` also runs on its own, for example from Windows Task Scheduler:

```powershell
.venv\Scripts\python signals.py --lists my_watchlists.txt               # print the report
.venv\Scripts\python signals.py --lists my_watchlists.txt --telegram    # and send it (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)
.venv\Scripts\python signals.py                                         # use the lists saved in the app
```
## What it means: what happens next

You read "Bank of Japan raises rates to 1.5%". Instead of searching what that means, open the story's
**What happens next** panel (or the *What it means* tab, or `/impact` in Telegram):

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
| Business, Finance & Startups | Business & Markets · Startups & Venture | Reuters, Bloomberg, WSJ and FT headlines, CNBC, MarketWatch, BBC Business, NPR, TechCrunch, Crunchbase News, Sifted, Inc42 |
| Economy & World | Economy & Policy · Nepal: business & economy · Global events (G20, G7, IMF & summits) · The Economist & Economic Times · Geopolitics (kept short) | Reuters, Bloomberg, WSJ and FT headlines, Federal Reserve, ECB, Bank of England, The Economist, Economic Times, Google News event search, BBC World, Al Jazeera, UN News |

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
      RSS[60 RSS feeds<br/>news, central banks,<br/>magazines, tech press]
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
* Matching reports of the same event works on words, so now and then two related stories share a card or one event has two.
* Market prices come from Yahoo Finance's public data and can be delayed.
* Watchlist signals depend on the same free Yahoo data, which has no guarantee: if Yahoo changes it, scans can fail until the code is updated.
* Big jumps uses Yahoo's free stock screener. If Yahoo refuses it, the app falls back to Yahoo's ready-made gainer lists, which can miss some small companies. Notifications only arrive while the app or its desktop widget is open. The "with Widget" installer can start the widget when you sign in to Windows.
* Daily picks are ranked by popularity and word matching, not tested by anyone. Check a project before you install it.
* The app never changes Windows proxy or VPN settings, and a test checks that no code does. Its news requests follow whatever proxy or VPN is already on, like any other program. Its own window uses none.
* *What happens next* describes how markets have usually reacted in the past. Every event is different, and
  markets often move before the news when it was expected. It is not financial advice.
* The installer isn't code-signed yet, which is why Windows asks before running it.

## Contributing

Ideas, new sources and fixes are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and open an issue first for anything big.


## License

[MIT](LICENSE). Use it, change it, share it, and keep the credit.

<p align="center"><sub>Built for people who want the signal, not the noise.</sub></p>
