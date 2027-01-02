# Daily news curator

A cron-driven Python bot that sends a morning digest through Telegram.

- **Markets** · prices, yields and changes for the watchlist in [assets.yaml](assets.yaml), with each quote's timestamp in KST.
- **Official releases and commentary** · policy announcements, speeches and selected X posts from the last 24 hours, grouped by source. Edit [sources.yaml](sources.yaml) to change what is included.
- **GeekNews:** top 3 front-page entries at collection time. If the front page blocks automated access, use the site's linked Atom feed and explicitly label the results as **latest posts**, not trending.
- **Hacker News:** top 3 stories in the official API's `topstories` order at collection time.
- **🤗 HF Daily Papers** · up to three numbered and linked [Hugging Face Daily Papers](https://huggingface.co/papers) titles, ranked by upvotes in the latest available daily edition. An edition can repeat if Hugging Face has not published a new one.
- **🔐 AI & Tech Security** · up to three recent [The Hacker News](https://thehackernews.com/) headlines about AI and technology security incidents or post-quantum security. The job scans the feed for matches from the past 24 hours and shows a feed error separately from a quiet day.
- **CoinDesk** · three headlines from its Most Read ranking when available. The labeled RSS fallback shows the three latest published stories. The on-demand Latest news button uses RSS timestamps for CoinDesk.
- **Sparse sources** · clickable titles published on the previous KST calendar day from Naver Blog (ranto28, only `경제/주식/국제정세/사회`) and [Ethan Cho MediumRare](https://ethancho12.substack.com/) on Substack. The section appears only when there are matching titles or a feed failure.
- **[Tibo Sottiaux](https://x.com/thsottiaux)** via [Teapawt](https://teapawt.org/thsottiaux) · possible usage-limit reset announcements from the past 24 hours, with the original X link and Korean time. This section only appears when there are matches or a collection error.
- Each GeekNews and Hacker News entry includes a title, one sentence extracted from the source description or article text, and a link. Original languages are preserved. Summaries are extractive: no translation, paid AI service, or generated interpretation. If a page blocks access or provides no usable text, say the summary is unavailable.

## Why Telegram

Telegram is the simplest choice for a personal daily digest: create a bot with [BotFather](https://core.telegram.org/bots/tutorial#obtain-your-bot-token), send it `/start`, then call [`sendMessage`](https://core.telegram.org/bots/api#sendmessage). No web server or webhook is necessary for scheduled outbound delivery. Normal low-volume bot messaging is free; see [Telegram's limits](https://core.telegram.org/bots/faq#how-do-i-avoid-hitting-limits).

WhatsApp's official Business Platform adds business onboarding and message-template management. Its [messaging policy](https://business.whatsapp.com/policy) requires approved templates to initiate conversations outside the 24-hour customer service window. Its [pricing](https://business.whatsapp.com/products/platform-pricing) depends on message category and recipient market. These constraints add work for a daily proactive digest, so this project implements Telegram.

Source references: [official Hacker News API](https://github.com/HackerNews/API), [GeekNews subscription links](https://news.hada.io/geekbots).

## Setup

Requires Python 3.11+ on macOS or Linux.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

1. In Telegram, open **@BotFather**, use `/newbot`, and put the resulting token in `.env` as `TELEGRAM_BOT_TOKEN`. Keep this token private.
2. Open your new bot and send `/start`.
3. Start the Telegram worker described below. Each person who sends `/start` in a private chat subscribes to the scheduled briefing and reset alerts.
4. Set `TOP_N` below 3 to show fewer GeekNews and Hacker News stories.

Preview without sending or recording delivery state:

```sh
sh scripts/run-daily.sh --dry-run
sh scripts/run-daily.sh --check-resets --dry-run
sh scripts/run-daily.sh --markets-only
sh scripts/run-daily.sh --updates-only
```

The last three commands preview reset alerts, market quotes, and commentary with official releases, respectively. Add `--date YYYY-MM-DD` to a dry run or `--updates-only` to set the preview date. The daily briefing uses 09:00 KST for dated previews. Only items still visible in the current feeds are available. Trending stories and market quotes always reflect collection time.

Send a real digest after reviewing the preview:

```sh
sh scripts/run-daily.sh
```

## Market watchlist

Edit [assets.yaml](assets.yaml) to replace the examples or change their order. Set `assets: []` to disable the section. The reset-only job never fetches quotes. Existing installations should rerun `.venv/bin/python -m pip install -r requirements.txt` to install PyYAML.

```yaml
periods: [1D, 1W, YTD]
assets:
  - {symbol: SPY, name: S&P 500 ETF}
  - {symbol: ETH-USD, name: Ethereum}
  - {symbol: "^TNX", name: US 10Y Treasury, type: yield}
  - {symbol: "EURUSD=X", name: EUR/USD, decimals: 4}
```

- Use a Yahoo Finance `symbol`. Quote symbols that start with digits to preserve leading zeros. Optional fields are `name`, `unit`, `decimals` (0–10), and `type` (`price` or `yield`). Units are display labels only. Prices keep the source currency.
- Quote values with three or more digits before the decimal point round to whole units. Smaller values display two decimal places by default, or three for yields. Set `decimals` for an asset to override the precision of smaller values. Changes use the underlying unrounded data.
- Each row uses the latest regular-market quote and its time, which may be delayed or from the last session. Price changes compare the quote with historical closes and exclude dividends. For a yield series quoted in percent, `type: yield` shows differences in basis points.
- `1D` compares with the preceding available daily close. For crypto, `≈24h` uses the last completed five-minute bar at or before the 24-hour mark. `1W`, `1M` and `1Y` compare with the close seven days, one calendar month and one calendar year earlier. `YTD` compares with the last close of the prior year. Dates follow the exchange's trading calendar as represented by the feed.
- For missing daily observations, the search goes back up to seven additional calendar days. A dash means there is no usable baseline. The WTI example tracks the futures series, which can change contracts, so the change can include a roll effect.
- Data comes from the public Yahoo Finance chart endpoint without an API key. Availability and coverage can change. A quote failure leaves the other assets and news in the digest and returns exit code 1. Already prepared digests keep their saved contents until the next day.

## Official releases and X posts

The morning digest uses the latest 24 hours by publication time. Times are displayed in KST. A central bank can publish minutes weeks after a meeting. The publication timestamp determines inclusion.

| Section | Sources |
| --- | --- |
| Official releases | [Federal Reserve speeches and testimony, including the Chair, and monetary policy releases](https://www.federalreserve.gov/feeds/feeds.htm), [US Treasury statements and remarks](https://home.treasury.gov/news/press-releases/statements-remarks), selected [ECB](https://www.ecb.europa.eu/home/html/rss.en.html) and [Bank of Japan](https://www.boj.or.jp/en/whatsnew/) speeches and policy news |
| Policymakers on X | [Scott Bessent](https://x.com/SecScottBessent) |
| Investors on X | [Bill Ackman](https://x.com/BillAckman), [Ray Dalio](https://x.com/RayDalio), [Cathie Wood](https://x.com/CathieDWood), [Jeffrey Gundlach](https://x.com/TruthGundlach), [Lyn Alden](https://x.com/LynAldenContact), [Mohamed El-Erian](https://x.com/elerianm) |
| Business leaders on X | [Elon Musk](https://x.com/elonmusk) |
| AI scientists on X | [Demis Hassabis](https://x.com/demishassabis) |

The official section uses institutional websites and gives the original headline and link. X posts are separate excerpts from public Teapawt timelines, with a link to the original. The named X accounts remain fixed until you edit the configuration, even when officials change roles.

- Edit `sources.yaml` using `handle: Display name` without the @ sign. Use `{}` for an empty group and `policy_feeds: []` to turn off official releases.
- Accounts in `ai_scientists` skip the market filter so research posts can appear even without financial keywords. The same 24-hour window and per-account limit apply.
- The default is the two newest matching posts per account. Adjust `posts_per_account` from 1 to 10. The filter uses English finance and company keywords, including Tesla, SpaceX, Starlink, xAI and Grok. It can miss relevant posts or include unrelated ones. Set `market_only: false` to remove the keyword and minimum length checks.
- The bot skips replies, reposts, quoted text and media-only posts. It reads one profile page per account, so high activity or mirror delays may cause omissions. Duplicate post IDs and release links are removed within a digest. Source failures are listed separately. No separate alerts are sent for these updates.

## Daily Telegram briefing at 09:00 KST

If USD/KRW fails while generating a new Telegram briefing, the bot saves a
diagnostic file at `.state/usd-krw-error-YYYY-MM-DD.json` and logs its path.
The report includes the failure type and HTTP status when available.

To test formatting changes on Telegram, run `sh scripts/run-daily.sh --resend`.
Each invocation sends a test copy to all current subscribers, including anyone
who already received today's briefing. It reapplies the current formatting to
today's saved briefing text and leaves scheduled delivery progress intact.
If no reusable text is saved, it fetches fresh data once. Further test sends
that day reuse the same news.
Run `sh scripts/run-daily.sh --resend --refresh` to replace the test copy with
fresh data, including any newly added sources.

Run the default job to send the full briefing as Telegram text, with clickable
titles and market calendar reminders. Use the existing project user's crontab
and the timezone that cron actually uses.

The Telegram briefing uses one compact message. Market rows show the security
name, bold price, and daily move. It includes up to three ranked headlines each from Hacker News, GeekNews, and CoinDesk, in that order. It also includes up to three X posts across all accounts and up to three official releases.
Reset notices and calendar reminders get priority when space is limited.

| Cron timezone | Schedule |
| --- | --- |
| UTC | `0 0 * * *` |
| Asia/Seoul | `0 9 * * *` |

For a UTC server, use this entry in place of an older morning HTML or calendar entry.

```cron
0 0 * * * /bin/sh "/absolute/path/daily-news-curator/scripts/run-daily.sh" >> "/absolute/path/daily-news-curator/cron.log" 2>&1
```

## Optional hourly reset alerts

If you use cron for scheduling, use this entry for the reset job. The worker sends qualifying alerts as soon as it detects them. A post can take up to an hour to reach a scheduled check, plus any mirror delay.

```cron
0 * * * * /bin/sh "/absolute/path/daily-news-curator/scripts/run-daily.sh" --check-resets >> "/absolute/path/daily-news-curator/resets.log" 2>&1
```

- The first check sends matches from the past 24 hours. Later checks skip confirmed post IDs stored in `.state/resets.json`. The morning digest still recaps any matches independently. No X API key is needed.
- The checker reads the latest public profile page and matches English reset phrases in @thsottiaux’s own text. Quoted text is excluded. Posts may be missed if the mirror lags, the wording changes, or posts scroll off the page. A match does not verify an individual account’s quota.
- Post timestamps are displayed in KST. Explicit times like “tomorrow by 4pm PST” use the Pacific calendar date of the post. Relative times such as “reset in 2 hours” are estimated from the post timestamp. The alert says when an exact time is unavailable. Check the original wording for eligibility and whether the reset has already happened.
- With no matches the alert job stays silent. Fetch or parsing failures log an error and exit with code 1. A separate lock keeps concurrent alert checks from sending the same post twice.

## Reliability and limitations

- GET requests have timeouts and retry transient errors. Source failures are included in a partial digest, with exit code 1.
- Telegram messages are split below the platform limit, including emoji. The daily report escapes all source text before applying clickable title markup.
- `.state/` holds each day's digest and delivery progress. Concurrent runs are locked; rerunning the job resumes unsent parts without intentionally resending confirmed parts. Keep this directory persistent. Use a dry run to preview without broadcasting.
- If Telegram accepts a message but its response is lost, or the process crashes before saving progress, a retry may duplicate that part. Telegram does not provide an idempotency key for `sendMessage`.
- Once prepared, a day's digest is frozen, including any source failures. Rerunning does not refresh a partial digest. Inspect logs and use a dry run to diagnose; the next day's job fetches sources again. There is no automatic catch-up for a day when the host was offline.
- HTML layouts, access restrictions, and source descriptions can change. GeekNews's front page returned HTTP 403 during initial verification, so its latest-posts fallback is a known limitation for trending coverage. The bot does not bypass access restrictions. Extracted first sentences may be less informative than human or AI-written summaries.
- `.env`, `.state/`, logs, and `.venv/` are ignored by Git. Bot tokens are not logged. State and logs can grow over time; review them periodically.

## Checks

```sh
.venv/bin/python -m unittest discover -s tests -v
sh -n scripts/run-daily.sh
```

## Optional standalone market calendar reminders

The daily report already includes market reminders. The optional standalone job sends the events
that fall one, two, or three KST calendar days ahead. It stays quiet on empty
days. The market calendar is maintained in [market-events.yaml](market-events.yaml).
Enter dates in KST and update them against official schedules. The starter list
covers selected US jobs, CPI, Fed, options expiry and Russell dates. Additional
events need a dated entry. The job does not download calendar updates.

Preview without Telegram delivery or state changes.

```sh
sh scripts/run-daily.sh --check-calendar --dry-run --date 2027-01-05
```

Add the following to the project user's crontab on a UTC server. For a server
running cron in Asia/Seoul, use `0 9 * * *` instead.

```cron
0 0 * * * /bin/sh "/absolute/path/daily-news-curator/scripts/run-daily.sh" --check-calendar >> "/absolute/path/daily-news-curator/calendar.log" 2>&1
```

## Optional HTML briefing

Run the HTML job to combine markets, policy and X updates, tech news, reset
announcements, and any upcoming market reminders. The job saves one dated page
under `briefings/` and sends its HTTPS link to Telegram. The original
announcements and articles are linked from the page.

Serve only the `briefings/` directory over HTTPS using a static server such as
Nginx or Caddy. Set `BRIEFING_BASE_URL` in `.env` to the HTTPS URL that maps to
this directory. Make sure your phone can reach that URL. For a private briefing,
protect the directory with authentication or a private network. Keep the project
root, `.env` and `.state/` outside the served directory.

Preview the HTML with `sh scripts/run-daily.sh --publish-html --dry-run`.
Schedule the HTML job in place of the daily text and calendar entries if you
want a single morning link. For a UTC server, use the following entry. For
an Asia/Seoul server, use `0 9 * * *`.

```cron
0 0 * * * /bin/sh "/absolute/path/daily-news-curator/scripts/run-daily.sh" --publish-html >> "/absolute/path/daily-news-curator/briefing.log" 2>&1
```

## Fetch the latest news from Telegram

Run the worker with your bot token. Send `/start` in a private chat to
subscribe and show the **Latest news** keyboard button, or use
`/latest` to request the same briefing. Both return up to five items total
across GeekNews, Hacker News, official releases, tracked X accounts and reset
announcements. The worker sorts by feed timestamps, skips undated items,
and removes duplicate links. It picks the newest item from each source first,
then fills any remaining slots with the newest remaining items. Each item shows
its source and time in KST.
Market quotes and calendar entries are outside the news ranking.

On Ubuntu, keep this worker running with a systemd service. Replace the
user and paths with the account and directory you use for the curator.

```ini
[Unit]
Description=Daily news curator Telegram worker
After=network-online.target
Wants=network-online.target

[Service]
User=curator
WorkingDirectory=/opt/daily-news-curator
ExecStart=/opt/daily-news-curator/.venv/bin/python /opt/daily-news-curator/telegram_news.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Save this as `/etc/systemd/system/telegram-news.service`, then run
`sudo systemctl daemon-reload` and `sudo systemctl enable --now telegram-news.service`.
Use one polling worker per bot. The bot must have polling available and no
active webhook. Keep `.state/subscribers.sqlite3` persistent and run the worker
and cron under the same Ubuntu user. Anyone with the bot link can opt in.
People who already started the bot can send `/start` again to register.
Send `/stop` to unsubscribe from broadcasts.

`TELEGRAM_CHAT_ID` is optional for legacy single-chat installs before the
subscription database is created. You can remove it when using subscriptions.

## X post alerts every five minutes

The watchlist in [x-alerts.yaml](x-alerts.yaml) starts with Elon Musk and
lauren. Each check looks for new original posts, including quote posts with
their own text, and sends an excerpt of up to 140 characters with a link to
Telegram subscribers. Longer excerpts end at a word boundary when possible.
The first check establishes a baseline without sending older posts. The job
checks one public Teapawt profile page per account, so mirror delays and busy
timelines can affect coverage. Keep the state directory persistent.

Set an account to `false` to pause its alerts. After the job observes that it
is paused, the next enabled check establishes a new baseline. The watchlist
does not change the account's inclusion in the daily briefing.

Add this entry to the same Ubuntu user's crontab, replacing the repo path.
The five-minute schedule works in either UTC or KST.

```cron
*/5 * * * * /absolute/path/daily-news-curator/.venv/bin/python /absolute/path/daily-news-curator/x_alerts.py >> /absolute/path/daily-news-curator/x-alerts.log 2>&1
```

## Run everything with one systemd service

Add `--schedule` to the existing Telegram worker's `ExecStart` line. That
enables the 09:00 KST Telegram briefing by default, hourly Tibo reset checks,
and the X watchlist checks every five minutes. The alert jobs also check
once at service startup. The service needs to be running at 09:00 KST
for the scheduled briefing.

Use `sudo systemctl edit telegram-news` and add a drop-in using the absolute
path to your clone. The empty `ExecStart=` clears the earlier command.

```ini
[Service]
ExecStart=
ExecStart=/opt/daily-news-curator/.venv/bin/python /opt/daily-news-curator/telegram_news.py --schedule
```

Then run `sudo systemctl restart telegram-news` and check
`sudo journalctl -u telegram-news -f`. If these jobs already have crontab
entries, remove those entries to avoid scheduling each job twice.

With `--schedule`, set `BRIEFING_TIME_KST=07:00` in `.env` for a 07:00 KST
briefing and restart `telegram-news`. The default is 09:00 KST. Alert intervals
are independent of the briefing time.

## Industry indices on demand

Send `/myid` in your private bot chat to find its chat ID. Add
`INDUSTRY_INDEX_RECEIVER_CHAT_ID=your_numeric_id` to the server's `.env` and restart
`telegram-news`. Send `/start` to refresh the keyboard. The **Industry indices**
button and `/indices` return the same snapshot and are available only to that
private chat.

The snapshot shows 14 series with observation dates. It covers semiconductor
equities and production, four Ornn GPU prices, six Ornn token prices, Henry Hub
natural gas, and the New York Fed supply chain index. A failed feed is marked
unavailable while other values can still appear.

Set `X_ALERT_INTERVAL_MINUTES=15` in `.env` and restart the systemd worker to
check the X alert watchlist every 15 minutes. The default is five minutes, and
the alert job still checks once at startup. The briefing and Tibo schedules
are independent of this setting.
