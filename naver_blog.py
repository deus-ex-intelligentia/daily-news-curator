"""Read yesterday's titles for one category from the blog's public RSS feed."""

import xml.etree.ElementTree as ET
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

FEED = "https://rss.blog.naver.com/ranto28.xml"
CATEGORY = "경제/주식/국제정세/사회"


def yesterday_titles(xml, now):
    return rss_yesterday_titles(xml, now, {"blog.naver.com", "m.blog.naver.com"}, category=CATEGORY)


def rss_yesterday_titles(xml, now, hosts, *, category=None, description_excerpt=False):
    root = ET.fromstring(xml)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("Missing RSS channel")
    yesterday = now.date() - timedelta(days=1)
    matches = {}
    for item in channel.findall("item"):
        if category is not None and not any(
                (tag.text or "").strip() == category for tag in item.findall("category")):
            continue
        published = parsedate_to_datetime(item.findtext("pubDate") or "")
        if published.tzinfo is None:
            raise ValueError("Missing publication time zone")
        if published.astimezone(now.tzinfo).date() != yesterday:
            continue
        title = " ".join((item.findtext("title") or "").split())
        if not title and description_excerpt:
            body = BeautifulSoup(item.findtext("description") or "", "html.parser")
            words = body.get_text(" ", strip=True).split()
            title = " ".join(words[:25]) + ("…" if len(words) > 25 else "")
        link = (item.findtext("link") or "").strip()
        url = urlsplit(link)
        if not title or url.scheme not in ("https", "http") or url.hostname not in hosts:
            raise ValueError("Invalid blog post title or link")
        matches[link] = (published, title)
    return [(title, link) for link, (_, title) in sorted(
        matches.items(), key=lambda entry: entry[1][0], reverse=True)]
