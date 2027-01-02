"""Daily news digest. Preview with: python curator.py --dry-run."""

import argparse
import fcntl
import json
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, time as clock_time, timedelta
from decimal import Decimal
from html import escape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
import yaml
from briefing_html import briefing_url, render_briefing
from market_events import calendar_reminders
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from markets import market_briefing, round_large_quote
from coindesk import headlines as coindesk_headlines
from daily_papers import daily_paper_headlines
from naver_blog import FEED as NAVER_BLOG_FEED, rss_yesterday_titles, yesterday_titles
from resets import KST, PROFILE, recent_resets
from scheduler import briefing_time
from security_news import FEED as SECURITY_FEED, security_headlines
from subscribers import subscriber_ids
from teapawt import post_excerpt
from updates import GROUPS, briefing_updates

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("curator")
HADA = "https://news.hada.io/"
HADA_FEED = "https://feeds.feedburner.com/geeknews-feed"


@dataclass
class Story:
    title: str
    url: str
    summary: str = ""
    published: datetime | None = None


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def sentence(text: str) -> str:
    """Extract one sentence; do not invent a summary when text is unavailable."""
    text = clean(text)
    if not text:
        return "Summary unavailable from the source."
    text = re.split(r"(?<=[.!?。！？])\s+", text, maxsplit=1)[0]
    if len(text) > 350:
        text = text[:347].rstrip() + "…"
    return text


class Web:
    def __init__(self, *, retries=2, timeout=(10, 25)):
        self.session = requests.Session()
        self.timeout = timeout
        self.session.headers["User-Agent"] = "DailyNewsCurator/1.0 (personal daily digest)"
        # Only GET requests are retried; retrying a Telegram POST can duplicate a send.
        retry = Retry(total=retries, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["GET"], respect_retry_after_header=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def get(self, url: str, **kwargs) -> requests.Response:
        response = self.session.get(url, timeout=self.timeout, **kwargs)
        response.raise_for_status()
        return response

    def html(self, url: str, **kwargs) -> str:
        return self.get(url, **kwargs).content.decode("utf-8", errors="replace")


def parse_hada(html: str, limit: int) -> list[Story]:
    stories = []
    for row in soup(html).select(".topic"):
        link = row.select_one(".topictitle a")
        desc = row.select_one(".topicdesc")
        if link and link.get("href"):
            stories.append(Story(clean(link.get_text(" ")), urljoin(HADA, link["href"]),
                                 sentence(desc.get_text(" ")) if desc else ""))
    if not stories:
        raise ValueError("GeekNews front-page structure was not recognized")
    return stories[:limit]


def parse_hada_feed(xml: str, limit: int) -> list[Story]:
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(xml)
    stories = []
    for entry in root.findall("a:entry", ns):
        link = entry.find("a:link[@rel='alternate']", ns)
        title = entry.findtext("a:title", "", ns)
        content = entry.findtext("a:content", "", ns)
        if link is not None and title:
            doc = soup(content)
            first = doc.select_one("li, p")
            stamp = entry.findtext("a:published") or entry.findtext("a:updated")
            try:
                published = datetime.fromisoformat(stamp) if stamp else None
            except ValueError:
                published = None
            stories.append(Story(clean(title), link.attrib["href"],
                                 sentence((first or doc).get_text(" ")), published))
    if not stories:
        raise ValueError("GeekNews Atom feed had no recognizable entries")
    return stories[:limit]


def geeknews(web: Web, limit: int) -> tuple[list[Story], str]:
    try:
        return parse_hada(web.html(HADA), limit), ""
    except (requests.RequestException, ValueError):
        LOG.warning("GeekNews front page unavailable; using its latest-posts feed")
        return parse_hada_feed(web.html(HADA_FEED), limit), "Latest RSS posts; front-page trending order unavailable."


def hackernews(web: Web, limit: int, *, latest: bool = False) -> list[Story]:
    base = "https://hacker-news.firebaseio.com/v0/"
    ids = web.get(base + ("newstories.json" if latest else "topstories.json")).json()
    stories = []
    for item_id in ids:
        item = web.get(f"{base}item/{item_id}.json").json()
        if not item or item.get("deleted") or item.get("dead") or item.get("type") != "story":
            continue
        stamp = item.get("time")
        published = datetime.fromtimestamp(stamp, KST) if type(stamp) is int else None
        stories.append(Story(item["title"], item.get("url") or
                             f"https://news.ycombinator.com/item?id={item_id}",
                             sentence(soup(item["text"]).get_text(" ")) if item.get("text") else "",
                             published))
        if len(stories) == limit:
            break
    if not stories:
        raise ValueError("Hacker News returned no stories")
    return stories


def article_summary(web: Web, url: str) -> str:
    try:
        doc = soup(web.html(url))
        for selector in ['meta[property="og:description"]', 'meta[name="description"]']:
            meta = doc.select_one(selector)
            if meta and clean(meta.get("content", "")):
                return sentence(meta["content"])
        for tag in doc.select("script, style, nav, header, footer, aside"):
            tag.decompose()
        for paragraph in doc.select("article p, main p"):
            text = clean(paragraph.get_text(" "))
            if len(text) >= 60:
                return sentence(text)
    except requests.RequestException:
        LOG.warning("An article could not be fetched for its summary")
    return "Summary unavailable from the source."


def build_digest(web: Web, now: datetime, limit: int, *, quote_errors=None) -> tuple[str, bool]:
    today = now.date()
    sections = [f"Daily briefing · {today.isoformat()} · KST"]
    markets, failed = market_briefing(web, ROOT / "assets.yaml", quote_errors=quote_errors)
    if markets:
        sections.append(markets)
    updates, updates_failed = briefing_updates(web, ROOT / "sources.yaml", now, x_limit=3)
    if updates:
        sections.append(updates)
    failed |= updates_failed
    sparse = []
    for label, collect in [
        ("메르", lambda: yesterday_titles(web.html(NAVER_BLOG_FEED), now)),
        ("Ethan Cho", lambda: rss_yesterday_titles(
            web.html("https://ethancho12.substack.com/feed"), now, {"ethancho12.substack.com"})),
        ("Terence Tao", lambda: rss_yesterday_titles(
            web.html("https://mathstodon.xyz/@tao.rss"), now, {"mathstodon.xyz"}, description_excerpt=True)),
    ]:
        try:
            sparse.extend(f"{label}\n{title}\n{url}" for title, url in collect())
        except (requests.RequestException, ET.ParseError, ValueError, OverflowError):
            LOG.warning("%s feed unavailable.", label)
            sparse.append(f"{label} feed unavailable.")
            failed = True
    if sparse:
        sections.extend(["Sparse sources", *sparse])
    sections.append("Tech news · source excerpts in their original language")
    for name, fetch in [
        ("Hacker News", lambda: (hackernews(web, min(limit, 3)), "")),
        ("GeekNews", lambda: geeknews(web, min(limit, 3))),
    ]:
        sections.append(name)
        try:
            stories, note = fetch()
            if note:
                sections.append(note)
            for index, story in enumerate(stories, 1):
                summary = story.summary or article_summary(web, story.url)
                sections.append(f"{index}. {clean(story.title)}\n{summary}\n{story.url}")
        except (requests.RequestException, ValueError, KeyError, TypeError, ET.ParseError):
            # Avoid logging request URLs, which could include credentials in other APIs.
            LOG.error("%s collection failed", name)
            sections.append("Source unavailable; this is a partial digest.")
            failed = True
    try:
        posts = recent_resets(web.html(PROFILE), now)
        if posts:
            sections.append("Reset announcements · past 24 hours")
            sections.extend(post.message() for post in posts)
    except (requests.RequestException, ValueError):
        LOG.error("Teapawt collection failed")
        sections.append("Reset announcements unavailable from Teapawt. This is a partial digest.")
        failed = True
    sections.append("CoinDesk")
    try:
        headlines, note = coindesk_headlines(web)
        sections.append(note)
        sections.extend(f"{index}. {title}\n{url}" for index, (title, url) in enumerate(headlines[:3], 1))
    except (requests.RequestException, ET.ParseError, ValueError, OverflowError):
        LOG.warning("CoinDesk feeds unavailable.")
        sections.append("Feed unavailable.")
        failed = True
    try:
        papers = daily_paper_headlines(web)
        if papers:
            sections.extend(["HF Daily Papers", *(f"{index}. {title}\n{url}"
                                                   for index, (title, url) in enumerate(papers, 1))])
    except (requests.RequestException, ValueError):
        LOG.warning("Hugging Face Daily Papers feed unavailable.")
        sections.extend(["HF Daily Papers", "Daily Papers feed unavailable."])
        failed = True
    try:
        security = security_headlines(web.html(SECURITY_FEED), now)
        if security:
            sections.extend(["AI & Tech Security", *(f"{index}. {title}\n{url}"
                                                     for index, (title, url) in enumerate(security, 1))])
    except (requests.RequestException, ET.ParseError, ValueError):
        LOG.warning("The Hacker News security feed unavailable.")
        sections.extend(["AI & Tech Security", "Security feed unavailable."])
        failed = True
    return "\n\n".join(sections), failed


def chunks(text: str, limit: int = 3800) -> list[str]:
    """Keep entries and their links together when they fit the UTF-16 limit."""
    result, current, units = [], [], 0
    for entry in re.split(r"(?<=\n\n)", text):
        width = len(entry.encode("utf-16-le")) // 2
        if current and units + width > limit:
            result.append("".join(current))
            current, units = [], 0
        for char in entry:
            size = 2 if ord(char) > 0xFFFF else 1
            if units + size > limit:
                result.append("".join(current))
                current, units = [], 0
            current.append(char)
            units += size
    if current:
        result.append("".join(current))
    return result


WEB_LINK = re.compile(r"https?://[^\s<>]+", re.I)
BRIEFING_HEADINGS = {
    "Daily briefing": "☀️",
    "Markets": "📊",
    "Official releases": "🏛️",
    "Policymakers on X": "🎙️",
    "Investors on X": "💬",
    "Business leaders on X": "🏢",
    "Science and technology on X": "🔬",
    "AI scientists on X": "🔬",
    "HF Daily Papers": "🤗",
    "AI & Tech Security": "🔐",
    "Tech news": "💻",
    "GeekNews": "📰",
    "Hacker News": "🟠",
    "Naver Blog": "📝",
    "Sparse sources": "📝",
    "CoinDesk": "🪙",
    "Reset announcements": "🔔",
    "Market calendar": "📅",
}
DAILY_MOVE = re.compile(r"(?:^| ·\s+)(?:1D|≈24h) ([+-]\d+(?:\.\d+)?)(%| bp)(?=\s+·|$)")
QUOTE_HEADING = re.compile(r"(.+)  (-?[\d,.]+[^\n]*?) · \d{4}-\d{2}-\d{2} \d{2}:\d{2} KST")


def telegram_briefing_part(text: str, *, compact: bool = False) -> str:
    """Render complete digest entries using Telegram's supported HTML tags."""
    blocks = []
    for block in text.split("\n\n"):
        lines = block.split("\n")
        url = lines[-1]
        linked = len(lines) > 1 and WEB_LINK.fullmatch(url)
        lines = [escape(WEB_LINK.sub("[link]", line)) for line in (lines[:-1] if linked else lines)]
        if linked:
            # Policy and X entries put their timestamp above the headline or excerpt.
            index = 1 if (len(lines) > 1 and lines[0].endswith(" KST")
                          and not lines[0].startswith("Possible usage reset")) else 0
            try:
                host = urlsplit(url).hostname
            except ValueError:
                host = None
            if host:
                if host in ("x.com", "www.x.com") and index == 1 and " · @" in lines[0]:
                    lines[index] = escape(post_excerpt(WEB_LINK.sub("[link]", block.splitlines()[index])))
                number = re.match(r"\d+\. ", lines[index])
                prefix = number[0] if number else ""
                title = lines[index][len(prefix):] or "Open source"
                lines[index] = f'{prefix}<a href="{escape(url, quote=True)}">{title}</a>'
                if host in ("x.com", "www.x.com") and index == 1 and " · @" in lines[0]:
                    name, _, details = lines[0].partition(" · ")
                    lines[0] = f"<b>{name}</b>"
                    if compact:
                        lines = [f"{lines[0]} · {lines[1]}", *lines[2:]]
                    else:
                        lines[0] += f" · {details}"
        elif len(lines) == 1:
            icon = BRIEFING_HEADINGS.get(block.partition(" · ")[0])
            if icon:
                lines[0] = f"<b>{icon} {lines[0]}</b>"
        elif len(lines) == 2 and (quote := QUOTE_HEADING.fullmatch(lines[0])):
            name, price = quote.groups()
            lines[0] = f"{name}  <b>{round_large_quote(price)}</b>"
            move = DAILY_MOVE.search(lines[1])
            if name == "US 10Y Treasury":
                lines[0] = f"📜 {lines[0]}"
            elif move:
                value = float(move[1])
                up, down = ("▲", "▼") if move[2] == " bp" else ("🟢", "🔴")
                icon = up if value > 0 else down if value < 0 else "⚪"
                lines[0] = f"{icon} {lines[0]}"
            if compact:
                lines = [lines[0] + (f" · {move[0].strip(' ·')}" if move else "")]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def compact_briefing(text: str) -> str:
    """Keep the important sections and fit a single Telegram message."""
    sections = {}
    fx_quotes = {}
    update_notice = ""
    section = "Daily briefing"
    x_sections = set(GROUPS.values())
    omitted = 0
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        if block.startswith("Updates unavailable from "):
            sources = block.removeprefix("Updates unavailable from ").rstrip(".").split(", ")
            update_notice = f"{len(sources)} update sources unavailable. See server logs for details."
            continue
        heading = block.partition(" · ")[0]
        if block == "AI research":
            heading = "HF Daily Papers"
        if "\n" not in block and heading in BRIEFING_HEADINGS:
            section = heading
            sections.setdefault(section, [])
            if section == "Daily briefing":
                if re.fullmatch(r"Daily briefing · \d{4}-\d{2}-\d{2} · KST", block):
                    block = f"{block[:-3]}{briefing_time():%H:%M} KST"
                sections[section].append(telegram_briefing_part(block))
            continue
        lines = block.splitlines()
        if section == "Markets" and (quote := QUOTE_HEADING.fullmatch(lines[0])):
            name, price = quote.groups()
            if name in ("USD/KRW", "JPY/KRW"):
                number = Decimal(price.split()[0].replace(",", ""))
                precision = 2 if name == "JPY/KRW" else 0
                fx_quotes[name] = f"{name} <b>{number:,.{precision}f}</b>"
                continue
        if len(lines) > 1 and WEB_LINK.fullmatch(lines[-1]):
            if section == "HF Daily Papers" and not re.match(r"\d+\. ", lines[0]):
                index = len(sections[section]) + 1
                lines[0] = f"{index}. {lines[0]}"
            if section == "Sparse sources":
                if len(lines) == 2:
                    old_label, separator, title = lines[0].partition(" · ")
                    author = {"Naver Blog": "메르", "Substack": "Ethan Cho"}.get(old_label)
                    if separator and author:
                        lines = [author, title, lines[-1]]
                if len(lines) == 3:
                    author, title, url = lines
                    linked_title = telegram_briefing_part(f"{title[:220]}\n{url}", compact=True)
                    sections.setdefault(section, []).append(f"<b>{escape(author)}</b> · {linked_title}")
                    continue
            if section in ("GeekNews", "Hacker News"):
                lines = [lines[0], lines[-1]]
            elif section == "Official releases" and len(lines) >= 3:
                label = lines[0].split(" · ")[0]
                lines = [f"{label} · {lines[1]}", lines[-1]]
            elif section == "Reset announcements":
                lines = [*lines[:2], lines[-1]]
            if len(lines[0]) > 220:
                lines[0] = lines[0][:219] + "…"
        block = "\n".join(lines)
        if len(lines) == 1 and len(block) > 220:
            block = block[:219] + "…"
        if section in ("GeekNews", "Hacker News", "CoinDesk") and len(lines) > 1:
            count = sum("<a " in item for item in sections.get(section, []))
            if count >= 3:
                omitted += 1
                continue
        sections.setdefault(section, []).append(telegram_briefing_part(block, compact=True))

    if fx_quotes:
        sections.setdefault("Markets", []).append("💵 " + " · ".join(
            fx_quotes[name] for name in ("USD/KRW", "JPY/KRW") if name in fx_quotes))

    releases = sections.pop("Official releases", [])
    x_posts = []
    for group in tuple(sections):
        if group in x_sections:
            x_posts.extend(sections.pop(group))
    commentary = releases[:3] + x_posts[:3]
    if update_notice:
        commentary.append(update_notice)
    if commentary:
        sections["Policy & X"] = commentary
        omitted += max(0, len(releases) - 3) + max(0, len(x_posts) - 3)

    priority = ("Daily briefing", "Reset announcements", "Market calendar", "Markets",
                "AI & Tech Security", "HF Daily Papers", "Hacker News", "GeekNews", "Sparse sources", "Naver Blog",
                "CoinDesk", "Policy & X", "Tech news")
    kept = {}
    remaining = 3780
    for name in priority:
        heading = ("" if name == "Daily briefing" else "<b>🏛️ Policy &amp; X</b>"
                   if name == "Policy & X" else telegram_briefing_part(name))
        remaining -= len(heading.encode("utf-16-le")) // 2 + 4
        for item in sections.get(name, []):
            size = len(item.encode("utf-16-le")) // 2 + 2
            if size <= remaining:
                kept.setdefault(name, []).append(item)
                remaining -= size
            else:
                omitted += 1
        if heading and name in kept:
            kept[name].insert(0, heading)
    order = ("Daily briefing", "Markets", "Policy & X", "HF Daily Papers", "AI & Tech Security", "Hacker News", "GeekNews", "CoinDesk", "Sparse sources", "Naver Blog",
             "Reset announcements", "Market calendar", "Tech news")
    result = "\n\n".join("\n".join(kept[name]) for name in order if name in kept)
    if omitted:
        result += f"\n\n{omitted} more item(s) omitted."
    return result


class TelegramForbidden(RuntimeError):
    pass


def telegram(token: str, method: str, payload: dict) -> dict:
    try:
        response = requests.post(f"https://api.telegram.org/bot{token}/{method}",
                                 json=payload, timeout=(10, 30))
        if response.status_code == 429:
            raise RuntimeError("Telegram rate limit reached; retry this job later")
        if response.status_code == 403:
            raise TelegramForbidden("Telegram denied delivery to this chat")
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError("Telegram rejected the request; check bot access and chat ID")
        return data["result"]
    except (requests.RequestException, ValueError):
        raise RuntimeError("Telegram request failed; check credentials, chat ID, and network") from None


def save_state(path: Path, state: dict):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def check_resets(web: Web, now: datetime, state_path: Path, token: str, chat_id: str,
                 dry_run: bool, *, posts=None) -> int:
    if posts is None:
        try:
            posts = recent_resets(web.html(PROFILE), now)
        except (requests.RequestException, ValueError):
            LOG.error("Could not check @thsottiaux on Teapawt.")
            return 1
    if dry_run:
        print("\n\n".join(post.message() for post in posts) or "No matching posts in the past 24 hours.")
        return 0
    state = {"chat_id": chat_id, "sent": {}}
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state["chat_id"] != chat_id:
            raise RuntimeError("Reset alerts are configured for another chat. Check TELEGRAM_CHAT_ID.")
    # Keep IDs even when a post temporarily disappears from the mirror.
    cutoff = (now - timedelta(hours=24)).timestamp()
    state["sent"] = {key: ts for key, ts in state["sent"].items() if ts > cutoff}
    for post in posts:
        if post.post_id in state["sent"]:
            continue
        telegram(token, "sendMessage", {"chat_id": chat_id, "text": post.message(),
                 "link_preview_options": {"is_disabled": True}})
        state["sent"][post.post_id] = post.published.timestamp()
        save_state(state_path, state)
        time.sleep(1)
    return 0


def main() -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Print only; no Telegram or delivery state")
    parser.add_argument("--refresh", action="store_true", help="Fetch new data before resending")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--markets-only", action="store_true", help="Preview the watchlist without sending")
    mode.add_argument("--updates-only", action="store_true", help="Preview X posts and policy releases without sending")
    mode.add_argument("--check-resets", action="store_true", help="Check only @thsottiaux reset alerts")
    mode.add_argument("--check-calendar", action="store_true", help="Check upcoming market events")
    mode.add_argument("--publish-html", action="store_true", help="Save the HTML briefing and send its link")
    mode.add_argument("--resend", action="store_true", help="Send today's briefing again using current formatting")
    mode.add_argument("--chat-id", action="store_true", help="Read chat IDs after you message the bot")
    parser.add_argument("--date", type=date.fromisoformat, help="KST digest date, for dry runs only")
    args = parser.parse_args()
    if args.refresh and not args.resend:
        parser.error("--refresh requires --resend")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if args.date and not (args.dry_run or args.updates_only):
        parser.error("--date requires --dry-run or --updates-only")
    preview_hour = 8 if args.updates_only or args.check_resets else 9
    now = datetime.combine(args.date, clock_time(preview_hour), KST) if args.date else datetime.now(KST)
    if args.updates_only:
        updates, failed = briefing_updates(Web(), ROOT / "sources.yaml", now)
        print(updates or "No matching X posts or policy releases in the past 24 hours.")
        return int(failed)
    if args.markets_only:
        briefing, failed = market_briefing(Web(), ROOT / "assets.yaml")
        print(briefing or "Market briefing disabled in assets.yaml.")
        return int(failed)
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if args.chat_id:
        if not token:
            raise RuntimeError("Set TELEGRAM_BOT_TOKEN in .env first")
        updates = telegram(token, "getUpdates", {"timeout": 0, "allowed_updates": ["message"]})
        ids = {str(update["message"]["chat"]["id"]) for update in updates if "message" in update}
        print("Chat IDs: " + ", ".join(sorted(ids)) if ids else "No chats found. Send /start to your bot and try again.")
        return 0
    try:
        limit = 5 if args.check_resets or args.check_calendar else int(os.getenv("TOP_N", "5"))
    except ValueError:
        raise RuntimeError("TOP_N must be an integer from 1 to 30") from None
    if not 1 <= limit <= 30:
        raise RuntimeError("TOP_N must be an integer from 1 to 30")
    state_dir = ROOT / ".state"
    alert_path = state_dir / "resets.json"
    if not args.check_resets:
        try:
            reminders = calendar_reminders(ROOT / "market-events.yaml", now.date())
        except (ValueError, OSError, yaml.YAMLError):
            if args.check_calendar:
                raise RuntimeError("Check the dates and event entries in market-events.yaml") from None
            reminders = "Market calendar unavailable. Check market-events.yaml."
        if args.check_calendar and args.dry_run:
            print(reminders or "No market events in the next three KST calendar days.")
            return 0
        if args.check_calendar and not reminders:
            return 0
    if args.check_resets and args.dry_run:
        return check_resets(Web(), now, alert_path, "", "", True)
    if args.dry_run:
        digest, failed = build_digest(Web(), now, limit)
        print(render_briefing(now.date(), digest, reminders) if args.publish_html else
              "\n\n".join(filter(None, (digest, reminders))))
        return int(failed)
    if not token:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN in .env; see README.md")
    state_dir.mkdir(exist_ok=True, mode=0o700)
    subscriptions = state_dir / "subscribers.sqlite3"
    legacy = bool(chat_id and not subscriptions.exists())
    recipients = [chat_id] if legacy else subscriber_ids(subscriptions)
    if not recipients and not args.publish_html:
        LOG.info("No Telegram subscribers yet.")
        return 0
    job = "html" if args.publish_html else "calendar" if args.check_calendar else "run"
    lock_name = "resets.lock" if args.check_resets else f"{job}.lock"
    if args.publish_html:
        report = ROOT / "briefings" / f"{now.date().isoformat()}.html"
        try:
            link = briefing_url(os.getenv("BRIEFING_BASE_URL", ""), report.name)
        except ValueError:
            raise RuntimeError("Set BRIEFING_BASE_URL to the HTTPS address of the briefing directory") from None
    with (state_dir / lock_name).open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.info("Another instance of this job is already running")
            return 0
        if args.check_resets:
            if legacy:
                return check_resets(Web(), now, alert_path, token, chat_id, False)
            try:
                posts = recent_resets(Web().html(PROFILE), now)
            except (requests.RequestException, ValueError):
                LOG.error("Could not check @thsottiaux on Teapawt.")
                return 1
            failed = False
            for recipient in recipients:
                if recipient not in subscriber_ids(subscriptions):
                    continue
                try:
                    check_resets(Web(), now, state_dir / f"resets-{recipient}.json",
                                 token, recipient, False, posts=posts)
                except TelegramForbidden:
                    LOG.info("Skipping reset delivery to an unavailable chat.")
                except RuntimeError:
                    LOG.warning("Reset delivery failed for a subscriber.")
                    failed = True
            return int(failed)
        prefix = f"{job}-" if job != "run" else ""
        state_path = state_dir / f"{prefix}{now.date().isoformat()}.json"
        if args.resend:
            saved = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
            preview_path = state_dir / f"resend-{now.date().isoformat()}.json"
            if preview_path.exists():
                saved = json.loads(preview_path.read_text(encoding="utf-8"))
            text = saved.get("briefing_text")
            failed = saved.get("partial", False)
            if args.refresh or text is None:
                LOG.info("Fetching fresh data for the Telegram resend.")
                digest, failed = build_digest(Web(), now, limit)
                text = "\n\n".join(filter(None, (digest, reminders)))
            if args.refresh or not preview_path.exists():
                save_state(preview_path, {"briefing_text": text, "partial": failed})
            messages = [compact_briefing(text)]
            for recipient in recipients:
                for message in messages:
                    if not legacy and recipient not in subscriber_ids(subscriptions):
                        break
                    try:
                        telegram(token, "sendMessage", {"chat_id": recipient, "text": message,
                                 "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}})
                    except TelegramForbidden:
                        LOG.info("Skipping test delivery to an unavailable chat.")
                        break
                    except RuntimeError:
                        LOG.warning("Test delivery failed for a subscriber.")
                        failed = True
                        break
                    time.sleep(1)
            return int(failed)
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
        else:
            if args.check_calendar:
                digest, failed = reminders, False
            else:
                quote_errors = []
                digest, failed = build_digest(Web(), now, limit, quote_errors=quote_errors)
                usd_krw_error = next((error for error in quote_errors if error["symbol"] == "KRW=X"), None)
                if usd_krw_error and not args.publish_html:
                    report_path = state_dir / f"usd-krw-error-{now.date()}.json"
                    try:
                        save_state(report_path, {
                            "briefing_date_kst": now.date().isoformat(),
                            "recorded_at_kst": datetime.now(KST).isoformat(),
                            "provider": "Yahoo Finance",
                            "pair": "USD/KRW",
                            "request": {"range": "2y", "interval": "1d"},
                            **usd_krw_error,
                        })
                    except OSError:
                        LOG.warning("Could not write the USD/KRW diagnostic report.")
                    else:
                        LOG.info("USD/KRW diagnostic saved to %s", report_path)
            state = {"messages": chunks(digest), "sent": 0, "partial": failed, "chat_id": chat_id}
            if args.publish_html:
                report.parent.mkdir(exist_ok=True)
                temporary = report.with_suffix(".tmp")
                temporary.write_text(render_briefing(now.date(), digest, reminders), encoding="utf-8")
                temporary.replace(report)
                state["messages"] = [f"Daily briefing · {now.date()} · KST\n{link}"]
            elif not args.check_calendar:
                text = "\n\n".join(filter(None, (digest, reminders)))
                state["briefing_text"] = text
                state["messages"] = [compact_briefing(text)]
                state["parse_mode"] = "HTML"
            save_state(state_path, state)
        if legacy and state["chat_id"] != chat_id:
            raise RuntimeError("Today's saved digest belongs to another chat; check TELEGRAM_CHAT_ID")
        if args.publish_html and not report.is_file():
            raise RuntimeError("Today's saved HTML briefing is missing")
        progress = state.setdefault("recipients", {})
        if state.get("chat_id"):
            progress.setdefault(state["chat_id"], state["sent"])
        failed = state["partial"]
        delivered = 0
        for recipient in recipients:
            for index in range(progress.get(recipient, 0), len(state["messages"])):
                if not legacy and recipient not in subscriber_ids(subscriptions):
                    break
                try:
                    payload = {"chat_id": recipient, "text": state["messages"][index],
                               "link_preview_options": {"is_disabled": True}}
                    if state.get("parse_mode"):
                        payload["parse_mode"] = state["parse_mode"]
                    telegram(token, "sendMessage", payload)
                except TelegramForbidden:
                    LOG.info("Skipping briefing delivery to an unavailable chat.")
                    break
                except RuntimeError:
                    if legacy:
                        raise
                    LOG.warning("Briefing delivery failed for a subscriber.")
                    failed = True
                    break
                progress[recipient] = index + 1
                save_state(state_path, state)
                delivered += 1
                time.sleep(1)
        if delivered:
            LOG.info("Sent %d Telegram message part(s).", delivered)
        elif recipients and all(progress.get(recipient, 0) >= len(state["messages"])
                                for recipient in recipients):
            LOG.info("Today's briefing was already delivered to all current subscribers.")
        if state["partial"]:
            LOG.warning("The briefing is partial because one or more sources were unavailable.")
        return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        # RuntimeError messages above are controlled and contain no secrets.
        LOG.error("%s", error)
        sys.exit(1)
    except (OSError, ValueError):
        # Deliberately avoid exception repr/tracebacks that might expose bot URLs.
        LOG.error("Job failed. Check configuration, network, and local state; see README.md.")
        sys.exit(1)
