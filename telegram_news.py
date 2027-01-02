"""Long-poll Telegram for private, on-demand news requests."""

import argparse
import fcntl
import json
import logging
import os
import time
from threading import Thread
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from textwrap import shorten

import requests
import yaml

import curator as c
from industry_indices import industry_report
from scheduler import briefing_time, run_scheduler, x_alert_interval
from coindesk import latest as latest_coindesk
from subscribers import set_subscription, subscriber_ids
from resets import is_reset, Reset
from teapawt import post_excerpt, recent_posts
from updates import FEEDS, GROUPS, policy_updates, sources

BUTTON = "Latest news"
INDUSTRY_BUTTON = "Industry indices"
LIMIT = 5
LOG = logging.getLogger("telegram_news")


def catalog():
    config = sources(c.ROOT / "sources.yaml")
    choices = {"geek": "GeekNews", "hn": "Hacker News", "coindesk": "CoinDesk"}
    choices.update({f"feed:{key}": FEEDS[key][0] for key in config["policy_feeds"]})
    for group in GROUPS:
        for handle, name in config[group].items():
            choices[f"x:{handle}"] = f"{name} (@{handle})"
    choices["reset"] = "Tibo · Reset announcements"
    choices["markets"] = "Market quotes"
    choices["calendar"] = "Upcoming market events"
    return choices


def latest(web, key, now):
    if key == "geek":
        stories = c.parse_hada_feed(web.html(c.HADA_FEED), LIMIT)
    elif key == "hn":
        stories = c.hackernews(web, LIMIT, latest=True)
    elif key == "markets":
        text, _ = c.market_briefing(web, c.ROOT / "assets.yaml")
        return text or "The market watchlist is disabled."
    elif key == "calendar":
        return c.calendar_reminders(c.ROOT / "market-events.yaml", now.date())
    elif key.startswith("feed:"):
        feed = key.partition(":")[2]
        items = policy_updates(feed, web.html(FEEDS[feed][1]), now, window=None)
        return "\n\n".join(f"{title}\n{url}" for _, title, url in sorted(items, reverse=True)[:LIMIT])
    else:
        handle = "thsottiaux" if key == "reset" else key.partition(":")[2]
        posts = recent_posts(web.html(f"https://teapawt.org/{handle}"), handle, now,
                             window=None, include_replies=key == "reset")
        if key == "reset":
            matches = [Reset(p.post_id, p.published, p.text) for p in posts if is_reset(p.text)]
            return "\n\n".join(p.message() for p in reversed(matches[-LIMIT:]))
        return "\n\n".join(
            f"{p.published:%Y-%m-%d %H:%M} KST\n{post_excerpt(p.text)}\n"
            f"https://x.com/{handle}/status/{p.post_id}" for p in reversed(posts[-LIMIT:]))
    return "\n\n".join(
        "\n".join(filter(None, (story.title, story.summary, story.url))) for story in stories
    )


def news_items(key, now):
    web = c.Web()
    if key == "coindesk":
        return latest_coindesk(web)[:LIMIT]
    if key in ("geek", "hn"):
        stories = (c.parse_hada_feed(web.html(c.HADA_FEED), LIMIT) if key == "geek"
                   else c.hackernews(web, LIMIT, latest=True))
        return [(s.published, s.title, s.url) for s in stories]
    if key.startswith("feed:"):
        feed = key.partition(":")[2]
        return [(stamp, title.split("\n", 1)[-1], url) for stamp, title, url in
                policy_updates(feed, web.html(FEEDS[feed][1]), now, window=None)]
    handle = "thsottiaux" if key == "reset" else key.partition(":")[2]
    posts = recent_posts(web.html(f"https://teapawt.org/{handle}"), handle, now,
                         window=None, include_replies=key == "reset")
    return [(p.published, post_excerpt(p.text), f"https://x.com/{handle}/status/{p.post_id}")
            for p in posts if key != "reset" or is_reset(p.text)]


def combined_latest(now):
    labels = {key: name for key, name in catalog().items() if key not in ("markets", "calendar")}
    candidates, failures = [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        pending = {key: pool.submit(news_items, key, now) for key in labels}
        for key, future in pending.items():
            try:
                items = future.result()
            except (requests.RequestException, OSError, ValueError, KeyError, ET.ParseError, OverflowError):
                failures.append(labels[key])
                continue
            candidates.extend((stamp, labels[key], title, url) for stamp, title, url in items
                              if stamp is not None and stamp.tzinfo and stamp <= now)

    selected, deferred, seen, represented = [], [], set(), set()
    for item in sorted(candidates, reverse=True):
        _, label, _, url = item
        if url in seen:
            continue
        seen.add(url)
        if label in represented:
            deferred.append(item)
            continue
        represented.add(label)
        selected.append(item)
    lines = []
    for stamp, label, title, url in sorted((selected + deferred)[:LIMIT], reverse=True):
        lines.append(f"{len(lines) + 1}. {label} · {stamp.astimezone(c.KST):%m-%d %H:%M} KST\n"
                     f"{shorten(title, width=280, placeholder='…')}\n{url}")
    if not lines:
        lines.append("No dated news items were available.")
    if failures:
        lines.append("Sources unavailable: " + ", ".join(failures))
    return "Latest news\n\n" + "\n\n".join(lines)


def handle_update(token, subscriptions, update):
    callback = update.get("callback_query")
    message = callback.get("message", {}) if callback else update.get("message", {})
    chat = message.get("chat", {})
    if chat.get("type") != "private" or not chat.get("id"):
        return
    chat_id = str(chat["id"])

    def send(text, **extra):
        c.telegram(token, "sendMessage", {"chat_id": chat_id, "text": text,
                   "link_preview_options": {"is_disabled": True}, **extra})

    if callback:
        if str(callback.get("from", {}).get("id")) != chat_id:
            return
        try:
            c.telegram(token, "answerCallbackQuery", {"callback_query_id": callback["id"]})
        except RuntimeError:
            LOG.info("Could not acknowledge the button press. Processing the request.")
        key = callback.get("data", "")
        try:
            choices = catalog()
            if key not in choices:
                send("This source changed. Tap Latest news to refresh the menu.")
                return
            title = choices[key]
            text = latest(c.Web(), key, datetime.now(c.KST))
        except (requests.RequestException, OSError, ValueError, KeyError, ET.ParseError, yaml.YAMLError):
            send("That source is temporarily unavailable.")
            return
        for part in c.chunks(title + "\n\n" + (text or "No matching items available.")):
            send(part)
        return

    text = message.get("text", "").strip()
    command = text.split(maxsplit=1)[0] if text else ""
    if command == "/start":
        set_subscription(subscriptions, chat_id, True)
        keyboard = [[{"text": BUTTON}]]
        if chat_id == os.getenv("INDUSTRY_INDEX_RECEIVER_CHAT_ID"):
            keyboard.append([{"text": INDUSTRY_BUTTON}])
        send("Subscribed to briefings and reset alerts. Tap Latest news for the five newest items. Send /stop to unsubscribe.", reply_markup={
            "keyboard": keyboard, "resize_keyboard": True, "is_persistent": True})
    elif command == "/myid":
        send(f"Your private chat ID is {chat_id}.")
    elif text in (INDUSTRY_BUTTON, "/indices"):
        if chat_id != os.getenv("INDUSTRY_INDEX_RECEIVER_CHAT_ID"):
            send("Industry indices are available only to the bot owner.")
            return
        send(industry_report(lambda: c.Web(retries=0, timeout=(5, 10))))
    elif command == "/stop":
        set_subscription(subscriptions, chat_id, False)
        send("Unsubscribed from scheduled messages. You can still use Latest news. Send /start to resubscribe.")
    elif text in (BUTTON, "/latest"):
        try:
            result = combined_latest(datetime.now(c.KST))
        except (OSError, ValueError, yaml.YAMLError):
            send("The source list is temporarily unavailable.")
            return
        for part in c.chunks(result):
            send(part)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule", action="store_true", help="Also run the scheduled briefing and alert jobs")
    args = parser.parse_args()
    c.load_dotenv(c.ROOT / ".env")
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env.")
    if args.schedule:
        try:
            daily_time = briefing_time()
            interval = x_alert_interval()
        except ValueError as error:
            raise SystemExit(str(error)) from None
    c.logging.basicConfig(level=c.logging.INFO)
    state_dir = c.ROOT / ".state"
    state_dir.mkdir(mode=0o700, exist_ok=True)
    state_path = state_dir / "telegram-news.json"
    subscriptions = state_dir / "subscribers.sqlite3"
    with (state_dir / "telegram-news.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("The Telegram news worker is already running.") from None
        subscriber_ids(subscriptions)
        if args.schedule:
            LOG.info("Daily briefing scheduled at %s KST.", daily_time.strftime("%H:%M"))
            LOG.info("X alert checks scheduled every %d minute(s).", interval)
            Thread(target=run_scheduler, args=(c.ROOT, daily_time, interval), daemon=True).start()
        offset = json.loads(state_path.read_text())["offset"] if state_path.exists() else 0
        while True:
            try:
                updates = c.telegram(token, "getUpdates", {"offset": offset, "timeout": 20,
                                    "allowed_updates": ["message", "callback_query"]})
                for update in updates:
                    try:
                        handle_update(token, subscriptions, update)
                    except c.TelegramForbidden:
                        LOG.info("Skipping an update from a chat that blocks delivery.")
                    offset = update["update_id"] + 1
                    c.save_state(state_path, {"offset": offset})
            except RuntimeError:
                LOG.warning("Telegram request failed. Retrying in 10 seconds.")
                time.sleep(10)


if __name__ == "__main__":
    main()
