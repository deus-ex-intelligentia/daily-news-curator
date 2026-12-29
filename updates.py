"""Daily market commentary and primary-source policy releases."""

import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
import yaml
from bs4 import BeautifulSoup

from teapawt import KST, post_excerpt, recent_posts

LOG = logging.getLogger("curator.updates")
GROUPS = {
    "officials": "Policymakers on X",
    "investors": "Investors on X",
    "business_leaders": "Business leaders on X",
    "science_and_technology": "Science and technology on X",
    "ai_scientists": "AI scientists on X",
}
FEEDS = {
    "fed_speeches": ("Federal Reserve", "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml"),
    "fomc": ("Fed monetary policy", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
    "treasury": ("US Treasury", "https://home.treasury.gov/news/press-releases/statements-remarks"),
    "ecb": ("ECB", "https://www.ecb.europa.eu/rss/press.html"),
    "boj": ("Bank of Japan", "https://www.boj.or.jp/en/rss/whatsnew.xml"),
}
MARKET = re.compile(
    r"\$[A-Z]{1,6}\b|\b(?:invest(?:ing|or[s]?|ments?|ed)?|stocks?|shares?|equities|equity|"
    r"bonds?|yields?|treasur(?:y|ies)|bills?|debt|credit|loans?|mortgages?|funds?|portfolios?|"
    r"earnings|profits?|revenues?|valuations?|cash flow|dividends?|buybacks?|IPOs?|mergers?|"
    r"Tesla|TSLA|SpaceX|Starlink|xAI|Grok|robotaxis?|deliveries|production|capex|acquisitions?|funding|"
    r"markets?|S&P|nasdaq|indices|ETFs?|crypto|bitcoin|ethereum|BTC|ETH|gold|crude|oil|"
    r"currenc(?:y|ies)|FX|yen|dollar|inflation|deflation|CPI|PCE|GDP|payrolls?|unemployment|"
    r"rates?|fed|FOMC|ECB|BOJ|central banks?|monetary|fiscal|liquidity|tariffs?|sanctions|"
    r"productivity|recession|macro(?:economic)?|econom(?:y|ic|ies)|deficit|volatility)\b", re.I)
ERRORS = (requests.RequestException, ValueError, ET.ParseError, OverflowError)


def market_related(text: str) -> bool:
    words = re.sub(r"https?://\S+", "", text).strip()
    return len(words.split()) > 1 and bool(MARKET.search(words))


def sources(path: Path) -> dict:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("market_only"), bool):
        raise ValueError("Invalid source settings")
    limit = config.get("posts_per_account")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("Invalid account limit")
    feeds = config.get("policy_feeds")
    if not isinstance(feeds, list) or any(not isinstance(f, str) or f not in FEEDS for f in feeds):
        raise ValueError("Unknown policy feed")
    seen = set()
    for group in GROUPS:
        if not isinstance(config.setdefault(group, {}), dict):
            raise ValueError("Expected account mapping")
        for handle, name in config[group].items():
            if (not isinstance(handle, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle)
                    or handle.lower() in seen or not isinstance(name, str) or not name.strip()):
                raise ValueError("Invalid or duplicate account")
            seen.add(handle.lower())
    return config


def treasury_items(html: str):
    rows = BeautifulSoup(html, "html.parser").select("[data-news-list] > div")
    if not rows:
        raise ValueError("Treasury listing unavailable")
    for row in rows:
        stamp = row.select_one("time[datetime]")
        link = row.select_one('h3 a[href^="/news/press-releases/"]')
        if not stamp or not link:
            raise ValueError("Treasury listing changed")
        yield datetime.fromisoformat(stamp["datetime"]), link.get_text(" ", strip=True), link["href"]


def rss_items(xml: str):
    items = ET.fromstring(xml).findall("./channel/item")
    if not items:
        raise ValueError("Policy feed unavailable")
    for item in items:
        published = parsedate_to_datetime(item.findtext("pubDate") or "")
        yield published, item.findtext("title") or "", item.findtext("link") or ""


def policy_updates(key: str, content: str, now: datetime, *,
                   window: timedelta | None = timedelta(hours=24)) -> list[tuple[datetime, str, str]]:
    name, base = FEEDS[key]
    items = treasury_items(content) if key == "treasury" else rss_items(content)
    updates = []
    for published, title, href in items:
        if not published.tzinfo or not title.strip() or not href.strip():
            raise ValueError("Incomplete policy release")
        published = published.astimezone(KST)
        if published > now or (window is not None and published <= now - window):
            continue
        title = " ".join(title.split())
        if key == "boj" and not re.search(
                r"monetary policy|speech|governor|outlook for economic|money market operations|summary of opinions",
                title, re.I):
            continue
        if key == "ecb" and not re.search(
                r"monetary policy|governing council|interest rates?|inflation|financial stability|Lagarde|"
                r"/(?:sp|inter|is|press_conference)/", title + " " + href, re.I):
            continue
        url = urlsplit(urljoin(base, href.strip()))
        if url.scheme not in ("http", "https") or url.netloc != urlsplit(base).netloc:
            raise ValueError("Unexpected policy link")
        link = url._replace(scheme="https").geturl()
        updates.append((published, f"{name} · {published:%m-%d %H:%M} KST\n{title}", link))
    return updates


def briefing_updates(web, path: Path, now: datetime, *, x_limit: int | None = None) -> tuple[str, bool]:
    try:
        config = sources(path)
    except (OSError, ValueError, yaml.YAMLError):
        LOG.error("Check sources.yaml")
        return "Commentary and policy updates unavailable. Check sources.yaml.", True
    failures = []
    sections = []

    def section(title, items):
        seen = set()
        lines = []
        for _, text, url in sorted(items, reverse=True):
            if url not in seen:
                seen.add(url)
                lines.append(f"{text}\n{url}")
        if lines:
            sections.append(f"{title} · past 24 hours\n\n" + "\n\n".join(lines))

    releases = []
    for key in config["policy_feeds"]:
        name, url = FEEDS[key]
        try:
            releases.extend(policy_updates(key, web.html(url), now))
        except ERRORS:
            failures.append(name)
    section("Official releases", releases)
    grouped = {}
    for group, title in GROUPS.items():
        excerpts = []
        for handle, name in config[group].items():
            try:
                posts = recent_posts(web.html(f"https://teapawt.org/{handle}"), handle, now)
            except ERRORS:
                failures.append(f"@{handle}")
                continue
            if config["market_only"] and group not in ("ai_scientists", "science_and_technology"):
                posts = [post for post in posts if market_related(post.text)]
            for post in posts[-config["posts_per_account"]:]:
                excerpt = post_excerpt(post.text)
                text = f"{name} · @{handle} · {post.published:%m-%d %H:%M} KST\n{excerpt}"
                excerpts.append((post.published, text, f"https://x.com/{handle}/status/{post.post_id}"))
        grouped[title] = excerpts
    if x_limit is not None:
        newest = sorted((item for items in grouped.values() for item in items), reverse=True)[:x_limit]
        allowed = {url for _, _, url in newest}
        grouped = {title: [item for item in items if item[2] in allowed]
                   for title, items in grouped.items()}
    for title, excerpts in grouped.items():
        section(title, excerpts)
    if failures:
        LOG.warning("Update sources unavailable: %s", ", ".join(failures))
        sections.append("Updates unavailable from " + ", ".join(failures) + ".")
    return "\n\n".join(sections), bool(failures)
